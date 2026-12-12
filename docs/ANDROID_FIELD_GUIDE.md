# Android field guide: Samsung phone + Kali Linux laptop (v2.4)

This guide turns a Samsung (or other Android) phone with an active SIM into a CELLGUARD field sensor, with the
CELLGUARD server running on a Kali Linux (or any Debian/Ubuntu) laptop. No SDR hardware is needed.

**What you get:** the phone's *own* modem reports (serving and neighbour cells, RSRP/RSRQ/SINR/RSSI where the
phone exposes them), its GPS position, and health heartbeats, delivered reliably even when the Wi-Fi drops.
**What you never get:** IMSI, IMEI, phone number, SIM serial, SMS, calls or anyone's traffic. CELLGUARD is
receive-only; it never transmits.

> Use only a phone you own or are authorized to operate. Read `docs/LEGAL_AND_ETHICS.md` first.

## 0. What Samsung phones actually expose

Android's `getAllCellInfo()` (read by `termux-telephony-cellinfo`) differs by model, Android version, modem
(Exynos/Snapdragon) and operator. Typical on recent Galaxy phones:

| Field | Serving cell | Neighbour cells |
|---|---|---|
| RAT, MCC/MNC, TAC, Cell ID (ECI/NCI) | usually | often missing (PCI only) |
| PCI, ARFCN | usually | usually |
| RSRP | usually | usually |
| RSRQ, SINR (LTE `rssnr`, NR `ssSinr`) | often | sometimes |
| RSSI, timing advance | sometimes | rarely |

CELLGUARD stores what arrives and leaves the rest **null**. It never fills in missing fields. The Field Validation
page shows the *missing %* per field for your phone. A phone in a 5G NSA connection may report the LTE anchor as
serving and NR only as a neighbour; that is the modem's view, not a fault.

## 1. Laptop (Kali Linux): install and start CELLGUARD

```bash
git clone https://github.com/0xDEADVrm/cellguard.git && cd cellguard
./scripts/install_linux.sh                 # Python venv, PHP/Composer deps, frontend build (asks before apt)
cd backend && source .venv/bin/activate
python -m app.setup --admin admin          # fresh install: password ≥ 12 characters, typed twice
```

Already on v2.3.x? Do **not** run setup again. Back up, pull, migrate (see `docs/MIGRATIONS.md`):

```bash
cp backend/data/cellguard.db ~/cellguard-v232-backup.db
git pull && cd backend && source .venv/bin/activate && python -m app.setup --migrate
```

Start it (two terminals):

```bash
cd ~/cellguard/backend && source .venv/bin/activate && uvicorn app.main:app --port 8000
cd ~/cellguard/gateway && HOST=0.0.0.0 ./serve.sh          # 0.0.0.0 = reachable from the phone on your Wi-Fi
```

Find the laptop's address and open port 8080 **for your Wi-Fi only**:

```bash
ip -4 addr show | grep inet                                  # e.g. 192.168.1.20
sudo ufw allow from 192.168.1.0/24 to any port 8080 proto tcp     # if ufw is active
# firewalld instead: sudo firewall-cmd --add-rich-rule='rule family=ipv4 source address=192.168.1.0/24 port port=8080 protocol=tcp accept'
```

Kali has no firewall enabled by default; if neither tool is installed, nothing needs opening.

## 2. Phone: Termux and Termux:API

1. Install **Termux** and **Termux:API** from **F-Droid** (or both from GitHub releases). Do *not* mix with the
   Play-Store Termux; the two apps must come from the same source.
2. In Termux:
   ```bash
   pkg update && pkg install python termux-api
   termux-setup-storage
   ```
   Or run `bash install_termux.sh` from `tools/agent/` after copying it to the phone.
3. Android settings → Apps → **Termux:API** → Permissions: **Location → Allow all the time, Use precise
   location**, and **Phone** (needed by Android for cell info). Samsung: also Settings → Location → on.
4. **Battery** (Samsung kills background apps aggressively): Settings → Apps → Termux and Termux:API → Battery →
   **Unrestricted**. Settings → Battery → Background usage limits → remove both from *Sleeping/Deep sleeping apps*.
5. Check:
   ```bash
   termux-telephony-cellinfo | head -40      # must list cells; [] = permission or no signal
   termux-location -p gps -r once            # needs sky view the first time
   ```

## 3. Register the phone and copy the agent

1. Dashboard (`http://192.168.1.20:8080`) → **Live Monitor → Register sensor**: name (e.g. `galaxy-a54`), kind
   *phone*, authorization reference (e.g. *own device*). Copy the token — it is shown once.
2. Copy the agent to the phone. On the laptop: `cd ~/cellguard/tools/agent && python3 -m http.server 8081`;
   on the phone: `curl -O http://192.168.1.20:8081/cellguard_agent.py` (then Ctrl+C on the laptop). Open port 8081
   the same way as 8080 if needed, and close it afterwards.
3. On the phone, store the token privately:
   ```bash
   echo 'cgd_PASTE_TOKEN' > ~/.cellguard_token && chmod 600 ~/.cellguard_token
   ```

## 4. Run the doctor, then collect

```bash
python cellguard_agent.py --server http://192.168.1.20:8080 --allow-http --token-file ~/.cellguard_token doctor
```

Each line is PASS / WARN / FAIL: Termux, cell info (serving cell, which fields this phone exposes), location fix and
provider, battery, background-execution hint, token-file and queue permissions, server reachability, token
accepted, clock offset.
Fix every FAIL before collecting.

```bash
termux-wake-lock
python cellguard_agent.py --server http://192.168.1.20:8080 --allow-http --token-file ~/.cellguard_token \
  phone --interval 15 --location gps --save ~/walk.jsonl
```

Each capture prints one line (`10:41:15Z queued 5 cells at 12.97160,77.59460 ±6 m (gps) …`). If the laptop is
unreachable it prints `delivery failed (…); N queued, retry in Ns` and keeps collecting into `~/.cellguard/queue.db`; when the link returns it sends the backlog in order.
Stop with **Ctrl+C** (it flushes for up to 20 s), then `termux-wake-unlock`. Check the queue any time:
`python cellguard_agent.py queue`.

`--allow-http` sends the token unencrypted; use it only on your own Wi-Fi. For anything else use HTTPS
(`docs/PHONE_AND_TOWERS.md` §1.5) and drop the flag.

## 5. A field-test session

1. Dashboard → **Field Validation → New session**: name, the phone, *stationary* or *moving*, test area,
   authorization reference, expected interval (15 s).
2. Collect (stand still for a stationary test; walk/drive the area for a moving one). Watch the sensor-health
   table: success rate, sequence gaps, latency, queue depth, GPS and cell-API availability.
3. **Stop** the session → **Report** (completeness, GPS availability and accuracy, missing % per field, gaps,
   delivery, agent interruptions, stationary vs moving comparison, alerts raised).
4. **Export** → a ZIP with `raw.jsonl` (exactly what the phone sent, with SHA-256 per record),
   `observations.jsonl/.csv` (derived), `rejected.jsonl`, `alerts.jsonl`, `quality_report.json`, `manifest.json`,
   its Ed25519 signature and public key, and `SHA256SUMS`. **Verify export** re-checks every hash and the signature.
5. Investigators can **Send to case**: the export becomes write-once evidence with chain of custody.

## 6. Reading the results honestly

* **Handset RSRP is ±6 dB absolute** (3GPP TS 36.133 / 38.133) and varies between phone models. Compare a phone with
  itself (baselines), not with another model.
* **A phone cannot measure where a tower stands.** Cells first seen live are *estimated* from where you received them;
  the estimate improves only if you move around.
* **Alerts are observations for review.** An unknown cell is LOW severity and often just missing from OpenCelliD.
  Every alert's *Why this alert?* panel lists the evidence, the baseline used, known limitations and how to verify.
* **Baselines** come from your own data and are not calibrated against the operator.
* The session report labels data *live device measurements* when it arrived in real time from the registered
  sensor. CELLGUARD cannot prove the sensor ran on real hardware; that rests on the device's authorization record
  and on who held the token.

## 7. Troubleshooting

| Symptom | Fix |
|---|---|
| `doctor`: cell info `[]` | Termux:API location (precise, all the time) and phone permissions; SIM with signal; reboot the Termux:API app |
| `doctor`: no GPS fix | go outdoors; Samsung *Improve accuracy* on; first fix can take minutes |
| collection stops with the screen off | `termux-wake-lock`; Unrestricted battery for both apps; remove from sleeping apps |
| `delivery failed` keeps repeating | gateway started with `HOST=0.0.0.0`? firewall rule? router *AP/client isolation*? `curl http://LAPTOP:8080/api/health` from Termux |
| HTTP 401 | token mistyped or revoked → *new token* in Live Monitor |
| HTTP 429 | gateway rate limit (default 120 requests/min per sensor); the agent waits and keeps its queue |
| clock-offset warning | enable automatic date & time on the phone (and NTP on the laptop) |
| `storage full, collection paused` | the queue reached `--max-queue-mb`; restore the connection or raise the limit |
| refused records in `queue` | the server rejected those records (reason shown); they are kept locally, never retried endlessly |
