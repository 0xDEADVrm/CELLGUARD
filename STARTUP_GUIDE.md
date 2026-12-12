# CELLGUARD v2.4.0 — Startup Guide

This guide takes you from a fresh computer to a running CELLGUARD dashboard, step by step. You can set it up in two
ways:

| Option | Best for | Time |
|---|---|---|
| **A. Local (no Docker)** | development, learning, a single machine | ~15 min |
| **B. Docker** | a shared or server installation with PostgreSQL + PostGIS | ~10 min after Docker is installed |

CELLGUARD runs as three programs. In option A you start each one in its own terminal window:

```
Browser ──▶ React dashboard (:5173) ──▶ Laravel gateway (:8080) ──▶ Python engine (:8000)
                                              └────────── same database ──────────┘
```

> **No demo data.** CELLGUARD starts completely empty: one administrator that you create, no pre-loaded accounts,
> towers, measurements or cases. Information arrives from the sensors you register (section 2.7), the reference
> towers you import, and the analyses you run. Nothing is ever transmitted or intercepted. Do not use real
> subscriber data without the authorizations in `docs/LEGAL_AND_ETHICS.md`.

---

## 1. Get the code

```bash
git clone https://github.com/0xDEADVrm/cellguard.git
cd cellguard
```

Without Git: on the GitHub repository page click **Code → Download ZIP**, unzip it and open the `cellguard`
folder (it may be named `cellguard-main`).

> **On Kali, Debian or Ubuntu** you can let `./scripts/install_linux.sh` install every dependency and build the
> dashboard (it asks before using `apt`), then continue at §2.2 with `python -m app.setup`.
>
> **Already running v2.3.x?** Do not run `app.setup` again. Stop both services, back up `backend/data/`, run
> `git pull`, then `./scripts/install_linux.sh` (or reinstall dependencies by hand and run
> `python -m app.setup --migrate` in `backend/`). Your users, sensors, observations, alerts and cases are kept.
> Details and rollback: [docs/MIGRATIONS.md](docs/MIGRATIONS.md).

---

## 2. Option A: local installation

### 2.1 Install the prerequisites (once)

| Tool | Version | Check with |
|---|---|---|
| Python | 3.12 or newer (tested 3.13) | `python --version` (Windows) / `python3 --version` |
| PHP | 8.2 or newer (tested 8.3) | `php --version` |
| Composer | 2.x | `composer --version` |
| Node.js | 22 (or 20.19+) | `node --version` |
| Git | any | `git --version` |

**Windows 10/11**
1. Python: download from python.org. Tick **"Add python.exe to PATH"** during setup.
2. PHP: download the *VS16 x64 Thread Safe* zip from windows.php.net and unzip it to `C:\php`. Add `C:\php` to
   PATH. Copy `php.ini-development` to `php.ini`, then remove the leading `;` from these lines:
   `extension=pdo_sqlite`, `extension=sqlite3`, `extension=mbstring`, `extension=openssl`, `extension=fileinfo`,
   `extension=curl`.
3. Composer: run the *Composer-Setup.exe* installer from getcomposer.org.
4. Node.js: install the LTS version from nodejs.org.

**macOS** (with Homebrew)
```bash
brew install python@3.13 php composer node@22
```

**Ubuntu / Debian**
```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip php8.3-cli php8.3-sqlite3 php8.3-mbstring \
                    php8.3-xml php8.3-curl php8.3-pgsql unzip git
curl -sS https://getcomposer.org/installer | php && sudo mv composer.phar /usr/local/bin/composer
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash - && sudo apt install -y nodejs
```

**Check that PHP supports Argon2 password hashing.** CELLGUARD needs it.
```bash
php -r "echo defined('PASSWORD_ARGON2ID') ? 'argon2 OK' : 'argon2 MISSING';"
```
The official Windows builds, Homebrew and Ubuntu packages all include it.

### 2.2 Terminal 1: Python engine (start this first)

The engine creates the database and the shared secret that the gateway needs.

**Linux / macOS**
```bash
cd backend
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.txt
python -m app.setup --admin admin # first run only: creates the empty database + your administrator
                                  # (asks for a new password, min 12 characters, twice)
uvicorn app.main:app --port 8000
```

> **Check that setup finished.** The password must be **at least 12 characters** (letters, digits and symbols are
> all fine; the typing is hidden). Setup is done only when it prints
> `CELLGUARD fresh install ready: administrator 'admin' created`. If you see anything else, no account was created
> and signing in will fail: run the command again. Forgot the password later? Run
> `python -m app.setup --reset-password admin`.

**Windows (PowerShell)**
```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1        # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r requirements-dev.txt
python -m app.setup --admin admin
uvicorn app.main:app --port 8000
```

Leave it running. You should see `Uvicorn running on http://127.0.0.1:8000`.

### 2.3 Terminal 2: Laravel gateway

**Linux / macOS**
```bash
cd gateway
composer install
cp .env.example .env
php artisan key:generate
./serve.sh                        # → http://127.0.0.1:8080
```

**Windows (PowerShell)**
```powershell
cd gateway
composer install
copy .env.example .env
php artisan key:generate
cd public
php -d upload_max_filesize=50M -d post_max_size=55M -S 127.0.0.1:8080 ..\vendor\laravel\framework\src\Illuminate\Foundation\resources\server.php
```

Check it: open http://127.0.0.1:8080/api/health. It should show `"status":"ok"` and `"engine":{"status":"ok", …}`.

### 2.4 Terminal 3: React dashboard

```bash
cd frontend
npm ci
npm run dev                       # → http://localhost:5173
```

Open **http://localhost:5173** in your browser.

You can also skip the dev server: run `npm run build` once, and the gateway serves the dashboard itself at
http://127.0.0.1:8080.

### 2.5 Log in and create your team

Sign in with the administrator name and password you chose in step 2.2. There are no other built-in accounts.
Under **Settings & Admin → Users & roles**, create one account per person:

| Role | Can do |
|---|---|
| `viewer` | read-only |
| `analyst` | + run analyses and scenarios, triage alerts |
| `investigator` | + forensic cases, evidence, exports |
| `admin` | everything, incl. users, sensors, audit log, User Activity, settings |

### 2.6 (Optional) Allow only the gateway to call the engine

Pick a long random value and set it in **both** terminals before starting them:

```bash
export CELLGUARD_GATEWAY_TOKEN=put-a-long-random-value-here      # PowerShell: $env:CELLGUARD_GATEWAY_TOKEN="..."
```

The engine then answers 403 to anything that does not come through the gateway. Docker sets this up
automatically.

### 2.7 Connect live sensors

1. **Live Monitor → Register sensor:** give it a name, kind (`phone` or `sdr`) and authorization reference
   (an SDR also needs its surveyed latitude and longitude). Copy the **device token**: it is shown only once.
2. **On the sensor:** copy `tools/agent/cellguard_agent.py` there and run it:
   * **Android phone:** install Termux and the Termux:API app (both from F-Droid), run
     `pkg install python termux-api`, give Termux:API the **precise location** and **phone** permissions, store
     the token with `echo 'cgd_…' > ~/.cellguard_token && chmod 600 ~/.cellguard_token`, check everything with
     `python cellguard_agent.py --server https://your-server --token-file ~/.cellguard_token doctor`, then start
     `python cellguard_agent.py --server https://your-server --token-file ~/.cellguard_token phone --interval 15`.
     Every capture is kept in a queue on the phone until the server confirms it, so Wi-Fi drops lose nothing.
     The full Samsung + Kali walkthrough (permissions, battery settings, firewall, Wi-Fi access) is in
     [docs/ANDROID_FIELD_GUIDE.md](docs/ANDROID_FIELD_GUIDE.md).
   * **PC with an RTL-SDR** (optional; not needed for phone-only field tests): install `rtl-sdr`, then run
     `python cellguard_agent.py --server https://your-server rtl-power -f 925M:960M:10k -i 10 -g 30`.

   Within seconds the sensor shows as online in **Live Monitor**.
3. **Load reference towers** (recommended; the unknown-cell rule needs them), either:
   * put your OpenCelliD key in `CELLGUARD_OPENCELLID_KEY` (engine environment), restart the engine, and use
     **Live Monitor → Fetch area** (up to 4 km² per request); or
   * cut a country CSV from opencellid.org down to your area with `python tools/filter_opencellid.py …` and import
     it under **Settings & Admin → Data sources → Import OpenCelliD CSV**.

   To try everything without a phone, import `samples/reference_towers_test_plmn_001-01.csv` and replay
   `tools/agent/samples/phone_walk_gps.json` (test network 001-01; see `samples/README.md`). The towers then
   appear on the Cellular Tower Map.
4. **Field Validation:** start a session for the phone, collect, stop it, read the data-quality report and export a
   signed evidence package. See [docs/FIELD_VALIDATION.md](docs/FIELD_VALIDATION.md).
5. **User Activity (admin):** see what each user opened, analysed and downloaded.

Details, rules and limits are in [docs/LIVE.md](docs/LIVE.md); phones and tower imports step by step in
[docs/PHONE_AND_TOWERS.md](docs/PHONE_AND_TOWERS.md).

---

## 3. First tour (5 minutes)

Every page, button and field is explained in [docs/DASHBOARD_GUIDE.md](docs/DASHBOARD_GUIDE.md) ([PDF](docs/CELLGUARD_Dashboard_Guide.pdf)).

1. **Overview:** health of the gateway and engine, live sensors online, alert counts. On a new install most counts
   are 0 until sensors report.
2. **Live Monitor:** your sensors, their latest cell observations and spectrum sweeps, refreshed every few seconds.
   **Cellular Tower Map** then shows every tower your phones have seen or you have imported. Click a marker for its
   identifiers and data source.
3. **Source Localization (reverse signal tracing):**
   1. Choose *Rogue base station*. Optionally click the map to place the emitter.
   2. Press **Detect → trace source**. The towers detect the signal, and the map shows the hyperbolas, bearings
      and the red 95% uncertainty ellipse.
   3. Press **reveal** (simulated runs only) to see the true position and the error in metres.
   4. Press **Accuracy study** to run 30 trials and see the error distribution.
4. **Digital Forensics:** create a case (as an `admin` or `investigator`).
5. **Alert Center:** the localization run created a detection alert and a localization alert. Open one, set a
   disposition, and attach it to your case as evidence.
6. **Digital Forensics** again:
   1. Open the case and press **Verify** on the evidence: the SHA-256 hash matches and the custody chain is valid.
   2. Press **Export signed bundle** and check the ZIP with:
      `python backend/scripts/verify_bundle.py <bundle.zip>`
7. **Reports:** download the accuracy & evaluation PDF.
8. **User Activity** (admin): your own steps above appear here with the time and the SHA-256 of each download. Sign
   in as one of your analysts in another browser and watch the analyst's dot turn green and their history grow.

---

## 4. Option B: Docker (PostgreSQL + PostGIS + TLS)

Requires Docker Engine 24+ with Compose v2 (Docker Desktop on Windows/macOS).

1. **Create the settings file.**
   ```bash
   cp .env.example .env
   ```
2. **Replace every `change-me` value in `.env`.** Generate the random values with:
   ```bash
   python3 -c "import secrets;print(secrets.token_urlsafe(48))"                        # CELLGUARD_JWT_SECRET
   python3 -c "import secrets;print(secrets.token_urlsafe(32))"                        # CELLGUARD_GATEWAY_TOKEN
   python3 -c "import base64,os;print('base64:'+base64.b64encode(os.urandom(32)).decode())"   # GATEWAY_APP_KEY
   ```
3. **Start the stack.**
   ```bash
   docker compose up -d --build                    # db, engine, gateway, edge → http://127.0.0.1:8080
   docker compose exec engine python -m app.setup --admin admin   # first run only: asks for the admin password
   ```
4. **(Optional) HTTPS with TLS 1.3 only**, on https://localhost:8443:
   ```bash
   sh deploy/gen_dev_cert.sh                       # self-signed certificate, for testing only
   docker compose --profile tls up -d
   ```

Useful commands:

```bash
docker compose ps                     # status
docker compose logs -f gateway engine # logs
docker compose down                   # stop (data kept in volumes)
docker compose down -v                # stop AND delete all data
```

> Docker was not available in the environment where v2.0 was built, so the Compose stack itself was not run
> there. The same production path (nginx → PHP-FPM → engine on PostgreSQL in prod mode) was tested without Docker.
> After the first `up`, run the interop check in §5 once.

---

## 5. Check that everything works

```bash
# Python engine tests (120)
cd backend && python -m pytest -q

# Scientific accuracy suite (33 checks, ~40 s)
python -m scripts.validate_accuracy

# Laravel gateway tests (34)
cd ../gateway && php artisan test

# Live gateway ↔ engine check (engine and gateway must be running; adds one temporary account, then disables it)
cd ../backend && python -m scripts.cross_verify --admin-password 'your-admin-password'

# Check of a FRESH LIVE install (22 checks; creates three test users and five test sensors!)
python -m scripts.live_check --admin-password 'your-admin-password'

# Field pipeline with a real agent process, fake Termux and a 25 s network outage (14 checks, ~2 min)
python -m scripts.field_e2e --admin-password 'your-admin-password'
```

Expected: `120 passed`, `33/33 checks passed`, `34 passed`, `21/21 interoperability checks passed`,
`22/22 live-installation checks passed`, `14/14 field-pipeline checks passed`. Run `live_check` and `field_e2e` only
on a throw-away live install, because they add test accounts, sensors and data. They use synthetic data: they
validate the software, not your phone (for that, see `docs/FIELD_VALIDATION.md`). Running the three checks back to
back can hit the login limit (10 per minute); wait a minute between them.

---

## 6. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `/api/health` shows `"engine": {"reachable": false}` or pages say *scientific engine unavailable* (502) | engine not running, or on another port | start Terminal 1; check that `CELLGUARD_ENGINE_URL` in `gateway/.env` is `http://127.0.0.1:8000` |
| Login fails with *internal error*; gateway log says `no such table: app_user` | database not created yet | run `python -m app.setup --admin admin` in `backend/` first |
| Every API call returns 403 *engine reachable only via the CELLGUARD gateway* | gateway token set on the engine but different or missing on the gateway | use the same `CELLGUARD_GATEWAY_TOKEN` for both, or unset it in both |
| Logged in, but every page says *Invalid or expired token* | engine and gateway use different JWT secrets | locally, leave `CELLGUARD_JWT_SECRET` empty in both (they share `backend/data/keys/jwt_secret`); in Docker it comes from `.env` |
| Sign-in says *No administrator account exists yet* (or *Invalid credentials* right after setup) | setup did not finish, usually because the password was shorter than 12 characters, so no account was created | in `backend/`, run `python -m app.setup --admin admin` again with a password of at least 12 characters and wait for the *fresh install ready* line; no restart needed |
| Forgot a password | — | in `backend/`: `python -m app.setup --reset-password <username>` (also unlocks the account) |
| `Account temporarily locked` (423) | 5 wrong passwords | wait 15 minutes, or reset the password as above |
| `Too many attempts; slow down` (429) | more than 10 logins per minute from one IP | wait one minute |
| Evidence upload fails for files over 2 MB | PHP default upload limit | start the gateway with `./serve.sh` (or the Windows command above), which raises it to 50 MB |
| `argon2 MISSING` / password errors in PHP | PHP built without Argon2 | install an official PHP build (see §2.1) |
| `could not find driver` | PHP SQLite/PostgreSQL extension missing | enable `pdo_sqlite` (or `pdo_pgsql`) in `php.ini` |
| Port already in use | another program on 8000/8080/5173 | stop it, or change the port (also update `CELLGUARD_ENGINE_URL` / `CELLGUARD_API`) |
| Map shows markers but a grey background | no internet access to OpenStreetMap tiles | normal offline; markers and overlays still work |
| Agent prints `delivery failed (…); N queued` | the phone cannot reach the gateway | nothing is lost; check `HOST=0.0.0.0`, the firewall and the Wi-Fi (see `docs/ANDROID_FIELD_GUIDE.md` §7); the queue drains when the link returns |
| Agent HTTP 429 | more than 120 ingest requests per minute from one sensor | the agent waits and keeps its queue; raise `CELLGUARD_INGEST_RATE_LIMIT_PER_MINUTE` in `gateway/.env` if needed |
| Engine stops with *migration … checksum mismatch* | the code of an applied migration was changed | restore the original release; never edit an applied migration (`docs/MIGRATIONS.md`) |
| Want a fresh start | — | stop everything; delete `backend/data/cellguard.db`, `backend/data/evidence/` and `backend/data/reports/`; run `python -m app.setup` again (Docker: `docker compose down -v`) |

---

## 7. Where to go next

| Document | What it covers |
|---|---|
| `README.md` | overview and measured accuracy |
| `docs/CELLGUARD_Project_Report.pdf` | the full 60-page project report |
| `docs/ANDROID_FIELD_GUIDE.md` | Samsung phone + Kali laptop field setup |
| `docs/FIELD_VALIDATION.md` | data-quality metrics, sessions, export and a field protocol |
| `docs/MIGRATIONS.md` | upgrade from v2.3.x and rollback |
| `docs/GATEWAY.md` | how Laravel and Python work together |
| `docs/MODULES.md` | the science behind every module, including source localization |
| `docs/SECURITY.md` | hardening checklist before any real deployment |
| `docs/LEGAL_AND_ETHICS.md` | Indian legal requirements to check with a lawyer |
