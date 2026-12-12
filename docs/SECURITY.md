# Security architecture

## 1. Assets & threat model

| Asset | Threats considered | Controls |
|---|---|---|
| Evidence files and custody history | silent modification, deletion, back-dating | SHA-256 at acquisition; write-once files (mode 0440, never overwritten); hash-chained custody log; PostgreSQL append-only triggers; re-verification raises a critical alert; Ed25519-signed export manifest |
| Audit log | covering tracks | hash-chained `audit_event` (each row stores the previous hash); verifier reports the first broken link; DB-level append-only on PostgreSQL |
| User accounts & sessions | credential stuffing, brute force, username enumeration, token theft | Argon2id (RFC 9106; m = 64 MiB, t = 4, p = 1, 16-byte salt, PHC format verified identically by PHP and Python; v1.0 scrypt hashes upgraded at next login); the gateway verifies unknown usernames against a dummy Argon2id hash to equalise timing; lockout after 5 failures for 15 min; per-IP login rate limit (10/min); short-lived JWT (60 min, HS256, secret ≥ 32 chars enforced in prod); token kept in `sessionStorage` (cleared when the tab closes) |
| Anomaly model files | swapped or poisoned pickle | joblib file SHA-256 recorded in `model_registry`; load refused on mismatch |
| Signing key | theft | file mode 0600 under `data/keys`, never logged or returned by the API; production should use an HSM/KMS |
| Crypto demo keys | key exposure | the API exposes only a key id (truncated SHA-256 fingerprint), never key bytes |
| Gateway ↔ engine trust | bypassing the gateway, spoofed client IP | engine on an internal network with no published port; shared `X-Gateway-Token` checked in constant time on every `/api/*` call except health (403 otherwise); `X-Gateway-Client-IP` trusted only after the token check; JWT and RBAC re-checked by the engine; only 3 response headers relayed to the browser |
| Hash chains with two writers | forked chain from concurrent appends | PHP and Python take the same PostgreSQL advisory lock before reading the chain head; byte-identical canonical JSON enforced by Python-generated vectors in the PHP suite; tested with 120 concurrent mixed writes |
| API | injection, mass assignment, oversized uploads, path traversal | Laravel validation and Pydantic schemas with ranges/patterns on every input (422 on violation); query builder / SQLAlchemy ORM (parameterised SQL); evidence filenames reduced to `[A-Za-z0-9._-]`; SPA file serving confined to the build directory; upload size limit (50 MB); generic 500 responses with a request id, no stack traces |
| Browser UI | XSS, clickjacking, sniffing | React escaping; CSP in `index.html` (`default-src 'self'`; images only from self/OSM tiles; `connect-src 'self'`); `X-Frame-Options: DENY`; `X-Content-Type-Options: nosniff`; `Referrer-Policy: no-referrer`; `Cache-Control: no-store` |
| Transport | eavesdropping, downgrade | nginx proxy with **TLS 1.3 only** (`ssl_protocols TLSv1.3`, verified to refuse TLS 1.2); HSTS; edge port bound to 127.0.0.1 in compose; database and engine on an `internal` Docker network |
| Data at rest | disk theft | deploy the PostgreSQL volume and `appdata` volume on encrypted storage (LUKS / cloud KMS-encrypted disks). CELLGUARD does not implement its own disk encryption: this is a deployment requirement, see §5 |

**Out of scope by design.** CELLGUARD contains no capability to transmit RF, jam, spoof, run a rogue base station,
intercept third-party traffic or handle real subscriber identifiers. The lab's "attacks" run only against in-process
toy services, 127.0.0.1 TLS and synthetic telemetry.

Source localization processes receive-only signal measurements to estimate the position of a **transmitter**. It has
no input for phone numbers, IMSI/IMEI or other subscriber identifiers, and it does not attribute a transmitter to a
person.

## 2. Role-based access control (least privilege, hierarchical)

| Role | Can do (cumulative) |
|---|---|
| `viewer` | read dashboards, map, signal and spectrum results, alerts, reports, evaluation; run *stateless* calculators (RF link budget, path loss, polarization, multipath, signal estimate, crypto demos, TLS-config check) that store nothing |
| `analyst` | + run source-localization scenarios, solves and accuracy studies; create spectrum captures (synthetic or uploaded recording), run security-lab detectors and the TLS handshake lab, lab scenarios, measurement scans, model retrain and evaluation, validation runs; triage and disposition alerts |
| `investigator` | + create cases, acquire and verify evidence, write notes, change case status, export reports and signed bundles |
| `admin` | + user management (create, disable, change role), audit-log viewing and chain verification, system settings, data import |

The per-endpoint minimum role is generated from the code in [API.md](API.md). Server-side checks are
authoritative and applied twice for forwarded routes: by the gateway (`role:` middleware or the authenticated
catch-all) and by the engine (`require_role`). The UI only hides controls for convenience. Tests assert 401 without a token and
403 for an insufficient role.

## 3. Audit

These actions write a hash-chained audit record (actor, UTC time, action, object, details):

* login success and failure;
* user and setting changes;
* imports;
* analyses that raise alerts;
* alert disposition;
* case creation and status change;
* evidence acquisition, verification and export;
* report generation;
* model training.

`GET /api/admin/audit` returns the log with a chain-verification result.

### 3.1 User-activity monitoring (v2.1)

Separately from the audit log, the gateway records **every signed-in request** in the hash-chained `activity_event`
table:
* **Categories:** page opened, data viewed, analysis run, download, upload, change, sign-in, sign-out and denied.
* **Downloads and uploads:** the SHA-256 of the file bytes.
* **Parameters:** stored with passwords, keys, tokens, plaintext, ciphertext, nonces and signatures redacted.
* **Polling:** dashboard polling is excluded.

Administrators review it in **User Activity** (`/api/admin/activity*`, admin role only): per-user timelines,
presence, chain verification and CSV export, with spreadsheet-formula injection neutralised. Sign-out revokes every
token issued before it (millisecond issue time).

Users are told at sign-in that activity is recorded. Set a proportionate `activity_days` retention. Details are in
[LIVE.md](LIVE.md).

### 3.2 Live sensors

* **Device tokens:** random `cgd_` + 256-bit tokens, shown once and stored as SHA-256. They are revocable (disable)
  and rotatable.
* **Scope:** a token can only post to `/api/live/ingest/*`, phones only cell records and SDRs only sweeps.
* **Validation:** batches are capped (500 records, 200 sweeps, 8 MiB). Every record is checked against 3GPP
  identifier ranges, physical value ranges and a time window (−7 d … +5 min). Invalid records are rejected and
  counted, never coerced.
* **Transport:** the agent refuses to send its token over plain HTTP to a non-local host.
* **v2.4 hardening:**
  * the gateway rate-limits ingest per device token (`CELLGUARD_INGEST_RATE_LIMIT_PER_MINUTE`, default 120;
    HTTP 429 with `Retry-After`); the agent backs off and keeps its queue, so throttling delays data but never loses it;
  * any record containing identity keys (IMSI, IMEI/IMEISV, MSISDN/phone number, ICCID/SIM serial, SUPI/SUCI, TMSI,
    GUTI, MEID/ESN, SMS, call-log or contact fields) is rejected and stored only in redacted form;
  * raw payloads are kept as canonical JSON with SHA-256 (separate from derived data) for forensic traceability;
  * the agent refuses a world-readable token file and keeps its queue in a mode-600 file;
  * sequence numbers and event ids make loss, replay and duplication visible (Field Validation, `sensor_integrity`);
  * map layers that show a test device's movement (GPS fixes, paths) are returned only to investigators and admins;
  * field-session exports are signed with the installation's Ed25519 forensic key and verifiable offline.

## 4. Configuration & secrets

* All secrets come from environment variables (`CELLGUARD_*`, see `.env.example`). `.env` is git-ignored and
  docker-ignored.
* With `CELLGUARD_ENV=prod`:
  * the engine refuses to start, and the gateway refuses to issue or accept tokens, if `CELLGUARD_JWT_SECRET` is
    missing or shorter than 32 characters;
  * Swagger/OpenAPI are disabled on both sides;
* Docker compose additionally requires `CELLGUARD_GATEWAY_TOKEN` and `GATEWAY_APP_KEY`.
* There are no default accounts or passwords. `python -m app.setup` creates one administrator with a password of at
  least 12 characters, refuses to run once any user exists, and refuses the passwords published with earlier
  versions. In dev mode a random JWT secret is created once in `backend/data/keys/jwt_secret` (mode 0600) and read
  by both processes.
* The engine and gateway containers run as an unprivileged user (uid 10001). PHP runs with `expose_php=Off` and
  `display_errors=Off`. Laravel returns FastAPI-style `{"detail": …}` errors without stack traces.

## 5. Hardening checklist before any real deployment

- [ ] Use strong, unique passwords for every account, and enforce MFA at the reverse proxy or IdP (OIDC) layer.
- [ ] Issue a real TLS certificate. Keep the TLS 1.3-only setting.
- [ ] Put the PostgreSQL and app-data volumes on encrypted storage, and back them up with integrity checks.
- [ ] Move the Ed25519 signing key to an HSM/KMS, and publish its fingerprint out-of-band.
- [ ] Discipline host time with NTP and record the time source in the SOP.
- [ ] Replace the in-process and file-cache rate limiters with a shared one (e.g. Redis) if more than one replica runs.
- [ ] Generate a long random `CELLGUARD_GATEWAY_TOKEN` and rotate it together with the JWT secret.
- [ ] Consider HttpOnly secure cookies plus CSRF tokens instead of bearer tokens in `sessionStorage`.
- [ ] Run dependency scanning (`pip-audit`, `npm audit`) and container scanning in CI.
- [ ] Complete the legal review in [LEGAL_AND_ETHICS.md](LEGAL_AND_ETHICS.md).
