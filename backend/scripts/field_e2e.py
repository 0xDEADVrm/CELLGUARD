"""End-to-end field-pipeline check with real processes: agent → (outage proxy) → gateway → engine.

The phone agent runs as a separate process with a FAKE Termux (shell scripts printing termux-api JSON), so this
exercises the real collection loop, local queue, retries, heartbeats and signal-based shutdown — but the data is
synthetic. It is a software validation of the pipeline, not a field validation.

    python -m scripts.field_e2e --gateway http://127.0.0.1:8080 --admin-password '…'

Steps: register a phone, start a field session, run the agent at a 5 s interval, cut the network for ~25 s with a
TCP proxy that refuses connections (the agent keeps collecting into its queue), restore it, stop the agent with
SIGTERM, then check every capture arrived exactly once and in order, the queue is empty, the session report and
signed export verify, and a tampered export fails verification. Run only on a throw-away install.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import select
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

from app.core.db import SessionLocal
from app.models import LiveCellObservation, LiveDevice
from scripts.cross_verify import RESULTS, Client, check

ROOT = Path(__file__).resolve().parents[2]
AGENT = ROOT / "tools" / "agent" / "cellguard_agent.py"


class OutageProxy:
    """Plain TCP forwarder; while `down` it refuses new connections and drops open ones (a lost Wi-Fi link)."""

    def __init__(self, target: tuple[str, int]):
        self.target, self.down, self.conns = target, False, []
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(32)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            c, _ = self.sock.accept()
            if self.down:
                c.close()
                continue
            threading.Thread(target=self._pipe, args=(c,), daemon=True).start()

    def _pipe(self, c):
        try:
            u = socket.create_connection(self.target, timeout=10)
        except OSError:
            c.close()
            return
        self.conns.append((c, u))
        try:
            while not self.down:
                r, _, _ = select.select([c, u], [], [], 0.5)
                for s in r:
                    d = s.recv(65536)
                    if not d:
                        return
                    (u if s is c else c).sendall(d)
        except OSError:
            pass
        finally:
            c.close()
            u.close()

    def set_down(self, down: bool):
        self.down = down
        if down:
            for c, u in self.conns:
                for s in (c, u):
                    try:
                        s.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
            self.conns.clear()


FAKE = {
    "termux-telephony-cellinfo": """#!/bin/sh
N=$(cat "$CG_FAKE/n" 2>/dev/null || echo 0); echo $((N+1)) > "$CG_FAKE/n"
cat <<EOF
[{"type":"lte","registered":true,"mcc":1,"mnc":1,"tac":4242,"ci":$((7700000 + N % 2)),"pci":$((60 + N % 2)),
  "earfcn":1850,"rsrp":$((-90 - N % 7)),"rsrq":-11,"rssnr":12,"rssi":-60,"timing_advance":3},
 {"type":"lte","registered":false,"pci":201,"earfcn":1850,"rsrp":-108,"rsrq":-16}]
EOF
""",
    "termux-location": """#!/bin/sh
N=$(cat "$CG_FAKE/n" 2>/dev/null || echo 0)
echo "{\\"latitude\\":12.97$((100 + N)),\\"longitude\\":77.59$((100 + N)),\\"accuracy\\":6.0,\\"provider\\":\\"gps\\",\\"elapsedMs\\":900}"
""",
    "termux-battery-status": """#!/bin/sh
echo '{"percentage":81,"plugged":"UNPLUGGED","status":"DISCHARGING","temperature":31.0}'
""",
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gateway", default="http://127.0.0.1:8080")
    ap.add_argument("--admin", default="admin")
    ap.add_argument("--admin-password", required=True)
    ap.add_argument("--outage-s", type=float, default=25)
    a = ap.parse_args()
    host, port = a.gateway.split("//")[1].split(":")
    adm = Client(a.gateway)
    adm.login(a.admin, a.admin_password)
    name = f"e2e-phone-{int(time.time())}"
    s, dev, _ = adm.req("POST", "/api/live/devices", {"name": name, "kind": "phone", "authorization_ref": "own lab device"})
    check("register phone through gateway", s == 200 and dev.get("token", "").startswith("cgd_"), str(s))
    s, sess, _ = adm.req("POST", "/api/field/sessions", {"name": f"E2E outage {name}", "device_id": dev["id"],
                                                         "mode": "stationary", "test_area": "lab bench",
                                                         "authorization_ref": "own lab device", "interval_s": 5})
    check("start field session", s == 200 and sess.get("running"), str(s))

    work = Path(tempfile.mkdtemp(prefix="cg_e2e_"))
    bindir = work / "bin"
    bindir.mkdir()
    for n, body in FAKE.items():
        (bindir / n).write_text(body)
        (bindir / n).chmod(0o755)
    tokf = work / "token"
    tokf.write_text(dev["token"] + "\n")
    tokf.chmod(0o600)
    proxy = OutageProxy((host, int(port)))
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "CG_FAKE": str(work)}
    log = open(work / "agent.log", "w")
    p = subprocess.Popen([sys.executable, str(AGENT), "--server", f"http://127.0.0.1:{proxy.port}",
                          "--token-file", str(tokf), "--queue", str(work / "queue.db"),
                          "phone", "--interval", "5", "--heartbeat-every", "2"], env=env, stdout=log, stderr=log)
    time.sleep(16)
    proxy.set_down(True)
    t_down = time.time()
    time.sleep(a.outage_s)
    qd = subprocess.run([sys.executable, str(AGENT), "--queue", str(work / "queue.db"), "queue"],
                        capture_output=True, text=True).stdout
    depth_offline = json.loads(qd[: qd.rindex("}") + 1])["queued_cells"]
    check("agent keeps collecting into its queue while offline", depth_offline >= 6,
          f"{depth_offline} records queued after {time.time() - t_down:.0f} s offline")
    proxy.set_down(False)
    time.sleep(40)  # backoff + drain
    p.send_signal(signal.SIGTERM)
    rc = p.wait(timeout=60)
    log.close()
    check("agent exits cleanly on SIGTERM after flushing", rc == 0, f"exit {rc}")
    captures = int((work / "n").read_text())
    qd = subprocess.run([sys.executable, str(AGENT), "--queue", str(work / "queue.db"), "queue"],
                        capture_output=True, text=True).stdout
    q = json.loads(qd[: qd.rindex("}") + 1])
    check("queue drained, nothing refused", q["queued_cells"] == 0 and q["refused_by_server"] == 0, json.dumps(q)[:120])

    db = SessionLocal()
    d = db.query(LiveDevice).filter_by(name=name).one()
    rows = db.query(LiveCellObservation).filter_by(device_id=d.id).all()
    seqs = sorted(r.seq for r in rows)
    check("every capture stored exactly once (2 cells per capture)", len(rows) == 2 * captures and
          len(set(r.event_id for r in rows)) == len(rows), f"{captures} captures → {len(rows)} rows")
    check("sequence numbers contiguous (no loss, no duplicates)", seqs == list(range(seqs[0], seqs[0] + len(seqs))))
    late = [r for r in rows if r.ingest_latency_ms and r.ingest_latency_ms > a.outage_s * 500]
    check("records captured during the outage arrived later (latency shows queueing)", len(late) >= 4,
          f"{len(late)} records with latency > {a.outage_s / 2:.0f} s")
    check("provenance recorded", all(r.measurement_source == "live" and r.location_source == "gps" and r.raw_record_id
                                     for r in rows))
    check("heartbeats with diagnostics received", bool(d.last_heartbeat_at and d.diagnostics
                                                      and d.diagnostics.get("cellinfo")), str(d.agent_version))
    db.close()

    s, _, _ = adm.req("POST", f"/api/field/sessions/{sess['id']}/stop")
    s, rep, _ = adm.req("GET", f"/api/field/sessions/{sess['id']}/report")
    check("session quality report covers every record", s == 200 and rep["records"]["live"] == len(rows)
          and rep["delivery"]["rejected"] == 0,
          f"validation_kind={rep.get('validation_kind')}, gps availability={rep['gps']['availability']}, "
          f"interruptions={rep['agent']['connectivity_interruptions']}")
    s, zbytes, _ = adm.req("GET", f"/api/field/sessions/{sess['id']}/export.zip", raw=True)
    zf = zipfile.ZipFile(io.BytesIO(zbytes))
    names = set(zf.namelist())
    check("export contains raw JSONL, CSV and signed manifest",
          {"raw.jsonl", "observations.csv", "manifest.json", "manifest.sig.ed25519.hex"} <= names, ", ".join(sorted(names)))
    s, v, _ = adm.req("POST", "/api/field/verify-export", files={"file": ("export.zip", zbytes)})
    check("signed export verifies through the gateway", s == 200 and v["valid"], str(s))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as out:
        for n in zf.namelist():
            data = zf.read(n)
            if n == "observations.csv":
                data = data.replace(b"-9", b"-8", 1)
            out.writestr(n, data)
    s, v, _ = adm.req("POST", "/api/field/verify-export", files={"file": ("tampered.zip", buf.getvalue())})
    check("tampered export fails verification", s == 200 and not v["valid"],
          ", ".join(c["check"] for c in v.get("checks", []) if not c["ok"]))
    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} field-pipeline checks passed "
          f"(synthetic Termux data through real processes; not a field validation). Agent log: {work / 'agent.log'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
