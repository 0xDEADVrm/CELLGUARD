# CELLGUARD sensor agent

`cellguard_agent.py` sends **receive-only** measurements from a device you own or are authorized to operate to
CELLGUARD's Live Monitor. It needs only Python 3.9+ and the standard library.

| Mode | Device | Reads | Never reads |
|---|---|---|---|
| `phone` | Android with [Termux](https://termux.dev) + Termux:API app (`pkg install python termux-api`) | `termux-telephony-cellinfo` (serving/neighbour cells, RSRP/RSRQ/SINR/RSSI) and `termux-location` | IMSI, IMEI, phone number, SIM serial, SMS, calls, traffic |
| `rtl-power` | PC/Raspberry Pi with an RTL-SDR (`rtl_power` from rtl-sdr) at a surveyed position | power sweeps (`rtl_power -f start:stop:bin`) | demodulated content of any signal |
| `replay` | anywhere | a saved cells JSON (Termux or CELLGUARD format) or rtl_power CSV | — |

```bash
export CELLGUARD_DEVICE_TOKEN=cgd_…            # from Live Monitor → Register sensor (shown once)
python3 cellguard_agent.py --server https://cellguard.example phone --interval 15
python3 cellguard_agent.py --server https://cellguard.example rtl-power -f 925M:960M:10k -i 10 -g 30
python3 cellguard_agent.py --server http://127.0.0.1:8080 replay samples/termux_cellinfo.json
```

* **Token safety.** Keep the token in a file readable only by you (`--token-file`). The agent refuses plain HTTP to
  non-local servers; use HTTPS.
* **Timestamps.** `rtl_power` writes local time; the agent converts it to UTC using the machine's time zone (for
  `replay` of a CSV, pass `--utc-offset-minutes`).
* **Termux:API versions.** Field names vary between versions; the mapper accepts the known aliases and turns Android's
  "unavailable" values into null. `samples/termux_cellinfo.json` shows the expected shape.
* **Legality.** Receiving radio signals or operating receivers may need authorization for some bands or equipment.
  See `docs/LEGAL_AND_ETHICS.md`.
