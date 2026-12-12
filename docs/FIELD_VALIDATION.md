# Field validation guide (v2.4)

The **Field Validation** page measures how well your real sensor streams are being collected and delivered, and
packages a field test as verifiable evidence. It reports data quality; it does **not** claim that the measurements
are accurate (handset values are ±6 dB) or that any alert is correct.

## Two kinds of validation — never mix them

| | Software (simulated) validation | Field validation |
|---|---|---|
| Data | synthetic telemetry, fake Termux output, replayed recordings | live reports from your registered phone |
| Where | `pytest`, `scripts/field_e2e.py`, `scripts/validate_accuracy.py`, AI benchmark | Field Validation sessions |
| Proves | the pipeline does not lose, duplicate or corrupt data; detectors behave as specified on known inputs | how complete and timely *your* phone's data was in *your* area |
| Label | SIMULATED / "not a field validation" | "live device measurements" |

A session that contains any replayed record is labelled *contains replayed data — not a field validation*.

## Sensor health (top of the page, last 24 h)

Per sensor: last seen, records accepted, **ingest success rate** (accepted / (accepted + rejected)),
**duplicates** (re-sent records the server already had; acknowledged, stored once), **rejected** (kept with the
reason, see *Rejected records*), **sequence gaps** (numbers the agent created but the server never received — real
loss or records still queued on the phone), **latency p50/p95** (phone observation time → server receipt; includes
time in the offline queue), **data gaps** (silences longer than 3 × the collection interval), agent queue depth,
clock offset, cell-info and GPS availability from the last heartbeat, agent version.

Sensors on a pre-2.4 agent show "heartbeat never" and no sequence numbers; update the agent.

## Field-test sessions

A session is a named time window for one authorized device: name, device, declared mode (stationary/moving), test
area, authorization reference, expected interval, notes. Only one session per device can run at a time. A session can
also be started retrospectively (start time up to 31 days back) to cover data already collected.

### Quality report

| Section | Meaning |
|---|---|
| records | total / live / replayed, serving vs neighbour |
| collection | captures (distinct capture times), expected captures = duration / interval, **capture completeness**, **cellular-API availability** (captures with a serving cell), heartbeat cell-info success |
| gps | availability (serving reports with a position), counts per source (gps/network/none), robust accuracy (median, MAD), stale fixes (> 120 s old) |
| missing_pct_serving | % of serving reports without each field (RSRP, RSRQ, SINR, RSSI, PCI, ARFCN, TAC, cell ID…). A field missing 100 % of the time is usually not exposed by that phone |
| delivery | batches, accepted, duplicates, rejected, success rate, sequence gaps, latency, reject reasons |
| gaps | count, longest gap, list (threshold 3 × interval) |
| agent | heartbeats, max uptime, queue depth max/last, reported connectivity interruptions, last clock offset, battery, agent version |
| network | distinct serving cells, reports per RAT, transitions, robust RSRP |
| movement | reports split into stationary (< 0.5 m/s between GPS fixes with accuracy ≤ 50 m) and moving; robust RSRP/RSRQ, cell changes and distinct cells for each — compare the stationary MAD with the moving one |
| alerts | live alerts raised for this device in the window, per rule and per analyst disposition |
| limitations | what the numbers cannot tell you |

### Export and verification

**Export** produces a ZIP:

| File | Content |
|---|---|
| `raw.jsonl` | every record exactly as received (canonical JSON) with its SHA-256 — the original observation |
| `observations.jsonl`, `observations.csv` | the derived, validated observations with provenance and `raw_sha256` |
| `rejected.jsonl` | refused records with reasons |
| `alerts.jsonl` | live alerts with their structured explanations |
| `quality_report.json` | the report above |
| `manifest.json` | format, session, device, window, software and agent versions, analysis parameters, per-file SHA-256 and record counts |
| `manifest.sig.ed25519.hex`, `manifest_signing_public_key.pem` | Ed25519 signature of the manifest (the installation's forensic signing key) |
| `SHA256SUMS` | `sha256sum -c` compatible list |

**Verify export** in the dashboard, or offline without the server: `python backend/scripts/verify_bundle.py export.zip` (or `sha256sum -c SHA256SUMS` after unzipping), re-hashes every
file, checks counts and every raw record hash, and verifies the signature. Changing one byte fails verification
(tested). A valid signature proves the export is unchanged since this installation signed it; it does not prove the
measurements are true, and it is not by itself legal admissibility (see `docs/LEGAL_AND_ETHICS.md`).

**Send to case** (investigator) stores the export as write-once evidence in a forensic case, with SHA-256, custody
event "linked" and the session reference; the case page lists linked sessions.

## A recommended field protocol

1. `cellguard_agent.py doctor` on the phone — fix every FAIL.
2. **Stationary test, 30 min:** phone on a table near a window, charging. Expect completeness ≥ 95 %, low RSRP MAD
   (typically 1–3 dB), no cell changes. This is your phone's noise level.
3. **Moving test, 30–60 min:** walk or drive a known route. Expect more cell changes and larger spread; GPS accuracy
   should stay below ~20 m outdoors.
4. **Outage test:** during a session, switch the laptop's Wi-Fi off for 2–5 minutes. Afterwards: sequence gaps 0,
   duplicates possibly > 0, latency p95 ≈ the outage length, capture completeness unchanged. This shows the queue works
   on your hardware.
5. Export each session, verify it, and record phone model, Android version, Termux:API version and conditions in the
   notes.
6. Review any alerts with the *Why this alert?* panel and record a disposition; the AI page then shows the reviewed
   false-positive rate per rule.

Report the numbers as measured on your device and area. Do not generalise them to other phones or networks.
