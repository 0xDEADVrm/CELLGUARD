# CELLGUARD Dashboard Guide — every page, every option

This guide lists every page in the CELLGUARD dashboard, every button, field and menu on it, and what each one does.
It matches version 2.4.0 (20 pages).

**How to read it.** Each page has a short purpose, the role needed, a table of options, what the page shows, and
tips. "Live" means the page uses data from your registered phones and sensors. "Simulated" means it calculates or
runs a safe lab exercise. Nothing in CELLGUARD transmits radio signals, intercepts traffic or reads subscriber
identities.

---

## Contents

1. [Roles: who can do what](#roles-who-can-do-what)
2. [Sign-in, header and sidebar](#sign-in-header-and-sidebar)
3. [Overview](#1-overview)
4. [Live Monitor](#2-live-monitor)
5. [Cellular Tower Map](#3-cellular-tower-map)
6. [Cell Information](#4-cell-information)
7. [Signal Analytics](#5-signal-analytics)
8. [Frequency Monitor](#6-frequency-monitor)
9. [RF Simulator](#7-rf-simulator)
10. [Polarization Analysis](#8-polarization-analysis)
11. [Encryption Center](#9-encryption-center)
12. [MITM & Security Monitor](#10-mitm--security-monitor)
13. [AI Anomaly Detection](#11-ai-anomaly-detection)
14. [Source Localization](#12-source-localization)
15. [Attack & Defense Lab](#13-attack--defense-lab)
16. [Digital Forensics](#14-digital-forensics)
17. [Alert Center](#15-alert-center)
18. [Reports](#16-reports)
19. [Settings & Admin](#17-settings--admin)
20. [User Activity](#18-user-activity)
21. [Field Validation](#19-field-validation-v24)
22. [Network Baselines](#20-network-baselines-v24)
23. [What else changed in v2.4](#what-else-changed-in-v24)
24. [Data labels used everywhere](#data-labels-used-everywhere)
25. [Typical workflows](#typical-workflows)

---

## Roles: who can do what

Every account has one role. Higher roles can do everything the lower ones can.

| Role | Can do |
|---|---|
| **viewer** | Open every page except User Activity; view maps, cells, signals, alerts, cases and reports; run the RF, polarization and encryption calculators; analyse existing spectrum captures; download alert reports. |
| **analyst** | Everything a viewer can, plus: generate and upload spectrum captures; run security checks, lab scenarios, localization runs and anomaly-model training; run the validation suite; set alert status and disposition and add analyst notes. |
| **investigator** | Everything an analyst can, plus: create forensic cases, acquire and verify evidence, add case notes, change case status, export signed evidence bundles and link alerts to cases. |
| **admin** | Everything, plus: manage users and roles, register live sensors and issue their tokens, import or fetch reference towers, edit the retention policy, view the audit log and the **User Activity** page. |

A button you are not allowed to use is greyed out. If you try an action anyway, the server refuses it (HTTP 403),
and the attempt is recorded under **User Activity → Denied**.

---

## Sign-in, header and sidebar

**Sign-in page**

| Option | What it does |
|---|---|
| Username / Password | Your account. After 5 wrong passwords the account is locked for 15 minutes. |
| Sign in | Starts a session (valid for 60 minutes). Every sign-in, including failed ones, is written to the audit log. |
| *No administrator account exists yet* | Shown only on a fresh install before setup has finished. Run `python -m app.setup --admin admin` in `backend/`. |

**Header** (top of every page)

| Item | What it means |
|---|---|
| **LIVE INSTALL** badge | This installation holds only real data that you load, with no demo data. |
| Environment text | What is connected, e.g. "Live receive-only sensors (1/1 online)" and "Isolated security lab (loopback…)". |
| Your name and role | The account you are signed in as. |
| **Sign out** | Ends the session; the token stops working immediately. |
| ☰ (small screens) | Opens and closes the sidebar. |

**Sidebar:** the 18 pages below, numbered. **User Activity** appears only for admins. The version (e.g.
`v2.3.2 · research platform`) is shown under the logo.

---

## 1. Overview

**Purpose:** one screen with system health, live sensors, data freshness, alerts, cases and the validation status.
**Role:** viewer. **Data:** live and stored.

| Item | What it shows / does |
|---|---|
| Notice at the top | Which data environments are in use. On an empty install it links to Live Monitor to get started. |
| **Service** | `ok` when the gateway, database and engine are all reachable, plus the version. |
| **Sites / cells** | Tower sites and cells known (reference + discovered by phones). |
| **Measurements** | Stored signal measurements and the time of the latest one. |
| **Signal captures** | Recorded or synthetic radio captures (Frequency Monitor). |
| **Open alerts** | Alerts not yet resolved. Amber when there are any. |
| **Open cases** | Forensic cases not closed. |
| **Lab runs passed** | Attack & Defense Lab runs where the expected detection happened (last 50). |
| **Alerts by severity** | Bar chart: critical / high / medium / low. |
| **Alerts by category** | Ring chart by alert category (signal, frequency, security, live…). |
| **Accuracy & validation status** | The latest validation-suite result and the active anomaly model's test F1 and false-positive rate. **Open validation report →** goes to Reports. |
| **Recent alerts** (+ *all alerts →*) | The newest alerts. The link opens the Alert Center. |
| **Data sources & freshness** | Every data source, its trust level and age. Sources older than 7 days are marked amber ("stale"). |

---

## 2. Live Monitor

**Purpose:** connect your own phones and radio receivers and watch their data arrive in real time (refreshes
every 3 s). **Role:** viewer to watch; **admin** to register sensors and fetch towers. **Data:** live.

**Counters**

| Counter | Meaning |
|---|---|
| **Sensors online** | Sensors that sent data in the last 90 s / all registered sensors. |
| **Cell reports (24 h)** | Cell observations received from phones in the last 24 hours (and in total). |
| **Sweeps (24 h)** | Spectrum sweeps received from SDR receivers. |
| **Live alerts (24 h)** | Observations raised by the live rules. |
| **Cells seen live** | Distinct cells (with a network code and cell ID) that your phones reported. |
| **Reference cells** | Towers imported or fetched from OpenCelliD. These are what unknown-cell checks compare against. |

**Sensors card**

| Option | What it does |
|---|---|
| Sensor row (green dot = online) | Name, kind, last time seen, number of records and authorization note. |
| **disable** / **enable** | Stops (or allows again) a sensor from sending; its token is refused while disabled. |
| **new token** | Issues a new device token and invalidates the old one. The new token is shown **once**: copy it to the device. |
| name | A label for the device, e.g. `kevin-phone` (letters, digits, `_ . -` and spaces). |
| kind | **phone (cell info)**: an Android phone with Termux. **sdr (spectrum)**: a receive-only radio receiver (e.g. RTL-SDR); it also needs its fixed, surveyed position. |
| authorization ref | Why you may use this device, e.g. `own device`. Required. |
| notes | Optional free text. |
| **Register sensor** | Creates the sensor and shows its `cgd_…` token once. Run the agent on the device with that token (`tools/agent`). |

**Live alerts card:** the newest live observations; **Alert Center →** opens them all.

**Cell reports from phones (latest 50)**

| Column | Meaning |
|---|---|
| UTC | When the phone measured it. |
| Device | Which sensor sent it. |
| RAT | 2G / 3G / 4G / 5G. **serving** = the cell the phone is connected to; grey rows are neighbour cells. |
| PLMN | Network code, MCC-MNC (e.g. `404-49`). Neighbours usually have none (—). |
| TAC/LAC | Tracking / location area code. |
| Cell ID | Global cell identity. "—" means the modem did not decode it (usual for neighbours). |
| PCI | Physical cell ID (short, reused ID). |
| ARFCN | Channel number, when the phone reports it. |
| RSRP / RSRQ / SINR / RSSI | Signal strength, quality, signal-to-interference and total power (see Signal Analytics). |
| Match | **reference** (green): known tower. **not in reference** (amber): a reference list exists for this network but this cell is not in it. **no reference list** (grey): nothing loaded for this network yet, so no check. **cell**: opens Cell Information. |

A yellow notice above the table names networks that have no reference towers yet.

**Latest spectrum sweep per SDR sensor / Noise floor history:** power-vs-frequency of the latest sweep, and the
noise floor over time, per SDR receiver. A sudden rise over a sensor's own baseline raises a FREQUENCY_ANOMALY
observation. When 3 or more fixed receivers see the same rise, an estimated transmitter position is raised.

**Reference towers from OpenCelliD (public API)** (admin)

| Option | What it does |
|---|---|
| Badge | Green **API key configured**, or orange **set CELLGUARD_OPENCELLID_KEY** (put the key in `backend/.env` and restart the engine). |
| lat_min / lon_min / lat_max / lon_max | The box to fetch, in decimal degrees. At most 4 km² per request (about 2 km × 2 km = ±0.009° around a point). |
| **Fetch area** | Downloads the towers in the box and adds them as ESTIMATED reference cells, with their reported range as precision. |

---

## 3. Cellular Tower Map

**Purpose:** see towers on a map and inspect each site. It shows tower metadata only and cannot locate people or
phones. **Role:** viewer. **Data:** reference towers, plus cells discovered by phones.

| Option | What it does |
|---|---|
| **Technology** | Show only 2G, 3G, 4G or 5G sites (or All). |
| **Band** | Filter by band: GSM900, B1, B3, B40, n78 (or All). |
| **Data status** | Filter by VERIFIED_SOURCE, DERIVED, ESTIMATED or SIMULATED. |
| Legend | Colour per technology (5G purple, 4G blue, 3G green, 2G yellow). A dashed amber ring is an *estimated* location. |
| Click a marker | Opens the site's details on the right, and dotted lines to nearby sites. |
| Hover a marker | Site label, technologies and data status. |
| **info** (in the cells table) | Opens Cell Information for that cell. |
| **coverage** | Draws a predicted-coverage heat-map (median RSRP, 2.5 km radius) for that cell. It is a model estimate, not a measurement. Shown only when the cell's frequency is known. |
| Nearby site row | Click to jump to that site. |

**Site details card:** coordinates (WGS-84), precision (± m), antenna height, source and licence, observation time.
**Cells** table: RAT, band, PCI, identity, azimuth. **Nearby sites (≤ 3 km)**: distance and bearing.

Tip: if the map background is grey, the computer can't reach the OpenStreetMap tile server; markers still work.

---

## 4. Cell Information

**Purpose:** everything known about one cell. **Role:** viewer. **Data:** reference and live.

| Option | What it does |
|---|---|
| Cell selector (top right) | Choose any cell. Links from other pages open this page with a cell already selected. |
| **Show on map** | Opens the Tower Map. |
| **Signal analytics** | Opens Signal Analytics. |
| Cell link in **PCI reuse** | Opens that other cell. |

| Card | Shows |
|---|---|
| **Identity** | PLMN, area code (TAC/LAC), cell identity and how it splits: 4G = eNB ID × 256 + local cell; 5G = gNB ID + local cell, where the split depends on the operator's gNB-ID length (22–32 bits). Also the PCI and the global cell ID. |
| **Radio parameters** | Technology, band, channel number, downlink frequency, bandwidth, sector azimuth, transmit power and last update. "—" means unknown. |
| **Site & provenance** | Site, location ± precision, data status, source and licence. |
| **PCI reuse** | Other cells using the same PCI and how far away they are. Nearby reuse can confuse phones. |

---

## 5. Signal Analytics

**Purpose:** graphs and statistics of signal measurements for one cell. **Role:** viewer. **Data:** live phone
readings of serving cells that are in your reference list (VERIFIED_SOURCE) and other stored measurements.

| Option | What it does |
|---|---|
| Cell selector | Which cell to analyse. |
| Metric selector | **RSRP** (reference signal power, dBm), **RSRQ** (quality, dB), **SINR** (signal to interference + noise, dB), **RSSI** (total received power, dBm), **NOISE_FLOOR** (dBm). |

| Chart / card | Shows |
|---|---|
| **Metric over time** | The values with a shaded ±1σ uncertainty band. Missing values are gaps, and red × marks show why they're missing. |
| **Summary statistics** | n, mean, median, standard deviation, robust σ (MAD), 5th/95th percentiles, min/max, plus the metric's meaning, limitation and method. |
| **Distribution** | Histogram of the values. |
| **Historical comparison** | Each value against the usual value for that hour of day (robust z-score). Bars beyond ±4 are red: worth a look, not proof of an attack. |
| **Measurement calculator** | Enter **Serving RSRP dBm**, **Interferer 1/2 dBm**, **N RB** (resource blocks), **Noise figure dB** and **Load (0–1)**, then press **Compute**. You get RSRP, RSSI, RSRQ and SINR by the 3GPP definitions, plus the estimator's bias and RMSE from 60 simulated trials. |
| **Metric reference** | Meaning and limitation of every metric. |

---

## 6. Frequency Monitor

**Purpose:** analyse radio recordings (IQ samples) in the frequency domain. It only receives or uses synthetic
signals. **Role:** viewer to analyse; **analyst** to generate or upload. **Data:** recorded or synthetic captures.

| Option | What it does |
|---|---|
| Capture selector (top right) | Which capture to analyse. |
| **FFT segment N** | 1024–16384. Larger N gives finer frequency resolution but fewer averages (noisier). |
| **Window** | hann, hamming, blackmanharris, flattop, boxcar. These trade sidelobe leakage against resolution; flattop is best for measuring amplitude. |
| **Detection threshold (dB over noise)** | How far above the noise floor a peak must be to count as an emission (default 10 dB). |
| **STFT segment** | 128–1024. The spectrogram's time vs frequency resolution trade-off. |
| **Analyze** | Runs the analysis and shows the results. |
| **Analyze + raise alerts** | The same, and also creates alerts for detected anomalies. |
| **Preset** (New synthetic capture) | `clean_lte_1p4`, `two_tones`, `narrowband_spur`, `bursty_channel`, `wideband_noise_rise`. |
| **Seed** | Random seed; the same seed gives the same capture. |
| **Generate** | Creates a synthetic capture with known ground truth. Nothing is transmitted. |
| Upload: file | An authorized recording in complex-float32 (`cf32`) format. |
| Sample rate Hz / Centre freq Hz | Required to interpret the file. |
| Receiver / antenna, Authorization ref | Required provenance. |
| Calibration date, Gain dB | Optional. |
| **Upload** | Stores the file with its SHA-256 hash and selects it. |

| Result | Shows |
|---|---|
| **Power spectral density** | Power vs frequency; the dashed line is the estimated noise floor, red triangles are detections and pink bars mark deviations from the baseline. |
| **Capture & method** | SHA-256, sample rate, centre frequency, samples, bin spacing, noise floor ± uncertainty, total power, analysis-run number. |
| **Spectrogram (STFT)** | Frequency vs time heat-map. |
| **Detected emissions** | Each peak's kind (narrowband or wideband), frequency, power, SNR and width. |
| **Channel occupancy** | For each wideband channel, the percentage of time it was busy (energy 6 dB over noise). |
| **Validation against ground truth** | For synthetic captures only: the estimation errors against the known truth. |

---

## 7. RF Simulator

**Purpose:** a calculator for radio links: path loss, received power, SNR/SINR and fading. All results are
SIMULATED. **Role:** viewer. Results update as you type.

| Option | What it does |
|---|---|
| **Model** | Free-space (Friis); Log-distance; Two-ray ground reflection; Okumura-Hata (150–1500 MHz); COST-231 Hata (1500–2000 MHz); 3GPP TR 38.901 UMa (0.5–100 GHz). A warning appears when you leave a model's valid range. |
| **Environment** | urban_small, urban_large, suburban, rural, metropolitan (used by the Hata models). |
| **Frequency MHz** | Carrier frequency. |
| **Distance km** | Transmitter–receiver distance. |
| **Tx power dBm** | Transmitter power. |
| **Tx / Rx gain dBi** | Antenna gains. |
| **BS / MS height m** | Base-station and mobile antenna heights. |
| **Path-loss exponent n** | For the log-distance model (2 = free space, 2.7–3.5 urban, 4–6 obstructed). |
| **Bandwidth MHz** | Sets the noise power (kTB). |
| **Noise figure dB** | Receiver noise figure. |
| **Cable loss dB** | Feeder losses. |
| **Fading margin dB** | Extra safety margin. |
| **Antenna orientation** sliders | Tx and Rx linear-polarization angles (0–180°); the mismatch adds polarization loss. |
| **Co-channel interferers** | Each row is distance (km) and power (dBm); **+ interferer** adds one. These turn SNR into SINR. |
| **Power-delay profile** | Multipath model: `itu_ped_a` (pedestrian), `itu_veh_a` (vehicle), `flat`. |
| **Speed km/h** | Sets the Doppler spread (how fast fading changes). |
| **Rician K dB** | Strength of the direct path; leave blank for Rayleigh (no direct path). |
| **2-path delay µs / gain dB / phase °** | A simple two-path channel showing frequency-selective fading. |

**Results:** Path loss, Received power (with polarization loss), SNR / SINR, and the Shannon bound (a theoretical
maximum, not real throughput). There are also charts of path loss vs distance for every model, fading over time and
the frequency response, and a model reference table.

---

## 8. Polarization Analysis

**Purpose:** shows how the antenna polarization of transmitter and receiver affects received power (Jones-vector
model). **Role:** viewer. **Data:** simulated.

| Option | What it does |
|---|---|
| Preset buttons | **V → V (aligned)**, **V → H (cross-pol)**, **Slant ±45°**, **RHCP → linear**, **RHCP → LHCP**. |
| **Type** (Tx and Rx) | linear, circular or elliptical. |
| **Handedness** | RHCP or LHCP (right- or left-hand circular), for circular and elliptical. |
| **Orientation / Tilt** slider | 0° = horizontal, 90° = vertical. |
| **Axial ratio** slider | 0–30 dB, for elliptical (0 dB = circular). |
| **Cross-polar discrimination XPD** slider | 0–40 dB of depolarization by the channel. **Ideal (no depolarization)** sets it to infinite. |

**Results:** the polarization loss factor (PLF) and loss in dB, the E-field shapes over one period, and PLF vs
receive-antenna rotation.

---

## 9. Encryption Center

**Purpose:** a hands-on demonstration of modern encryption with the standard `cryptography` library (no
home-made algorithms). Use test data only. **Role:** viewer.

| Option | What it does |
|---|---|
| **Run known-answer self-test** | Checks the algorithms against published test vectors and confirms that tampered data is rejected. |
| **Algorithm** | AES-256-GCM or ChaCha20-Poly1305 (both authenticated encryption). |
| **Generate 256-bit key** | Creates a random key. Only a short key ID is shown, never the key itself. |
| **Plaintext** | The test message to encrypt. |
| **Associated data** | Data that is authenticated but not encrypted (e.g. a header). |
| **Encrypt** | Produces the nonce, ciphertext and tag. |
| Fields + **flip bit** | Change any byte of the nonce, ciphertext, tag or associated data to simulate tampering. |
| **Verify & decrypt** | Succeeds only if nothing was changed. Any change fails authentication. |
| **Reset to original** | Undoes your edits. |
| **Run handshake** | X25519 key agreement + HKDF-SHA-256 + an Ed25519 signature of the transcript; both sides derive the same key. |
| **Run with MITM key substitution** | An attacker swaps a public key; the signature check detects it. |
| **Tamper signature** | A changed signature is rejected. |
| **Run sequence** (Replay protection) | Sends a message sequence including repeats and old messages, and shows which are accepted or rejected by the sliding window. |
| **Sign & verify** / **Verify modified message** | An Ed25519 signature is valid for the original message and invalid after any change. |

The **Key-management rules enforced** card lists the rules: OS random keys, no key export, unique nonces with a
hard limit, and so on.

---

## 10. MITM & Security Monitor

**Purpose:** defensive detectors for certificate, TLS, DNS, ARP, routing and login problems, exercised only in an
isolated lab on this computer (127.0.0.1 and documentation-only addresses). **Role:** analyst to run the checks
(viewer can run the TLS configuration review).

| Option | What it does |
|---|---|
| **Raise alerts in Alert Center** (checkbox) | When ticked, findings also become alerts. |
| **Legitimate certificate** | A real TLS 1.3 handshake on localhost with a trusted lab certificate: passes. |
| **Self-signed impostor (MITM)** | A man-in-the-middle presents its own certificate: rejected and flagged. |
| **Expired certificate** | Rejected (expired). |
| **Hostname mismatch** | The certificate is for another name: rejected. |
| **Weak RSA-1024 key** | Flagged as too weak. |
| **Client with verification disabled** | Shows the danger: the client connects without checking, and this is flagged as a configuration risk. |
| **Review weak config** | Checks a sample TLS configuration (old TLS 1.0, weak ciphers, short HSTS) and lists the problems. |
| **Run DNS check** | Compares lab DNS answers with the known ones and flags a changed answer. |
| **Run ARP check** | Detects a virtual-LAN address taking over the gateway's IP (classic ARP spoofing sign). |
| **Run route check** | Detects an unexpected extra hop in a route. |
| **Run auth check** | Detects a burst of failed logins from one source. |

Each finding shows severity, reason, confidence, the telemetry behind it and a recommended action. **Detector
coverage** lists what each detector checks.

---

## 11. AI Anomaly Detection

**Purpose:** machine-learning detection of unusual signal behaviour, with honest accuracy figures from a held-out
test set. **Role:** viewer to view; analyst to retrain or run streams.

| Option | What it does |
|---|---|
| **Quick retrain** | Retrains and evaluates on a smaller synthetic data set (fast, less precise figures). |
| **Full retrain + evaluate** | Retrains Isolation Forest, LOF, One-Class SVM and robust-z, picks thresholds on validation data and evaluates on unseen test data. |
| Stream type | normal, rogue_cell, rat_downgrade, noise_rise, rsrp_drop, pci_conflict. |
| Seed | Random seed for the test stream. |
| **Run stream** | Scores one synthetic test-phone telemetry stream report by report and shows when (and why) it was flagged. |

| Result | Shows |
|---|---|
| **Held-out evaluation** | Precision, recall, F1, false-positive and false-negative rates, detection latency and confidence intervals per detector. |
| **Confusion matrix** | Correct and incorrect detections on the test set. |
| **Per-class event detection rate** | How often each anomaly type was caught. |
| **Features** | The inputs used (window of 5 reports). |

These figures come from a **synthetic benchmark**, not from real networks. Every detection starts as an
UNCLASSIFIED observation for an analyst to review.

---

## 12. Source Localization

**Purpose:** a simulation of how several fixed receivers ("tower monitors") could locate an unknown transmitter:
detection, time difference of arrival, signal strength and bearing, with a 95 % uncertainty ellipse. It locates
transmitters, never people. **Role:** viewer to view; analyst to run. **Data:** simulated. Real multi-receiver live
localization happens automatically in Live Monitor with 3 or more SDR sensors.

| Option | What it does |
|---|---|
| **Anomalous emitter type** | Rogue base station (LTE-like, 10 MHz); Wideband jammer / noise source; Unknown / unauthorised emitter. |
| **Emitter position** | Click the map to place the hidden transmitter, or leave it random; **clear** resets it. The solver never sees it. |
| **Tower monitors** | 3–8 receivers. |
| **Seed** | Makes the run repeatable. |
| **Clock sync σ (ns)** | Timing error between receivers (GPS-disciplined clocks ≈ 10–50 ns). |
| **Multipath** | `flat`, `itu_ped_a` (pedestrian) or `itu_veh_a` (vehicle) channel. |
| **Bearings (simulated DF, σ°)** | Also use direction-finding bearings with the given error. |
| **Received signal strength** | Also use signal strength. |
| **Detect → trace source** | Runs one scenario. |
| **Accuracy study** | 30 random positions: RMSE, median, 90th percentile, theoretical floor (CRLB) and how often the truth falls inside the 95 % ellipse. |
| **reveal (synthetic only)** / **hide truth** | Shows the true position and the error. |

**Results:** status, how many monitors detected it, ellipse size, quality, and four step cards (detection,
TDOA, RSS & bearing, position & method). **Recent runs** lists previous runs.

---

## 13. Attack & Defense Lab

**Purpose:** repeatable red-team/blue-team exercises against isolated targets. Each checks that the defence
detects the attack. **Role:** viewer to view; analyst to run.

| Option | What it does |
|---|---|
| **Run all scenarios** | Runs every scenario below in turn. |
| **Run** (per scenario) | Runs one: Certificate validation failure · MITM on key exchange · Replay attempt · Message tampering · DNS anomaly · ARP mapping change · Session token misuse · Authentication failures · Signal anomaly injection · Signal degradation · Rogue-cell indicators · Cell identity change (the last four synthetic). |

**Results:** a timeline of each run (attack steps and defence reactions) with a green **expected detection
observed** or red **NOT detected** badge, and the **Run history**.

---

## 14. Digital Forensics

**Purpose:** forensic cases with write-once evidence, SHA-256 hashes, a tamper-evident chain of custody, notes,
PDF reports and signed export bundles. **Role:** viewer to read; **investigator** to change anything.

| Option | What it does |
|---|---|
| **Cases** list | Click a case to open it. |
| **New case**: Title, Purpose, Authorization reference, Scope | All required; then **Create case**. A case number is assigned. |
| **PDF report** | Downloads the case report: manifest, custody, methodology, limitations, sign-off. |
| **Export signed bundle** | Downloads a ZIP of all evidence with an Ed25519-signed manifest (verifiable offline). |
| **→ open / under_review / closed** | Changes the case status. |
| **Evidence**: file, Description, Source, Collection method, data status, Known limitations | Then **Acquire evidence**: stores the file write-once and records its SHA-256 at acquisition. |
| **Verify** | Re-hashes the stored file. A mismatch raises a critical alert. |
| **custody** | Shows the chain of custody for that item, with a **hash chain valid** or **CHAIN BROKEN** badge. |
| **Linked alerts** | Alerts preserved in this case (link them from the Alert Center). |
| **Investigator notes**: text + **Add** | Adds a note with your name and UTC time. Notes are append-only. |

A matching hash shows the file is unchanged since acquisition. On its own it does not prove authenticity or
legal admissibility.

---

## 15. Alert Center

**Purpose:** every alert in one place, with reason, telemetry, confidence and recommended action. Nothing is
labelled an attack automatically. **Role:** viewer to read; analyst to triage; investigator to link to cases.

| Option | What it does |
|---|---|
| **CSV** / **PDF** | Downloads all alerts as a spreadsheet or a report. |
| Filters: **severity**, **category**, **status**, **confidence** | Narrows the list; the alert count updates. |
| Click an alert row | Opens its details on the right. |
| **acknowledged** / **resolved** | Sets the workflow status. |
| **true positive / false positive / benign / needs more data / confirmed incident** | Records your judgement (disposition) and updates the classification: *confirmed incident* → CONFIRMED_INCIDENT; *false positive* or *benign* → BENIGN_OR_FALSE_POSITIVE; the others → SUSPICIOUS_OBSERVATION. Use *confirmed incident* only after a human investigation. |
| **Analyst note** + **Save note** | Saves your reasoning with the alert. |
| **Preserve as evidence in case** → case number | Saves a snapshot of the alert and its telemetry (JSON, with SHA-256) as evidence in that open case and links the alert to it. |

Alert details include severity, data status, classification, detection reason, telemetry, confidence, recommended
action and timestamps.

---

## 16. Reports

**Purpose:** downloads and the scientific validation suite. **Role:** viewer to download; analyst to re-run the
validation.

| Option | What it does |
|---|---|
| Alert report **PDF** / **CSV** | All alerts with charts, timestamps, scores and statuses. |
| Accuracy & evaluation report **PDF** | Detection precision, recall, F1, false-positive and false-negative rates, confidence intervals, confusion matrix, latency, plus every validation check with its tolerance. |
| Forensic case reports | Made per case in Digital Forensics. |
| **Quick run** / **Full run** | Re-runs the validation suite on this server. |

**Scientific validation summary** shows every check (e.g. FFT and noise-floor accuracy, path-loss reference values,
crypto test vectors) as passed or failed, with its tolerance. **Estimation error statistics** shows MAE and RMSE
against ground truth.

---

## 17. Settings & Admin

**Purpose:** users, data sources, models, retention and the audit log. **Role:** admin (others see sources and
models read-only).

| Option | What it does |
|---|---|
| **Data sources** table | Every source with type, trust, licence and last sync. |
| File + **Licence** + **Import OpenCelliD CSV** | Imports towers from a CSV (cut to your area with `tools/filter_opencellid.py`). Shows imported/rejected counts; every identifier is checked against 3GPP ranges. |
| **Model registry** | Trained anomaly models with version, threshold and file SHA-256; a model loads only if its hash matches. |
| **User activity monitoring** → **Open User Activity** | Opens the User Activity page. |
| **Users & roles**: role selector | Changes a user's role immediately. |
| **Users & roles**: active checkbox | Disables or re-enables an account. |
| **Add user**: username, password (≥ 12 characters), role | Creates an account. |
| **Retention policy & system** | Shows system information and the current retention policy. Edit the JSON and **Save retention policy** to change how long alerts, measurements, audit and activity records are kept. |
| **Audit log** | Every security-relevant action, hash-chained; the badge shows **chain valid** or where it broke. |

Forgot a password or locked out? In `backend/` run `python -m app.setup --reset-password <username>`.

---

## 18. User Activity

**Purpose:** what every account opened, viewed, analysed, downloaded, uploaded and changed, live. **Role:** admin
only.

| Option | What it does |
|---|---|
| **Export CSV** | Downloads the activity shown, with the current filters. |
| Counters | **Online now**, **Events (24 h)**, **Events (total)**, **Activity chain** (valid or broken). |
| **Accounts** table | One row per user: online dot, role, last seen, last page and counts. Click a user to see their history. Auto-refreshes every 5 s. |
| User card / **Recent downloads** | The selected user's details and the files they downloaded, with size and SHA-256. |
| Time range | 24 h, 7 days, 30 days, All. |
| Search box | Searches action, path or file name. |
| Tabs | Everything · Pages opened · Data viewed · Analyses run · Downloads · Uploads · Changes · Sign-ins · Denied. |
| **details** / **hide** | Shows the full record of one event (request, redacted parameters, file hashes). |

Passwords, tokens, keys and message contents are never stored in the activity log.

## 19. Field Validation (v2.4)

**Purpose:** how complete and timely your real sensor data is, and field-test sessions packaged as verifiable
evidence. **Role:** viewer to look; analyst to create/stop sessions and verify exports; investigator to export and
send to a case. Sidebar position 3.

| Option | What it does |
|---|---|
| Counters | **Active sensors (24 h)**, **Observations accepted**, **Ingest success rate**, **Duplicates (re-sent)**, **Rejected** (kept with reason), **Missing sequence numbers**. |
| **Sensor health** table | Per sensor: last seen and last heartbeat, accepted, success %, duplicates, rejected, sequence gaps, latency p50/p95, data gaps (longest), agent queue depth, clock offset, cell info and GPS from the last heartbeat, battery, agent version. |
| **Rejected records** | Analyst+; appears once the server has refused a record. The records refused, with the reason, event id, raw-payload SHA-256 and a **raw** view (e.g. impossible identifier, timestamp out of range, identity field present). |
| **New session** form | Name, device, mode (stationary/moving), expected agent interval, test area, authorization, optional start time in the past, notes. One running session per device. |
| Sessions list | Name, device, start/end, observations, running/stopped, linked case. **Stop**, **Report**, **Export**, **Send to case**. |
| **Report** | Data-quality report: validation kind, records (live/replayed, serving/neighbour), capture completeness, cellular-API availability, GPS availability and accuracy, stale fixes, missing % per field, delivery, gaps, agent health and interruptions, serving cells and RATs, stationary vs moving comparison, alerts, limitations; raw JSON view. |
| **Export** | ZIP: `raw.jsonl` (exactly what the phone sent, with SHA-256), `observations.jsonl/.csv`, `rejected.jsonl`, `alerts.jsonl`, `quality_report.json`, signed `manifest.json`, public key, `SHA256SUMS`. |
| **Verify export** | Upload an export ZIP: every file hash, every raw-record hash and the Ed25519 signature are checked; any change fails. |
| **Send to case** | Choose a case: the export becomes write-once evidence with chain of custody. |

"Live device measurements" means the data arrived in real time from the registered sensor. CELLGUARD cannot prove
the sensor ran on real hardware. Sessions with replayed data are marked *not a field validation*. Full method:
`docs/FIELD_VALIDATION.md`.

---

## 20. Network Baselines (v2.4)

**Purpose:** what your own devices normally measure per network (MCC-MNC + RAT) and per serving cell; rules compare
new reports with these. **Role:** viewer to look; analyst to recompute, define and freeze; admin to delete.

| Option | What it does |
|---|---|
| **Recompute from field data** | Rebuilds all non-frozen baselines from live serving-cell reports (replays excluded). |
| Scope filter | All, network + RAT, cell. |
| Baselines table | Scope, key, samples, median RSRP/RSRQ, confidence (by sample count), status: *reviewed* (frozen), *auto*, or *too few samples* (< 30, not used by rules). |
| Detail card | Samples and devices, period, RSRP/RSRQ/SINR/RSSI median with MAD and 5–95 % range, PCIs, TACs/ARFCNs, sampled area, hour-of-day median RSRP chart. |
| **Mark reviewed & freeze** / **Unfreeze** | Freezing keeps the statistics fixed for the rules (e.g. after checking they come from normal conditions). |
| **Define a baseline** | Compute one baseline now for a given cell or network + RAT. |
| **Delete baseline** | Admin only. |

Baselines are labelled DERIVED: they describe your phones' history and are not calibrated against the operator.

---

## What else changed in v2.4

* **Live Monitor:** a *Delivery pipeline (24 h)* table (accepted, duplicates, rejected, success, sequence gaps, latency,
  agent queue, clock offset, GPS/cell-API, agent version), and a **Provenance** column in the cell-report table:
  *live* or *REPLAY*, location source and fix age, RAT/cell transition, validation warnings (⚠ n, hover for details),
  sequence number. The token box now shows the `doctor` command and token-file setup.
* **Cellular Tower Map:** a **Field layers** card with time window and checkboxes: reference towers, live-estimated
  cells (dashed circle = precision), phone positions, GPS fixes with accuracy circles, movement paths (investigator+),
  RSRP heatmap, SDR sensors, localization ellipses (red live, violet simulated), alert overlay; legend explaining what
  is measured, estimated or simulated.
* **Signal Analytics:** *Live serving-cell history* — pick a cell your phones used, RSRP/RSRQ/SINR over time with the
  baseline median and ±4 robust σ band; replayed points shown separately.
* **AI Anomaly Detection:** *Model versions* (SHA-256, report, JSON download), *Analyst-reviewed outcomes per
  detector* (FP rate over reviewed alerts only), *Anomaly-score history and feature importance*.
* **Alert Center:** **Why this alert?** on each alert: rule or model, explanation, evidence (observation ids, raw-record
  SHA-256), supporting measurements, baseline, rules triggered, feature contributions (ML), data-quality warnings,
  why it may be a false positive, limitations and verification steps. Scores are heuristic or ranking scores, never
  probabilities.
* **Digital Forensics:** *Linked field sessions* on each case.

---

## Data labels used everywhere

| Label | Meaning |
|---|---|
| **VERIFIED_SOURCE** | Came directly from an identified, authorized source (e.g. your phone's modem report). |
| **DERIVED** | Calculated from verified data. |
| **ESTIMATED** | A best estimate with stated uncertainty (e.g. a tower position from OpenCelliD or from phone sightings). |
| **SIMULATED** | Produced by a model or lab exercise; not a real-world measurement. |
| **UNCLASSIFIED observation** | Something unusual worth reviewing, not yet judged by an analyst. |

---

## Typical workflows

**A. Watch your own phone's network**
1. Live Monitor → **Register sensor** (kind phone) and copy the token.
2. Run `cellguard_agent.py … phone` on the phone (see `docs/PHONE_AND_TOWERS.md`).
3. Live Monitor → **Fetch area** around you (or import a CSV in Settings & Admin) so the network has a reference list.
4. Watch **Cell reports**, the **Tower Map** and **Live alerts**; open **Signal Analytics** for trends.

**B. Investigate an alert**
1. Alert Center: filter, click the alert, read the reason and telemetry.
2. Set **acknowledged**, add an **Analyst note**, choose a disposition.
3. If it matters: Digital Forensics → **New case**, then Alert Center → **Preserve as evidence in case**.
4. Add notes, **Verify** evidence, and download the **PDF report** or **Export signed bundle**.

**C. Run a team**
1. Settings & Admin → **Add user** with the lowest role each person needs.
2. User Activity: check who viewed, analysed or downloaded what; **Export CSV** for records.
3. Disable accounts that are no longer needed (active checkbox).
