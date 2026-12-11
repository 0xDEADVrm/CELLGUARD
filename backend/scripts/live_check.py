"""End-to-end check of a FRESH live installation (python -m app.setup, no demo data) through the gateway.

1. the admin creates analyst/investigator/viewer accounts;
2. those users open pages, view data, run analyses and download reports;
3. the admin sees each user's history (pages, views, analyses, downloads with SHA-256 of the exact
   bytes received by the user), presence and the activity chain (PHP and Python verifiers agree);
4. the admin registers a phone and four fixed SDR sensors; the sensor agent (tools/agent) posts
   Termux-format cell info and rtl_power sweeps; Live Monitor shows them and the rules fire.

    python -m scripts.live_check --gateway http://127.0.0.1:8080 --admin-password '…'
The data posted by the agent here is a recorded/synthetic sample (format test); real sensors are
needed for real observations.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np

from app.core.activity import verify as verify_activity
from app.core.db import SessionLocal
from app.localization.geo import LocalFrame
from scripts.cross_verify import RESULTS, Client, check

ROOT = Path(__file__).resolve().parents[2]
AGENT = ROOT / "tools" / "agent" / "cellguard_agent.py"
PW = "Live-Check-Pass-2026!"


def agent(server: str, token: str, *args: str) -> str:
    r = subprocess.run([sys.executable, str(AGENT), "--server", server, *args], capture_output=True, text=True,
                       env={**os.environ, "CELLGUARD_DEVICE_TOKEN": token}, timeout=120)
    if r.returncode:
        raise RuntimeError(r.stderr[-500:])
    return r.stdout


def rtl_csv(t: datetime, rng, carrier_db: float | None) -> str:
    rows = []
    for hop in range(2):
        lo = 925e6 + hop * 1e6
        p = -42 + rng.normal(0, 0.3, 200)
        if carrier_db is not None:
            f = lo + 5e3 * np.arange(200)
            p = np.where(np.abs(f - 925.5e6) < 100e3, np.maximum(p, carrier_db), p)
        rows.append(f"{t:%Y-%m-%d}, {t:%H:%M:%S}, {lo:.0f}, {lo + 1e6:.0f}, 5000.00, 16, " + ", ".join(f"{v:.2f}" for v in p))
    return "\n".join(rows) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gateway", default="http://127.0.0.1:8080")
    ap.add_argument("--admin", default="admin")
    ap.add_argument("--admin-password", required=True)
    a = ap.parse_args()
    adm = Client(a.gateway)
    adm.login(a.admin, a.admin_password)

    print("1. Fresh install: only the administrator, no demo data")
    s, ov, _ = adm.req("GET", "/api/overview")
    check("installation is live, no demo data", s == 200 and ov["installation"] == {"mode": "live", "demo_data": False})
    for u, role in (("asha", "analyst"), ("ravi", "investigator"), ("meena", "viewer")):
        s, j, _ = adm.req("POST", "/api/admin/users", {"username": u, "password": PW, "role": role})
        check(f"admin creates {role} '{u}'", s in (200, 409), str(j)[:80])

    print("2. Users work")
    an = Client(a.gateway)
    an.login("asha", PW)
    an.req("POST", "/api/activity/view", {"page": "/rf"})
    s, _, _ = an.req("POST", "/api/rf/path-loss-curve", {"f_mhz": 1800, "d_min_km": 0.05, "d_max_km": 5})
    check("analyst runs an RF analysis", s == 200, f"HTTP {s}")
    an.req("POST", "/api/activity/view", {"page": "/localization"})
    s, run, _ = an.req("POST", "/api/localization/scenario", {"kind": "rogue_base_station", "seed": 7})
    check("analyst runs a source-localization scenario", s == 200, f"HTTP {s} {str(run)[:80]}")
    an.req("POST", "/api/activity/view", {"page": "/reports"})
    s, pdf, _ = an.req("GET", "/api/reports/alerts.pdf", raw=True)
    check("analyst downloads the alert report", s == 200 and pdf[:5] == b"%PDF-", f"{len(pdf)} bytes")
    pdf_sha = hashlib.sha256(pdf).hexdigest()
    s, csv, _ = an.req("GET", "/api/reports/alerts.csv", raw=True)
    vw = Client(a.gateway)
    vw.login("meena", PW)
    vw.req("POST", "/api/activity/view", {"page": "/map"})
    vw.req("GET", "/api/network/sites")
    s, _, _ = vw.req("POST", "/api/localization/scenario", {"kind": "jammer", "seed": 1})
    check("viewer is refused an analyst action", s == 403, f"HTTP {s}")
    s, _, _ = vw.req("POST", "/api/auth/logout", {})
    s2, _, _ = vw.req("GET", "/api/auth/me")
    check("sign-out revokes the viewer's token", s == 200 and s2 == 401, f"logout {s}, then /me {s2}")

    print("3. Admin reviews every user's history")
    s, hist, _ = adm.req("GET", "/api/admin/activity?username=asha")
    cats = [i["category"] for i in reversed(hist["items"])]
    check("analyst history: login, pages, analysis, downloads", s == 200 and cats[:1] == ["login"] and
          {"page", "analyze", "download"} <= set(cats), " → ".join(cats))
    dl = [i for i in hist["items"] if i["category"] == "download" and (i["filename"] or "").endswith(".pdf")]
    check("download recorded with the SHA-256 of the bytes the user received", bool(dl) and dl[0]["content_sha256"] == pdf_sha,
          pdf_sha[:16])
    s, vh, _ = adm.req("GET", "/api/admin/activity?username=meena")
    vc = [i["category"] for i in reversed(vh["items"])]
    check("viewer history incl. denied action and sign-out", {"login", "page", "view", "denied", "logout"} <= set(vc),
          " → ".join(vc))
    s, sm, _ = adm.req("GET", "/api/admin/activity/summary")
    us = {u["username"]: u for u in sm["users"]}
    check("presence: analyst online, viewer offline after sign-out", us["asha"]["online"] and not us["meena"]["online"],
          f"online {sm['online']}/{len(sm['users'])}")
    s, pv, _ = adm.req("GET", "/api/admin/activity/verify")
    db = SessionLocal()
    try:
        av = verify_activity(db)
    finally:
        db.close()
    check("activity chain valid (PHP and Python verifiers)", pv["valid"] and av["valid"] and av["checked"] >= pv["checked"],
          f"{av['checked']} events")
    s, exp, hdr = adm.req("GET", "/api/admin/activity/export.csv", raw=True)
    check("activity CSV export", s == 200 and exp.startswith(b"id,timestamp_utc,username"), f"{exp.count(b'\n')} lines")

    print("4. Live sensors through the gateway (agent → Laravel → engine)")
    s, ph, _ = adm.req("POST", "/api/live/devices", {"name": "phone-check", "kind": "phone", "authorization_ref": "own handset"})
    check("register phone sensor (token shown once)", s == 200 and ph["token"].startswith("cgd_"))
    out = agent(a.gateway, ph["token"], "replay", str(AGENT.parent / "samples" / "termux_cellinfo.json"))
    res = json.loads(out.strip().replace("'", '"').replace("True", "true").replace("False", "false"))
    check("agent posts Termux cell info", res["accepted"] == 4 and res["rejected"] == 0, out.strip()[:120])
    lat0, lon0 = 12.9716, 77.5946
    fr = LocalFrame(lat0, lon0)
    pos = [(-1500, -1200), (1600, -1000), (200, 1700), (-1400, 1300)]
    toks = []
    for i, (e, n) in enumerate(pos):
        la, lo = fr.latlon(e, n)
        s, d, _ = adm.req("POST", "/api/live/devices", {"name": f"sdr-check-{i}", "kind": "sdr", "authorization_ref": "lab RX",
                                                         "latitude": la, "longitude": lo})
        toks.append((d["token"], np.array([e, n])))
    check("register 4 fixed SDR sensors", len(toks) == 4)
    rng = np.random.default_rng(3)
    t0 = datetime.now(UTC).replace(microsecond=0, tzinfo=None) - timedelta(minutes=20)
    emitter = np.array([250.0, -150.0])
    with tempfile.TemporaryDirectory() as td:
        for k, (tok, xy) in enumerate(toks):
            lines = [rtl_csv(t0 + timedelta(minutes=m), rng, None) for m in range(12)]
            lvl = 80 - 30 * math.log10(float(np.hypot(*(xy - emitter))))
            lines.append(rtl_csv(t0 + timedelta(minutes=15), rng, lvl))
            p = Path(td) / f"sdr{k}.csv"
            p.write_text("".join(lines))
            out = agent(a.gateway, tok, "replay", str(p))
    s, st, _ = adm.req("GET", "/api/live/status")
    det = {x["detector"] for x in st["alerts"]}
    check("Live Monitor shows sensors, reports and sweeps", s == 200 and st["counts"]["observations_total"] >= 4
          and st["counts"]["sweeps_total"] >= 52 and len(st["latest_sweeps"]) == 4, json.dumps(st["counts"]))
    check("spectrum rise + multi-sensor localization raised", {"live:spectrum_rise", "live:source_localization"} <= det,
          ", ".join(sorted(det)))
    loc = next(x for x in st["alerts"] if x["detector"] == "live:source_localization")["telemetry"]["estimate"]
    err = float(np.hypot(*(fr.to_enu(loc["lat"], loc["lon"])[:2] - emitter)))
    check("position estimate within its 95 % ellipse of the known test emitter", err <= max(150, loc["ellipse"]["semi_major_m"]),
          f"error {err:.0f} m, ellipse {loc['ellipse']['semi_major_m']:.0f} m, quality {loc['quality']}")
    s, _, _ = Client(a.gateway).req("POST", "/api/live/ingest/cells", {"observations": []})
    check("ingest without a device token is refused", s == 401, f"HTTP {s}")

    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} live-installation checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
