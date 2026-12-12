# CELLGUARD v2.4.0 — final implementation report

v2.4.0 upgrades v2.3.2 in place. The architecture is the same as before: FastAPI engine, Laravel 12 gateway, React
dashboard, SQLite or PostgreSQL/PostGIS, the same RBAC, audit and forensics. Existing data is preserved through
additive migrations, and existing tests were kept unchanged (none deleted, skipped or weakened). The baseline
audit is in `docs/V24_AUDIT.md`.

## What was built, by requirement

| Req. | Delivered | Where | Evidence |
|---|---|---|---|
| 1 Audit | baseline report, test baseline, findings, duplicate-avoidance | `docs/V24_AUDIT.md` | — |
| 2 Android agent | persistent SQLite queue (store-and-forward), seq + event_id, full-jitter backoff, 429/`Retry-After`, 422 isolation into a local `refused` table, storage limit that pauses (never deletes), heartbeats with diagnostics, clock-offset check, RAT/cell transitions persisted across restarts, SIGTERM flush, `doctor` and `queue` commands, token-file permission check, provenance (location source, fix age, accuracy) | `tools/agent/cellguard_agent.py` | `test_v24_pipeline.py` (11 tests), `scripts/field_e2e.py` (real processes) |
| 3 Pipeline | schema v1 + v2, per-record validation, idempotency by event_id, rejected-record store, raw-record preservation with SHA-256, identity-key redaction/rejection, batch records with seq gaps and processing time, ingest latency, heartbeat endpoint, delivery statistics, data gaps | `app/live/pipeline.py`, `app/live/cells.py`, `app/api/live.py` | pipeline tests; e2e 14/14 |
| 4 Detection | 13 live rules (8 new): cell identity change, PCI conflict, abnormal RSRQ vs baseline, location–signal inconsistency, cell flapping, suspicious neighbour, reporting-rate anomaly, sensor integrity, plus unknown cell (LOW), identity conflict, RAT downgrade, RSRP jump, combined. Structured explanation for every alert: category, severity, heuristic score (not a probability), evidence refs (observation + raw-record SHA-256), supporting measurements, baseline used, rules triggered, limitations, verification steps | `app/live/cells.py`, `app/live/explain.py` | `test_v24_detection_field.py` |
| 5 Baselines | per network+RAT and per cell; robust stats (median/MAD/p05/p95), hour-of-day profile, geography, PCIs/TACs/ARFCNs, sample counts, confidence; define, recompute, freeze/review, delete; labelled DERIVED, *not operator-calibrated* | `app/live/baselines.py`, Network Baselines page | baseline test |
| 6 Geo-spatial | map layers: reference towers (clustered above 3,000), live-estimated cells with precision circles, phone positions, GPS fixes with accuracy circles, movement paths (investigator+ only), RSRP heatmap, SDR sensors, localization ellipses (live vs SIMULATED), alert overlay; legend per data status | `/api/field/map`, Tower Map | map tests |
| 7 Explainable AI | per-alert explanation API (rules, features, model version + SHA-256, calibration status *uncalibrated*, data-quality warnings, false-positive reasons), model versions, reproducible evaluation report (seed, dataset hash, P/R/F1/FPR/FNR, confusion matrix, protocol), score history, feature importance (of past alerts), reviewed FP rate per rule | `app/api/anomaly.py`, Alert Center "Why this alert?", AI page | reproducibility test, score-history test |
| 8 Field Validation | sensor health table; sessions (name, device, mode, area, authorization, interval, notes; retrospective start); quality report (completeness, cellular-API and GPS availability, missing %, duplicates, gaps, latency, uptime, queue, interruptions, stationary vs moving); export | `app/live/sessions.py`, `app/api/field.py`, Field Validation page | session test, e2e |
| 9 Forensics | raw records kept apart from derived ones; original device timestamps; JSONL + CSV export with signed manifest and SHA256SUMS; verification (also offline with `verify_bundle.py`); evidence↔session and evidence↔alert links with raw records | sessions, `ForensicsController::evidenceFromAlert` | tamper test; offline verifier test |
| 10 Security | ingest rate limit per token; identity keys rejected; token file and queue mode 600; revoked tokens refused; movement layers restricted to investigators/admins; new endpoints under existing RBAC; activity logging for new pages | gateway routes, agent, field API | `LiveV24Test.php`, map access test |
| 11 Frontend | Field Validation and Network Baselines pages; Live Monitor delivery pipeline + provenance column (live/REPLAY, location source, warnings, transition, seq); map layers; live cell history in Signal Analytics; AI explainability panels; Forensics linked sessions; empty states; no fabricated values | `frontend/src/pages` | Playwright 20/20 pages |
| 12 Tests | see below | | |
| 13 Docs | README, CHANGELOG, STARTUP_GUIDE, ANDROID_FIELD_GUIDE (Samsung + Kali), FIELD_VALIDATION, MIGRATIONS (upgrade + rollback), SECURITY, LIVE, API, DATABASE, agent README, install scripts | `docs/`, `scripts/install_linux.sh`, `tools/agent/install_termux.sh` | install script tested on a clean copy |

## New API endpoints

* Engine/gateway, live: `POST /api/live/ingest/heartbeat` (device token, rate-limited), `GET /api/live/pipeline`,
  `GET /api/live/rejected` (analyst).
* Field: `GET|POST /api/field/sessions`, `POST /api/field/sessions/{id}/stop`, `GET /api/field/sessions/{id}`,
  `GET /api/field/sessions/{id}/report`, `GET /api/field/sessions/{id}/export.zip` (investigator),
  `POST /api/field/verify-export` (analyst), `POST /api/field/sessions/{id}/to-case` (investigator),
  `GET|POST /api/field/baselines`, `POST /api/field/baselines/recompute`, `PATCH|DELETE /api/field/baselines/{id}`,
  `GET /api/field/map`, `GET /api/field/cell-history`, `GET /api/field/rules`, `GET /api/field/live-cells`.
* AI: `GET /api/anomaly/explain/{alert_id}`, `GET /api/anomaly/false-positives`,
  `GET /api/anomaly/evaluation-report/{model_id}`, `GET /api/anomaly/score-history`.

Full list: `docs/API.md`.

## Test results (v2.4.0)

| Suite | v2.3.2 | v2.4.0 |
|---|---|---|
| `pytest`, SQLite | 100 | **120 passed** (20 new) |
| `pytest`, PostgreSQL 16 + PostGIS | — | **120 passed** |
| `php artisan test` | 31 (254 assertions) | **34 passed (272 assertions)** |
| `ruff`, `pint`, `tsc`, `vite build` | clean | clean |
| `validate_accuracy` | 33/33 | **33/33** |
| `live_check` (fresh install, through the gateway) | 22/22 | **22/22** on SQLite and PostgreSQL |
| `cross_verify` (Laravel ↔ Python interoperability) | 21/21 | **21/21** on SQLite and PostgreSQL |
| `field_e2e` (new: real agent process, fake Termux, 25 s network outage) | — | **14/14** on SQLite and PostgreSQL |
| Playwright, all dashboard pages | 18/18 | **20/20** |
| Upgrade of a real v2.3.2 SQLite file | — | all rows kept; second run no-op |

`field_e2e` result in numbers: 17 captures (34 rows), 10 records queued while offline, every capture stored exactly
once, sequence numbers contiguous, 12 records arrived late (latency shows the queueing), agent exit 0 after SIGTERM
flush, export verified, one changed byte detected.

Bugs found and fixed during the upgrade: `validation_status` overflowed `VARCHAR(16)` on PostgreSQL (SQLite does not
enforce lengths); a first version of the location–signal rule fired on an existing test's data and was redesigned
(the test was not changed); the session report called fake-Termux data "genuine field measurements" — it now says
"live device measurements" with a note that the server cannot prove real hardware.

## Acceptance criteria

| # | Criterion | Status |
|---|---|---|
| 1 | v2.3.2 features keep working | met — all v2.3.2 tests and end-to-end checks pass unchanged |
| 2 | A Samsung phone can provide genuine modem observations | **implemented, not demonstrated here**: the agent reads only Termux:API output; no phone is reachable from the build environment. Your v2.3.2 phone (5G, 404-49) already delivered real reports through the same `termux-telephony-cellinfo` path |
| 3 | Agent recovers from connectivity failures without losing queued data | met — unit tests and the real-process outage test |
| 4 | Backend reliably ingests and validates | met — idempotency, per-record validation, rejects kept |
| 5 | Dashboard shows live observations with timestamps and provenance | met — Live Monitor provenance column, Field Validation |
| 6 | Explainable detections | met — structured explanation on every live alert, "Why this alert?" |
| 7 | Field sessions exportable and verifiable | met — signed export, server and offline verification, tamper detection |
| 8 | Reproducible ML metrics | met — same seed ⇒ identical metrics (test), report with dataset hash |
| 9 | Automated tests pass | met — see table |
| 10 | Installation and field-testing docs complete | met — `docs/ANDROID_FIELD_GUIDE.md`, `docs/FIELD_VALIDATION.md`, `docs/MIGRATIONS.md` |

## Known limitations (honest list)

* **No genuine field validation was possible in the build environment** (no phone, no SDR, no Docker, OpenCelliD
  blocked). All end-to-end tests use synthetic or fake-Termux data and are labelled as software validation. Run the
  protocol in `docs/FIELD_VALIDATION.md` on your Samsung phone to produce field results.
* What a phone reports depends on model, Android version, modem and operator; missing fields stay empty.
* Handset RSRP is ±6 dB absolute; positions of cells first seen live are estimates from your readings.
* Baselines need ≥ 30 samples before rules use them and describe only your own phones' history.
* Rule scores are heuristic and AI scores are ranking scores; neither is a probability of malicious activity.
  False-positive rates are based on analyst dispositions only, not on ground truth.
* "Asynchronous ingestion" here means async FastAPI endpoints with rule evaluation in the same request after the
  commit; there is no external message broker. Throughput is sized for a handful of sensors.
* The gateway rate limiter uses Laravel's cache; with several gateway instances use a shared cache (Redis).
* A valid export signature proves integrity since signing by this installation's key, not truth of the
  measurements or legal admissibility.
* Legal review is still required before any real deployment (`docs/LEGAL_AND_ETHICS.md`).
