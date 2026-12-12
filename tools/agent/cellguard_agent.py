#!/usr/bin/env python3
"""CELLGUARD live sensor agent v2.4: stdlib only, receive-only, store-and-forward.

Modes
  phone      Android + Termux + Termux:API: reads the phone's own modem cell info
             (termux-telephony-cellinfo) and location (termux-location) and posts them.
             Never reads IMSI, IMEI, phone number, SIM serial, SMS or calls.
  rtl-power  RTL-SDR: runs `rtl_power` (receive-only power sweeps) and posts every sweep.
  replay     Posts a saved file: a phone capture or walk saved with `phone --save` (cells + GPS),
             a bare termux-telephony-cellinfo list, CELLGUARD-format observations, or an rtl_power CSV.
             Replayed records are labelled measurement_source=replay and never shown as live data.
  doctor     Checks Termux:API, permissions, cell-info fields, GPS, battery settings, the queue, the
             token file and the server (no data is sent except one heartbeat).
  queue      Shows the local queue (depth, oldest record, records the server refused).

Reliability (phone and rtl-power)
  Every observation is first written to a local SQLite queue (~/.cellguard/queue.db, mode 600) with a
  sequence number and an event_id, then delivered in order. A record is deleted from the queue only after
  the server acknowledges its event_id, so network outages, server restarts, Termux being killed or the
  phone rebooting lose nothing: the next start resumes from the queue. Retries use exponential backoff with
  full jitter (capped at 5 minutes). When the queue reaches --max-queue-mb the agent pauses *collection*
  (it never deletes queued data) and keeps delivering. Ctrl+C / SIGTERM flushes and exits cleanly.

  export CELLGUARD_DEVICE_TOKEN=cgd_…            # shown once when the admin registers the device
  python3 cellguard_agent.py --server https://cellguard.example doctor
  python3 cellguard_agent.py --server https://cellguard.example phone --interval 15
  python3 cellguard_agent.py --server http://127.0.0.1:8080 rtl-power -f 925M:960M:10k -i 10 -g 30
  python3 cellguard_agent.py --server http://127.0.0.1:8080 replay samples/phone_walk_gps.json

Only use devices you own or are authorized to operate, in places where receiving is lawful.
"""
from __future__ import annotations

import argparse
import email.utils
import hashlib
import json
import os
import platform
import random
import shutil
import signal
import sqlite3
import ssl
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta

AGENT_VERSION = "2.4.0"
SCHEMA_VERSION = 2

UNAVAILABLE = {2147483647, -2147483648, 9223372036854775807}
RAT = {"gsm": "2G", "wcdma": "3G", "tdscdma": "3G", "lte": "4G", "nr": "5G"}
FORBIDDEN = {"imsi", "imei", "imeisv", "msisdn", "iccid", "subscriberid", "subscriber_id", "line1number", "meid", "esn",
             "phone_number", "sim_serial", "simserialnumber", "suci", "supi", "tmsi", "guti"}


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
            prov = str(loc.get("provider") or "").lower()
            if prov in ("gps", "network", "passive", "fused"):
                o["location_source"] = prov
            if isinstance(loc.get("elapsedMs"), (int, float)) and loc["elapsedMs"] >= 0:
                o["location_age_s"] = round(loc["elapsedMs"] / 1000.0, 1)  # Termux:API: age of the fix
        else:
            o["location_source"] = "none"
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


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def backoff_delay(attempt: int, base: float = 2.0, cap: float = 300.0, rng=random.random) -> float:
    """Exponential backoff with full jitter: uniform in [0, min(cap, base·2^attempt)]."""
    return rng() * min(cap, base * (2 ** min(attempt, 20)))


class FatalServerError(Exception):
    """The server refused the device (401/403): retrying will not help; queued data is kept."""


class Client:
    def __init__(self, server: str, token: str, insecure_http_ok: bool = False, ca_file: str | None = None,
                 timeout: float = 30):
        if not server.startswith("https://") and not insecure_http_ok and not server.startswith(("http://127.", "http://localhost")):
            raise SystemExit("refusing to send the device token over plain HTTP to a remote host (use https://)")
        self.base, self.token, self.timeout = server.rstrip("/"), token, timeout
        # --ca-file: trust your own server certificate (e.g. deploy/gen_dev_cert.sh) without disabling verification
        self.ctx = ssl.create_default_context(cafile=ca_file) if ca_file else None
        self.clock_offset_s: float | None = None  # local clock minus server clock (from the Date header)

    def post_once(self, path: str, payload: dict) -> dict:
        """One attempt. Raises FatalServerError (401/403), ValueError (413/422 batch refused) or OSError."""
        data = json.dumps(payload).encode()
        req = urllib.request.Request(self.base + path, data=data, method="POST", headers={
            "Content-Type": "application/json", "X-Device-Token": self.token,
            "User-Agent": f"cellguard-agent/{AGENT_VERSION}"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self.ctx) as r:
                self._clock(r.headers.get("Date"))
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            body = e.read()[:300].decode(errors="replace")
            if e.code in (401, 403):
                raise FatalServerError(f"server refused the device ({e.code}): {body}") from None
            if e.code in (413, 422):
                raise ValueError(f"server rejected the batch ({e.code}): {body}") from None
            raise OSError(f"HTTP {e.code}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise OSError(str(getattr(e, "reason", e))) from None

    def _clock(self, date_header: str | None) -> None:
        if not date_header:
            return
        try:
            srv = email.utils.parsedate_to_datetime(date_header)
        except (TypeError, ValueError):
            return
        self.clock_offset_s = round((datetime.now(UTC) - srv).total_seconds(), 1)  # ±1 s resolution

    def post(self, path: str, payload: dict, tries: int = 5) -> dict:
        """Post with retries (jittered backoff). Used by replay; live modes go through the queue instead."""
        for i in range(tries):
            try:
                return self.post_once(path, payload)
            except FatalServerError as e:
                raise SystemExit(str(e)) from None
            except ValueError as e:
                raise SystemExit(str(e)) from None
            except OSError as e:
                wait = backoff_delay(i, cap=60)
                print(f"post failed ({e}); retry in {wait:.1f}s", file=sys.stderr)
                time.sleep(wait)
        raise SystemExit("giving up after repeated failures")


def event_id_for(device_hint: str, seq: int, rec: dict) -> str:
    body = json.dumps(rec, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(f"{device_hint}|{seq}|{body}".encode()).hexdigest()[:40]


class Queue:
    """Persistent store-and-forward queue (SQLite). Sequence numbers are AUTOINCREMENT, so they never repeat even
    after records are deleted; event_ids are derived from the sequence number and the record."""

    def __init__(self, path: str, device_hint: str):
        self.path, self.hint = os.path.expanduser(path), device_hint
        d = os.path.dirname(self.path)
        if d:
            os.makedirs(d, mode=0o700, exist_ok=True)
        new = not os.path.exists(self.path)
        self.db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        if new:
            os.chmod(self.path, 0o600)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")  # survive power loss / Termux being killed
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS q (seq INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT UNIQUE, kind TEXT NOT NULL,
                created_at TEXT NOT NULL, payload TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT);
            CREATE TABLE IF NOT EXISTS refused (seq INTEGER PRIMARY KEY, event_id TEXT, kind TEXT, created_at TEXT,
                payload TEXT, reason TEXT, refused_at TEXT);
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);""")

    def put(self, kind: str, records: list[dict]) -> list[int]:
        seqs = []
        self.db.execute("BEGIN IMMEDIATE")
        try:
            for r in records:
                cur = self.db.execute("INSERT INTO q (kind, created_at, payload) VALUES (?, ?, '{}')", (kind, now_iso()))
                seq = cur.lastrowid
                rec = dict(r, seq=seq) if kind == "cells" else dict(r)
                eid = event_id_for(self.hint, seq, rec)
                if kind == "cells":
                    rec["event_id"] = eid
                self.db.execute("UPDATE q SET event_id = ?, payload = ? WHERE seq = ?", (eid, json.dumps(rec), seq))
                seqs.append(seq)
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        return seqs

    def peek(self, kind: str, limit: int) -> list[tuple[int, str, dict]]:
        rows = self.db.execute("SELECT seq, event_id, payload FROM q WHERE kind = ? ORDER BY seq LIMIT ?",
                               (kind, limit)).fetchall()
        return [(s, e, json.loads(p)) for s, e, p in rows]

    def ack(self, event_ids) -> int:
        ids = list(event_ids)
        n = 0
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            n += self.db.execute(f"DELETE FROM q WHERE event_id IN ({','.join('?' * len(chunk))})", chunk).rowcount
        return n

    def ack_seqs(self, seqs) -> int:
        seqs = list(seqs)
        return self.db.execute(f"DELETE FROM q WHERE seq IN ({','.join('?' * len(seqs))})", seqs).rowcount if seqs else 0

    def fail(self, seqs, err: str) -> None:
        for s in seqs:
            self.db.execute("UPDATE q SET attempts = attempts + 1, last_error = ? WHERE seq = ?", (err[:200], s))

    def refuse(self, seq: int, reason: str) -> None:
        """Move a record the server refuses outright (HTTP 422 for that single record) out of the delivery path.
        It stays on the phone (table `refused`, shown by `queue`) instead of being deleted."""
        self.db.execute("BEGIN IMMEDIATE")
        self.db.execute("INSERT OR REPLACE INTO refused SELECT seq, event_id, kind, created_at, payload, ?, ? FROM q "
                        "WHERE seq = ?", (reason[:300], now_iso(), seq))
        self.db.execute("DELETE FROM q WHERE seq = ?", (seq,))
        self.db.execute("COMMIT")

    def depth(self, kind: str | None = None) -> int:
        if kind:
            return self.db.execute("SELECT COUNT(*) FROM q WHERE kind = ?", (kind,)).fetchone()[0]
        return self.db.execute("SELECT COUNT(*) FROM q").fetchone()[0]

    def refused_count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM refused").fetchone()[0]

    def oldest(self) -> str | None:
        r = self.db.execute("SELECT created_at FROM q ORDER BY seq LIMIT 1").fetchone()
        return r[0] if r else None

    def size_bytes(self) -> int:
        return sum(os.path.getsize(p) for p in (self.path, self.path + "-wal") if os.path.exists(p))

    def get_meta(self, k: str, default=None):
        r = self.db.execute("SELECT value FROM meta WHERE key = ?", (k,)).fetchone()
        return json.loads(r[0]) if r else default

    def set_meta(self, k: str, v) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (k, json.dumps(v)))

    def close(self) -> None:
        try:
            self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            self.db.close()


ENDPOINT = {"cells": "/api/live/ingest/cells", "sweeps": "/api/live/ingest/sweeps"}


class Forwarder:
    """Delivers the queue in order. Never deletes a record the server has not acknowledged."""

    def __init__(self, cl: Client, q: Queue, batch: int = 200, log=print):
        self.cl, self.q, self.batch, self.log = cl, q, batch, log
        self.failures, self.next_try, self.offline_since, self.last_error = 0, 0.0, None, None
        self.sent = self.duplicates = self.rejected = 0
        self.last_success = None
        self.fatal: str | None = None

    def due(self) -> bool:
        return self.fatal is None and time.monotonic() >= self.next_try

    def _failed(self, err: str) -> None:
        self.failures += 1
        self.last_error = err
        self.offline_since = self.offline_since or now_iso()
        wait = backoff_delay(self.failures)
        self.next_try = time.monotonic() + wait
        self.log(f"delivery failed ({err}); {self.q.depth()} queued, retry in {wait:.0f}s", file=sys.stderr)

    def flush(self, deadline: float | None = None) -> bool:
        """Deliver until the queue is empty, a failure occurs or the deadline passes. True if the queue emptied."""
        for kind in ("cells", "sweeps"):
            size = self.batch if kind == "cells" else 20
            while True:
                if deadline is not None and time.monotonic() > deadline:
                    return False
                rows = self.q.peek(kind, size)
                if not rows:
                    break
                if kind == "cells":
                    payload = {"schema_version": SCHEMA_VERSION, "batch_id": uuid.uuid4().hex,
                               "observations": [r for _, _, r in rows]}
                else:
                    payload = {"sweeps": [r for _, _, r in rows]}
                try:
                    res = self.cl.post_once(ENDPOINT[kind], payload)
                except FatalServerError as e:
                    self.fatal = str(e)
                    self.log(f"{e}. Queued data is kept ({self.q.depth()} records); fix the token and restart.",
                             file=sys.stderr)
                    return False
                except ValueError as e:
                    if len(rows) > 1:  # find the offending record: retry in smaller batches
                        size = max(1, len(rows) // 2)
                        continue
                    self.q.refuse(rows[0][0], str(e))
                    self.rejected += 1
                    self.log(f"server refused record #{rows[0][0]} (kept locally, see `queue`): {e}", file=sys.stderr)
                    continue
                except OSError as e:
                    self.q.fail([s for s, _, _ in rows], str(e))
                    self._failed(str(e))
                    return False
                acked = res.get("acked_event_ids")
                if kind == "cells" and isinstance(acked, list):
                    done = self.q.ack(acked)
                    if done < len(rows):  # a server that did not acknowledge everything: keep the rest
                        self.log(f"server acknowledged {done}/{len(rows)} records; the rest stay queued",
                                 file=sys.stderr)
                        if done == 0:
                            self._failed("no records acknowledged")
                            return False
                else:  # sweeps, or a pre-2.4 server: HTTP 200 means the batch was processed
                    self.q.ack_seqs([s for s, _, _ in rows])
                self.sent += res.get("accepted", len(rows)) or 0
                self.duplicates += res.get("duplicates", 0) or 0
                self.rejected += res.get("rejected", 0) or 0
                if self.failures:
                    self.log(f"delivery restored after {self.failures} failed attempt(s)")
                self.failures, self.offline_since, self.next_try, self.last_error = 0, None, 0.0, None
                self.last_success = now_iso()
                self.last_result = res
        return True


def _termux(cmd: list[str], timeout: float = 60):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"{cmd[0]} failed: {r.stderr.strip()[:200]}")
    out = json.loads(r.stdout or "null")
    if isinstance(out, dict) and out.get("error") and "latitude" not in out:
        raise RuntimeError(f"{cmd[0]}: {str(out.get('error'))[:200]}")  # e.g. permission missing
    return out


def read_location(provider: str) -> dict | None:
    """GPS fix first (needs the phone's location switched on and the Termux:API app allowed 'precise' location),
    then the network/last-known position. Returns termux-location JSON or None."""
    attempts = [("gps", "once"), ("network", "last")] if provider == "gps" else [(provider, "last")]
    for prov, req in attempts:
        try:
            loc = _termux(["termux-location", "-p", prov, "-r", req])
        except (RuntimeError, ValueError, subprocess.TimeoutExpired, FileNotFoundError):
            continue
        if isinstance(loc, dict) and loc.get("latitude") is not None:
            loc.setdefault("provider", prov)
            return loc
    return None


def read_battery() -> dict | None:
    try:
        b = _termux(["termux-battery-status"], timeout=15)
    except (RuntimeError, ValueError, subprocess.TimeoutExpired, FileNotFoundError):
        return None
    return {k: b.get(k) for k in ("percentage", "plugged", "status", "temperature")} if isinstance(b, dict) else None


class Transitions:
    """Marks serving-cell records whose RAT or cell identity differs from the previous serving record."""

    def __init__(self, q: Queue | None = None):
        self.q = q
        self.prev = q.get_meta("last_serving") if q else None

    def mark(self, obs: list[dict]) -> None:
        for o in obs:
            if not o.get("registered"):
                continue
            cur = [o.get("rat"), o.get("mcc"), o.get("mnc"), o.get("cell_identity"), o.get("pci")]
            if self.prev and cur != self.prev:
                if self.prev[0] != cur[0]:
                    o["transition"] = f"rat:{self.prev[0]}>{cur[0]}"
                elif self.prev[3] != cur[3] or self.prev[4] != cur[4]:
                    o["transition"] = "cell_change"
            self.prev = cur
            if self.q:
                self.q.set_meta("last_serving", cur)
            break  # one serving record per capture (dual-SIM: the first)


class Runner:
    """Collect → enqueue → deliver loop with heartbeat, storage limit and graceful shutdown."""

    def __init__(self, cl: Client, q: Queue, interval: float, max_queue_mb: float = 50, heartbeat_every: int = 4,
                 log=print):
        self.cl, self.q, self.interval, self.log = cl, q, interval, log
        self.fw = Forwarder(cl, q, log=log)
        self.max_bytes = max_queue_mb * 2**20
        self.heartbeat_every = max(1, heartbeat_every)
        self.stop = False
        self.started = time.monotonic()
        self.cycles = self.collected = 0
        self.last_collect = None
        self.collect_errors = 0
        self.last_read_error: str | None = None
        self.status_extra: dict = {}

    def install_signals(self) -> None:
        def _h(signum, _frame):
            self.log(f"signal {signum}: flushing the queue and stopping", file=sys.stderr)
            self.stop = True
        signal.signal(signal.SIGINT, _h)
        signal.signal(signal.SIGTERM, _h)

    def storage_full(self) -> bool:
        return self.q.size_bytes() >= self.max_bytes

    def heartbeat(self) -> dict | None:
        body = {"sent_at": now_iso(), "agent_version": AGENT_VERSION, "queue_depth": self.q.depth(),
                "queue_bytes": self.q.size_bytes(), "uptime_s": round(time.monotonic() - self.started, 1),
                "interval_s": self.interval, "collected": self.collected, "sent": self.fw.sent,
                "failures": self.fw.failures, "consecutive_failures": self.fw.failures,
                "last_error": self.fw.last_error or self.last_read_error, "offline_since": self.fw.offline_since,
                "storage_full": self.storage_full(), "last_collect_at": self.last_collect,
                "last_success_at": self.fw.last_success, "platform": platform.system()} | self.status_extra
        try:
            r = self.cl.post_once("/api/live/ingest/heartbeat", body)
        except (OSError, ValueError, FatalServerError):
            return None  # heartbeats are best-effort; observations are what must not be lost
        for w in r.get("warnings") or []:
            self.log(f"server warning: {w}", file=sys.stderr)
        return r

    def run(self, collect, once: bool = False) -> None:
        """collect() → list of (kind, records). Runs until stopped; then flushes for up to 20 s."""
        try:
            while not self.stop:
                t0 = time.monotonic()
                if self.storage_full():
                    self.log(f"queue at its limit ({self.q.size_bytes() / 2**20:.1f} MB): collection paused, nothing "
                             "deleted; delivery continues", file=sys.stderr)
                    self.status_extra["storage_full"] = True
                else:
                    try:
                        for kind, recs in collect():
                            if recs:
                                self.q.put(kind, recs)
                                self.collected += len(recs)
                        self.last_collect = now_iso()
                    except (RuntimeError, ValueError, subprocess.TimeoutExpired, FileNotFoundError, OSError) as e:
                        self.collect_errors += 1
                        self.last_read_error = f"read failed: {e}"[:200]
                        self.log(self.last_read_error, file=sys.stderr)
                if self.fw.due():
                    self.fw.flush(deadline=time.monotonic() + max(self.interval, 10))
                self.cycles += 1
                if self.cycles % self.heartbeat_every == 1 or once:
                    self.heartbeat()
                if self.fw.fatal or once:
                    break
                while not self.stop and time.monotonic() - t0 < self.interval:
                    time.sleep(min(0.5, self.interval))
        finally:
            if self.fw.fatal is None:
                self.fw.next_try = 0
                self.fw.flush(deadline=time.monotonic() + 20)
            left = self.q.depth()
            self.log(f"stopped: {self.fw.sent} sent, {left} still queued in {self.q.path}"
                     + (" (they are sent at the next start)" if left else ""))
            self.q.close()


def phone_collector(provider: str, save: str | None, trans: Transitions, log=print, runner: Runner | None = None):
    def collect():
        cells = _termux(["termux-telephony-cellinfo"]) or []
        if not isinstance(cells, list):
            raise RuntimeError("termux-telephony-cellinfo returned no list (permission or Termux:API missing?)")
        loc = read_location(provider)
        obs = map_termux(cells, loc, now_iso())
        trans.mark(obs)
        if save:  # one JSON capture per line; `replay` accepts the file as a recorded walk
            with open(save, "a", encoding="utf-8") as f:
                f.write(json.dumps({"captured_at": now_iso(), "cells": cells, "location": loc}) + "\n")
        if runner is not None:
            runner.status_extra.update({"cellinfo": {"cells": len(cells), "serving": sum(1 for o in obs if o.get("registered")),
                                                     "with_rsrp": sum(1 for o in obs if o.get("rsrp") is not None)},
                                        "location": {"fix": loc is not None, "provider": (loc or {}).get("provider"),
                                                     "accuracy_m": (loc or {}).get("accuracy")}})
            if runner.cycles % runner.heartbeat_every == 0:
                bat = read_battery()
                if bat:
                    runner.status_extra["battery"] = bat
        where = (f"{loc['latitude']:.5f},{loc['longitude']:.5f} ±{loc.get('accuracy') or '?'} m ({loc.get('provider')})"
                 if loc else "NO LOCATION (cells will not be placed on the map)")
        log(f"{datetime.now(UTC):%H:%M:%S}Z queued {len(obs)} cells at {where}"
            + (f" [{next((o['transition'] for o in obs if o.get('transition')), '')}]"
               if any(o.get("transition") for o in obs) else ""))
        return [("cells", obs)]
    return collect


def run_phone(cl: Client, interval: float, once: bool, provider: str = "gps", save: str | None = None,
              queue_path: str = "~/.cellguard/queue.db", max_queue_mb: float = 50, heartbeat_every: int = 4):
    q = Queue(queue_path, cl.token[:10])
    if q.depth():
        print(f"resuming: {q.depth()} queued records from a previous run will be sent first")
    r = Runner(cl, q, interval, max_queue_mb, heartbeat_every)
    r.install_signals()
    r.run(phone_collector(provider, save, Transitions(q), runner=r), once=once)


def run_rtl_power(cl: Client, freq: str, interval: int, gain: float | None, ppm: int, once: bool,
                  queue_path: str = "~/.cellguard/queue.db", max_queue_mb: float = 50):
    cmd = ["rtl_power", "-f", freq, "-i", str(interval), "-p", str(ppm)]
    if gain is not None:
        cmd += ["-g", str(gain)]
    cmd += ["-1"] if once else []
    cmd += ["-"]
    off = local_utc_offset_minutes()
    print("running:", " ".join(cmd), f"(local UTC offset {off:+d} min)")
    q = Queue(queue_path, cl.token[:10])
    fw = Forwarder(cl, q)
    stop = {"v": False}

    def _h(signum, _frame):
        stop["v"] = True
    signal.signal(signal.SIGINT, _h)
    signal.signal(signal.SIGTERM, _h)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True)
    buf, key = [], None
    try:
        for line in proc.stdout:
            if stop["v"]:
                break
            k = ",".join(line.split(",")[:2])
            if key is not None and k != key and buf:
                q.put("sweeps", parse_rtl_power(buf, off))
                if fw.due():
                    fw.flush(deadline=time.monotonic() + interval)
                print(f"sweep {key}: queued; {q.depth()} waiting")
                buf = []
            key = k
            buf.append(line)
        if buf:
            q.put("sweeps", parse_rtl_power(buf, off))
    finally:
        proc.terminate()
        fw.next_try = 0
        fw.flush(deadline=time.monotonic() + 20)
        print(f"stopped: {q.depth()} sweeps still queued")
        q.close()


def run_replay(cl: Client, path: str, utc_offset_minutes: int):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if path.endswith(".csv"):
        sw = parse_rtl_power(text.splitlines(), utc_offset_minutes)
        for i in range(0, len(sw), 50):
            print(cl.post("/api/live/ingest/sweeps", {"sweeps": sw[i:i + 50]}))
        return
    for obs in replay_batches(text):
        recs = []
        for o in obs:
            o = dict(o, measurement_source="replay")
            o["event_id"] = "rp" + hashlib.sha256(json.dumps(o, sort_keys=True).encode()).hexdigest()[:38]
            recs.append(o)
        r = cl.post("/api/live/ingest/cells", {"schema_version": SCHEMA_VERSION, "batch_id": uuid.uuid4().hex,
                                               "observations": recs})
        print({k: r.get(k) for k in ("accepted", "rejected", "duplicates", "indicators_raised") if r.get(k) is not None})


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


def read_token(path: str | None) -> str:
    if not path:
        return os.environ.get("CELLGUARD_DEVICE_TOKEN", "").strip()
    st = os.stat(path)
    if st.st_mode & stat.S_IROTH:
        raise SystemExit(f"{path} is readable by every user on this machine; run: chmod 600 {path}")
    if st.st_mode & stat.S_IRGRP:
        print(f"warning: {path} is group-readable; consider: chmod 600 {path}", file=sys.stderr)
    with open(path, encoding="utf-8") as f:
        return f.read().strip()


def doctor(cl: Client | None, queue_path: str, token_path: str | None) -> int:
    """Field-readiness checks. Prints PASS/WARN/FAIL lines; exit code 1 if anything FAILs."""
    res = []

    def out(level, name, detail=""):
        res.append(level)
        print(f"[{level}] {name}" + (f": {detail}" if detail else ""))

    out("PASS" if sys.version_info >= (3, 9) else "FAIL", "Python", platform.python_version())
    termux = bool(os.environ.get("TERMUX_VERSION") or os.path.isdir("/data/data/com.termux"))
    out("PASS" if termux else "WARN", "Termux", os.environ.get("TERMUX_VERSION", "not detected (fine for SDR/replay)"))
    for tool in ("termux-telephony-cellinfo", "termux-location", "termux-battery-status"):
        out("PASS" if shutil.which(tool) else ("FAIL" if termux else "WARN"), f"{tool} installed",
            "" if shutil.which(tool) else "pkg install termux-api, and install the Termux:API app (same source as Termux)")
    if shutil.which("termux-telephony-cellinfo"):
        try:
            cells = _termux(["termux-telephony-cellinfo"], timeout=30) or []
            obs = map_termux(cells if isinstance(cells, list) else [], None)
            serving = [o for o in obs if o.get("registered")]
            out("PASS" if serving else "FAIL", "cell info", f"{len(cells)} cells, {len(serving)} serving"
                + ("" if serving else " — grant Termux:API the Location permission (precise), SIM must have service"))
            fields = ("mcc", "mnc", "lac_tac", "cell_identity", "pci", "arfcn", "rsrp", "rsrq", "sinr", "rssi")
            if serving:
                have = [f for f in fields if serving[0].get(f) is not None]
                miss = [f for f in fields if f not in have]
                out("PASS" if "rsrp" in have or "rssi" in have else "WARN", "serving-cell fields exposed by this phone",
                    ", ".join(have) + (f" | not exposed: {', '.join(miss)}" if miss else ""))
        except (RuntimeError, ValueError, subprocess.TimeoutExpired) as e:
            out("FAIL", "cell info", str(e)[:200])
    if shutil.which("termux-location"):
        t0 = time.monotonic()
        loc = read_location("gps")
        out("PASS" if loc and loc.get("provider") == "gps" else ("WARN" if loc else "FAIL"), "location",
            (f"{loc.get('provider')} fix ±{loc.get('accuracy')} m in {time.monotonic() - t0:.0f}s" if loc else
             "no fix: switch Location on, allow Termux:API 'precise' location, go near a window"))
    if shutil.which("termux-battery-status"):
        b = read_battery()
        out("PASS" if b else "WARN", "battery", json.dumps(b) if b else "unavailable")
    out("WARN" if termux else "PASS", "background execution",
        "run termux-wake-lock and set Termux + Termux:API to Battery → Unrestricted (Samsung: also remove them from "
        "'Sleeping apps')" if termux else "not Android")
    if token_path:
        try:
            m = stat.S_IMODE(os.stat(token_path).st_mode)
            out("PASS" if not m & 0o077 else "WARN", "token file permissions", oct(m))
        except OSError as e:
            out("FAIL", "token file", str(e))
    try:
        q = Queue(queue_path, "doctor")
        m = stat.S_IMODE(os.stat(q.path).st_mode)
        out("PASS" if not m & 0o077 else "WARN", "queue", f"{q.path} ({oct(m)}), {q.depth()} queued, "
            f"{q.refused_count()} refused, {q.size_bytes() / 2**20:.2f} MB")
        q.close()
    except (OSError, sqlite3.Error) as e:
        out("FAIL", "queue", str(e))
    if cl is not None:
        try:
            req = urllib.request.Request(cl.base + "/api/health", headers={"User-Agent": f"cellguard-agent/{AGENT_VERSION}"})
            with urllib.request.urlopen(req, timeout=15, context=cl.ctx) as r:
                cl._clock(r.headers.get("Date"))
                out("PASS", "server reachable", f"{cl.base} → HTTP {r.status}")
        except (urllib.error.URLError, OSError) as e:
            out("FAIL", "server reachable", f"{cl.base}: {getattr(e, 'reason', e)} (same Wi-Fi? HOST=0.0.0.0? firewall?)")
        else:
            try:
                hb = cl.post_once("/api/live/ingest/heartbeat", {"sent_at": now_iso(), "agent_version": AGENT_VERSION,
                                                                 "doctor": True, "platform": platform.system()})
                off = hb.get("clock_offset_s")
                out("PASS", "device token accepted", f"server time {hb.get('server_time')}")
                out("PASS" if off is None or abs(off) <= 30 else "WARN", "clock offset",
                    f"{off:+.1f} s (includes network delay)" if off is not None else "unknown")
            except FatalServerError as e:
                out("FAIL", "device token", str(e)[:200])
            except (OSError, ValueError) as e:
                out("WARN", "heartbeat", f"{e} (a pre-2.4 server has no heartbeat endpoint)")
    print(f"\n{res.count('PASS')} pass, {res.count('WARN')} warn, {res.count('FAIL')} fail")
    return 1 if "FAIL" in res else 0


def show_queue(queue_path: str) -> None:
    q = Queue(queue_path, "inspect")
    print(json.dumps({"path": q.path, "queued_cells": q.depth("cells"), "queued_sweeps": q.depth("sweeps"),
                      "oldest_queued_at": q.oldest(), "refused_by_server": q.refused_count(),
                      "size_mb": round(q.size_bytes() / 2**20, 3)}, indent=2))
    for seq, reason, at in q.db.execute("SELECT seq, reason, refused_at FROM refused ORDER BY seq DESC LIMIT 20"):
        print(f"refused #{seq} at {at}: {reason}")
    q.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--server", help="gateway base URL, e.g. https://cellguard.example (required except for `queue`)")
    ap.add_argument("--token-file", help="file holding the device token (else $CELLGUARD_DEVICE_TOKEN); chmod 600")
    ap.add_argument("--allow-http", action="store_true", help="permit plain HTTP to a non-local server (lab only)")
    ap.add_argument("--ca-file", help="PEM certificate to trust for an https:// server with its own (self-signed) certificate")
    ap.add_argument("--queue", default=os.environ.get("CELLGUARD_QUEUE", "~/.cellguard/queue.db"),
                    help="local store-and-forward queue file (default ~/.cellguard/queue.db)")
    ap.add_argument("--max-queue-mb", type=float, default=50,
                    help="pause collection (never delete) when the queue file reaches this size (default 50)")
    sub = ap.add_subparsers(dest="mode", required=True)
    p = sub.add_parser("phone")
    p.add_argument("--interval", type=float, default=15, help="seconds between captures (default 15; minimum 5)")
    p.add_argument("--once", action="store_true")
    p.add_argument("--location", choices=["gps", "network", "passive"], default="gps",
                   help="gps (default): fresh GPS fix, falling back to the network position")
    p.add_argument("--save", help="also append every capture (cells + location) to this JSON-lines file")
    p.add_argument("--heartbeat-every", type=int, default=4, help="send a health heartbeat every N captures")
    s = sub.add_parser("rtl-power")
    s.add_argument("-f", "--freq", required=True, help="start:stop:bin, e.g. 925M:960M:10k")
    s.add_argument("-i", "--interval", type=int, default=10)
    s.add_argument("-g", "--gain", type=float)
    s.add_argument("-p", "--ppm", type=int, default=0)
    s.add_argument("--once", action="store_true")
    r = sub.add_parser("replay")
    r.add_argument("file")
    r.add_argument("--utc-offset-minutes", type=int, default=0, help="for rtl_power CSV recorded in local time")
    sub.add_parser("doctor")
    sub.add_parser("queue")
    a = ap.parse_args(argv)
    if a.mode == "queue":
        return show_queue(a.queue)
    if not a.server:
        raise SystemExit("--server is required")
    tok = read_token(a.token_file)
    if a.mode == "doctor":
        cl = Client(a.server, tok, a.allow_http, a.ca_file) if tok else None
        if not tok:
            print("[FAIL] device token: none (set CELLGUARD_DEVICE_TOKEN or --token-file)")
        raise SystemExit(doctor(cl, a.queue, a.token_file) or (0 if tok else 1))
    if not tok:
        raise SystemExit("no device token (set CELLGUARD_DEVICE_TOKEN or --token-file)")
    cl = Client(a.server, tok, a.allow_http, a.ca_file)
    if a.mode == "phone":
        if a.interval < 5:
            raise SystemExit("--interval must be at least 5 seconds")
        run_phone(cl, a.interval, a.once, a.location, a.save, a.queue, a.max_queue_mb, a.heartbeat_every)
    elif a.mode == "rtl-power":
        run_rtl_power(cl, a.freq, a.interval, a.gain, a.ppm, a.once, a.queue, a.max_queue_mb)
    else:
        run_replay(cl, a.file, a.utc_offset_minutes)


if __name__ == "__main__":
    main()
