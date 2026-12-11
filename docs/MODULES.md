# CELLGUARD — module reference (science, inputs, assumptions, validation, limitations)

Every module follows the same accuracy contract (spec §5):

| Label | Meaning in CELLGUARD |
|---|---|
| `VERIFIED_SOURCE` | Taken unchanged from an authorized, attributable source (with licence/authority reference). |
| `DERIVED` | Computed deterministically from verified inputs (e.g. eNB-ID from ECI). |
| `ESTIMATED` | Inferred with uncertainty (e.g. crowdsourced tower position; precision radius shown). |
| `SIMULATED` | Produced by a model or synthetic generator. CELLGUARD ships no pre-loaded data; simulators and benchmarks label everything they generate SIMULATED. |

Missing values are stored and shown as `null` with a `missing_reason`, never as 0. Every analysis run
records algorithm version, parameters, input hash and UTC time, so it can be reproduced.

Numbers quoted below come from `python -m scripts.validate_accuracy` (full run, `docs/ACCURACY_RESULTS.json`).

---

## Module 1 — Cellular tower & network mapping

**Principle.** A cell is globally identified by PLMN (MCC+MNC) plus a technology-specific identity
(TS 23.003): GSM CI (16 bit) within a LAC, UMTS UC-Id (28 bit), LTE ECI (28 bit = 20-bit macro eNB-ID ‖ 8-bit
cell id), NR NCI (36 bit = 22–32-bit gNB-ID ‖ cell id). PCI (0–503 LTE, 0–1007 NR) is a **reused**
physical-layer label and is never treated as a unique identity. Carrier frequency is derived from the channel
number: EARFCN (TS 36.101 §5.7.3), NR-ARFCN global raster (TS 38.104 §5.4.2.1), GSM ARFCN (TS 45.005),
UARFCN (TS 25.101).

**Inputs.** (a) the synthetic digital twin: test PLMN **001-01** (a 3GPP test code, so it cannot be confused with
a real operator), 24 sites and 165 cells around a configurable centre (default Bengaluru), all labelled SIMULATED;
(b) authorized/public imports in OpenCelliD CSV format (CC BY-SA 4.0), labelled ESTIMATED with
precision = reported `range`.

**Implementation.** `app/ingestion/identifiers.py`, `synthetic.py`, `opencellid.py`; API `/api/network/*`;
UI pages *Cellular Tower Map* (Leaflet, colour = RAT, dashed outline + precision circle = estimated location)
and *Cell Information* (identity decomposition, frequency derivation, provenance, neighbours by haversine distance).

**Validation.** Unit tests check ECI/NCI pack/unpack, EARFCN↔frequency for several bands and NR-ARFCN
against TS 38.104 examples. The importer rejects rows outside per-RAT ranges (LAC/TAC reserved values, CI/ECI/NCI
widths, PSC/PCI ranges), null-island or out-of-range coordinates, missing precision/timestamps and duplicate global
identities. Each rejection is counted with its reason (test `test_opencellid_import_validates_identifiers`).

**Limitations.** No operator database is accessed. Crowdsourced positions are centroids of observations, not
surveyed antenna locations (errors of hundreds of metres are normal). OpenCelliD stores MNC as an integer, so a
3-digit MNC with a leading zero is ambiguous. Azimuth, power and band are unknown for imported cells (stored as null).

---

## Module 2 — Cellular signal intelligence

**Principle (3GPP TS 36.214 §5.1 / TS 38.215 §5.1).**

* **RSRP**: linear mean power per resource element (15 kHz) carrying reference signals, in dBm.
* **RSSI** (E-UTRA carrier RSSI): total received power over N resource blocks in the measured OFDM
  symbols (serving and non-serving cells, interference, noise).
* **RSRQ** = N·RSRP / RSSI, in dB (range about −3 to −19.5 dB in practice).
* **SINR**: RS power divided by interference plus noise on the same REs. Its estimator is not standardised
  and is vendor-specific.
* Thermal noise: −174 dBm/Hz + 10·log10(B) + NF.

The analytic model includes the fact that RS REs are always transmitted. Subcarrier activity is
a = 2/12 + 10/12·load per RB in RS-bearing symbols. This is why RSRQ for a lightly loaded cell is about −10.8 dB, not −3 dB.

**Implementation.** `app/signal/metrics.py` provides (1) closed-form relations and (2) an **OFDM resource-grid
simulator**. The simulator synthesises RE samples (serving CRS, two co-channel interferers with v-shifted CRS,
data REs at the given load, AWGN). It then *measures* the quantities the way a UE would: least-squares channel
estimates on RS REs, with noise variance estimated from RS-pair differences and subtracted (bias-corrected RSRP).

**Validation (300 random links, RSRP −115 to −70 dBm, N_RB ∈ {25, 50, 100}, load 0.3–1, AWGN):**

| Quantity | RMSE vs analytic definition | Tolerance |
|---|---|---|
| RSRP | 0.106 dB | 0.5 dB |
| RSSI | 0.046 dB | 0.5 dB |
| RSRQ | 0.117 dB | 0.5 dB |
| SINR | 0.271 dB | 0.5 dB |

**UI.** *Signal Analytics* shows the time series with ±1σ measurement-uncertainty bands and missing samples as gaps (✖),
plus distribution, robust statistics (median, MAD), and an hour-of-day baseline with robust z-score. Every metric has
an on-page meaning / limitation / method text.

**Limitations.** Validation covers AWGN only; real UEs add fading, timing error and chipset-specific filtering
(3GPP allows ±6 dB absolute RSRP accuracy, TS 36.133 §9.1). The bundled time series are SIMULATED, using COST-231 /
38.901 median loss, AR(1) log-normal shadowing (σ = 3 dB) and a diurnal load model.

---

## Module 3 — Frequency spectrum analysis

**Principle.**

* **Welch PSD.** Hann window, 50% overlap, density scaling, two-sided (complex IQ), in dBFS/Hz. Bin spacing is
  Δf = Fs/N; zero-padding is never used to claim resolution. Band power is computed by *integrating* the linear
  PSD, so it is immune to scalloping loss.
* **Noise floor.** An order-statistic (10th percentile) estimator of the per-bin PSD. The averaged periodogram
  follows a scaled χ² distribution with 2K_eff degrees of freedom, where K_eff includes Welch overlap correlation;
  the exact percentile bias is removed analytically. An iterative step then re-estimates the noise-only fraction φ
  of bins so occupied spectrum does not bias the floor. Reported uncertainty is σ ≈ 4.34/√K_eff dB.
* **Emission detection.** Bins above floor + threshold (default 10 dB) are segmented into regions with a 11-bin
  median filter and a 6 dB wideband threshold. Wideband regions report 99% occupied bandwidth and integrated
  power. Narrowband peaks report frequency, with the closed-form Hann magnitude-ratio interpolator
  δ = 2(|X₊|−|X₋|)/(|X₋|+2|X₀|+|X₊|), and main-lobe integrated power. A tonal-lobe test (≥95% of region energy in
  the main lobe) separates tones from narrow channels, and in-band spurs are detected on top of wideband carriers.
* **STFT spectrogram** (default 256-point segments) and **channel occupancy**: energy detection per frame against
  floor + 10 dB, giving duty cycle per channel.
* **Baseline deviation**: per-bin z-score of the current PSD against a stored baseline capture.

**Inputs.** Synthetic IQ presets with stored ground truth (`clean_lte_1p4`, `two_tones`, `narrowband_spur`,
`bursty_channel`, `wideband_noise_rise`), or an **uploaded authorized receive-only recording** (cf32 IQ). Upload
requires sample rate, centre frequency, receiver/antenna and an authorization reference; the SHA-256 of the
recording is stored. Nothing is ever transmitted.

**Validation.**

| Check | Result | Tolerance |
|---|---|---|
| Tone frequency RMSE (200 tones, N = 4096, Δf = 468.75 Hz) | **0.029 Hz** (6×10⁻⁵ bin) | 0.01 bin |
| Tone power max error | **0.005 dB** | 0.2 dB |
| Noise floor RMSE, 4 presets × 60 trials | **0.026–0.032 dB** (bias ≤ 0.006 dB) | 0.2 dB |
| Occupancy MAE (duty 0.1–0.9) | **0.016** | 0.02 |
| Low-SNR characterisation: peak SNR 15 dB / 25 dB | freq RMSE 15.3 Hz / 2.9 Hz, detection 100% | reported only |

**Limitations.** `bursty_channel` (rectangular TDMA gating) has a known **+1.17 dB** noise-floor bias
(RMSE 1.18 dB), caused by gating splatter spreading energy across the band. This is reported in the validation
output as a characterisation, not hidden. Calibration to absolute dBm requires receiver gain/calibration metadata;
without it, results are in dBFS. Analysis is not demodulation or decoding: no content is ever extracted.

---

## Module 4 — RF simulation & polarization

**Propagation models** (`app/rf/propagation.py`). Each model has an explicit validity range; inputs outside it raise an
error, or with `strict=False` return a warning shown in the UI.

| Model | Formula / source | Validity enforced | Reference check |
|---|---|---|---|
| Free space | Friis: 20log d + 20log f + 32.4478 (km, MHz) | any | 92.4478 dB @ 1 km, 1 GHz (exact) |
| Log-distance | FSPL(d₀) + 10n·log(d/d₀) | d ≥ d₀ | — |
| Two-ray ground reflection | exact phasor sum with Γ = −1 | any | far-field asymptote 40log d − 20log(hₜhᵣ) ±0.2 dB |
| Okumura–Hata | urban / suburban / open, a(h_m) small/large city | 150–1500 MHz, 1–20 km, h_b 30–200 m | 126.42 dB (900 MHz, 1 km) ±0.05 |
| COST-231 Hata | + C_m 0/3 dB | 1500–2000 MHz | 136.20 dB (1800 MHz, 1 km) ±0.05 |
| 3GPP TR 38.901 UMa | LOS (with breakpoint) / NLOS = max(LOS, NLOS′) | 0.5–100 GHz, 10 m–5 km | free-space floor enforced |

**Link budget** (`app/rf/link.py`). P_rx = P_tx + G_tx + G_rx − L_cable − PL − L_pol − margin. Antenna gain uses
the 3GPP sector pattern G = G_max − min(12(φ/φ₃dB)², A_m), with φ₃dB = 65° and A_m = 30 dB. Noise is
−174 + 10log B + NF. SINR is computed with explicit co-channel interferers. The Shannon bound B·log₂(1+SINR)
is labelled as an upper bound, not a throughput estimate. A coverage grid computes best-server RSRP over a map area.

**Polarization** (`app/rf/polarization.py`). Jones vectors; PLF = |ê_w·ê_a*|² (Balanis §2.12). Linear PLF =
cos²θ, circular→linear = 0.5 (−3 dB), RHCP→LHCP = 0. Finite cross-polar discrimination (XPD) mixes a fraction
1/(1+XPD) of power into the orthogonal state, which bounds the otherwise infinite mismatch loss. The idealised
and XPD curves are shown side by side.

**Multipath & fading** (`app/rf/fading.py`). Tapped-delay-line frequency response with ITU-R M.1225
Pedestrian-A / Vehicular-A profiles. Clarke/Jakes sum-of-sinusoids flat fading with f_D = v·f/c (Rayleigh, or
Rician with K-factor). A two-path model shows notches every 1/τ Hz.

**Validation.** All reference values in the table pass. Polarization identities pass to 1e-12. The sum-of-sinusoids
envelope matches Rayleigh with KS D = 0.0035 (tolerance 0.02), and mean power is 0.989 (±5%).

**Limitations.** Empirical models give *median* loss; real loss varies with terrain and clutter (shadowing σ ≈ 6–10 dB).
No ray tracing or terrain database is used. All outputs are SIMULATED, and nothing is transmitted.

---

## Module 5 — Encryption & secure communication

Only maintained primitives from the `cryptography` library (OpenSSL backend) are used. No custom algorithms.

* **AEAD:** AES-256-GCM and ChaCha20-Poly1305. The 96-bit nonce is a per-key 32-bit random prefix plus a
  64-bit counter (deterministic construction, NIST SP 800-38D §8.2.1). The counter is checked against wrap-around
  and the per-key invocation limit, so a nonce is never reused under one key. The API returns only a key **id**
  (a truncated SHA-256 fingerprint), never key bytes. Associated data is authenticated but not encrypted.
* **Key agreement:** X25519 (RFC 7748). Keys are derived with HKDF-SHA-256 (RFC 5869), bound to the transcript hash.
* **Signatures:** Ed25519 (RFC 8032) over the handshake transcript. The "MITM key substitution" run shows the
  signature check failing, and "tamper signature" shows rejection.
* **Replay protection:** a 64-entry sliding-window bitmap (RFC 4303 §3.4.3 style) plus a timestamp freshness window.
* **TLS 1.3:** the teaching handshake mirrors the *shape* of TLS 1.3. Real TLS 1.3 is exercised in Module 6's
  loopback lab and in the deployment proxy, which is TLS 1.3 only.

**Validation (known-answer tests).** AES-256-GCM (McGrew–Viega test cases 13 and 14), X25519 (RFC 7748 §5.2) and
HKDF (RFC 5869 test case 1, in unit tests) all pass. 16/16 single-bit flips are rejected for each AEAD; a wrong key
or nonce fails closed; 10,000 nonces under one key are unique; the replay accept/reject pattern matches exactly.

**Limitations.** This is a demonstration environment. Keys live in process memory, and the KMS/HSM integration
needed for production key custody is out of scope.

---

## Module 6 — MITM detection & network-security monitoring

**Principle.** A man-in-the-middle shows up as violations of authenticated-channel invariants: an untrusted or
changed certificate chain, a hostname mismatch, an expired certificate, a weak key, a downgraded protocol, a
changed DNS answer, an ARP IP→MAC change, unexpected routes, or bursts of authentication failures.

**Implementation.**

* `security_monitor/pki.py` builds an ephemeral lab CA plus deliberately defective certificates: self-signed
  impostor, expired, wrong hostname, and RSA-1024.
* `tls_lab.py` runs **real TLS 1.3 handshakes over 127.0.0.1 only**. The client uses CERT_REQUIRED, checks the
  hostname, requires TLS 1.3 minimum and trusts only the lab CA. The exact verification error becomes the telemetry.
  If the server refuses to load a weak key (OpenSSL security level), this is reported as a `server_config_rejected`
  finding.
* `detectors.py` covers chain validation (`cryptography` x509 `PolicyBuilder`), pin/fingerprint change, TLS
  configuration weaknesses, DNS answer change / private-address answers for public names, ARP mapping change,
  route change and auth-failure bursts.

Every finding carries severity, UTC timestamp, reason, the related telemetry, a confidence value and a
recommended defensive action, and starts as `UNCLASSIFIED_OBSERVATION`.

**Limitations.** Inputs are lab telemetry only. CELLGUARD never captures third-party traffic. Confidence values
are rule-assigned priors, not calibrated probabilities.

---

## Module 7 — AI-based anomaly detection

**Telemetry** (`detection/telemetry.py`). Synthetic UE measurement reports (1 s period) from devices moving
through the digital twin. These include shadowing, fast fading, load changes and handovers as benign variation.
Five anomaly classes are injected with recorded onset:

* `rogue_cell`: unknown identity, unexpectedly strong RSRP, new TAC, no neighbours, sometimes a 2G downgrade and
  null ciphering.
* `rat_downgrade`.
* `noise_rise` (20–35 dB).
* `rsrp_drop`.
* `pci_conflict`.

**Features** (5-report windows). **Digital-twin residuals** (measured minus model-predicted RSRP/SINR for the
reported cell at the reported position) are the most informative features. Also used: RSRQ and SINR means,
RSSI−RSRP, SINR drop, RSRP delta, SINR std and neighbour count. Missing LTE metrics (2G) are imputed with a neutral
value *and* flagged.

**Two-layer pipeline.**

1. **Transparent rules**, each with ID, version, evidence and recommended action:
   * R-ID-01 unknown cell identity.
   * R-SEC-01 null ciphering.
   * R-ID-02 2G downgrade despite good predicted LTE.
   * R-ID-03 PCI/identity mismatch.
   * R-ID-04 TAC change without handover.
   * R-RF-01 SINR collapse with RSRP intact.
   * R-RF-02 abrupt RS power loss.
   * R-CORR-01 corroborated rogue-cell indicator set (≥3 of 5): the only rule that raises HIGH.
2. **Unsupervised ML trained on normal data only:** Isolation Forest, Local Outlier Factor (novelty),
   One-Class SVM, and a robust-z statistical baseline. Each threshold is set at **1% FPR on a separate validation
   set of normals**. An ML alert requires 2 consecutive windows (persistence). The detector is selected by
   validation F1. The test set is used once, for reporting only.

**Results** are in [TESTING_AND_ACCURACY.md](TESTING_AND_ACCURACY.md#3-anomaly-detection-held-out-synthetic-benchmark).
The selected configuration, rules OR LOF, scores F1 = 0.937 (95% CI 0.907–0.962) at a window-level FPR of 0.43%.

**Outputs per alert.** Anomaly score (a *ranking*, not a probability), the triggering rules or model, supporting
measurements, a historical comparison and a recommended action. Every alert starts as `UNCLASSIFIED_OBSERVATION`.
Only an analyst disposition (`true_positive`, `false_positive`, `benign`, `needs_more_data`, `confirmed_incident`)
can turn it into an incident. Model files are stored with their SHA-256 and loaded only if the hash matches the
registry.

**Limitations.** All metrics come from a synthetic benchmark. Real-world performance is unknown until the models are
evaluated on labelled, authorized field data. Noise-rise anomalies under 20 dB are physically masked on
interference-limited links, and event recall for noise_rise is 0.80.

---

## Module 7b — Source localization / reverse signal tracing (v2)

**Question answered.** Several tower monitors see the same anomalous signal (a rogue base station, a jammer or an
unauthorized emitter). *Where is the transmitter, and how sure are we?* This is the receive-only "interference
hunting" done by spectrum regulators. It locates **a transmitter**; it never identifies or tracks a person or a
phone.

**Inputs.** Time-aligned complex baseband (IQ) captures from ≥ 3 receive-only monitors, each co-located with a known
tower, with GPS-disciplined clocks. Alternatively, pre-measured TDOA/RSS/bearing values can be entered via
`POST /api/localization/solve` (data status ESTIMATED, with an authorization reference). Sensor coordinates come
from the tower database. The emitter height is assumed (preset value).

**Pipeline** (`backend/app/localization/`).

1. **Geodesy** (`geo.py`). Exact WGS-84 geodetic ↔ ECEF ↔ local ENU conversions (iterative inverse, round-trip
   error 2.7 nm). The solver works in a tangent plane. Earth curvature is included in the emitter's up-coordinate
   (`h − (x²+y²)/2R`), so ranges of several km are not biased.
2. **Detection** (`scenario.band_detection`). Welch PSD (1024-point Hann). The noise is estimated from guard bands
   outside the emission. The in-band energy statistic `z` must exceed 6 (false-alarm probability ≈ 1e-9 per test).
   A monitor that fails energy detection can still be used if the signal is **coherently** detected against the
   strongest site. The detection threshold uses the GCC-PHAT coherence γ: `√(ln(L/10⁻⁶)/N_b)` over the L
   searched lags.
3. **Time difference of arrival** (`tdoa.gcc_phat`). Band-limited generalized cross-correlation with phase
   transform, ×16 zero-padded interpolation, then parabolic peak refinement. The lag search is limited to the
   physically possible ±baseline/c. Multipath is quantified as the spread of correlation peaks ≥ 0.3 of the
   maximum within ±3 µs. This spread is added to the delay variance, so the ellipse is not over-confident in
   multipath.
4. **Delay uncertainty.** Cramér–Rao bound for band-limited signals:
   `σ_τ = √(3 / (π² · T · B³ · G))`, where `G = S₁S₂ / (1+S₁+S₂)` (two-sensor SNR combination). Receiver clock
   jitter `σ_sync` is added per receiver. The TDOA covariance has the common reference term on every off-diagonal
   (`Σ = σ_ref² · 11ᵀ + diag(σ_i²)`). Ignoring that correlation under-states uncertainty.
5. **Received signal strength.** Band power in dBm with the log-distance model `P = P₀ − 10·n·log₁₀(d)`.
   `P₀` (EIRP) is an **unknown nuisance parameter** profiled out analytically, so the transmitter power never has
   to be guessed. `n` = 3.9 (3GPP 38.901 UMa NLOS slope). σ = 6 dB shadowing.
6. **Bearings (optional).** Angle of arrival from a direction-finding antenna (simulated here with σ = 5°). Each
   bearing residual is wrapped to ±180°.
7. **Solver** (`solver.py`). Weighted maximum likelihood over all available measurements:
   * initial points: closed-form spherical intersection (TDOA), least-squares bearing intersection, RSS-weighted
     centroid and a 61×61 grid;
   * each start refined with Levenberg–Marquardt;
   * the search region is confined to the sensor hull plus 7.5 km, so a TDOA-only fit cannot run off to infinity.
8. **Uncertainty.**
   * Covariance `(JᵀWJ)⁻¹` at the optimum.
   * 95% ellipse from the χ²₂ quantile 5.991.
   * DRMS and CEP50.
   * Goodness of fit: χ² test with its p-value. If p < 0.01 the result is flagged **inconsistent** (e.g. a
     multipath outlier).
   * Two local optima within Δχ² < 4 and separated by more than the smaller semi-major axis are reported as
     **ambiguous**, with both candidates drawn on the map. This is the classic three-sensor TDOA mirror ambiguity.
   * If fewer than two independent measurements exist, the result is **not localizable**. It is never a guess.
9. **Alerts.** A `FREQUENCY_ANOMALY` alert records the detection. A `SOURCE_LOCALIZATION` alert carries the
   estimate, ellipse and quality. Severity is *high* only for a rogue/jammer type with quality "good". Both start as
   `UNCLASSIFIED_OBSERVATION`, and analysts attach them to forensic cases as usual.

**Simulator** (`scenario.py`; all SIMULATED). Physics of the bundled scenarios:

| Element | Value |
|---|---|
| Sampling | 15.36 MHz, 65 536 samples (4.3 ms) |
| Emitter types | rogue base station (30 dBm EIRP, 9 MHz, 3 m), jammer (40 dBm, 10 MHz, 2 m), unknown emitter (20 dBm, 5 MHz, 1.5 m) |
| Path loss and shadowing | 3GPP 38.901 UMa NLOS path loss, 6 dB log-normal shadowing |
| Receiver | 5 dB noise figure, 2 dBi omni, 1 dB cable |
| Channel options | flat, or ITU Pedestrian-A / Vehicular-A tapped-delay multipath |
| Impairments | per-receiver clock offset `σ_sync`; fractional delays applied in the frequency domain |

The ground-truth position is hidden from the solver. The UI shows the error only when the analyst explicitly
reveals it (possible only for synthetic runs).

**Validation** (`validation.localization_accuracy`; full run):

| Check | Result | Pass criterion |
|---|---|---|
| Geodesy round trip | max 2.7 × 10⁻⁹ m | < 1 mm |
| GCC-PHAT RMSE / CRLB, 0 dB in-band SNR | 0.546 / 0.541 ns (×1.01) | 0.7–1.5× at −10 dB |
| GCC-PHAT RMSE / CRLB, −10 dB | 3.37 / 3.42 ns (×0.98) | ✓ |
| GCC-PHAT RMSE / CRLB, −15 dB | 12.4 / 10.2 ns (×1.21) | characterised |
| Solver, 300 Monte-Carlo trials (3 sensors, TDOA, σ_sync 20 ns) | RMSE 8.09 m vs CRLB 8.15 m (efficiency 0.99) | ≤ 1.25× |
| 95% ellipse coverage | 0.947 | 0.91–0.99 |
| End-to-end from IQ, flat (30 trials) | median 8.5 m, RMSE 11.1 m, p90 15.3 m, coverage 0.93 | characterised |
| End-to-end from IQ, ITU Veh-A (30 trials) | median 38.7 m, RMSE 46.0 m, p90 75.8 m, coverage 0.97 | characterised |

Below about −20 dB in-band SNR, GCC-PHAT shows the well-known threshold effect: a large error from a wrong peak
(RMSE ≈ 94× CRLB). The coherent-detection test exists to reject such sensors rather than use them.

**Tests:** `tests/test_localization.py` (9 tests). They cover:
* exact noiseless solution;
* efficiency and ellipse coverage;
* ambiguity on a symmetric ring;
* GCC-PHAT vs CRLB;
* no false detection on noise only;
* end-to-end detection at all 3 towers with < 100 m error;
* a far, weak emitter reported as *not localizable*;
* API RBAC and input validation.

**Assumptions and limitations.**
* Accuracy is dominated by **clock synchronization** (each 10 ns of uncorrelated timing error ≈ 3 m of range
  difference), **non-line-of-sight bias** (a blocked direct path makes every TDOA too long; the χ² test can flag
  this but not remove it) and **geometry** (an emitter outside the sensor triangle has a long, thin ellipse).
* The RSS model is a population average. Use it to break ambiguities, not as a precise ranging method.
* The bundled AoA values are simulated. Real DF needs calibrated antenna arrays.
* A 2-D position is solved at an assumed emitter height, so a wrong height adds a small horizontal bias at short
  range.
* Real use requires authorized receive-only monitoring equipment and a legal basis (see LEGAL_AND_ETHICS.md §2).
  The estimate must be confirmed on site by the operator or regulator.

---

## Module 8 — Attack & defense simulation laboratory

The lab has 12 scenarios. Each one resets to a known state, runs only against in-process toy services, loopback TLS or
synthetic telemetry, records a timeline, runs the defensive control, and compares expected against observed detection:

1. Certificate validation failure.
2. MITM on key exchange.
3. Replay attempt.
4. Message tampering.
5. DNS anomaly.
6. ARP mapping change.
7. Session-token misuse.
8. Authentication-failure burst.
9. Signal anomaly injection.
10. Signal degradation.
11. Rogue-cell indicators.
12. Cell-identity change.

All 12 pass. Results are stored as `LabScenarioRun` with a timeline and pass/fail.

**Safety scope.** No radio transmission, jamming, spoofing, interception, rogue base station or real subscriber
identifiers. The lab uses `TestIdentity` records (synthetic IMSI-like strings with test MCC 001) only.

---

## Module 9 — Digital forensics & evidence management

*v2:* the case, note, evidence, verification and custody workflow is implemented in the Laravel gateway
(`ForensicsController`), writing to the same tables and evidence store with byte-identical hash chains. Case PDF
reports and signed export bundles are still produced by the Python engine. Both writers' chains verify in both
implementations (see GATEWAY.md §3).

* **Cases** have an auto-numbered `CG-YYYY-NNNN` ID, purpose, a mandatory **authorization reference**, scope,
  status workflow (open → under_review → closed) and investigator notes.
* **Evidence acquisition** (upload, or from an alert's telemetry) records:
  * SHA-256 computed at acquisition;
  * write-once storage (file mode 0440, never overwritten);
  * source, collection method, tool name and version, time source (system UTC), acquiring user;
  * data status and limitations.
* **Re-verification** recomputes SHA-256 and records `verified` or **`MISMATCH`** in custody. A mismatch or a
  broken custody chain raises a **critical `FORENSICS` alert**. Case status changes raise low-severity informational alerts.
* **Chain of custody and audit log** are **hash-chained**: each event stores the previous hash, and
  event_hash = SHA-256(canonical JSON). The chain verifier reports the first broken link. On PostgreSQL, triggers
  also make both tables append-only.
* **Exports:**
  * Case PDF report.
  * Signed ZIP bundle containing the evidence files, `manifest.json`, an **Ed25519 signature** over the canonical
    manifest, the public key, `SHA256SUMS` and the report.
  * Independent verification with `sha256sum -c SHA256SUMS` and `python backend/scripts/verify_bundle.py bundle.zip`,
    which needs no server.

**Validation.** Tests modify a stored evidence file and a log row and confirm that both are detected. The bundle
verifier flags a manifest edit as an invalid signature.

**Limitations.** A SHA-256 match shows only that the bytes are unchanged since acquisition. It does **not** establish
who created the file, that its content is true, or legal admissibility (see [LEGAL_AND_ETHICS.md](LEGAL_AND_ETHICS.md)).
Time comes from the host clock, so NTP discipline should be documented for real casework. The signing key is a local
file (mode 0600); production should use an HSM or KMS.

---

## Module 10 — Alert & reporting center

Alerts come from all modules (spectrum, telemetry, security monitor, lab) and are grouped as critical, high, medium or
low across these categories:

* `RF_ANOMALY`
* `FREQUENCY_ANOMALY`
* `NETWORK_IDENTITY`
* `PROTOCOL_SECURITY`
* `CERTIFICATE`
* `NETWORK_SECURITY`
* `FORENSICS`

Analysts can filter, acknowledge, record a disposition with a note (audited), and attach an alert to a case as
evidence. Available reports:

* Alerts PDF and CSV.
* Validation/accuracy PDF (every check with tolerance and reference).
* Case PDF.
* Signed case bundle.

All reports are timestamped in UTC and state data status and limitations.
