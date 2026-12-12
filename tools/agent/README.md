# CELLGUARD sensor agent (v2.4)

`cellguard_agent.py` sends **receive-only** measurements from a device you own or are authorized to operate to
CELLGUARD's Live Monitor. It needs only **Python 3.11+** and the standard library (Termux and current Kali ship
3.12 or newer).

| Mode | Device | Reads | Never reads |
|---|---|---|---|
| `phone` | Android with [Termux](https://termux.dev) + Termux:API app (`pkg install python termux-api`) | `termux-telephony-cellinfo` (serving/neighbour cells, RSRP/RSRQ/SINR/RSSI), `termux-location`, `termux-battery-status` | IMSI, IMEI, phone number, SIM serial, SMS, calls, traffic |
| `rtl-power` | PC/Raspberry Pi with an RTL-SDR (`rtl_power`) at a surveyed position — **optional** | power sweeps | demodulated content of any signal |
| `replay` | anywhere | a saved cells JSON/JSONL or rtl_power CSV, **labelled REPLAY** (never shown as live) | — |
| `doctor` | the sensor | checks Termux, Termux:API, permissions, GPS, battery optimisation hints, queue, server and token | — |
| `queue` | the sensor | shows the local queue (depth, oldest record, refused records) | — |

```bash
echo 'cgd_…' > ~/.cellguard_token && chmod 600 ~/.cellguard_token    # token from Live Monitor (shown once)
python3 cellguard_agent.py --server https://cellguard.example --token-file ~/.cellguard_token doctor
python3 cellguard_agent.py --server https://cellguard.example --token-file ~/.cellguard_token phone --interval 15
python3 cellguard_agent.py --queue ~/.cellguard/queue.db queue
```

## Reliability (store-and-forward)

* **Every capture goes to a local SQLite queue first** (`~/.cellguard/queue.db`, mode 600, WAL, synchronous
  writes). A record is deleted only after the server acknowledges its `event_id`. Wi-Fi drops, a stopped
  laptop, a Termux restart or a phone reboot lose nothing: the next start resumes from the queue.
* **Each record has a per-device sequence number and an `event_id`.** The server stores an event once; a batch
  re-sent after a lost response is recognised as duplicates and acknowledged, not stored twice.
* **Retries use exponential backoff with full jitter** (random delay up to `min(300 s, 2 s × 2^attempt)`), and
  honour `Retry-After` on HTTP 429 (gateway rate limit).
* **Records the server refuses** (HTTP 422, e.g. an impossible identifier) are isolated by splitting the batch, then
  moved to a local `refused` table with the reason. They are kept, shown by `queue`, and never retried forever.
* **Storage limit:** when the queue file reaches `--max-queue-mb` (default 50), the agent *pauses collection* and
  warns. It never deletes queued observations to make room.
* **Heartbeats** (every `--heartbeat-every` captures, default 4) report agent version, queue depth, uptime,
  battery, last error, offline time, cell-info and GPS availability. The server's `Date` header gives the clock
  offset; more than 30 s raises a warning.
* **SIGINT/SIGTERM** stop collection and flush the queue for up to 20 s before exiting; anything still queued is
  sent at the next start.
* **Transitions** (RAT change, serving-cell change) are tracked across restarts and sent with the record.

## Options

Global: `--server`, `--token-file` (else `$CELLGUARD_DEVICE_TOKEN`; the agent refuses a world-readable token
file), `--queue`, `--max-queue-mb`, `--allow-http` (plain HTTP to a non-local server, trusted LAN trial only),
`--ca-file` (trust your own HTTPS certificate).

`phone`: `--interval` (≥ 5 s, default 15), `--location gps|network|passive`, `--heartbeat-every`, `--save
walk.jsonl` (also keep a JSON-lines copy), `--once`.

## What is (and is not) collected

Only what Android exposes through Termux:API, which differs between phones, Android versions and modems. Missing
values are sent as null, never filled in: many Samsung models report neighbour cells with only a PCI, some report no
RSRQ/SINR for NR, and timing advance is often absent. Location records carry `location_source` (gps/network/none),
fix age and accuracy. The server additionally rejects any record containing identity keys (IMSI, IMEI, MSISDN,
ICCID, SUPI/SUCI, TMSI, phone number, SMS/call fields).

Step-by-step Samsung + Kali setup: `docs/ANDROID_FIELD_GUIDE.md`. Legal notes: `docs/LEGAL_AND_ETHICS.md`.
