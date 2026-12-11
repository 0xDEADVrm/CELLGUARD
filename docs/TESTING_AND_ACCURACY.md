# Testing methodology & accuracy evaluation

> Every number in this document is reproducible:
> `cd backend && python -m scripts.validate_accuracy --out ../docs/ACCURACY_RESULTS.json`
> (fixed seeds; about 40 s on a laptop-class CPU). The raw output from the run that produced this document is in
> [`ACCURACY_RESULTS.json`](ACCURACY_RESULTS.json). Only numbers backed by this reproducible test are reported.
> No "99% accuracy"-style claim is made, and every detection metric refers to the **synthetic** benchmark.

## 1. Test layers

| Layer | Tool | What it covers | Result (2026-12-11) |
|---|---|---|---|
| Unit & property tests | pytest (`backend/tests`) | DSP estimators, path-loss reference values, polarization identities, fading statistics, crypto KATs and fail-closed behaviour, replay window, PKI/TLS lab, detectors, rules, ML protocol, hash chains, source localization (9 tests), Argon2id, gateway-token guard, live ingestion and rules (10 tests, incl. the v2.2 fresh-install source regression and the v2.3 GPS walk) | **96 passed** (SQLite, v2.3) and **94 passed** (PostgreSQL 16 + PostGIS 3) |
| API/integration tests | pytest + FastAPI TestClient | auth, lockout, RBAC (401/403), input validation (422), end-to-end acceptance flow, audit-chain and evidence tamper detection, importer validation, safe 404s | included above |
| Scientific validation suite | `app/services/validation.py` (API: `POST /api/reports/validation/run`, `GET /api/reports/validation`; PDF via `/api/reports/evaluation.pdf`) | estimator error against analytical/published references | **33/33 checks pass** |
| Laravel gateway | PHPUnit (`gateway/tests`) | 18 canonical-JSON vectors, audit/custody hashes, JWT and Argon2id generated **by Python** and checked in PHP; Python float `repr`; login/lockout/rate limit/forged, expired and wrong-issuer tokens; RBAC; alerts; user admin; audit and custody tamper detection; evidence write-once, path traversal, tamper alert; engine forwarding (JSON, multipart, binary, headers, 502); SPA traversal | **30 passed** (incl. 6 user-activity tests, v2.1) |
| Live interoperability | `backend/scripts/cross_verify.py` against running gateway + engine | engine isolation (403 without token); gateway login → engine call; localization via the gateway; PHP-acquired evidence; engine PDF + signed bundle of that evidence verified with `verify_bundle.py`; mixed-writer audit and custody chains verified by **both** implementations | v2.0: **15/15** on SQLite, PostgreSQL + PostGIS, and nginx → PHP-FPM → engine in prod mode. v2.1 (adds the activity chain checked by both verifiers): **18/18** on SQLite. v2.2 (runs on a fresh install, creates and disables its own temporary account): **21/21** on SQLite |
| Fresh live installation (v2.1) | `backend/scripts/live_check.py` against a running `app.setup` install | admin creates users; analyst/viewer work; admin sees each history incl. download SHA-256 equal to the bytes received; presence; sign-out revocation; activity chain (PHP = Python); sensor agent → gateway → engine; live rules; 4-sensor RSS localization of a known test emitter | **22/22** on SQLite and **22/22** on PostgreSQL 16 + PostGIS |
| Concurrency | 120 concurrent PHP and Python audit writes (8 PHP workers, 4 uvicorn workers, PostgreSQL) | no forked chain | chain valid in both verifiers; 120/120 HTTP 200 |
| Detection evaluation | `app/detection/evaluation.py` | held-out precision/recall/F1/FPR/FNR, confusion counts, bootstrap CI, event-level latency | see §3 |
| Lab scenarios | `app/lab/scenarios.py` | expected vs. observed detection for 12 attack/defense scenarios | **12/12 pass** |
| End-to-end UI | Playwright (`frontend/e2e/pages.spec.ts`) | login, all 18 dashboard sections render, no console/page errors | **pass** through the Laravel gateway, on a fresh live install, both empty and after the live check has filled it |
| Static checks | ruff (E9, F, B), Laravel Pint, TypeScript `tsc` strict | | clean |
| Deployment checks | manual | prod mode refuses to start without strong secrets; OpenAPI/docs disabled in prod; nginx proxy negotiates TLS 1.3 and refuses TLS 1.2; PostGIS GiST index used by `ST_DWithin` | verified |

Not executed in this build environment: `docker compose up`, because no Docker daemon was available. The image
steps were each run individually on the host: `npm ci && npm run build`, `pip install -r requirements.txt`,
`composer install`, PostGIS init, the nginx TLS 1.3 config, and the nginx edge → PHP-FPM configuration with the
production PHP settings.

## 2. Scientific validation (estimator error vs. known truth)

Synthetic inputs are generated with stored ground truth, so error is measured, not assumed.

### 2.1 Spectrum (Module 3)

| Quantity | Conditions | MAE | RMSE | Bias | Tolerance | Pass |
|---|---|---|---|---|---|---|
| Tone frequency | 200 tones, SNR 70–95 dB/Hz, Hann, N = 4096, Δf = 468.75 Hz, K = 31 | — | **0.029 Hz** | — | < 0.01 bin (4.69 Hz) | ✔ |
| Tone power | same | — | max **0.005 dB** | — | 0.2 dB | ✔ |
| Noise floor: two_tones | 60 trials | 0.022 dB | **0.026 dB** | +0.003 dB | RMSE < 0.2, \|bias\| < 0.15 dB | ✔ |
| Noise floor: clean_lte_1p4 | 60 trials | 0.026 dB | **0.032 dB** | +0.006 dB | same | ✔ |
| Noise floor: wideband_noise_rise | 60 trials | 0.027 dB | **0.032 dB** | +0.006 dB | same | ✔ |
| Noise floor: narrowband_spur | 60 trials | 0.026 dB | **0.032 dB** | +0.006 dB | same | ✔ |
| Noise floor: bursty_channel | 60 trials | 1.17 dB | 1.18 dB | **+1.17 dB** | *characterisation only* | known limitation |
| Channel occupancy | duty 0.1–0.9, 4 ms period, SNR 30 dB | **0.016** | — | — | MAE < 0.02 | ✔ |

The mean reported noise-floor uncertainty is 0.063 dB, against an empirical std of 0.026–0.032 dB. The stated
uncertainty is therefore conservative, by about 2×.

**Low-SNR characterisation** (reported, no pass/fail): at peak SNR 15 dB the frequency RMSE is 15.3 Hz (0.033 bin);
at 25 dB it is 2.9 Hz. Detection is 100% in both cases.

**Known limitation: bursty TDMA signals.** Rectangular gating spreads energy over the whole band (spectral splatter),
so the order statistic sees an elevated floor (+1.17 dB). This value is published in the validation output rather
than hidden behind a looser tolerance. Mitigation (future work): gate-aware estimation using STFT frames classified
as idle.

### 2.2 LTE measurement quantities (Module 2)

300 random links: RSRP −115 to −70 dBm, 2 co-channel interferers, N_RB ∈ {25, 50, 100}, load 0.3–1, 8 measured OFDM
symbols, AWGN. The resource-grid simulator *measures* each quantity from RE samples (LS channel estimation,
noise-variance bias correction). Error is taken against the TS 36.214 definitions computed analytically.

| Metric | MAE | RMSE | Tolerance |
|---|---|---|---|
| RSRP | — | **0.106 dB** | 0.5 dB |
| RSSI | — | **0.046 dB** | 0.5 dB |
| RSRQ | — | **0.117 dB** | 0.5 dB |
| SINR | — | **0.271 dB** | 0.5 dB |

These figures describe the *estimator* under AWGN. 3GPP permits ±6 dB absolute RSRP accuracy for real UEs
(TS 36.133), so field data will be much noisier.

### 2.3 RF models (Module 4)

| Check | Result | Reference | Tolerance |
|---|---|---|---|
| FSPL 1 km, 1000 MHz (exact Friis) | 92.4478 dB | 92.4478 dB | 0.001 dB |
| FSPL 2 km, 1800 MHz vs. 32.44 rule of thumb | 103.574 dB | 103.566 dB | 0.01 dB |
| Okumura–Hata urban, 900 MHz, h_b 30 m, h_m 1.5 m, 1 km | 126.403 dB | 126.42 dB | 0.05 dB |
| COST-231 Hata, 1800 MHz, same geometry | 136.197 dB | 136.20 dB | 0.05 dB |
| Two-ray far-field asymptote, 10 km, h_t 30 m, h_r 1.5 m | 126.946 dB | 126.936 dB | 0.2 dB |
| Linear PLF = cos²θ | max error 4.4e-16 | 0 | 1e-12 |
| Circular→linear PLF | 0.5000 | 0.5 | 1e-12 |
| RHCP→LHCP PLF | 0 | 0 | 1e-12 |
| Sum-of-sinusoids envelope vs. Rayleigh CDF | KS D = 0.0035 | 0 | 0.02 |
| Fading mean power | 0.989 | 1.0 | 5% |

### 2.4 Cryptography (Module 5)

| Check | Result |
|---|---|
| AES-256-GCM known-answer TC13 (empty plaintext) and TC14 (ct‖tag) | exact match |
| X25519 RFC 7748 §5.2 vector 1 | exact match |
| HKDF-SHA-256 RFC 5869 test case 1 | exact match (unit test) |
| AES-256-GCM / ChaCha20-Poly1305: 16 single-bit flips each | 16/16 rejected; wrong key and wrong nonce fail closed |
| Nonce uniqueness under one key | 10,000/10,000 unique (counter construction) |
| Replay window pattern | exact match to expected accept/reject sequence |

### 2.5 Source localization (Module 7b)

| Check | Result | Criterion |
|---|---|---|
| WGS-84 geodetic ↔ ECEF ↔ ENU round trip | 2.7 × 10⁻⁹ m max | < 1 mm |
| GCC-PHAT TDOA RMSE vs CRLB @ 0 dB in-band SNR | 0.546 vs 0.541 ns (1.01×) | characterised |
| … @ −10 dB | 3.37 vs 3.42 ns (0.98×) | 0.7–1.5× ✓ |
| … @ −15 dB | 12.4 vs 10.2 ns (1.21×) | characterised |
| ML solver, 300 trials, 3 sensors, TDOA, σ_sync = 20 ns | RMSE 8.09 m vs CRLB DRMS 8.15 m (0.99) | ≤ 1.25× ✓ |
| 95% ellipse coverage (same trials) | 0.947 | 0.91–0.99 ✓ |
| End-to-end from IQ, flat channel, 30 trials | 30/30 localized; median 8.5 m; RMSE 11.1 m; p90 15.3 m; coverage 0.93 | characterised |
| End-to-end from IQ, ITU Vehicular-A, 30 trials | 30/30 localized; median 38.7 m; RMSE 46.0 m; p90 75.8 m; coverage 0.97 | characterised |

End-to-end conditions:

| Element | Value |
|---|---|
| Emitter | rogue base station, 30 dBm, 9 MHz |
| Monitors | the 3 nearest towers, receive-only |
| Propagation | 3GPP 38.901 UMa NLOS with 6 dB shadowing |
| Clock synchronization | σ_sync 20 ns |
| Bearings | σ 5° (simulated DF) |
| RSS model | path-loss exponent n = 3.9 |

**Meaning.** The solver reaches the theoretical limit: an RMSE equal to the CRLB means no unbiased estimator could do
better with these measurements. Its 95% ellipses are honest, containing the truth about 95% of the time.

**Limits.** These figures hold for the stated simulated conditions. Real errors will be larger with:
* worse clock synchronization;
* non-line-of-sight bias;
* an emitter outside the tower triangle.

Real figures must be measured with authorized field equipment against surveyed reference transmitters.

## 3. Anomaly detection (held-out synthetic benchmark)

**Protocol.**

* Three disjoint datasets from independent seeds (seed 20261210):
  * **train**: 150 normal sequences, 17,250 windows, *normal only*.
  * **validation**: 110 sequences, 12,650 windows, 2,962 anomalous.
  * **test**: 180 sequences (80 normal + 20 per anomaly class), 20,700 windows, 6,213 anomalous.
* Each ML threshold is set at 1% FPR on validation normals, and ML alerts need 2 consecutive windows.
* The configuration is chosen by validation F1. The test set is touched once.
* 95% CIs are percentile bootstraps over sequences (1,000 resamples).
* Event detection means an alert within the event window after onset; latency is in seconds (reports are 1 s apart).

### 3.1 Window-level results on the test set

| Detector | Precision | Recall | F1 [95% CI] | FPR | FNR | TP / FP / TN / FN |
|---|---|---|---|---|---|---|
| Rules only | 0.994 | 0.641 | 0.780 [0.706, 0.839] | 0.17% | 35.9% | 3985 / 24 / 14463 / 2228 |
| Rules OR Isolation Forest | 0.972 | 0.812 | 0.885 [0.841, 0.923] | 0.99% | 18.8% | 5046 / 143 / 14344 / 1167 |
| **Rules OR LOF (selected)** | **0.989** | **0.891** | **0.937 [0.907, 0.962]** | **0.43%** | **10.9%** | **5536 / 63 / 14424 / 677** |
| Rules OR One-Class SVM | 0.989 | 0.864 | 0.923 [0.887, 0.953] | 0.41% | 13.6% | 5371 / 59 / 14428 / 842 |
| Rules OR robust-z | 0.977 | 0.854 | 0.912 [0.874, 0.943] | 0.86% | 14.6% | 5308 / 124 / 14363 / 905 |

ML-only (persist-2) F1 on the same test set: LOF 0.811, OCSVM 0.792, robust-z 0.774, Isolation Forest 0.587.
The rule layer and ML layer are complementary, so neither alone is adequate.

**Confusion matrix (selected detector, windows):**

|  | Predicted anomalous | Predicted normal |
|---|---|---|
| **Actually anomalous** | TP 5,536 | FN 677 |
| **Actually normal** | FP 63 | TN 14,424 |

### 3.2 Event-level results (selected detector)

| Class | Event detection rate (20 sequences each) |
|---|---|
| rogue_cell | 1.00 |
| rat_downgrade | 1.00 |
| rsrp_drop | 1.00 |
| pci_conflict | 1.00 |
| noise_rise | **0.80** |
| **All anomalous sequences** | **0.96** |

* **Detection latency:** median 0 s, p90 4.0 s after onset. A 0 s median means the first window that contains the
  onset already alerts.
* **False alarms per normal sequence:** 17.5% of the 80 normal sequences (about 2 min each) produced at least one alert. This
  is consistent with a window-level FPR of 0.43%, but it shows why alerts are *observations for triage*, not verdicts.
* **Inference cost:** LOF about 0.03 ms per window, so real-time use is not compute-limited.

### 3.3 Interpretation & limitations

* All results describe a synthetic benchmark whose anomaly generator was written by the same project. Real-world
  precision and recall are **unknown** until the models are evaluated on authorized, labelled field data. Expect
  lower performance there.
* noise_rise events under about 20 dB are physically masked on interference-limited links: SINR barely changes when
  interference already dominates thermal noise. The benchmark therefore injects 20–35 dB rises and reports 0.80 recall
  honestly.
* An anomaly score ranks how unusual a window is. It is not a probability of attack, and every alert starts as
  `UNCLASSIFIED_OBSERVATION`.

## 4. How to re-run everything

```bash
cd backend
python -m pytest -q                                          # 96 tests, ~35 s
CELLGUARD_TEST_DATABASE_URL=postgresql+psycopg://user@host/db_test python -m pytest -q   # same suite on PostGIS
python -m scripts.validate_accuracy --out ../docs/ACCURACY_RESULTS.json   # validation + detection evaluation
python -m scripts.cross_verify --admin-password '…'          # any install; needs engine + gateway running
python -m scripts.live_check --admin-password '…'              # fresh live install (adds test users and sensors)
cd ../gateway && php artisan test                            # 30 tests
cd ../frontend && CELLGUARD_ADMIN_PASSWORD=… npm run test:e2e  # needs the gateway on :8080 serving the built SPA
```
