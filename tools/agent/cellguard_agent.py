#!/usr/bin/env python3
"""CELLGUARD live sensor agent: stdlib only, receive-only.

Modes
  phone      Android + Termux + Termux:API: reads the phone's own modem cell info
             (termux-telephony-cellinfo) and location (termux-location) and posts them.
             Never reads IMSI, IMEI, phone number or SIM serial.
  rtl-power  RTL-SDR: runs `rtl_power` (receive-only power sweeps) and posts every sweep.
  replay     Posts a saved file: a phone capture or walk saved with `phone --save` (cells + GPS),
             a bare termux-telephony-cellinfo list, CELLGUARD-format observations, or an rtl_power CSV.

  export CELLGUARD_DEVICE_TOKEN=cgd_…            # shown once when the admin registers the device
  python3 cellguard_agent.py --server https://cellguard.example phone --interval 15
  python3 cellguard_agent.py --server http://127.0.0.1:8080 rtl-power -f 925M:960M:10k -i 10 -g 30
  python3 cellguard_agent.py --server http://127.0.0.1:8080 replay samples/phone_walk_gps.json

Only use devices you own or are authorized to operate, in places where receiving is lawful.
"""
from __future__ import annotations

import argparse
import json
import os
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta

UNAVAILABLE = {2147483647, -2147483648, 9223372036854775807}
RAT = {"gsm": "2G", "wcdma": "3G", "tdscdma": "3G", "lte": "4G", "nr": "5G"}
FORBIDDEN = {"imsi", "imei", "msisdn", "iccid", "subscriberid", "line1number", "meid"}


def _v(d: dict, *keys):
    for k in keys:
        v = d.get(k)
        if v is None or v == "":
            continue
        if isinstance(v, (int, float)) and int(v) in UNAVAILABLE:
            continue
        return v
    return None


def map_termux(cells: list[dict], location: dict | None, now: str | None = None) -> list[dict]:
    """termux-telephony-cellinfo records → CELLGUARD live schema v1. Field names differ between Termux:API
    versions, so aliases are accepted; Android's UNAVAILABLE sentinels become null."""
    now = now or datetime.now(UTC).isoformat().replace("+00:00", "Z")
    loc = location or {}
    out = []
    for c in cells:
        rat = RAT.get(str(c.get("type", "")).lower())
        if not rat:
            continue  # CDMA and unknown types are not supported
        o = {"observed_at": now, "rat": rat, "registered": bool(c.get("registered", False))}
        mcc, mnc = _v(c, "mcc", "mcc_string"), _v(c, "mnc", "mnc_string")
        if mcc is not None and mnc is not None:
            o["mcc"], o["mnc"] = str(mcc).zfill(3), str(mnc).zfill(2)
        o["lac_tac"] = _v(c, "tac", "lac")
        o["cell_identity"] = _v(c, "nci", "ci", "cid")
        if not o["registered"] and "mcc" not in o:
            # Neighbour cells: many modems report 0 for identities they did not decode; that is "unknown", not cell 0.
            if o["cell_identity"] == 0:
                o["cell_identity"] = None
            if o["lac_tac"] == 0:
                o["lac_tac"] = None
        o["pci"] = _v(c, "pci", "psc", "bsic")
        o["arfcn"] = _v(c, "nrarfcn", "earfcn", "uarfcn", "arfcn")
        if rat == "5G":
            o["rsrp"], o["rsrq"], o["sinr"] = _v(c, "ss_rsrp", "csi_rsrp"), _v(c, "ss_rsrq", "csi_rsrq"), _v(c, "ss_sinr", "csi_sinr")
        elif rat == "4G":
            o["rsrp"], o["rsrq"], o["rssi"] = _v(c, "rsrp", "dbm"), _v(c, "rsrq"), _v(c, "rssi")
            snr = _v(c, "rssnr")
            o["sinr"] = None if snr is None else snr / 10.0  # Android reports RSSNR in 0.1 dB
        else:
            o["rssi"] = _v(c, "rssi", "dbm")
        if loc.get("latitude") is not None and loc.get("longitude") is not None:
            o["lat"], o["lon"], o["loc_accuracy_m"] = loc["latitude"], loc["longitude"], loc.get("accuracy")
        out.append({k: v for k, v in o.items() if k.lower() not in FORBIDDEN})
    return out


def parse_rtl_power(lines, utc_offset_minutes: int = 0) -> list[dict]:
    """Group rtl_power CSV rows (one per hop) into sweeps by timestamp; convert local time → UTC."""
    groups: dict[str, list] = {}
    for line in lines:
        f = [x.strip() for x in line.split(",")]
        if len(f) < 7 or not f[0]:
            continue
        groups.setdefault(f"{f[0]} {f[1]}", []).append((float(f[2]), float(f[4]),
                                                        [float(x) for x in f[6:] if x not in ("", "nan", "-nan")]))
    out = []
    for key, rows in groups.items():
        rows.sort()
        p = [v for r in rows for v in r[2]]
        ts = datetime.strptime(key, "%Y-%m-%d %H:%M:%S") - timedelta(minutes=utc_offset_minutes)
        out.append({"observed_at": ts.replace(tzinfo=UTC).isoformat(), "f_start_hz": rows[0][0], "bin_hz": rows[0][1],
                    "power_db": p})
    return out


def local_utc_offset_minutes() -> int:
    off = datetime.now().astimezone().utcoffset()
    return int(off.total_seconds() // 60) if off else 0


class Client:
    def __init__(self, server: str, token: str, insecure_http_ok: bool = False, ca_file: str | None = None):
        if not server.startswith("https://") and not insecure_http_ok and not server.startswith(("http://127.", "http://localhost")):
            raise SystemExit("refusing to send the device token over plain HTTP to a remote host (use https://)")
        self.base, self.token = server.rstrip("/"), token
        # --ca-file: trust your own server certificate (e.g. deploy/gen_dev_cert.sh) without disabling verification
        self.ctx = ssl.create_default_context(cafile=ca_file) if ca_file else None

    def post(self, path: str, payload: dict, tries: int = 5) -> dict:
        data = json.dumps(payload).encode()
        for i in range(tries):
            req = urllib.request.Request(self.base + path, data=data, method="POST", headers={
                "Content-Type": "application/json", "X-Device-Token": self.token, "User-Agent": "cellguard-agent/2.3.2"})
            try:
                with urllib.request.urlopen(req, timeout=30, context=self.ctx) as r:
                    return json.loads(r.read() or b"{}")
            except urllib.error.HTTPError as e:
                if e.code in (401, 403, 413, 422):
                    raise SystemExit(f"server refused ({e.code}): {e.read()[:300].decode(errors='replace')}") from None
                err = f"HTTP {e.code}"
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                err = str(getattr(e, "reason", e))
            wait = min(60, 2 ** i)
            print(f"post failed ({err}); retry in {wait}s", file=sys.stderr)
            time.sleep(wait)
        raise SystemExit("giving up after repeated failures")


def _termux(cmd: list[str]):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError(f"{cmd[0]} failed: {r.stderr.strip()[:200]}")
    return json.loads(r.stdout or "null")


def read_location(provider: str) -> dict | None:
    """GPS fix first (needs the phone's location switched on and the Termux:API app allowed 'precise' location),
    then the network/last-known position. Returns termux-location JSON or None."""
    attempts = [("gps", "once"), ("network", "last")] if provider == "gps" else [(provider, "last")]
    for prov, req in attempts:
        try:
            loc = _termux(["termux-location", "-p", prov, "-r", req])
        except (RuntimeError, ValueError, subprocess.TimeoutExpired):
            continue
        if isinstance(loc, dict) and loc.get("latitude") is not None:
            return loc
    return None


def run_phone(cl: Client, interval: float, once: bool, provider: str = "gps", save: str | None = None):
    while True:
        try:
            cells = _termux(["termux-telephony-cellinfo"]) or []
            loc = read_location(provider)
            obs = map_termux(cells, loc)
            if save:  # one JSON capture per line; `replay` accepts the file as a recorded walk
                with open(save, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"captured_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                                        "cells": cells, "location": loc}) + "\n")
            r = cl.post("/api/live/ingest/cells", {"observations": obs})
            where = (f"{loc['latitude']:.5f},{loc['longitude']:.5f} ±{loc.get('accuracy') or '?'} m ({loc.get('provider')})"
                     if loc else "NO LOCATION (cells will not be placed on the map)")
            print(f"{datetime.now(UTC):%H:%M:%S}Z sent {len(obs)} cells at {where}: accepted {r.get('accepted')} "
                  f"indicators {r.get('indicators_raised')}")
        except (RuntimeError, ValueError, subprocess.TimeoutExpired, FileNotFoundError) as e:
            print(f"read failed: {e}", file=sys.stderr)
        if once:
            return
        time.sleep(interval)


def run_rtl_power(cl: Client, freq: str, interval: int, gain: float | None, ppm: int, once: bool):
    cmd = ["rtl_power", "-f", freq, "-i", str(interval), "-p", str(ppm)]
    if gain is not None:
        cmd += ["-g", str(gain)]
    cmd += ["-1"] if once else []
    cmd += ["-"]
    off = local_utc_offset_minutes()
    print("running:", " ".join(cmd), f"(local UTC offset {off:+d} min)")
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True)
    buf, key = [], None
    for line in proc.stdout:
        k = ",".join(line.split(",")[:2])
        if key is not None and k != key and buf:
            r = cl.post("/api/live/ingest/sweeps", {"sweeps": parse_rtl_power(buf, off)})
            print(f"sweep {key}: accepted {r.get('accepted')} indicators {r.get('indicators_raised')}")
            buf = []
        key = k
        buf.append(line)
    if buf:
        cl.post("/api/live/ingest/sweeps", {"sweeps": parse_rtl_power(buf, off)})


def run_replay(cl: Client, path: str, utc_offset_minutes: int):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if path.endswith(".csv"):
        sw = parse_rtl_power(text.splitlines(), utc_offset_minutes)
        for i in range(0, len(sw), 50):
            print(cl.post("/api/live/ingest/sweeps", {"sweeps": sw[i:i + 50]}))
        return
    for obs in replay_batches(text):
        print(cl.post("/api/live/ingest/cells", {"observations": obs}))


def replay_batches(text: str, now: datetime | None = None) -> list[list[dict]]:
    """Saved phone data → one observation batch per capture. Recorded walks keep their spacing in time but are
    shifted so the last capture is 'now' (the server accepts observations up to 7 days old)."""
    now = now or datetime.now(UTC)
    s = text.strip()
    if s.startswith("{") and "\n{" in s:  # JSON lines written by `phone --save`
        data = [json.loads(line) for line in s.splitlines() if line.strip()]
    else:
        data = json.loads(s)
    if isinstance(data, dict) and "observations" in data:
        return [data["observations"]]
    if isinstance(data, dict) and "cells" in data:
        data = [data]
    if isinstance(data, list) and data and isinstance(data[0], dict) and "cells" in data[0]:
        def ts(c):
            v = c.get("captured_at")
            return datetime.fromisoformat(v.replace("Z", "+00:00")) if v else None
        last = max((t for t in map(ts, data) if t), default=None)
        out = []
        for c in data:
            t = ts(c)
            when = now - (last - t) if (t and last) else now
            out.append(map_termux(c["cells"], c.get("location"), when.isoformat().replace("+00:00", "Z")))
        return out
    return [map_termux(data, None)]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--server", required=True, help="gateway base URL, e.g. https://cellguard.example")
    ap.add_argument("--token-file", help="file holding the device token (else $CELLGUARD_DEVICE_TOKEN)")
    ap.add_argument("--allow-http", action="store_true", help="permit plain HTTP to a non-local server (lab only)")
    ap.add_argument("--ca-file", help="PEM certificate to trust for an https:// server with its own (self-signed) certificate")
    sub = ap.add_subparsers(dest="mode", required=True)
    p = sub.add_parser("phone")
    p.add_argument("--interval", type=float, default=15)
    p.add_argument("--once", action="store_true")
    p.add_argument("--location", choices=["gps", "network", "passive"], default="gps",
                   help="gps (default): fresh GPS fix, falling back to the network position")
    p.add_argument("--save", help="also append every capture (cells + location) to this JSON-lines file")
    s = sub.add_parser("rtl-power")
    s.add_argument("-f", "--freq", required=True, help="start:stop:bin, e.g. 925M:960M:10k")
    s.add_argument("-i", "--interval", type=int, default=10)
    s.add_argument("-g", "--gain", type=float)
    s.add_argument("-p", "--ppm", type=int, default=0)
    s.add_argument("--once", action="store_true")
    r = sub.add_parser("replay")
    r.add_argument("file")
    r.add_argument("--utc-offset-minutes", type=int, default=0, help="for rtl_power CSV recorded in local time")
    a = ap.parse_args(argv)
    tok = open(a.token_file).read().strip() if a.token_file else os.environ.get("CELLGUARD_DEVICE_TOKEN", "")
    if not tok:
        raise SystemExit("no device token (set CELLGUARD_DEVICE_TOKEN or --token-file)")
    cl = Client(a.server, tok, a.allow_http, a.ca_file)
    if a.mode == "phone":
        run_phone(cl, a.interval, a.once, a.location, a.save)
    elif a.mode == "rtl-power":
        run_rtl_power(cl, a.freq, a.interval, a.gain, a.ppm, a.once)
    else:
        run_replay(cl, a.file, a.utc_offset_minutes)


if __name__ == "__main__":
    main()
