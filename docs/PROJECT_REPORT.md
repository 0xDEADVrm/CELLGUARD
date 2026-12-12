# CELLGUARD — Intelligent Cellular Network Security, Signal Intelligence & Digital Forensics Platform

**Project report, version 2.4.0 (12 December 2026)**

| Companion document | Content |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | architecture, technology, DFDs, folder structure, phase mapping |
| [LIVE.md](LIVE.md) | v2.1: fresh live installation, receive-only sensors and agent, live rules, user-activity monitoring |
| [PHONE_AND_TOWERS.md](PHONE_AND_TOWERS.md) | v2.3: connecting a real Android phone (GPS + cell info), importing towers, sample walk |
| [ANDROID_FIELD_GUIDE.md](ANDROID_FIELD_GUIDE.md) / [FIELD_VALIDATION.md](FIELD_VALIDATION.md) | v2.4: Samsung + Kali field setup; data-quality metrics, field sessions, signed export |
| [V24_IMPLEMENTATION_REPORT.md](V24_IMPLEMENTATION_REPORT.md) | v2.4: requirement-by-requirement implementation, test results, acceptance criteria |
| [GATEWAY.md](GATEWAY.md) | Laravel gateway: responsibilities, request flow, cross-language contracts, operations |
| [MODULES.md](MODULES.md) | science, algorithms, inputs, assumptions, validation and limitations of all modules, incl. source localization |
| [DATABASE.md](DATABASE.md) | schema and ER diagram (generated from code) |
| [API.md](API.md) | 117 REST operations with minimum role and serving component (generated from code) |
| [SECURITY.md](SECURITY.md) | threat model, controls, RBAC, hardening checklist |
| [TESTING_AND_ACCURACY.md](TESTING_AND_ACCURACY.md) | test methodology and every measured accuracy figure |
| [LEGAL_AND_ETHICS.md](LEGAL_AND_ETHICS.md) | Indian legal framework, items needing professional verification |

---

## 1. Introduction

Cellular networks are critical infrastructure. Understanding how they are laid out, how radio signals behave,
whether a link is secure, and whether something unusual is happening needs skills from telecommunications,
signal processing, cryptography, machine learning and digital forensics. These are usually taught and tooled
separately. CELLGUARD brings them into one explainable, research-oriented platform. It monitors live, receive-only
data from devices its users own (an Android phone's own modem reports, SDR power sweeps), compares them with public
tower data, and runs every attack demonstration in an isolated lab. Every number it shows carries its provenance and
uncertainty.

## 2. Problem statement

**Background.** Mobile networks carry calls, messages, payments, identity checks and emergency services for a
very large share of India's population. They are also a target. Fake base stations ("rogue cells" or IMSI
catchers) can lure phones onto a hostile network. A phone can be forced from 4G/5G down to weaker 2G security.
Man-in-the-middle attacks can intercept or alter traffic, and radio interference can degrade service. These threats
are largely invisible to ordinary users and hard for defenders to observe.

**The problem.** There is no single, trustworthy and lawful tool with which a student, researcher or security
team can observe what their own phone's network is doing, recognise suspicious behaviour, understand why it is
suspicious, and preserve the evidence properly. In particular:

1. **Fragmented tools.** Tower maps, signal meters, spectrum analysers, RF calculators, encryption demonstrators,
   anomaly detectors and forensic tools are separate products with separate data formats. Nobody sees the whole
   picture, from the radio signal to the evidence report.
2. **Estimates presented as facts.** Crowdsourced tower positions are drawn as exact points, cell identifiers are
   confused (PCI versus global cell ID), anomaly scores are shown as "attack probability", and accuracy claims
   such as "99 % detection" are published without a reproducible test.
3. **No lawful way to experiment.** Realistic experiments with fake towers, downgrades or interception would
   require transmitting, intercepting traffic or collecting subscriber identities (IMSI, IMEI, phone numbers),
   which the Telecommunications Act 2023, the IT Act 2000 and the DPDP Act 2023 prohibit without authorisation.
   Students and defenders therefore rarely get hands-on practice.
4. **No real-time, receive-only monitoring from ordinary devices.** Commercial drive-test and network-monitoring
   systems are expensive and operator-only. Phone apps that claim to detect fake towers use undisclosed
   heuristics and have no published evaluation.
5. **Unexplained alerts and premature verdicts.** Existing detectors raise alarms without saying which
   measurement triggered them, how confident they are or what to do next, and often label any anomaly an
   "attack". This produces both panic and alert fatigue.
6. **Weak integrity and accountability.** In research and training settings, evidence is often kept in ordinary
   folders with no hashing, no chain of custody and no tamper-evident log, and no one can see which user viewed,
   analysed or downloaded what. Such evidence is hard to defend and easy to dispute.

**Who is affected.** Students and researchers in telecommunications and cybersecurity, security analysts and
network defenders, digital-forensics investigators, and institutions that must show their monitoring is lawful
and accountable.

**The need.** A unified, receive-only and explainable platform is needed that:

* combines network mapping, signal intelligence, spectrum analysis, RF simulation, secure-communication
  demonstrations, security monitoring, AI anomaly detection, attack-and-defence training and digital forensics;
* works with live data from devices its users own, with public tower data and with isolated simulations;
* labels every result as measured, estimated or simulated, with its uncertainty;
* treats every detection as an observation for human review;
* preserves evidence and user activity with verifiable integrity.

**Proposed solution in brief.** CELLGUARD is a modular platform with a React dashboard, a Laravel 12 gateway
(sign-in, roles, audit, forensics and activity logging) and a Python scientific engine (signal processing,
propagation models, cryptography, machine learning and localization). Android phones send their own modem's cell
reports and GPS position, and SDR receivers send power sweeps. CELLGUARD compares them with OpenCelliD reference
towers, raises explained observations, places newly discovered towers with an honest precision and keeps every
step in hash-chained, exportable records. It never transmits, never intercepts traffic and never reads subscriber
identities.

**Short version** (for a synopsis or the first slide): *Cellular threats such as fake towers, forced 2G downgrades
and man-in-the-middle attacks are hard to observe lawfully, and existing tools are fragmented, present estimates as
facts and keep weak evidence. CELLGUARD is a unified, receive-only platform that monitors live data from users' own
devices, explains every detection with its uncertainty, trains defenders in an isolated lab and preserves evidence
with verifiable integrity.*

## 3. Objectives

1. Visualise cellular infrastructure and identifiers with correct 3GPP semantics and explicit data status.
2. Compute and explain RSRP, RSRQ, SINR and RSSI faithfully to 3GPP definitions, with quantified estimator error.
3. Provide spectrum analysis (Welch PSD, STFT, noise floor, occupancy, emission detection) validated against ground truth.
4. Simulate propagation, polarization and multipath with models that enforce their validity ranges.
5. Demonstrate modern authenticated encryption, key agreement, signatures and replay protection using only vetted
   libraries.
6. Detect MITM and network-security indicators in an isolated lab, using real TLS 1.3 on loopback.
7. Detect anomalies with transparent rules plus unsupervised ML, evaluated with a held-out protocol, CIs and latency.
8. Offer repeatable attack/defense scenarios with expected-versus-observed detection.
9. Manage forensic evidence with SHA-256, write-once storage, hash-chained custody and audit, and signed exports.
10. Report everything through a unified alert center and downloadable reports.
11. **(v2)** Trace an anomalous transmitter detected by three or more towers back to an estimated position, with an
    uncertainty that is validated against the Cramér–Rao bound. Locate transmitters, never people.
12. **(v2)** Serve the platform through a Laravel gateway without losing the Python engine's validated accuracy,
    keeping hash chains, tokens and password hashes byte-compatible between the two languages.

## 4. Scope

**In scope:**
* live, receive-only data from devices the user owns or is authorised to operate: an Android phone's own modem
  cell reports and GPS position, and SDR power sweeps;
* authorised public tower metadata (OpenCelliD API and CSV);
* authorised receive-only IQ recordings and synthetic data;
* an isolated security lab;
* single-organisation deployment with role-based access, an audit log and user-activity oversight.

**Out of scope, by design:** RF transmission, jamming, spoofing, rogue base stations, interception, real subscriber
identifiers (IMSI, IMEI, phone numbers), operator-database access, decoding of user content, locating people, and
offensive tooling.

## 5. Existing-system limitations

| Typical existing tools | Limitation | CELLGUARD response |
|---|---|---|
| Cell-tower map sites and apps | Positions are crowdsourced estimates shown as points; PCI is often confused with cell identity | Precision circles, ESTIMATED labels, identity decomposition (ECI/NCI vs PCI) |
| SDR spectrum tools | Raw plots with no calibrated noise floor, uncertainty or ground-truth validation | χ²-corrected noise floor with uncertainty, validated estimators, recorded provenance |
| RF calculators | Use models outside their validity range without warning | Validity enforced; warnings surfaced |
| IMSI-catcher detector apps | Heuristics without published evaluation; alarming labels | Rules plus ML with a published held-out evaluation; "observation, not verdict" |
| Generic SIEMs | Not cellular-aware; no RF context | Cellular-specific features (digital-twin residuals) and RF alerts in one schema |
| Ad-hoc forensic folders | No hashing, custody or tamper evidence | SHA-256, write-once storage, hash chains, signed bundles, independent verifier |
| Direction-finding / TDOA tools | Proprietary; a single position, often without an honest uncertainty; ambiguities hidden | Open ML solver with CRLB-validated covariance, 95% ellipse, χ² consistency test, explicit ambiguity reporting, all labelled ESTIMATED/SIMULATED |

## 6. Proposed system

A modular platform with ten modules plus source localization, a 16-section dashboard, a validation suite and a
reproducible evaluation. It runs as a Laravel 12 gateway, a Python/FastAPI scientific engine, React and PostGIS.
Key design principles:

* **Data-status labelling:** VERIFIED_SOURCE / DERIVED / ESTIMATED / SIMULATED.
* **Null over zero** for missing data.
* **Versioned, reproducible analyses**, with algorithm version, parameters, input hash and seed recorded.
* **Explainability:** every alert has a reason, evidence and a recommended action.
* **Safety by construction:** no transmit or intercept code paths exist.

## 7. Literature & technical background

* **Cellular identifiers and measurements.** 3GPP TS 23.003 (numbering and identities); TS 36.214 and TS 38.215
  (RSRP/RSRQ/RSSI/SINR definitions); TS 36.101 and TS 38.104 (EARFCN, NR-ARFCN rasters); TS 36.133 (measurement accuracy).
* **Spectrum estimation.** Welch (1967), the averaged modified periodogram; Harris (1978), windows and scalloping;
  order-statistic noise estimation with χ² statistics of averaged periodograms; Hann-window frequency interpolation
  (magnitude-ratio estimators: Grandke 1983, Jain et al. 1979).
* **Propagation.** Friis free-space equation; Hata (1980) empirical formulas for Okumura's measurements; COST-231
  extension (1999); 3GPP TR 38.901 channel model; Rappaport, *Wireless Communications*; Goldsmith,
  *Wireless Communications* (two-ray, shadowing).
* **Polarization.** Jones calculus; Balanis, *Antenna Theory* §2.12 (polarization loss factor).
* **Fading.** Clarke (1968) and Jakes (1974) models; sum-of-sinusoids simulators (Pop & Beaulieu 2001); ITU-R M.1225
  power-delay profiles.
* **Rogue base stations.** Research on IMSI catchers and fake base stations shows that indicators such as unknown
  identities, downgrade to 2G, absent neighbour lists and null ciphering are individually weak and must be
  corroborated. Examples: Dabrowski et al. 2014, "IMSI-Catch Me If You Can"; Shaik et al. 2016; Li et al. 2017
  "FBS-Radar".
* **Anomaly detection.** Liu, Ting & Zhou (2008) Isolation Forest; Breunig et al. (2000) LOF; Schölkopf et al.
  (2001) One-Class SVM; Chandola, Banerjee & Kumar (2009) survey.
* **Cryptography.** NIST SP 800-38D (GCM), RFC 8439 (ChaCha20-Poly1305), RFC 7748 (X25519), RFC 5869 (HKDF),
  RFC 8032 (Ed25519), RFC 8446 (TLS 1.3), RFC 4303 (anti-replay window), RFC 9106 (Argon2), RFC 7914 (scrypt, legacy), RFC 5280 (X.509).
* **Emitter localization.** Knapp & Carter (1976), the generalized cross-correlation with phase transform; Chan &
  Ho (1994) and Smith & Abel (1987), closed-form/spherical-intersection TDOA solutions; Torrieri (1984), statistical
  theory of passive location; Kay, *Fundamentals of Statistical Signal Processing: Estimation Theory* (CRLB, ML);
  ITU-R *Handbook on Spectrum Monitoring* (2011), TDOA, AoA and hybrid geolocation for interference hunting.
* **Digital forensics.** NIST SP 800-86 (integrating forensics into incident response); ISO/IEC 27037 (identification,
  collection and preservation of digital evidence); Bharatiya Sakshya Adhiniyam, 2023 §63.

## 8. System architecture

See [ARCHITECTURE.md](ARCHITECTURE.md): component diagram, technology purposes, communication, DFD levels 0–1,
pipelines, evidence sequence diagram, folder structure and phase mapping. [GATEWAY.md](GATEWAY.md) explains the v2
split:
* the Laravel gateway owns identity, RBAC, users, audit, alerts and the forensic workflow;
* the private Python engine owns all numerical work;
* the two share one database, one evidence store, the same JWT and Argon2id formats, and hash chains that verify
  byte-for-byte in both languages.

## 9. Module-wise explanation, algorithms & mathematics

See [MODULES.md](MODULES.md). It covers, for every module, the principle, inputs, implementation, validation and
limitations. The key equations are summarised here:

| Topic | Equation |
|---|---|
| RSRQ | RSRQ = N·RSRP / RSSI |
| Thermal noise | N = −174 dBm/Hz + 10 log₁₀ B + NF |
| Free space | FSPL = 20 log₁₀(4πdf/c) = 32.4478 + 20 log d_km + 20 log f_MHz |
| Okumura–Hata (urban) | L = 69.55 + 26.16 log f − 13.82 log h_b − a(h_m) + (44.9 − 6.55 log h_b) log d |
| COST-231 | L = 46.3 + 33.9 log f − 13.82 log h_b − a(h_m) + (44.9 − 6.55 log h_b) log d + C_m |
| Sector antenna | G(φ) = G_max − min(12(φ/φ₃dB)², A_m) |
| Polarization | PLF = \|ê_w · ê_a*\|²; linear: cos²θ |
| Doppler | f_D = v f / c |
| Welch noise floor | P̂ = q_p · 2K / χ²_{2K}(p), with K the effective number of segments |
| Hann interpolation | δ = 2(\|X₊\| − \|X₋\|) / (\|X₋\| + 2\|X₀\| + \|X₊\|) |
| Shannon bound | C = B log₂(1 + SINR) |
| Hash chain | h_i = SHA-256(h_{i−1} ‖ canonical(event_i)) |
| GCC-PHAT | R(τ) = F⁻¹{ X₁X₂* / \|X₁X₂*\| } over the emission band; τ̂ = argmax, parabolic refinement |
| TDOA CRLB | σ_τ = √(3 / (π² T B³ G)), G = S₁S₂/(1+S₁+S₂) |
| TDOA model | c·τ_i1 = ‖x − s_i‖ − ‖x − s_1‖ |
| ML position | x̂ = argmin Σ rᵀ W r over TDOA, RSS (P₀ profiled out) and bearing residuals |
| Uncertainty | Cov(x̂) ≈ (JᵀWJ)⁻¹; 95% ellipse semi-axes √(5.991 λ_i) |
| Metrics | P = TP/(TP+FP), R = TP/(TP+FN), F1 = 2PR/(P+R), FPR = FP/(FP+TN), FNR = FN/(FN+TP) |

## 10. Database design

18 tables: users; network sources, sites, cells and measurements; captures and analysis runs; alerts; lab runs and
test identities; localization runs; cases, evidence, notes and custody; audit; model registry; settings. The Python
engine owns the schema. The Laravel gateway uses the same tables without migrations of its own. Every observation has
provenance and data status, and measurement values are nullable with a `missing_reason`. On PostGIS, site and probe
geographies are GiST-indexed, and audit and custody tables are append-only via triggers. See [DATABASE.md](DATABASE.md).

## 11. API documentation

84 REST operations under `/api`, JSON, JWT bearer auth, role checked per endpoint. 20 are implemented natively in
Laravel; the rest are forwarded to the engine. See [API.md](API.md). The interactive Swagger UI is at `/api/docs`
in non-production modes.

## 12. UI design

A dark, high-contrast analyst theme with a persistent 18-item sidebar (User Activity only for admins). Every page follows the same pattern:

* **Title and one-line purpose.**
* **Safety or interpretation note** where relevant (e.g. "an anomaly score is not a probability of attack").
* **Input controls → results:** stat tiles, interactive Plotly charts, tables.
* **Method / data-status card:** algorithm, version, parameters, source, timestamp, uncertainty.

Data-status pills (SIMULATED, ESTIMATED, VERIFIED SOURCE, DERIVED) appear next to results. Controls the user's role
cannot use are hidden, and the server enforces the role anyway.

| # | Section | Screenshot |
|---|---|---|
| 1 | Overview Dashboard | ![overview](screenshots/01-overview.png) |
| 1b | Overview right after `app.setup` (empty install) | ![overview-live](screenshots/19-overview-live-install.png) |
| 2 | Live Monitor (v2.1) | ![live](screenshots/17-live-monitor.png) |
| 3 | Cellular Tower Map | ![map](screenshots/02-tower-map.png) |
| 4 | Cell Information | ![cell](screenshots/03-cell-info.png) |
| 5 | Signal Analytics | ![signal](screenshots/04-signal-analytics.png) |
| 6 | Frequency Monitor | ![spectrum](screenshots/05-frequency-monitor.png) |
| 7 | RF Simulator | ![rf](screenshots/06-rf-simulator.png) |
| 8 | Polarization Analysis | ![pol](screenshots/07-polarization.png) |
| 9 | Encryption Center | ![crypto](screenshots/08-encryption-center.png) |
| 10 | MITM & Security Monitor | ![security](screenshots/09-security-monitor.png) |
| 11 | AI Anomaly Detection | ![anomaly](screenshots/10-anomaly-detection.png) |
| 12 | Source Localization (v2) | ![localization](screenshots/16-source-localization.png) |
| 13 | Attack & Defense Lab | ![lab](screenshots/11-attack-defense-lab.png) |
| 14 | Digital Forensics | ![forensics](screenshots/12-forensics.png) |
| 15 | Alert Center | ![alerts](screenshots/13-alert-center.png) |
| 16 | Reports | ![reports](screenshots/14-reports.png) |
| 17 | Settings & Administration | ![admin](screenshots/15-admin.png) |
| 18 | User Activity (v2.1, admin) | ![activity](screenshots/18-user-activity.png) |

*(All screenshots come from a live v2.2 install with no demo data. Screenshot 1b was taken right after
`python -m app.setup`. The others were taken after `scripts/live_check.py` had registered test sensors and users, and
the administrator had run the validation suite, the anomaly evaluation, the 12 lab scenarios and two synthetic
captures. The tower map is empty because no reference towers were imported and the sample phone report carried no
location fix. Map tiles would be blank anyway, because the build environment had no access to the OpenStreetMap tile
servers.)*

### 12.0 No demo data (v2.2)

Version 2.2 removed the demo installation entirely: the seeder, the demo accounts and their published passwords,
the pre-loaded digital-twin towers, measurements, captures, cases and lab runs. `python -m app.setup` is the only
way to install, and it creates an empty database with one administrator. Simulators and benchmarks remain as tools
whose results are generated on request and labelled SIMULATED. The automated tests use their own fixtures with
test-only passwords. Removing the seeder exposed one defect, which is now fixed: signal-capture generation and IQ
upload assumed that the seeder had created their source records. These records are now created on first use, and a
regression test covers this.

### 12.0a Real phones and tower positions (v2.3)

A phone cannot measure where a tower is; it only reports the serving cell and its own GPS position. CELLGUARD places
a cell that is not in the reference list at the signal-weighted centroid of the located readings in which it was the
serving cell. Weights are proportional to the received power in milliwatts, so the strongest (usually closest)
readings dominate. The stated precision is twice the weighted RMS spread plus the mean GPS accuracy, bounded to
300 m–5 km. The estimate is biased towards the observer's route, so it stays ESTIMATED.

On the bundled simulated walk (16 captures, 3GPP TR 36.942 path loss, 3 dB shadowing), the errors were 193 m and
151 m, both inside the stated 300 m. Reference towers come from OpenCelliD (API, 4 km² per request, or a country CSV
cut down with `tools/filter_opencellid.py`).

### 12.1 Live installation and user-activity monitoring (v2.1)

A fresh install (`python -m app.setup`) holds only the administrator. Real-time data then come from registered
receive-only sensors:
* phones report their own modem's cell information and location;
* SDR receivers report `rtl_power` sweeps;
* OpenCelliD supplies reference towers.

Indicator rules raise unclassified observations: unknown cell, identity conflict, 2G downgrade, RSRP jump, combined
pattern and spectrum rise. Three or more fixed SDR sensors trigger an automatic RSS position estimate of the
transmitter.

The gateway records every signed-in request in a hash-chained activity log. The administrator sees, per user, the
pages opened, data viewed, analyses run, files downloaded (with SHA-256), uploads, changes, sign-ins and refused
requests, plus who is online.

Full details, thresholds and verification are in [LIVE.md](LIVE.md).

## 13. Security architecture

See [SECURITY.md](SECURITY.md). It covers Argon2id passwords shared by PHP and Python, the gateway-only engine
(internal network plus a shared gateway token), short JWTs, lockout and rate limiting, hierarchical RBAC,
the hash-chained audit, write-once evidence, signed exports, a TLS 1.3-only proxy, security headers and CSP,
fail-closed production configuration, and an unprivileged container.

## 14. Testing methodology & accuracy evaluation

See [TESTING_AND_ACCURACY.md](TESTING_AND_ACCURACY.md). Headline, all reproducible:

* 86/86 Python tests pass on SQLite and on PostgreSQL + PostGIS; 24/24 Laravel tests pass.
* 15/15 live gateway↔engine interoperability checks pass on SQLite, on PostgreSQL, and on nginx → PHP-FPM in prod
  mode. 120 concurrent mixed PHP/Python audit writes leave a valid chain.
* 33/33 scientific validation checks pass; 12/12 lab scenarios pass; the Playwright E2E test passes through the gateway.
* Source localization: the solver reaches the CRLB (RMSE 8.09 m vs 8.15 m), and its 95% ellipse covers the truth
  94.7% of the time. End-to-end from simulated IQ at 3 towers: median 8.5 m (flat channel), 38.7 m (Vehicular-A
  multipath).
* Spectrum: tone frequency RMSE 0.029 Hz; noise floor RMSE ≤ 0.032 dB (bursty TDMA: +1.17 dB, a known limitation);
  occupancy MAE 0.016.
* LTE measurement estimators: RMSE RSRP 0.106, RSSI 0.046, RSRQ 0.117, SINR 0.271 dB (AWGN).
* Detection, synthetic held-out test: rules OR LOF gives precision 0.989, recall 0.891, F1 0.937
  (95% CI 0.907–0.962), FPR 0.43%, FNR 10.9%, event detection 96%, latency p90 4 s.

## 15. Legal & ethical considerations

See [LEGAL_AND_ETHICS.md](LEGAL_AND_ETHICS.md). It covers the Telecommunications Act 2023, the IT Act 2000,
DPDP Act 2023 and Rules 2025, Bharatiya Sakshya Adhiniyam 2023 §63, BNSS 2023 and DoT/TRAI/WPC. It lists the items
that need professional verification before any real-world use.

## 16. Limitations

1. **Synthetic evaluation.** Detection metrics come from a synthetic benchmark generated by the project itself.
   Field performance is unknown.
2. **Bursty TDMA noise floor** is biased by +1.17 dB.
3. **Noise-rise masking.** Rises under 20 dB are hard to see on interference-limited links; event recall is 0.80.
4. **Measurement-estimator validation is AWGN only**: no fading or UE impairments.
5. **Empirical propagation models** are median predictions, with no terrain or ray tracing.
6. **Crowdsourced tower positions** are estimates; the MNC leading-zero ambiguity remains in the OpenCelliD format.
7. **SQLite mode** has no DB-level append-only enforcement (application hash chains still detect tampering). Use
   PostgreSQL for anything beyond a single-user trial.
8. The **rate limiter** is in-process, and the **JWT is stored in `sessionStorage`**. See SECURITY.md for production
   alternatives.
9. The signing key is file-based, and **time comes from the host clock**.
10. The MITM lab uses in-process toy services rather than a Mininet/Containerlab network topology.
11. `docker compose` was not executed in the build environment, which had no Docker daemon. Its individual steps were
    verified.
12. The JavaScript bundle is large (about 5 MB, mostly Plotly). Code-splitting is future work.
13. **Source localization is validated on simulated signals only.** Real accuracy depends on tower clock
    synchronization, non-line-of-sight bias and geometry, and must be measured against surveyed reference
    transmitters. Bearings are simulated. Three-sensor TDOA can be ambiguous, and this is reported rather than
    guessed. Below about −20 dB SNR, time-delay estimation breaks down.
14. **Two-language backend.** On SQLite (local development) the gateway and engine cannot share a chain lock. Use
    PostgreSQL for multi-user work. Docker images were not built in the development environment; the production
    path itself (nginx → PHP-FPM → engine, prod mode, PostgreSQL) was tested.

## 17. Future enhancements

* Evaluate detectors on authorized, labelled field datasets (e.g. drive tests with consent), and add calibration
  and drift monitoring.
* Gate-aware noise-floor estimation for TDMA/bursty signals.
* A fading and UE-impairment model in the measurement validation; NR SS-RSRP / CSI-RSRP variants.
* Terrain-aware propagation (SRTM DEM) and ray tracing for small areas.
* A Containerlab-based optional network lab; PCAP ingestion from lab captures only.
* OIDC/SSO with MFA; HSM/KMS key custody; RFC 3161 trusted timestamps on manifests.
* Supervised classifiers once labelled data exist; SHAP-style feature attributions per alert.
* Code-split the frontend; offline map tiles; i18n (Hindi and regional languages).
* Localization: NLOS-robust estimators (e.g. residual weighting or identification), FDOA for moving emitters,
  tracking with a Kalman filter, calibration against reference transmitters, and ingestion of real time-stamped IQ
  from authorized monitoring receivers (e.g. SigMF files).
* Gateway: move PDF rendering and bundle signing to PHP (libsodium is already in use) to reduce engine coupling;
  Redis-backed rate limiting; OIDC in Laravel.

## 17a. Version 2.4: field testing with real phones

Version 2.4 turns the live mode into a field-testing platform for an authorized Android phone, without changing the
architecture. Its parts and the reasons for them:

* **Reliable collection.** The phone agent writes every capture to a local SQLite queue and deletes it only when the
  server acknowledges its event id. Retries use exponential backoff with full jitter, so many phones coming back
  online do not retry in lock-step. A storage limit pauses collection rather than deleting data. A real-process test
  with a 25 s network outage stored every capture exactly once, with contiguous sequence numbers.
* **Traceable ingestion.** Each record keeps its raw JSON and SHA-256 next to the validated observation, together with
  its provenance: sequence number, event and server time, measurement and location source, fix age, validation
  warnings and ingest latency. Invalid records are rejected one by one and kept with a reason; duplicates are
  acknowledged and not stored twice. Identity fields (IMSI, IMEI, MSISDN, ICCID, SUPI/SUCI, TMSI…) are refused.
* **Explainable hybrid detection.** Eight new rules (13 in total) look at identity changes, PCI conflicts, RSRQ
  against a per-cell robust baseline (median and MAD), location–signal consistency, flapping, suspicious neighbours,
  reporting rate and sensor integrity. Every alert carries a structured explanation with evidence hashes,
  measurements, baseline, limitations and verification steps. Confidence values are heuristic rule scores or ML
  ranking scores, never probabilities. An unknown cell alone is LOW severity.
* **Baselines** per network+RAT and per cell are DERIVED from the user's own data and can be reviewed and frozen;
  they are not calibrated against an operator.
* **Field validation.** Named sessions produce a data-quality report (completeness, cellular-API and GPS
  availability, missing fields, gaps, latency, agent health, stationary vs moving) and a signed JSONL + CSV export
  that can be verified on the server or offline.
* **Schema migrations** are additive and checksummed, so existing installations keep their data.

Validation status: all v2.3.2 tests pass unchanged; 120 engine tests pass on SQLite and PostgreSQL; the gateway,
interoperability, live-install and new field-pipeline checks pass on both databases. These are software validations
with synthetic or fake-Termux data. No genuine field results are reported here, because no phone was reachable from
the build environment; the protocol in FIELD_VALIDATION.md is how to produce them.

## 18. Conclusion

CELLGUARD delivers all ten specified modules in one platform. Version 2 adds reverse signal tracing of anomalous
transmitters and a Laravel gateway; version 2.4 adds reliable, explainable field testing with real phones. The platform is runnable, tested and documented, and
it keeps accuracy honest: each estimator is validated against known truth with published tolerances, each detector
is evaluated on held-out data with confidence intervals, and every result is labelled with its data status. The
platform is safe by construction, with no transmit, intercept or subscriber-data paths. It provides a sound base for
teaching and for defensive research, and for extension to authorized field data after the legal steps in
LEGAL_AND_ETHICS.md are completed.

## 19. References

1. 3GPP TS 23.003, *Numbering, addressing and identification*.
2. 3GPP TS 36.214, *E-UTRA; Physical layer; Measurements*; TS 38.215, *NR; Physical layer measurements*.
3. 3GPP TS 36.101 / TS 38.104, *UE / BS radio transmission and reception*; TS 36.133, *Requirements for support of radio resource management*.
4. 3GPP TR 38.901, *Study on channel model for frequencies from 0.5 to 100 GHz*; TR 36.814.
5. P. D. Welch, "The use of FFT for the estimation of power spectra", *IEEE Trans. Audio Electroacoust.*, 1967.
6. F. J. Harris, "On the use of windows for harmonic analysis with the DFT", *Proc. IEEE*, 1978.
7. M. Hata, "Empirical formula for propagation loss in land mobile radio services", *IEEE Trans. Veh. Technol.*, 1980.
8. COST Action 231, *Digital mobile radio towards future generation systems*, final report, 1999.
9. T. S. Rappaport, *Wireless Communications: Principles and Practice*, 2nd ed.
10. A. Goldsmith, *Wireless Communications*, Cambridge University Press, 2005.
11. C. A. Balanis, *Antenna Theory: Analysis and Design*, 4th ed.
12. R. H. Clarke, "A statistical theory of mobile-radio reception", *Bell Syst. Tech. J.*, 1968; W. C. Jakes, *Microwave Mobile Communications*, 1974.
13. ITU-R M.1225, *Guidelines for evaluation of radio transmission technologies for IMT-2000*.
14. F. T. Liu, K. M. Ting, Z.-H. Zhou, "Isolation Forest", ICDM 2008.
15. M. M. Breunig et al., "LOF: Identifying density-based local outliers", SIGMOD 2000.
16. B. Schölkopf et al., "Estimating the support of a high-dimensional distribution", *Neural Computation*, 2001.
17. V. Chandola, A. Banerjee, V. Kumar, "Anomaly detection: A survey", *ACM Computing Surveys*, 2009.
18. A. Dabrowski et al., "IMSI-Catch Me If You Can: IMSI-Catcher-Catchers", ACSAC 2014.
19. Z. Li et al., "FBS-Radar: Uncovering fake base stations at scale in the wild", NDSS 2017.
20. NIST SP 800-38D (GCM); RFC 8439; RFC 7748; RFC 5869; RFC 8032; RFC 8446; RFC 4303; RFC 7914; RFC 5280.
21. NIST SP 800-86, *Guide to integrating forensic techniques into incident response*; ISO/IEC 27037:2012.
22. Telecommunications Act, 2023; Information Technology Act, 2000; Digital Personal Data Protection Act, 2023 and DPDP Rules, 2025; Bharatiya Sakshya Adhiniyam, 2023; Bharatiya Nagarik Suraksha Sanhita, 2023 (Government of India).
23. OpenCelliD (Unwired Labs), CC BY-SA 4.0 cell-tower database format.
24. C. H. Knapp, G. C. Carter, "The generalized correlation method for estimation of time delay", *IEEE Trans. ASSP*, 1976.
25. Y. T. Chan, K. C. Ho, "A simple and efficient estimator for hyperbolic location", *IEEE Trans. Signal Process.*, 1994.
26. J. O. Smith, J. S. Abel, "Closed-form least-squares source location estimation from range-difference measurements", *IEEE Trans. ASSP*, 1987.
27. D. J. Torrieri, "Statistical theory of passive location systems", *IEEE Trans. Aerosp. Electron. Syst.*, 1984.
28. S. M. Kay, *Fundamentals of Statistical Signal Processing, Vol. I: Estimation Theory*, Prentice Hall, 1993.
29. ITU-R, *Handbook on Spectrum Monitoring*, 2011 edition.
30. NIMA TR8350.2, *Department of Defense World Geodetic System 1984*.
31. RFC 9106, *Argon2 Memory-Hard Function for Password Hashing*; Laravel 12 documentation (laravel.com/docs/12.x).
