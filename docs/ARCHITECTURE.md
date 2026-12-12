# System architecture

## 1. Overview

CELLGUARD v2 has four parts:
* a **Laravel 12 gateway** (PHP 8.3), the public backend;
* a **Python scientific engine** (FastAPI), private;
* a React single-page application;
* PostgreSQL/PostGIS (or SQLite for zero-configuration local runs), shared by both backends.

The engine is a modular monolith whose domain packages are independent and individually tested.

**v2.4 additions (same architecture):** `app/core/migrations.py` (versioned additive migrations run after
`create_all`); `app/live/pipeline.py` (validation, idempotency, raw-record preservation, batch and heartbeat
statistics); `app/live/explain.py` and `app/live/baselines.py` (structured alert explanations, per-network and
per-cell baselines); `app/live/sessions.py` and `app/api/field.py` (field sessions, quality reports, signed exports,
map layers). The phone agent gained a local SQLite store-and-forward queue. Live data flow:

```
phone (Termux:API) → agent queue (SQLite, seq + event_id) → gateway (device-token rate limit) → engine ingest
  → raw record (SHA-256) + validated observation (provenance) | rejected record (reason)
  → live rules (+ baselines) → alerts with explanation → Alert Center / Field Validation / signed export → forensics
``` See
[GATEWAY.md](GATEWAY.md) for the split of responsibilities and the cross-language contracts.

Three data environments are kept strictly apart and labelled everywhere:

1. **Authorized/public metadata imports**: ESTIMATED or VERIFIED_SOURCE, with licence or authority reference.
2. **Simulated digital twin**: test PLMN 001-01, fictitious sites, SIMULATED.
3. **Isolated security lab**: in-process toy services and 127.0.0.1 TLS.

```mermaid
flowchart LR
  subgraph Browser
    UI[React 19 + TypeScript SPA<br/>Tailwind · Leaflet · Plotly]
  end
  subgraph Edge
    NGX[nginx<br/>TLS 1.3 · static SPA · FastCGI]
  end
  subgraph GW[Laravel 12 gateway · PHP 8.3 · public]
    GAUTH[login · JWT · lockout · RBAC]
    GADM[users · audit chain]
    GALR[alert workflow]
    GFOR[cases · evidence · custody]
    GPX[engine client<br/>X-Gateway-Token]
  end
  subgraph ENG[Python engine · FastAPI · internal only]
    NET[network & identifiers]
    SIG[signal metrics]
    SPEC[spectrum DSP]
    RF[RF models]
    CRY[crypto lab]
    SEC[security monitor + TLS lab]
    DET[rules + ML detection]
    LOC[source localization<br/>GCC-PHAT · ML solver]
    LAB[attack/defense scenarios]
    REP[reports · signed bundles]
    VAL[validation suite]
  end
  DB[(PostgreSQL 16 + PostGIS 3<br/>or SQLite)]
  FS[(shared /data volume<br/>evidence · keys · reports · models)]
  UI -- HTTPS JSON / JWT --> NGX --> GW
  GPX -- HTTP, internal network --> ENG
  GW -- PDO --> DB
  ENG -- SQLAlchemy 2 --> DB
  GFOR --> FS
  REP --> FS
  LOOP[[loopback TLS lab<br/>127.0.0.1 only]]
  SEC --> LOOP
```

## 2. Technology choices & purpose

| Layer | Technology | Purpose |
|---|---|---|
| UI | React 19, TypeScript (strict), Vite 8 | Typed, component-based SPA with fast builds |
| Styling | Tailwind CSS 4 | Consistent, responsive dark analyst theme |
| Maps | Leaflet + react-leaflet 5 (OpenStreetMap tiles) | Tower markers, precision circles, coverage overlays |
| Charts | Plotly.js | Scientific plots: PSD, spectrogram heatmaps, log axes, CDFs, confusion matrices |
| Routing | react-router 7 | 16 dashboard sections |
| Gateway | Laravel 12 (PHP 8.3), firebase/php-jwt, libsodium, Argon2 | Public API: identity, RBAC, users, audit, alerts, forensic workflow; forwarding to the engine |
| Engine API | FastAPI + Pydantic 2 | Typed REST endpoints for the scientific modules, input validation, OpenAPI docs (non-prod) |
| ORM | SQLAlchemy 2 | Portable models for SQLite and PostgreSQL |
| Spatial DB | PostgreSQL 16 + PostGIS 3 | `geography` points, GiST index, `ST_DWithin` proximity queries; append-only triggers |
| Scientific | NumPy, SciPy, pandas | FFT/Welch/STFT, statistics, χ² quantiles, filtering, time series |
| ML | scikit-learn | Isolation Forest, LOF, One-Class SVM, scaling |
| Crypto | `cryptography` (OpenSSL), Python `ssl` | AEAD, X25519, HKDF, Ed25519, X.509, real TLS 1.3 |
| Auth | HS256 JWT (php-jwt / PyJWT), Argon2id (PHC) | Bearer tokens and password hashes, identical in PHP and Python |
| Reports | ReportLab + Matplotlib | PDF reports with charts |
| Tests | pytest, PHPUnit, Playwright | Unit, integration and validation tests; cross-language vectors; browser end-to-end |
| Delivery | Docker, docker-compose, nginx, PHP-FPM | Reproducible deployment; TLS 1.3 termination; engine on an internal network |

Mininet/Containerlab were considered for the MITM lab. They were replaced by in-process toy services and loopback TLS,
which give the same detection telemetry with zero risk of touching a real network and no root or kernel requirements.
This is a deliberate scope decision. A Containerlab topology could be added later as an optional lab backend.

## 3. How the components communicate

* **Browser ↔ gateway.** JSON over HTTPS.
  * `POST /api/auth/login` (Laravel) returns a JWT. The SPA stores it in `sessionStorage` and sends it as
    `Authorization: Bearer`.
  * Binary downloads (PDF, CSV, ZIP) send the same header via `fetch` and blob URLs.
  * In development, Vite proxies `/api` to the gateway on `127.0.0.1:8080`.
  * In production, nginx serves the static build and passes `/api/` to PHP-FPM.
* **Gateway ↔ engine.** HTTP on the internal network. The gateway verifies the JWT, then forwards the request path,
  query, body (JSON, raw or rebuilt multipart) and the caller's `Authorization` header. It adds
  `X-Gateway-Token`, `X-Gateway-Client-IP` and `X-Request-ID`. The engine rejects calls without the token (403),
  re-validates the JWT and applies its own RBAC.
* **Gateway ↔ DB and engine ↔ DB.** Same tables. The engine owns the schema (`init_db()` also applies
  `scripts/postgis_init.sql` on PostgreSQL). Hash-chained tables are appended under a shared PostgreSQL advisory
  lock.
* **Engine internals.** Plain Python calls. The domain packages (`signal`, `rf`, `crypto_lab`, `security_monitor`,
  `detection`, `localization`, `lab`, `forensics`) have no web dependencies and are tested directly.
* **Alerts.** Engine modules raise alerts through `services/alerts.create_alert`. The gateway uses
  `App\Support\Alerts::create`, which writes the identical schema (severity, category, explanation, telemetry,
  score, confidence, recommended action, data status, classification).

## 4. Data-flow diagrams

### 4.1 Level 0 (context)

```mermaid
flowchart LR
  A([Analyst / Investigator / Admin]) -- requests, uploads, dispositions --> C[CELLGUARD]
  C -- dashboards, alerts, reports, signed bundles --> A
  P[(Public/authorized datasets<br/>OpenCelliD CSV, receive-only IQ)] -- import with licence/authorization ref --> C
  C -- nothing transmitted · no external interception --> X[[Real networks]]
  style X stroke-dasharray: 5 5
```

### 4.2 Level 1: observation to report (traceability)

```mermaid
flowchart TD
  I[Ingest<br/>synthetic generator / import / IQ upload] -->|provenance, data_status, SHA-256| S[(Stored observation)]
  S --> AN[Analysis run<br/>algorithm version, params, input hash]
  AN --> D{Detector<br/>rules / ML / thresholds}
  D -->|indicator| AL[Alert<br/>UNCLASSIFIED_OBSERVATION]
  AL --> T[Analyst triage<br/>disposition + note, audited]
  T -->|attach| EV[Evidence item<br/>SHA-256, write-once, custody]
  EV --> CS[Case]
  CS --> R[Report PDF / signed ZIP bundle<br/>manifest + Ed25519 + SHA256SUMS]
```

### 4.3 Anomaly-detection pipeline

```mermaid
flowchart LR
  M[UE measurement reports 1 s] --> W[5-report window features<br/>digital-twin residuals]
  W --> R1[Rule layer<br/>R-ID-01…04, R-SEC-01, R-RF-01/02, R-CORR-01]
  W --> ML[ML layer · trained on normal only<br/>IF / LOF / OCSVM / robust-z]
  ML --> TH[threshold @ 1% validation FPR<br/>+ persistence 2]
  R1 --> OR((OR))
  TH --> OR
  OR --> AL[Alert with score, rules, evidence, action]
```

### 4.4 Source localization (reverse signal tracing)

```mermaid
flowchart LR
  IQ[Receive-only IQ at ≥3 tower monitors<br/>GPS-disciplined clocks] --> DETn[Energy detection z>6<br/>vs guard-band noise]
  DETn --> COH[Coherent detection<br/>GCC-PHAT vs strongest site]
  COH --> TD[TDOA + σ from CRLB<br/>+ multipath spread]
  IQ --> RSS[RSS dBm] 
  IQ --> AOA[bearing σ° optional]
  TD --> ML[Max-likelihood solver<br/>WGS-84 ENU · LM · multi-start]
  RSS --> ML
  AOA --> ML
  ML --> OUT[estimate + 95% ellipse<br/>χ² consistency · ambiguity]
  OUT --> AL[Alerts: FREQUENCY_ANOMALY +<br/>SOURCE_LOCALIZATION] --> CASE[Forensic case / hand-over]
```

### 4.5 Evidence lifecycle

```mermaid
sequenceDiagram
  participant I as Investigator
  participant API as Laravel gateway
  participant FS as Evidence store
  participant DB
  I->>API: upload / from-alert (case, source, method)
  API->>API: SHA-256(bytes)
  API->>FS: write file, chmod 0440 (never overwrite)
  API->>DB: EvidenceItem + CustodyEvent(acquired, prev_hash → event_hash)
  I->>API: verify
  API->>FS: re-hash
  API->>DB: CustodyEvent(verified or MISMATCH), critical alert if mismatch
  I->>API: export
  API->>API: forward to Python engine (ReportLab + Ed25519 key)
  API-->>I: ZIP: evidence + manifest.json + Ed25519 sig + public key + SHA256SUMS + report.pdf
```

## 5. Folder structure

```
cellguard/
├── backend/
│   ├── app/
│   │   ├── main.py              FastAPI app, middleware (security headers, request id, JSON logs), SPA serving
│   │   ├── setup.py             fresh install: schema + one administrator (no pre-loaded data)
│   │   ├── core/                config, db (init_db), security (Argon2id/JWT/RBAC/rate limit), audit, hashchain, time
│   │   ├── models/              SQLAlchemy models (18 tables)
│   │   ├── api/                 14 routers (auth, network, signal, spectrum, rf, crypto, security, anomaly,
│   │   │                        localization, lab, forensics, alerts, reports, admin)
│   │   ├── ingestion/           identifiers (3GPP), synthetic digital twin, OpenCelliD importer
│   │   ├── signal/              units, waveforms (ground truth), spectrum DSP, LTE metrics + RE-grid simulator
│   │   ├── rf/                  propagation, polarization, fading, link budget/coverage
│   │   ├── crypto_lab/          AEAD, X25519/HKDF/Ed25519 handshake, replay window
│   │   ├── security_monitor/    lab PKI, detectors, loopback TLS 1.3 lab
│   │   ├── detection/           telemetry generator, features, rules, ML, evaluation protocol
│   │   ├── localization/        geodesy (WGS-84/ENU), GCC-PHAT TDOA + CRLB, ML solver, IQ scenario simulator
│   │   ├── lab/                 12 attack/defense scenarios
│   │   ├── forensics/           evidence, signing, PDF/CSV/ZIP reports
│   │   └── services/            alerts, validation suite, model store
│   ├── scripts/                 validate_accuracy, verify_bundle, cross_verify, export_gateway_fixtures, gen_docs,
│   │                            postgis_init.sql
│   ├── tests/                   pytest suite (86 tests)
│   ├── requirements*.txt, pyproject.toml
├── gateway/                     Laravel 12 gateway (see GATEWAY.md §5)
│   ├── app/{Support, Services, Http/Middleware, Http/Controllers/Api}
│   ├── config/cellguard.php, routes/api.php, routes/web.php, bootstrap/app.php
│   ├── tests/{Unit, Feature, fixtures/(schema.sqlite.sql, vectors.json)}   PHPUnit (24 tests)
│   ├── serve.sh, composer.json, .env.example
├── frontend/
│   ├── src/{App.tsx, pages/ (16), components/ui.tsx, lib/ (api, auth, hooks)}
│   ├── e2e/ (Playwright spec + screenshot script), playwright.config.ts, vite.config.ts
├── deploy/                      nginx TLS 1.3 proxy, nginx edge (SPA + FastCGI), PHP-FPM settings, dev cert script
├── docs/                        this documentation, screenshots, ACCURACY_RESULTS.json
├── samples/                     OpenCelliD-format sample CSV (fictitious, test MCC 001)
├── Dockerfile, docker-compose.yml, .env.example
```

## 6. Development phases (spec §7) and where each is implemented

| Phase | Deliverable | Location | Tests |
|---|---|---|---|
| 1 Requirements & architecture | this document, [PROJECT_REPORT.md](PROJECT_REPORT.md) | `docs/` | — |
| 2 Dashboard & navigation | 16-section SPA, login, RBAC-aware UI | `frontend/src/App.tsx`, `pages/` | Playwright `pages.spec.ts` |
| 3 Tower mapping & metadata | digital twin, identifiers, importer, map and cell pages | `ingestion/`, `api/network.py`, `TowerMap.tsx`, `CellInfo.tsx` | `test_detection.py` (identifier/ARFCN tests), `test_api.py` (importer validation) |
| 4 Signal analytics & frequency | metrics + RE-grid simulator, Welch/STFT/noise/occupancy | `signal/`, `api/signal.py`, `api/spectrum.py` | `test_signal.py`, validation suite |
| 5 RF simulation & polarization | propagation, polarization, fading, link/coverage | `rf/`, `api/rf.py` | `test_rf.py` |
| 6 Encryption | AEAD, handshake, replay, signatures | `crypto_lab/`, `api/crypto.py` | `test_crypto.py` |
| 7 Security monitoring & MITM | PKI, TLS 1.3 lab, detectors | `security_monitor/`, `api/security.py` | `test_security_lab.py` |
| 8 AI anomaly detection | telemetry, features, rules, ML, evaluation | `detection/`, `api/anomaly.py` | `test_detection.py` |
| 8b Source localization (v2) | detection at ≥3 towers, GCC-PHAT TDOA, RSS, AoA, ML solver, ellipse | `localization/`, `api/localization.py`, `SourceLocalization.tsx` | `test_localization.py`, validation suite |
| 9 Attack/defense lab | 12 scenarios | `lab/`, `api/lab.py` | `test_security_lab.py` |
| 10 Forensics | cases, evidence, custody, signed export | `gateway/app/Http/Controllers/Api/ForensicsController.php` (workflow), `forensics/` (PDF, signed bundle) | `ForensicsTest.php`, `test_api.py` |
| 11 Testing, validation, docs, deployment | validation suite, scripts, Docker, docs | `services/validation.py`, `scripts/`, `deploy/` | all |
| 12 Laravel gateway (v2) | identity, RBAC, audit, alerts, forensics in PHP; engine forwarding | `gateway/` | PHPUnit (24), `cross_verify.py` (15 live checks) |
