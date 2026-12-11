# Changelog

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
