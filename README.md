# CELLGUARD

**Intelligent Cellular Network Security, Signal Intelligence & Digital Forensics Platform** (v2.4.0)

CELLGUARD is a research and education platform that brings together:

* cellular network mapping;
* 3GPP signal measurements;
* FFT/STFT spectrum analysis;
* RF propagation and polarization simulation;
* authenticated encryption;
* MITM detection;
* ML anomaly detection;
* **source localization (reverse signal tracing)** of an anomalous transmitter from three or more towers *(new in v2)*;
* **live, real-time monitoring** from your own receive-only sensors (phone cell info, RTL-SDR sweeps, OpenCelliD) *(new in v2.1)*;
* **user-activity monitoring**: the admin sees what every user opened, analysed, downloaded, uploaded and changed *(new in v2.1)*;
* **field testing with a real Android phone** *(new in v2.4)*: a store-and-forward agent that never drops data during outages, an idempotent ingest pipeline with provenance, 13 explainable live rules, network baselines, field-test sessions with a data-quality report and a signed, verifiable export;
* an attack/defense lab;
* digital-forensics evidence management;
* an alert and reporting center.

**v2 architecture:** a **Laravel 12 gateway** (PHP 8.3) is the public backend. It handles:

* identity and roles;
* users;
* the hash-chained audit log;
* the alert workflow;
* forensic cases, evidence and chain of custody.

It forwards scientific work to the private **Python engine** (FastAPI + NumPy/SciPy/scikit-learn). The engine keeps the validated accuracy. The React dashboard has 20 sections and talks only to the gateway.

> **Live installation only (v2.2).** `python -m app.setup` creates an empty database with only your administrator:
> no demo accounts, no demo towers, no demo cases. Everything you see afterwards comes from sensors you register,
> reference data you import, or analyses you run (see [docs/LIVE.md](docs/LIVE.md)). The simulators and validation
> benchmarks (RF, polarization, lab scenarios, localization study) still generate clearly labelled SIMULATED results
> on request; they are tools, not pre-loaded data.
>
> **Safety by construction.** CELLGUARD cannot transmit, jam, spoof, run a rogue base station, intercept traffic or
> handle real subscriber identifiers.
>
> Source localization estimates where a **transmitter** (a rogue base station, jammer or unauthorized emitter) is,
> with a stated uncertainty. It uses receive-only tower measurements. It does **not** identify or track a person or
> phone, and its output is not proof of who operated the device. See [docs/LEGAL_AND_ETHICS.md](docs/LEGAL_AND_ETHICS.md).

![Source localization](docs/screenshots/16-source-localization.png)

```
browser ──▶ nginx (SPA + /api) ──FastCGI──▶ Laravel gateway ──HTTP + X-Gateway-Token──▶ Python engine
                                                 │  auth · RBAC · audit · alerts · forensics     │  signal · spectrum · RF · crypto
                                                 │                                               │  ML · localization · lab · reports
                                                 └──────────────▶ PostgreSQL 16 + PostGIS ◀──────┘
```

## Measured accuracy (reproducible: `python -m scripts.validate_accuracy`)

| Area | Result |
|---|---|
| Automated tests | Python **96/96** (SQLite; 94/94 also on PostgreSQL in v2.2), Laravel **30/30**. On a fresh install with no demo data: gateway↔engine interoperability **21/21**, live-installation check **22/22**, Playwright E2E of all 18 sections through the gateway. |
| Scientific validation | **33/33 checks pass** against analytical and published references |
| **Source localization: solver** | Monte-Carlo RMSE **8.09 m** vs Cramér–Rao bound **8.15 m** (efficiency 0.99). The 95% ellipse contains the truth in **94.7%** of trials. |
| **Source localization: end-to-end from IQ** (3 towers, simulated) | Flat channel: median **8.5 m**, RMSE 11.1 m, 95% coverage 0.93. ITU Vehicular-A multipath: median **38.7 m**, RMSE 46 m, coverage 0.97. |
| TDOA delay estimation (GCC-PHAT) | Within 1.0–1.2× the CRLB down to −15 dB SNR. The threshold effect at −20 dB is documented. |
| FFT tone frequency / power | RMSE **0.029 Hz** (bin 468.75 Hz) / max error **0.005 dB** |
| Noise floor (Welch, χ²-corrected) | RMSE **≤ 0.032 dB** on 4 signal types. Bursty TDMA reads +1.17 dB, a documented limitation. |
| RSRP / RSSI / RSRQ / SINR estimators (AWGN) | RMSE **0.106 / 0.046 / 0.117 / 0.271 dB** |
| Anomaly detection (held-out **synthetic** test) | Rules OR LOF: precision **0.989**, recall **0.891**, F1 **0.937** (95% CI 0.907–0.962), FPR **0.43%** |

All numbers come from simulated data with known ground truth. Real-world accuracy must be measured on authorized
field data. For localization this especially depends on tower clock synchronization, multipath and geometry.
Full details are in [docs/TESTING_AND_ACCURACY.md](docs/TESTING_AND_ACCURACY.md).

## Quick start (local, no Docker)

> **New here?** Follow the step-by-step **[STARTUP_GUIDE.md](STARTUP_GUIDE.md)**
> ([PDF](docs/CELLGUARD_Startup_Guide.pdf)). It covers Windows, macOS and Linux, Docker, a first tour and
> troubleshooting. Every page and option is explained in [docs/DASHBOARD_GUIDE.md](docs/DASHBOARD_GUIDE.md). The full project report is [docs/CELLGUARD_Project_Report.pdf](docs/CELLGUARD_Project_Report.pdf).
> The explainer slides and video are in [docs/presentation/](docs/presentation/), and the whole project as one
> download is [releases/CELLGUARD_v2.4.0.zip](releases/CELLGUARD_v2.4.0.zip).
>
> **Field testing with a Samsung phone and Kali Linux:** [docs/ANDROID_FIELD_GUIDE.md](docs/ANDROID_FIELD_GUIDE.md).
> **Upgrading from v2.3.x:** back up, pull, `python -m app.setup --migrate` — see [docs/MIGRATIONS.md](docs/MIGRATIONS.md).

Requirements (or run `./scripts/install_linux.sh` on Kali/Debian/Ubuntu):
* Python 3.12+ (tested with 3.13); the phone agent needs Python 3.11+;
* PHP 8.2+ with pdo_sqlite (or pdo_pgsql), sodium and Argon2 support (tested with 8.3), plus Composer 2;
* Node.js 22 (or 20.19+).

```bash
# 1. Python engine (owns the database schema; creates data/keys/jwt_secret shared with the gateway)
cd backend
python -m venv .venv && . .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python -m app.setup --admin admin                     # first run only: empty database + ONE admin (prompts for a password ≥ 12 chars)
uvicorn app.main:app --port 8000

# 2. Laravel gateway (second terminal)
cd gateway
composer install
cp .env.example .env && php artisan key:generate
./serve.sh                                            # http://127.0.0.1:8080  (Windows: see gateway/README.md)

# 3. Frontend (third terminal)
cd frontend
npm ci
npm run dev                                           # http://localhost:5173 (proxies /api to the gateway on :8080)
#   or: npm run build  → the gateway then serves the app itself at http://127.0.0.1:8080
```

To make the engine accept calls only from the gateway, set the same random `CELLGUARD_GATEWAY_TOKEN` in both
processes' environments. Docker does this for you.

### Live mode in five steps

1. `python -m app.setup --admin admin` (fresh database: one administrator, nothing else).
2. Sign in, create your users (**Settings & Admin**).
3. **Live Monitor → Register sensor**: copy the one-time device token.
4. On the device: `python tools/agent/cellguard_agent.py --server https://… --token-file ~/.cellguard_token doctor`, then
   `… phone --interval 15` (Android/Termux) or `… rtl-power -f 925M:960M:10k` (RTL-SDR, optional). Data appear within
   seconds; captures are queued on the device until acknowledged; rules raise observations in the Alert Center.
5. **Field Validation → New session** to measure completeness, GPS/cell-API availability, gaps and latency, and to
   export a signed evidence package.
6. Optional: set `CELLGUARD_OPENCELLID_KEY` and fetch reference towers for your area (enables the unknown-cell rule).

The administrator reviews every user's pages, views, analyses, downloads (with SHA-256), uploads, changes and
sign-ins under **User Activity**.

### Accounts

There are no built-in accounts. `app.setup` creates the one administrator you name, with the password you choose;
the administrator then creates every other user (viewer, analyst, investigator, admin) under **Settings & Admin**.
Passwords are stored as Argon2id hashes that both PHP and Python verify. The passwords published with earlier
versions (`CellGuard!Admin2026`, `CellGuard!Demo2026`) are refused by `app.setup`.

Setup is complete only when it prints `CELLGUARD fresh install ready`; until then no account exists, and the sign-in
page says so. To set a new password for any account (it also unlocks it): `python -m app.setup --reset-password <username>`.

## Deployment (Docker, PostgreSQL + PostGIS, TLS 1.3)

```bash
cp .env.example .env              # set every secret (JWT ≥ 32 chars, gateway token, APP key)
docker compose up -d --build      # db + engine (internal only) + gateway (PHP-FPM) + edge nginx on 127.0.0.1:8080
docker compose exec engine python -m app.setup --admin admin   # first run only: one admin, prompts for the password
sh deploy/gen_dev_cert.sh         # self-signed cert for local testing only
docker compose --profile tls up -d              # nginx on https://localhost:8443, TLS 1.3 only
```

The database and the Python engine sit on an internal Docker network, and the engine rejects any API call without
the gateway token. In `CELLGUARD_ENV=prod` both services refuse to start without strong secrets, and the OpenAPI
explorer is disabled. Read [docs/SECURITY.md](docs/SECURITY.md) before any real deployment.

## Tests & verification

```bash
cd backend
python -m pytest -q                                   # 120 tests (engine)
CELLGUARD_TEST_DATABASE_URL=postgresql+psycopg://user@host/cellguard_test python -m pytest -q
python -m scripts.validate_accuracy --out ../docs/ACCURACY_RESULTS.json      # 33 scientific checks
python -m scripts.cross_verify --admin-password '…'                      # gateway↔engine interop (adds a temporary account)
python -m scripts.live_check --admin-password '…'     # fresh live install: users, admin review, sensors (22 checks)
python -m scripts.field_e2e --admin-password '…'      # agent process + fake Termux through a network outage (14 checks)
python -m scripts.export_gateway_fixtures             # regenerate the gateway's schema + cross-language vectors
python -m scripts.gen_docs                            # regenerate docs/API.md and docs/DATABASE.md from code
python scripts/verify_bundle.py case_bundle.zip       # independent check of an exported forensic bundle or field-session export
python -m app.setup --migration-status               # schema migrations applied / pending

cd ../gateway && php artisan test                     # 34 tests (gateway), incl. Python-generated vectors
cd ../frontend && npx tsc -p tsconfig.json && CELLGUARD_ADMIN_PASSWORD=… npm run test:e2e   # E2E against the gateway on :8080 with a built SPA
```

## The 20 dashboard sections

| # | Section | What it does |
|---|---|---|
| 1 | Overview | health of gateway and engine, sensors, freshness, alert breakdown, validation and model status |
| 2 | **Live Monitor** | registered sensors (online status, one-time tokens), delivery pipeline per sensor, live cell reports with provenance (live/REPLAY, location source, warnings, transitions), latest sweeps, noise-floor history, live alerts, OpenCelliD fetch |
| 2a | **Field Validation** *(v2.4)* | sensor health (success rate, duplicates, rejects, sequence gaps, latency, queue, clock, GPS/cell-API), field-test sessions, quality report, signed export, verification, send to case |
| 2b | **Network Baselines** *(v2.4)* | per network+RAT and per cell statistics from your own data, hour-of-day profile, review/freeze |
| 3 | Cellular Tower Map | Leaflet map of sites; RAT, band and status filters; field layers: phone positions + GPS accuracy, paths, RSRP heatmap, live-estimated cells, SDR sensors, localization ellipses, alert overlay |
| 4 | Cell Information | MCC/MNC, TAC/LAC, ECI→eNB+cell, NCI, PCI, EARFCN→frequency, provenance, neighbours |
| 5 | Signal Analytics | RSRP/RSRQ/SINR/RSSI time series with uncertainty, gaps for missing data, hour-of-day baseline; live serving-cell history with baseline band |
| 6 | Frequency Monitor | Welch PSD, STFT spectrogram, noise floor, emissions, occupancy, baseline deviation; synthetic or uploaded IQ |
| 7 | RF Simulator | link budget, 6 path-loss models with validity checks, interferers/SINR, multipath/fading, coverage |
| 8 | Polarization Analysis | Jones-vector PLF vs angle, circular/elliptical, XPD effects |
| 9 | Encryption Center | AES-256-GCM / ChaCha20-Poly1305, X25519 + HKDF + Ed25519 handshake (with MITM), replay window, signatures |
| 10 | MITM & Security Monitor | real TLS 1.3 loopback lab with defective certificates; DNS/ARP/route/auth detectors |
| 11 | AI Anomaly Detection | rules + IF/LOF/OCSVM/robust-z; held-out evaluation, CIs, confusion matrix, streaming test; model versions, reproducible report, score history, feature importance, reviewed FP rates |
| 12 | **Source Localization** | towers detect the anomalous emitter → GCC-PHAT TDOA + RSS + bearing → maximum-likelihood position, 95% ellipse, ambiguity warnings, accuracy study; alerts linked to forensics |
| 13 | Attack & Defense Lab | 12 isolated scenarios with expected-vs-observed detection timelines |
| 14 | Digital Forensics | cases, SHA-256 write-once evidence, custody chain, notes, PDF report, Ed25519-signed bundle |
| 15 | Alert Center | filter, triage, disposition (audited), attach to case, "Why this alert?" explanation |
| 16 | Reports | alerts PDF/CSV, accuracy & evaluation PDF, validation runs |
| 17 | Settings & Administration | users and roles, audit log with chain verification, settings, system info |
| 18 | **User Activity** (admin) | every user's pages, data views, analyses, downloads with SHA-256, uploads, changes, sign-ins and denials; presence, filters, chain verification, CSV export |

## Documentation

| Document | Content |
|---|---|
| [STARTUP_GUIDE.md](STARTUP_GUIDE.md) / [PDF](docs/CELLGUARD_Startup_Guide.pdf) | installation and first run, step by step, with troubleshooting |
| [docs/DASHBOARD_GUIDE.md](docs/DASHBOARD_GUIDE.md) / [PDF](docs/CELLGUARD_Dashboard_Guide.pdf) | every page, button, field and menu of the dashboard and what it does, with roles and workflows |
| [docs/CELLGUARD_Project_Report.pdf](docs/CELLGUARD_Project_Report.pdf) | everything below in one 60-page PDF |
| [docs/PROJECT_REPORT.md](docs/PROJECT_REPORT.md) | full project report: problem, objectives, scope, background, UI, limitations, future work, references |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | gateway + engine architecture, data flows, technology rationale, folder structure, phases |
| [docs/LIVE.md](docs/LIVE.md) | fresh live installation, sensors and agent, live detection rules, user-activity monitoring |
| [docs/ANDROID_FIELD_GUIDE.md](docs/ANDROID_FIELD_GUIDE.md) | Samsung phone + Kali laptop: install, permissions, doctor, collection, sessions, troubleshooting |
| [docs/FIELD_VALIDATION.md](docs/FIELD_VALIDATION.md) | data-quality metrics, field-test sessions, export and verification, recommended field protocol |
| [docs/MIGRATIONS.md](docs/MIGRATIONS.md) | schema migrations, upgrade from v2.3.x, rollback |
| [docs/V24_AUDIT.md](docs/V24_AUDIT.md) / [docs/V24_IMPLEMENTATION_REPORT.md](docs/V24_IMPLEMENTATION_REPORT.md) | v2.3.2 baseline audit; v2.4 implementation report, test results, acceptance criteria, limitations |
| [docs/PHONE_AND_TOWERS.md](docs/PHONE_AND_TOWERS.md) | connect a real Android phone (GPS + cell info), import towers from OpenCelliD, try it with the samples |
| [docs/GATEWAY.md](docs/GATEWAY.md) | Laravel gateway: responsibilities, route ownership, cross-language compatibility, operations |
| [docs/MODULES.md](docs/MODULES.md) | per-module science, algorithms, assumptions, validation, limitations (incl. source localization) |
| [docs/API.md](docs/API.md) | REST reference with minimum role per endpoint (generated from code) |
| [docs/DATABASE.md](docs/DATABASE.md) | schema and ER diagram (generated from code) |
| [docs/SECURITY.md](docs/SECURITY.md) | threat model, controls, RBAC, hardening checklist |
| [docs/TESTING_AND_ACCURACY.md](docs/TESTING_AND_ACCURACY.md) | methodology and all measured results |
| [docs/LEGAL_AND_ETHICS.md](docs/LEGAL_AND_ETHICS.md) | Indian legal framework and items needing professional review |
| [CHANGELOG.md](CHANGELOG.md) | what changed in each version |

## Licence & data

Code: provided for the project owner's research and education. Sample CSV data are fictitious (test MCC 001).
OpenCelliD data, if imported, are CC BY-SA 4.0 and must be attributed.
