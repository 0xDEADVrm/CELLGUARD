# Changelog

## 2.4.0 — 2026-12-12

Field-testing upgrade for real Android phones. Upgrades v2.3.2 in place: same architecture, same data (additive
migrations), all existing tests unchanged. Details: `docs/V24_IMPLEMENTATION_REPORT.md`; audit: `docs/V24_AUDIT.md`.

### Added
* **Schema migrations** (`app/core/migrations.py`): versioned, checksummed, additive, SQLite + PostgreSQL;
  `python -m app.setup --migrate` / `--migration-status`; run automatically at engine start.
* **Phone agent 2.4** (Python 3.11+): persistent store-and-forward queue (nothing is dropped during outages or
  restarts), per-device sequence numbers and event ids, exponential backoff with full jitter, `Retry-After` on 429,
  refused-record isolation, storage limit that pauses collection instead of deleting, heartbeats with diagnostics,
  clock-offset warning, RAT/cell transition tracking, graceful SIGTERM flush, `doctor` and `queue` commands,
  token-file permission check. Replays are labelled REPLAY.
* **Ingest pipeline**: schema v2 batches, idempotency (duplicates acknowledged, stored once), per-record validation
  with a rejected-record store, raw records preserved with SHA-256, identity keys rejected, provenance (measurement
  and location source, fix age, validation warnings, ingest latency), batch statistics, `POST /api/live/ingest/heartbeat`,
  `GET /api/live/pipeline`, `GET /api/live/rejected`.
* **8 new explainable live rules** (13 in total): cell identity change, PCI conflict, abnormal RSRQ against the cell
  baseline, location–signal inconsistency, cell flapping, suspicious neighbour, reporting-rate anomaly, sensor
  integrity. Every live alert carries a structured explanation (evidence with raw-record hashes, measurements,
  baseline, rules triggered, limitations, verification steps, heuristic score — not a probability).
* **Network baselines** per network+RAT and per cell from your own data (DERIVED, not operator-calibrated), with
  review/freeze. New page **Network Baselines**.
* **Field Validation** page: sensor health, field-test sessions, quality report, signed JSONL + CSV export with
  manifest, verification (also offline with `scripts/verify_bundle.py`), send to a forensic case.
* **Map layers**: phone positions and GPS accuracy, movement paths (investigator+), RSRP heatmap, live-estimated
  cells with precision, reference clusters, SDR sensors, localization ellipses, alert overlay, legend.
* **Explainable AI**: "Why this alert?" in the Alert Center, model versions, reproducible evaluation report,
  score history, feature importance of past alerts, analyst-reviewed false-positive rate per rule.
* Live serving-cell history with baseline band in Signal Analytics; delivery pipeline and provenance column in Live
  Monitor; linked field sessions in Digital Forensics.
* Gateway: per-device-token ingest rate limit (`CELLGUARD_INGEST_RATE_LIMIT_PER_MINUTE`, default 120).
* `scripts/field_e2e.py`: real agent process with fake Termux through a simulated network outage (14 checks).
* `scripts/install_linux.sh` (Kali/Debian/Ubuntu, fresh install or upgrade) and `tools/agent/install_termux.sh`.
* Docs: `docs/ANDROID_FIELD_GUIDE.md` (Samsung + Kali), `docs/FIELD_VALIDATION.md`, `docs/MIGRATIONS.md`
  (upgrade and rollback), `docs/V24_AUDIT.md`, `docs/V24_IMPLEMENTATION_REPORT.md`.

### Changed
* `unknown_cell` is LOW severity: absence from a reference list alone is never treated as malicious.
* Replayed recordings are stored as DERIVED with `measurement_source=replay`, excluded from baselines and live rules'
  history, and their alerts are titled `[REPLAY]`.
* Evidence created from a live alert now includes the raw records and observations behind it.

### Fixed
* A retried batch was stored twice; one invalid record made the whole batch fail; the agent dropped data after
  5 failed retries (all found in the audit).
* The agent README claimed Python 3.9+; the agent needs 3.11+.

### Verified
* `pytest` 120 passed on SQLite and on PostgreSQL 16 + PostGIS; gateway 34 passed (272 assertions);
  `validate_accuracy` 33/33; `live_check` 22/22, `cross_verify` 21/21 and `field_e2e` 14/14 on both databases;
  Playwright 20/20 pages; upgrade of a real v2.3.2 database keeps every row.
* Not verified here: a real Samsung phone, RTL-SDR hardware, Docker, live OpenCelliD.

## 2.3.2 — 2026-12-11

### Added
* **`docs/DASHBOARD_GUIDE.md`** (and PDF): every page, button, field and menu of the dashboard and what it does,
  with the role each action needs, how to read the results, and typical workflows.

Fixes found with the first real Android phone (5G NR on an Indian network).

### Fixed
* **Neighbour cells showed Cell ID `0`.** Many modems report 0 for a neighbour identity they did not decode.
  For neighbour cells without a network code, 0 is now stored as "unknown" (shown as "—"), both in the phone
  agent and in the engine.
* **"not in reference" was shown when no reference list exists for the phone's network.** The Match column now
  says *no reference list*, and Live Monitor names the networks that need reference towers. As before, no
  unknown-cell alert is raised without a reference list.
* **The "Reference cells" count included cells discovered by phones.** It now counts only imported or fetched
  reference cells, and "Cells seen live" ignores neighbours without an identity.
* **The OpenCelliD key in `backend/.env` was found only if the engine was started from `backend/`.** The engine
  now reads `backend/.env` by absolute path. When no key is loaded, Live Monitor says where to put it. The
  project-root `.env` stays Docker-only and is deliberately not read by a local engine.
* **Cell Information called every network a "3GPP test network code".** That note now appears only for the test
  codes (MCC 001/999). A 5G cell identity is no longer split as if the gNB ID were always 24 bits: the page
  explains that its length (22–32 bits) is set by the operator.
* The measurement note now cites 3GPP TS 38.133 for 5G NR next to TS 36.133 for LTE. It also explains that a
  phone that stays in one place can only place a tower at its own position.

## 2.3.1 — 2026-12-11

### Fixed
* **First-time setup could leave an install with no account.** A password shorter than 12 characters was
  rejected only after it had been typed twice, and setup then exited, so signing in later failed with
  *Invalid credentials*. Now:
  * setup checks the password straight away and asks again (3 tries);
  * it also refuses the formerly published default passwords when they are typed at the prompt;
  * it prints where to sign in when it finishes.
* **Sign-in on an install with no accounts** now explains how to create the administrator instead of showing
  *Invalid credentials* (HTTP 409).

### Added
* `python -m app.setup --reset-password <username>`: sets a new password for an account, unlocks it and
  re-enables it. The change is written to the audit log.

## 2.3.0 — 2026-12-11

### Added
* **`docs/PHONE_AND_TOWERS.md`:** step-by-step setup of a real Android phone and tower imports.
  * Phone setup covers Termux and Termux:API, permissions, reaching the server over Wi-Fi, HTTPS or a VPN, GPS,
    what appears where, and how accurate it is.
  * Tower imports cover an OpenCelliD API key, an OpenCelliD CSV file, or your own data.
* **Tower positions from phone sightings:** a cell known only from live reports is re-positioned from its 3rd
  located reading onwards. Its position becomes the signal-weighted centroid of those readings. The stated
  precision is computed from their spread and GPS accuracy (300 m–5 km), and the position stays ESTIMATED.
* **Agent:**
  * `phone --location gps` (the default) asks for a fresh GPS fix and falls back to the network position;
  * `phone --save` records every capture;
  * `replay` accepts recorded walks (JSON or JSON lines) and keeps their timing;
  * `--ca-file` trusts your own HTTPS certificate without switching verification off.
* **Samples (test network 001-01, not loaded automatically):**
  * `tools/agent/samples/phone_walk_gps.json`: an 8-minute walk with GPS;
  * `samples/reference_towers_test_plmn_001-01.csv`: a reference list.
* `tools/filter_opencellid.py` cuts an OpenCelliD country file (CSV or .gz) down to a box or radius.

### Changed
* OpenCelliD area fetch: the size limit is now computed in square metres. CELLGUARD caps each request at 4 km²;
  the old 0.05 square degrees was about 25 km × 25 km, not 5 km × 5 km as the code comment said.

### Tests
* Engine 96 passed (adds the GPS-walk placement test and the area-cap and country-filter test).


## 2.2.0 — 2026-12-11

### Removed
* **All demo content.** The demo seeder (`app/seed.py`), the demo accounts (`admin`/`analyst`/`investigator`/
  `viewer` with published passwords), the pre-loaded digital-twin towers, measurements, captures, cases and lab
  runs, the `CELLGUARD_DEMO_PASSWORD` setting and the DEMO DATA banner are gone. The only way to install is
  `python -m app.setup`, which creates an empty database and one administrator with a password you choose.
* `CELLGUARD_ADMIN_PASSWORD` is no longer read by the engine at start-up; it is only an optional input to
  `app.setup` (which otherwise prompts). `app.setup` refuses the passwords published with earlier versions.

### Changed
* The anomaly streaming endpoint is now `POST /api/anomaly/stream-test` (was `stream-demo`).
* `scripts/cross_verify.py` runs against any install: it needs `--admin-password` (or `CELLGUARD_ADMIN_PASSWORD`),
  creates a temporary investigator account and disables it again at the end.
* The automated test suite uses its own fixtures (`backend/tests/fixtures.py`) with test-only passwords.
* Documentation screenshots are taken from a live install.
* The Overview calls the generator "Synthetic generator (SIMULATED results produced on request)" instead of
  "digital twin".

### Fixed
* Generating a synthetic capture or uploading an IQ recording failed with HTTP 500 on a fresh install, because
  both relied on source records that only the demo seeder created. These records are now created on first use
  (`app/services/sources.py`), and a regression test covers this.

### Tests
* Engine 94 passed on SQLite and on PostgreSQL 16 + PostGIS. Gateway 30 passed.
* On a fresh `app.setup` install: `live_check` 22/22, `cross_verify` 21/21, Playwright 18/18 pages.


## 2.1.0 — 2026-12-11

### Added
* **Fresh live installation:** `python -m app.setup` creates the schema and one administrator, with no demo
  accounts and no simulated data. It refuses to touch an existing installation or the published demo password.
* **Live Monitor** (dashboard section 2, `/api/live/*`): real-time, receive-only intake from registered sensors.
  * Device registry with one-time `cgd_` tokens (stored as SHA-256), rotation and disable.
  * Phones (Termux:API) post their own modem cell info and location. Matched serving cells add VERIFIED_SOURCE
    measurements with the TS 36.133 σ. Cells first seen live are stored as ESTIMATED at the device position.
  * SDR sensors post `rtl_power` sweeps: P20 noise floor, occupancy, peaks and 1 MHz band power.
  * Indicator rules (UNCLASSIFIED observations): unknown cell, identity conflict, 4G/5G→2G downgrade, RSRP jump,
    combined rogue-cell pattern, spectrum rise.
  * Automatic RSS localization of a transmitter when ≥ 3 fixed SDR sensors see the same rise (ESTIMATED, with a
    95 % ellipse).
  * OpenCelliD `getInArea` fetch with your key, reusing the validated importer (ESTIMATED, CC BY-SA attribution).
* **Sensor agent** `tools/agent/cellguard_agent.py` (stdlib only): `phone`, `rtl-power` and `replay` modes,
  retry with backoff, and refusal to send tokens over plain HTTP to remote hosts.
* **User Activity** (admin, dashboard section 18, `/api/admin/activity*`): the gateway records every signed-in
  request.
  * **Categories:** page opened, data viewed, analysis, download (SHA-256 of the bytes sent), upload, change,
    sign-in, sign-out and denied.
  * **Redaction:** secrets are redacted and polling is excluded.
  * **Integrity:** the log is hash-chained and verified identically by PHP and Python. The page shows presence
    (online now), per-user timelines and filters, and offers CSV export.
* **Sign-out** (`POST /api/auth/logout`) revokes every token issued before it.
* `scripts/live_check.py`: 22 end-to-end checks of a fresh live installation through the gateway.
  `scripts/cross_verify.py` now also verifies the activity chain (18 checks).
* Documentation: `docs/LIVE.md`, plus updates to the README, STARTUP_GUIDE, SECURITY and LEGAL_AND_ETHICS.

### Changed
* An empty database is a normal state.
  * `/api/anomaly/latest-evaluation` and `/api/reports/validation` return `{"available": false}` instead of 404,
    and every page renders on an empty database (checked with Playwright).
* Localization scenarios no longer need the demo towers. They use the digital-twin sites, otherwise the positions
  of registered SDR sensors, otherwise a built-in fictitious layout (always SIMULATED).
* The sign-in notice states that activity is recorded. The username field is no longer pre-filled.
* Overview environments and labels are derived from the data actually present.

### Tests
* Engine: 93 (7 new in `tests/test_live.py`).
* Gateway: 30 (6 new in `ActivityTest`).
* Accuracy suite unchanged at 33/33.
* Playwright: 18 pages on both a demo and a fresh live install.
* `cross_verify` 18/18 (demo), `live_check` 22/22 (live).
* **Not tested here:** real handsets, SDR hardware, and the live OpenCelliD API.

## 2.0.0 — 2026-12-11

### Added
* **Laravel 12 API gateway** (`gateway/`, PHP 8.3). It is the public backend and implements these natively:
  * login with Argon2id, lockout and rate limiting, issuing HS256 JWTs;
  * RBAC;
  * user administration;
  * the hash-chained audit log, with its verifier;
  * the alert workflow and dispositions;
  * forensic cases, notes, write-once evidence acquisition, SHA-256 verification and chain of custody.

  It forwards all scientific endpoints to the Python engine with the caller's JWT, a shared `X-Gateway-Token` and
  the client IP. It also serves the React build.
* **Source Localization (reverse signal tracing)**, `/api/localization/*` and dashboard section 11. When three or more
  tower monitors detect an anomalous emitter:
  * energy and coherent detection;
  * GCC-PHAT TDOA with sub-sample refinement, RSS and optional bearings;
  * a maximum-likelihood (Levenberg–Marquardt) position solved on the exact WGS-84 geometry;
  * a 95% uncertainty ellipse and CEP50/DRMS;
  * a χ² consistency test and ambiguity detection;
  * alerts linked to forensics.

  Validated against the Cramér–Rao bound. Locates transmitters only, never people.
* `scripts/cross_verify.py`: a live interoperability check of the gateway and engine. It proves that chains written by
  PHP and Python together verify in both, and that bundles of PHP-acquired evidence verify.
* `scripts/export_gateway_fixtures.py`: generates the schema and cross-language test vectors for the PHP suite.
* Docker topology: `edge` (nginx) → `gateway` (PHP-FPM) → `engine` (internal) → `db` (internal), with a shared
  `/data` volume.
* 4 new validation checks (33 total): geodesy, GCC-PHAT vs CRLB, solver efficiency and ellipse coverage.

### Changed
* Password hashing: scrypt → **Argon2id (PHC format)**, shared by PHP and Python. Old hashes upgrade at the next login.
* The dev JWT secret is persisted in `backend/data/keys/jwt_secret` (0600) and shared with the gateway. It is no
  longer regenerated on each restart.
* Audit and custody appends take a PostgreSQL advisory lock, shared with the gateway. This makes concurrent writers
  safe: 120 concurrent mixed PHP/Python writes leave a valid chain.
* The Vite dev proxy and Playwright now target the gateway (:8080).

### Fixed
* `scripts/verify_bundle.py` rejected valid signatures when the manifest contained non-ASCII text, such as "—" in an
  alert title. The signer used ASCII-escaped canonical JSON but the verifier did not. Found by the interop check;
  covered by a regression test.
* `PUT /api/admin/settings/{key}`: two concurrent first writes of the same key could fail with a duplicate-key
  error. It now retries as an update.
