# Connecting a real phone and importing towers

This guide explains how to get real towers onto the **Cellular Tower Map** in three ways:

1. [Connect your own Android phone](#1-connect-a-real-android-phone). It reports the towers it hears, together with
   its GPS position.
2. [Import a tower list](#2-import-towers) from OpenCelliD, by API key or CSV file.
3. [Try both without a phone](#3-try-it-without-a-phone) using the sample files (test network 001-01).

Only use a phone you own, or one whose owner has agreed in writing. The phone's position is personal data: see
`docs/LEGAL_AND_ETHICS.md`. CELLGUARD only *receives*. The agent never reads the IMSI, IMEI, phone number or SIM
serial, and the server drops those fields if they are ever sent.

```
Android phone ── Termux + Termux:API ── cellguard_agent.py ──HTTPS + device token──▶ gateway :8080 ──▶ engine
 (modem cell info + GPS)                                                               (Live Monitor, map, alerts)
```

> **v2.4:** for a Samsung phone with a Kali laptop, the complete field guide (permissions, battery settings, `doctor`,
> field-test sessions) is [ANDROID_FIELD_GUIDE.md](ANDROID_FIELD_GUIDE.md). This page stays the short version.

---

## 1. Connect a real Android phone

**What you need:**
* An Android phone, version 7 or newer. iPhones cannot do this: iOS does not let apps read cell information.
* The phone and the CELLGUARD computer on the same Wi-Fi, or another route described in step 1.6.
* About 15 minutes.

### 1.1 Install Termux and Termux:API

1. Install **Termux** and **Termux:API** from **F-Droid** (https://f-droid.org) or from their GitHub release pages.
   Both apps must come from the *same* source; mixing a Play Store build with an F-Droid build does not work.
2. Open Termux and run:
   ```bash
   pkg update && pkg install python termux-api
   ```
3. Give **Termux:API** its permissions under Android **Settings → Apps → Termux:API → Permissions**:
   * **Location:** *Allow all the time* (or *While using the app*) and **Use precise location** on. Android only
     reports cell details to apps that have precise location permission.
   * **Phone:** *Allow*.
4. Turn the phone's **Location** on. For better GPS, use it near a window or outdoors.

### 1.2 Check that the phone can read cells and GPS

```bash
termux-telephony-cellinfo           # should print a JSON list: "type": "lte", "registered": true, "ci", "pci", "rsrp", …
termux-location -p gps -r once      # should print "latitude", "longitude", "accuracy" (may take 10–60 s outdoors)
```

If `termux-telephony-cellinfo` prints `[]`, check the location permission and that a SIM is inserted and has
signal. If `termux-location` hangs, step outside, or try `-p network -r last` to get a rough network position.

### 1.3 Register the phone in CELLGUARD

As an administrator, open **Live Monitor → Register sensor** and fill in:
* **name:** e.g. `asha-phone`;
* **kind:** `phone`;
* **authorization reference:** e.g. `own handset, consent form 2026-12`.

Copy the **device token** (`cgd_…`). It is shown only once; if you lose it, click **new token** next to the device.

### 1.4 Put the agent on the phone

The repository is private, so copy the single file `tools/agent/cellguard_agent.py` to the phone's **Download**
folder (USB cable, or send it to yourself). Then, in Termux:

```bash
termux-setup-storage                                  # once: allow Termux to read Download/
cp ~/storage/downloads/cellguard_agent.py ~/
echo 'cgd_PASTE_YOUR_TOKEN' > ~/.cellguard_token && chmod 600 ~/.cellguard_token
```

### 1.5 Make the server reachable from the phone

The phone talks only to the **gateway** (port 8080). The engine stays private.

**Option A: same Wi-Fi, for a quick trial.**
1. On the computer, start the gateway on all network interfaces:
   * Linux/macOS: `HOST=0.0.0.0 ./serve.sh` in `gateway/`;
   * Windows: replace `127.0.0.1:8080` with `0.0.0.0:8080` in the command from the startup guide.
2. Find the computer's address: `ip addr` (Linux), `ipconfig getifaddr en0` (macOS) or `ipconfig` (Windows),
   e.g. `192.168.1.20`.
3. Allow incoming TCP port 8080 in the computer's firewall, for the private network only.
4. Test on the phone: `curl http://192.168.1.20:8080/api/health` should print `"status":"ok"`.

This sends the device token without encryption on your Wi-Fi, so the agent requires `--allow-http`. Use it only on a
network you trust, and switch to B or C for regular use.

**Option B: HTTPS with your own certificate.**
1. Run the Docker stack with the `tls` profile (README → Deployment). Nginx then serves https on port 8443 with
   TLS 1.3 only.
2. Copy the certificate file `deploy/certs/server.crt` to the phone's Download folder.
3. Pass it to the agent with `--ca-file ~/storage/downloads/server.crt`. The agent then checks the server against
   that certificate; verification is never switched off.
4. The certificate must name the address the phone uses. `deploy/gen_dev_cert.sh` makes one only for
   `localhost` and `127.0.0.1`, so change its `-subj` and `subjectAltName` to your server's name or IP address
   (e.g. `IP:192.168.1.20`).

**Option C: a private VPN** (for example WireGuard, or a mesh VPN), with the phone and the server in it. Use HTTPS as
in B; this works from anywhere, not just at home.

### 1.6 Start sending

First let the agent check everything (Termux:API, cell info, GPS, battery, token, server, clock):

```bash
python ~/cellguard_agent.py --server http://192.168.1.20:8080 --allow-http --token-file ~/.cellguard_token doctor
```

Then:

```bash
termux-wake-lock          # keep the CPU awake while the screen is off
python ~/cellguard_agent.py --server http://192.168.1.20:8080 --allow-http --token-file ~/.cellguard_token \
    phone --interval 15 --location gps --save ~/walk.jsonl
```

Each capture prints one line, for example `09:41:15Z queued 4 cells at 12.97160,77.59460 ±6 m (gps) …`. Captures
go to a queue on the phone (`~/.cellguard/queue.db`) and are deleted only after the server confirms them, so if the
laptop is off or the Wi-Fi drops, nothing is lost: the agent prints `delivery failed …; N queued` and sends the
backlog when the link returns. `python ~/cellguard_agent.py queue` shows what is waiting.
If it says **NO LOCATION**, fix the location permission or step outside. Cells reported without a position are
still stored, but they cannot be placed on the map.

Also:
* Exempt **Termux** and **Termux:API** from battery optimisation (Settings → Battery), or Android may stop them.
* `--save ~/walk.jsonl` keeps a copy of every capture. You can later replay it into any CELLGUARD server with
  `cellguard_agent.py … replay walk.jsonl`; replayed data is labelled REPLAY and never counted as live.
* 15 s is a good interval. Android caches cell information and refreshes it only every few seconds, so polling
  faster mostly repeats values.

### 1.7 What you will see

| Where | What appears |
|---|---|
| **Live Monitor** | the phone turns *online*; the latest cell observations (RAT, PLMN, TAC, cell ID, PCI, RSRP/RSRQ/SINR) with the phone's position |
| **Cellular Tower Map** | the **serving cell**. If it is in your reference list (section 2), its reference position is used and your readings are matched to it. Otherwise it appears as a new cell, *ESTIMATED*: first at the phone's position with 5 km precision, then, from the 3rd located reading on, at the **signal-weighted centroid** of where the phone heard it, with a computed precision circle (300 m–5 km). |
| **Signal Analytics / Cell Information** | RSRP, RSRQ, SINR and RSSI time series for that cell, labelled VERIFIED_SOURCE (uncalibrated handset; RSRP stored with σ = 3 dB, RSRQ σ = 1.25 dB, after 3GPP TS 36.133 for LTE and TS 38.133 for 5G NR) |
| **Alert Center** | indicators such as an unknown cell, a parameter mismatch against the reference, a 4G/5G→2G fallback, or an RSRP jump, each as an UNCLASSIFIED observation for an analyst to review |

**How accurate are the positions?** A phone cannot measure where a tower is; it only hears it. The centroid of the
places where the phone heard a cell most strongly lies near the tower when the readings surround it. It is pulled
towards your route when they don't: a road on one side of the tower gives a position on that road. When the bundled
sample walk is replayed without a reference list, the estimates for its two cells are 193 m and 151 m from the
generator's true positions, inside the stated 300 m precision (checked by an automated test). That is one simulated
walk, not a general accuracy figure. More walks around a
tower, from different directions, give a better estimate.

**Why are neighbour cells missing from the map?** Android reports a neighbour cell's PCI and signal, but usually not
its global cell ID, so it cannot be identified uniquely. Many modems send 0 for an identity they did not decode;
CELLGUARD shows that as "—". Neighbours are shown in Live Monitor but not placed on the map.

**Match says "no reference list".** No reference towers are loaded for your phone's network (PLMN, e.g. `404-49`),
so there is nothing to compare against and the *unknown cell* rule is off for it. Live Monitor names the networks
concerned. Load towers for your area (section 2) to turn the rule on.

**My phone doesn't move.** Then every reading is taken at the same spot, and a cell first seen live can only be
placed at the phone's own position. Walk or drive around the area to improve the estimate, or load reference
towers (section 2).

---

## 2. Import towers

Reference towers make the map useful before any phone reports, and they enable the *unknown cell* and *parameter
mismatch* rules for that network. OpenCelliD data are crowdsourced, under the CC BY-SA 4.0 licence (credit
OpenCelliD), and their positions are estimates. CELLGUARD labels every imported cell ESTIMATED, with the reported
range as its precision.

### 2.1 Fetch an area with an OpenCelliD API key (online)

1. Create a free account at https://opencellid.org and copy your **access token**.
2. Give it to the engine:
   * locally: add the line `CELLGUARD_OPENCELLID_KEY=pk.…` to **`backend/.env`** (create the file if needed; not
     the project-root `.env`, which is for Docker), or `export CELLGUARD_OPENCELLID_KEY=pk.…` in the engine's
     terminal (PowerShell: `$env:CELLGUARD_OPENCELLID_KEY="pk.…"`), then stop and restart `uvicorn`;
   * Docker: set it in `.env`, then run `docker compose up -d`.
3. Go to **Live Monitor → Reference towers from OpenCelliD**. The badge should say *API key configured*. Enter a
   box (min/max latitude and longitude) and press **Fetch area**.
4. Each request may cover up to **4 km²**, for example 2 km × 2 km. Fetch neighbouring boxes for a larger area.
   A box of 0.018° latitude × 0.0185° longitude is about 2 km × 2 km around Bengaluru.

### 2.2 Import a CSV file (offline, whole regions)

1. While logged in at opencellid.org, download the file for your country's mobile country code, for example
   `404.csv.gz` or `405.csv.gz` for India. These files are large.
2. Cut it down to your area:
   ```bash
   python tools/filter_opencellid.py 404.csv.gz my_area.csv --center 12.9716,77.5946 --radius-km 5
   python tools/filter_opencellid.py 404.csv.gz my_area.csv --bbox 12.90,77.52,13.05,77.68 --radio LTE,NR
   ```
3. In **Settings & Admin → Data sources → Import OpenCelliD CSV**, choose `my_area.csv` and enter a licence reference
   (e.g. `OpenCelliD CC BY-SA 4.0, downloaded 2026-12-11`). The result shows how many rows were imported and how
   many were rejected, and why: every identifier is checked against 3GPP ranges.

### 2.3 Your own survey or operator data

Any list you are licensed to use can be imported, if you convert it to the same CSV columns:
`radio,mcc,net,area,cell,unit,lon,lat,range,samples,changeable,created,updated,averageSignal`.

---

## 3. Try it without a phone

The `samples/` folder holds files for the test network **001-01**, which no real operator uses:

```bash
# 1. Settings & Admin → Data sources → Import OpenCelliD CSV → samples/reference_towers_test_plmn_001-01.csv
# 2. Live Monitor → Register sensor (kind phone) → copy the token, then:
export CELLGUARD_DEVICE_TOKEN=cgd_…
python tools/agent/cellguard_agent.py --server http://127.0.0.1:8080 replay tools/agent/samples/phone_walk_gps.json
```

The walk is 8 minutes long, with 16 GPS-tagged captures passing two cells. Cell 307457 is in the sample reference
list, so it is matched to it. Cell 308994 is not, so CELLGUARD raises an *unknown cell* observation and estimates
its position from the walk. Both now appear on the map, and the readings appear under Signal Analytics.
