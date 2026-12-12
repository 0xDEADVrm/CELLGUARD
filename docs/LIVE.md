# Live installation, real-time sensors and user-activity monitoring

CELLGUARD runs only as a **live installation** (since v2.2 there is no demo installation): a fresh database holding
only the administrator, with no pre-loaded users or data. Real-time information then comes only from sources you control or are licensed to use:

| Source | What it provides | Data status |
|---|---|---|
| Your own Android phone (Termux + Termux:API) | the modem's serving and neighbour cell info (RAT, MCC-MNC, TAC/LAC, cell ID, PCI, ARFCN, RSRP/RSRQ/SINR/RSSI) plus the phone's location | VERIFIED_SOURCE (uncalibrated handset) |
| RTL-SDR or other SDR running `rtl_power` at a surveyed position | receive-only power sweeps: noise floor, occupancy, peaks, band power | VERIFIED_SOURCE, relative dB (uncalibrated) |
| OpenCelliD public API (your key) or CSV dumps | reference tower list with crowdsourced positions | ESTIMATED (precision = reported range) |
| Multi-sensor fit (≥ 3 fixed SDRs) | position of a transmitter causing a power rise | ESTIMATED, with a 95 % ellipse |

Nothing in CELLGUARD transmits, decodes traffic, or touches subscriber identities. The agent never reads the
IMSI, IMEI, phone number or SIM serial, and the server drops such fields if they are present.

## 1. Fresh install

```bash
cd backend
CELLGUARD_ADMIN_PASSWORD='choose-a-long-password' python -m app.setup --admin admin   # or omit the variable to be prompted
uvicorn app.main:app --port 8000
# gateway + frontend exactly as in the README
```

`app.setup` creates the schema, one administrator and the retention policy. It refuses to run if any user already
exists, so it can never overwrite an installation (use `--reset-password <username>` to change a password), and it
refuses the passwords published with earlier versions.

Step-by-step instructions for phones (permissions, Wi-Fi/HTTPS, GPS) and for importing towers are in
[PHONE_AND_TOWERS.md](PHONE_AND_TOWERS.md).

Then, as the administrator:
1. create accounts under **Settings & Admin → Users & roles**;
2. register sensors in **Live Monitor**;
3. load reference towers: **Live Monitor → OpenCelliD** (needs `CELLGUARD_OPENCELLID_KEY` in the engine
   environment) or **Settings & Admin → Import OpenCelliD CSV**;
4. optionally run **Reports → Full run** (accuracy suite) and **AI Anomaly Detection → Full retrain + evaluate**.
   The models are trained on the documented synthetic benchmark and are labelled that way.

Simulation tools (RF simulator, lab scenarios, localization scenarios, synthetic IQ) still work on a live install.
Their results are labelled SIMULATED. Localization scenarios use your SDR sensor positions when at least three are
registered, and otherwise a built-in fictitious layout.

## 2. Sensors and the agent

An administrator registers each device (**Live Monitor → Register sensor**) with an authorization reference. An SDR
also needs its surveyed latitude and longitude. A device token (`cgd_…`) is shown **once**; only its SHA-256 is
stored. Tokens can be rotated or a device disabled at any time.

The agent `tools/agent/cellguard_agent.py` needs only the Python standard library:

```bash
export CELLGUARD_DEVICE_TOKEN=cgd_…
# Android phone (Termux): pkg install python termux-api ; install the Termux:API app ; grant phone + location permissions
python cellguard_agent.py --server https://your-cellguard phone --interval 15
# RTL-SDR (receive-only): rtl_power must be installed
python cellguard_agent.py --server https://your-cellguard rtl-power -f 925M:960M:10k -i 10 -g 30
# replay a saved file (cells JSON or rtl_power CSV)
python cellguard_agent.py --server http://127.0.0.1:8080 replay samples/termux_cellinfo.json
```

The agent refuses to send its token over plain HTTP to a non-local server. Use HTTPS (the Docker TLS profile).
Ingestion goes to `POST /api/live/ingest/cells` and `POST /api/live/ingest/sweeps` on the gateway, with the
`X-Device-Token` header. The engine verifies the token. Termux:API field names differ between versions, so the
agent accepts the known aliases and turns Android's "unavailable" sentinels into null.

## 3. Detection rules

All rules raise **UNCLASSIFIED observations** for analyst review, never verdicts. Each is deduplicated per device and
cell (30 min) or per device and band (10 min).

| Rule | Condition | Severity / confidence |
|---|---|---|
| `unknown_cell` | serving cell absent from the reference list for its PLMN (only when such a list is loaded). Absence alone is never treated as malicious | **low** / low (v2.4; was medium) |
| `identity_conflict` | global cell ID matches the reference but PCI, ARFCN or TAC differ | medium / medium |
| `rat_downgrade` | registered on 2G within 10 min of a 4G/5G registration | medium / low |
| `rsrp_jump` | serving-cell RSRP deviates more than 4 robust σ **and** more than 15 dB from the device's own history (≥ 20 reports) | low / low |
| `combined` | ≥ 2 of the above on one cell, or unknown cell with RSRP > −75 dBm | high / medium |
| `cell_identity_change` *(v2.4)* | serving cell changes to a cell this device never used, same RAT, phone moved < 30 m within 120 s | low / low |
| `pci_conflict` *(v2.4)* | same PCI + ARFCN reported for a different cell identity within 2 km in 7 days | medium / low |
| `abnormal_rsrq` *(v2.4)* | RSRQ more than 4 robust σ and 6 dB from the cell's baseline (≥ 30 samples) while RSRP is normal | low / low |
| `location_signal_inconsistency` *(v2.4)* | the same cell received with RSRP > −100 dBm at places more than 15 km apart within 24 h | medium / low |
| `cell_flapping` *(v2.4)* | ≥ 6 serving-cell changes in 5 minutes | low / low |
| `suspicious_neighbour` *(v2.4)* | a neighbour PCI never seen on that channel by this device (≥ 50 neighbour reports of history) at > −70 dBm | low / low |
| `reporting_rate_anomaly` *(v2.4)* | more than 3 × the expected serving reports in 10 minutes | low / medium |
| `sensor_integrity` *(v2.4)* | sequence gaps (records created by the agent but never received) or a phone clock offset > 30 s | low / medium (gaps), high (clock) |
| `spectrum_rise` | 1 MHz sub-band power exceeds the sensor's baseline (median of ≤ 30 sweeps, ≥ 10 needed) by more than max(10 dB, 5·1.4826·MAD) | medium / medium |
| `source_localization` | ≥ 3 fixed SDRs see a rise in the same sub-band within ±90 s (≥ 6 dB) → RSS maximum-likelihood fit | medium / low–medium |

Since v2.4 every live alert has a structured **explanation** (Alert Center → *Why this alert?*): evidence references
(observation ids and the SHA-256 of the raw records), supporting measurements, the baseline used, rules triggered,
known limitations and verification steps. The confidence value is a **heuristic rule score**, not a probability.
Replayed recordings never feed these rules' history; their alerts are titled `[REPLAY]`. Rule catalogue:
`GET /api/field/rules`.

**Measurement notes**
* **Handset accuracy (3GPP TS 36.133 §9.1).** RSRP is accurate to ±6 dB and RSRQ to ±2.5 dB, so σ = 3 dB and
  1.25 dB are stored. SINR/RSSI accuracy is not specified for UEs and is stored without an uncertainty.
* **Cells first seen live.** These are placed at the observing device's position, labelled ESTIMATED with ±5 km
  precision, because the tower's real location is unknown.
* **Noise floor.** Taken as the 20th percentile of sweep bins: unbiased for averaged bins while less than 80 % of
  the band is occupied. In the test (σ = 0.3 dB noise) it lands within 0.15 dB of the theoretical P20. Occupancy
  counts bins more than 6 dB above the floor.
* **RSS localization.** Uses the same solver as the Source Localization module, with the transmit power profiled out
  (exponent n = 3, shadowing σ = 6 dB). Uncalibrated gain differences between sensors bias the result. With exactly 3
  sensors there are 0 degrees of freedom, so no consistency test is possible. In the automated test (4 sensors,
  known emitter, flat terrain) the error was 5 m against a 1.8 km 95 % ellipse; that is a code check, not field
  accuracy.

## 4. User-activity monitoring (admin)

Every request a signed-in user makes through the gateway is recorded in `activity_event`:

| Category | Recorded when |
|---|---|
| `page` | a dashboard page is opened (SPA beacon) |
| `view` | data are read (GET) |
| `analyze` | an analysis or simulation is run (POST to signal, spectrum, RF, crypto, security, anomaly, localization, lab or reports) |
| `download` | a response is sent as a file: file name, size and **SHA-256 of exactly the bytes sent** |
| `upload` | files are uploaded: names, sizes and SHA-256 |
| `modify` | changes in alerts, forensics, administration, sensors or imports |
| `login` / `logout` / `denied` | sign-in, sign-out, and refused (401/403/423) requests |

**What is and isn't stored**
* **Context.** Each event also records module, method, path, status, duration, IP and user agent.
* **Parameters.** Request parameters are stored after redaction: keys like password, token, key, secret, plaintext,
  ciphertext, message, nonce or signature become `[redacted]`, and other strings are cut to 120 characters.
* **Polls are skipped.** Dashboard auto-refreshes (`X-CG-Poll: 1`) are not logged; they only update `user_presence`
  (last seen, last page, sign-in and sign-out times). A user counts as *online* if seen within 120 s and not signed
  out.
* **Tamper evidence.** The log is hash-chained (`SHA-256(prev ‖ canonical(record))`). The gateway
  (`GET /api/admin/activity/verify`) and the engine (`app.core.activity.verify`) verify it identically. Sign-out
  revokes every token issued before it.

**Admin endpoints (admin role only)**
* `GET /api/admin/activity` — filters `username`, `role`, `category` (comma-separated), `module`, `since`,
  `until`, `q`, `limit`, `offset`;
* `GET /api/admin/activity/summary` — per-user presence, 24 h and total counts per category, recent downloads;
* `GET /api/admin/activity/export.csv` — same filters, at most 50 000 rows, with spreadsheet-formula neutralisation;
* `GET /api/admin/activity/verify`.

The **User Activity** page shows everything with 5 s refresh: accounts with online dots, per-category counts, a
timeline per user with tabs (Pages / Data viewed / Analyses / Downloads / Uploads / Changes / Sign-ins / Denied),
details, and CSV export.

**Privacy.** The sign-in screen tells every user that their activity is recorded and reviewable by
administrators. Keep the retention period (`activity_days` in the retention policy) proportionate. Monitoring
employees' use of a work system is generally permissible with notice, but confirm with counsel under the DPDP Act,
2023 (notice, purpose limitation, retention). See [LEGAL_AND_ETHICS.md](LEGAL_AND_ETHICS.md).

## 5. Verification

* `python -m pytest tests/test_live.py` (7 tests): device auth and rotation; ingestion, validation and every rule;
  the rtl_power parser and noise floor; rise detection and 4-sensor localization; OpenCelliD paging and errors
  (mocked); the agent's Termux mapping; and `app.setup`.
* `php artisan test --filter=ActivityTest` (6 tests): categories, redaction, download hashing, sign-out revocation,
  admin-only access, tamper and deletion detection, and device-token forwarding.
* `python -m scripts.live_check --admin-password …` (22 checks): runs against a running fresh install through the
  gateway, covering users, admin review, both chain verifiers, the agent → gateway → engine path and live alerts.

**Not tested here:** real handsets, real SDR hardware and the live OpenCelliD API (no network access to it from the
build environment). The formats follow the published tool outputs, and field behaviour must be confirmed on your
devices.
