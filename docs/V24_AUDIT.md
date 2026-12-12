# CELLGUARD v2.3.2 baseline audit (before the v2.4 upgrade)

Audit date: 2026-12-12. Code audited: commit `3e3dde9` (v2.3.2), the version pushed to GitHub before v2.4.

## Architecture (kept unchanged in v2.4)

| Component | Technology | Role |
|---|---|---|
| Engine | Python 3.13, FastAPI, SQLAlchemy, NumPy/SciPy/scikit-learn, `cryptography` | owns the schema; signal, spectrum, RF, crypto, ML, localization, live ingest and rules |
| Gateway | Laravel 12 (PHP 8.3) | public API on :8080: login (JWT), RBAC, users, audit, alerts workflow, forensics, user-activity log; forwards the rest to the engine with a shared gateway token |
| Frontend | React + TypeScript + Vite + Tailwind, Leaflet, Plotly | 18 dashboard pages served by the gateway |
| Storage | SQLite (default) or PostgreSQL + PostGIS | one database shared by engine and gateway; hash-chained audit and activity logs; write-once evidence files |
| Sensor agent | `tools/agent/cellguard_agent.py`, standard library | Termux phone, rtl_power SDR, replay |

## Test baseline (all run before any change)

| Suite | Result |
|---|---|
| `pytest` (engine) | 100 passed |
| `ruff check` | clean |
| `php artisan test` (gateway) | 31 passed, 254 assertions |
| `pint --test` | passed |
| `tsc --noEmit` + `vite build` | OK |
| `validate_accuracy` | 33/33 |
| Earlier end-to-end runs (v2.3.x) | `live_check` 22/22, `cross_verify` 21/21, Playwright 18/18 pages |

## Findings

| # | Area | Finding | Impact | v2.4 action |
|---|---|---|---|---|
| 1 | Schema | `init_db()` only ran `create_all`, which never adds columns to existing tables | any new column would be missing on upgraded installs | versioned, checksummed, additive migrations (`app/core/migrations.py`) |
| 2 | Agent | 5 fixed retries, then the batch was **dropped** | field data lost during Wi-Fi outages | persistent SQLite queue, delete only on acknowledgement, jittered backoff, storage limit that pauses instead of deleting |
| 3 | Agent | no sequence numbers or event ids | loss and duplication undetectable | per-device `seq`, deterministic `event_id` |
| 4 | Ingest | not idempotent: a retried batch was stored twice | duplicated observations, skewed statistics | unique `event_id`, duplicates acknowledged but not stored |
| 5 | Ingest | one bad record → HTTP 422 for the whole batch, nothing recorded | good records lost with the bad one; no trace of rejects | per-record validation; rejects stored with reason; agent isolates refused records |
| 6 | Provenance | no raw payload kept, no latency, location source or validation status | derived data could not be traced to what the device sent | `live_raw_record` (canonical JSON + SHA-256), provenance columns |
| 7 | Health | no heartbeat, diagnostics or clock check | silent sensor failures | heartbeat endpoint, diagnostics, clock offset |
| 8 | Rules | 5 rules, free-text explanations, no baselines | hard to review; no per-cell context | 8 new rules (13 live rules in total, covering all 10 required detection capabilities) + structured explanations, per-network/per-cell baselines, reviewed FP rates |
| 9 | Replay | replayed recordings stored like live data | could be mistaken for field measurements | `measurement_source=replay`, DERIVED status, `[REPLAY]` alert titles, excluded from baselines |
| 10 | Gateway | sensor ingest not rate-limited | a misbehaving device could flood the engine | per-token limit (default 120/min) with `Retry-After` |
| 11 | ML | no per-alert explanation API or reproducible report | explainability gap | explain endpoint, evaluation report with seed + dataset hash, score history |
| 12 | Agent | token file permissions not checked | token readable by other apps/users | agent refuses world-readable token files; queue file mode 600 |
| 13 | Docs | agent README claimed Python 3.9+ | wrong minimum | 3.11+ (uses `datetime.UTC`) |

## Partially implemented / limitations found (kept honest)

* RTL-SDR support worked but was never tested with real hardware here; it stays optional.
* OpenCelliD fetch is implemented but `opencellid.org` is unreachable from the build environment.
* The AI models are trained and evaluated on the synthetic benchmark only (labelled as such).
* Docker deployment files exist but Docker is not available in the build environment.

## Duplicate functionality avoided

* Device registration, token rotation and revocation already existed (`app/live/devices.py`) — reused.
* Forensic evidence acquisition, custody chain and Ed25519 signing already existed — field-session exports reuse
  the same key and evidence path.
* Alert creation (`app/services/alerts.py`) and dispositions already existed — explanations are added to the same
  alerts; FP tracking reads existing dispositions.
* The source-localization solver already existed — the map shows its results; nothing re-implemented.
