"""Live interoperability check: Laravel gateway + Python engine on one database.

Drives a realistic workflow through the gateway (some steps native in PHP, some forwarded to
the engine), then verifies — with the *Python* implementation — every hash chain the two
processes wrote together, and validates the engine-signed export bundle of evidence that the
*PHP* gateway acquired.

Usage (both services running, same database; see README "Run with the Laravel gateway"):
    python -m scripts.cross_verify --gateway http://127.0.0.1:8080
Exit status 0 = every check passed.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import secrets
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
import zipfile
from pathlib import Path

from app.core.audit import verify_audit_chain
from app.core.db import SessionLocal
from app.forensics.evidence import verify_custody_chain
from app.models import CustodyEvent, EvidenceItem
from scripts.verify_bundle import verify as verify_bundle

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, info: str = "") -> None:
    RESULTS.append((name, bool(ok), info))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {info}" if info else ""))


class Client:
    def __init__(self, base: str):
        self.base, self.token = base.rstrip("/"), None

    def req(self, method: str, path: str, body=None, files=None, raw=False):
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        data = None
        if files:
            boundary = uuid.uuid4().hex
            parts = []
            for k, v in (body or {}).items():
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
            for k, (fname, content) in files.items():
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{fname}"\r\n'
                             f"Content-Type: application/octet-stream\r\n\r\n".encode() + content + b"\r\n")
            data = b"".join(parts) + f"--{boundary}--\r\n".encode()
            headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        elif body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        r = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(r, timeout=300) as resp:
                content = resp.read()
                return resp.status, (content if raw else json.loads(content or b"null")), resp.headers
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"null"), e.headers

    def login(self, user: str, pw: str) -> None:
        self.token = None
        s, j, _ = self.req("POST", "/api/auth/login", {"username": user, "password": pw})
        assert s == 200, (s, j)
        self.token = j["access_token"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gateway", default="http://127.0.0.1:8080")
    ap.add_argument("--engine", default="http://127.0.0.1:8000")
    ap.add_argument("--admin", default="admin")
    ap.add_argument("--admin-password", default=os.environ.get("CELLGUARD_ADMIN_PASSWORD"),
                    help="password of the administrator created by `python -m app.setup` (or CELLGUARD_ADMIN_PASSWORD)")
    a = ap.parse_args()
    if not a.admin_password:
        ap.error("--admin-password (or CELLGUARD_ADMIN_PASSWORD) is required")
    gw = Client(a.gateway)
    inv_pw = "Xv-" + secrets.token_urlsafe(18)

    print("1. Gateway health and engine isolation")
    s, h, _ = gw.req("GET", "/api/health")
    check("gateway healthy and sees engine", s == 200 and h["engine"]["reachable"], h.get("framework", ""))
    try:
        code = urllib.request.urlopen(a.engine + "/api/alerts", timeout=10).status
    except urllib.error.HTTPError as e:
        code = e.code
    check("engine refuses direct (non-gateway) API calls", code == 403, f"HTTP {code}")

    print("2. Identity (native PHP: Argon2id hash written by Python app.setup, new user written by PHP)")
    gw.login(a.admin, a.admin_password)
    s, me, _ = gw.req("GET", "/api/auth/me")
    check("admin login (hash from Python setup)", s == 200 and me["role"] == "admin")
    inv = "xv-inv-" + secrets.token_hex(3)
    s, j, _ = gw.req("POST", "/api/admin/users", {"username": inv, "password": inv_pw, "role": "investigator"})
    check("admin creates a temporary investigator account", s == 200, inv)
    inv_id = j.get("id") if s == 200 else None
    gw.login(inv, inv_pw)
    s, me, _ = gw.req("GET", "/api/auth/me")
    check("gateway login + JWT", s == 200 and me["role"] == "investigator")

    print("3. Scientific work forwarded to the engine with the gateway-issued JWT")
    s, run, _ = gw.req("POST", "/api/localization/scenario", {"kind": "rogue_base_station", "seed": 7})
    check("source localization via gateway", s == 200 and run.get("status") == "localized",
          f"error {run.get('error_m') or float('nan'):.1f} m vs hidden ground truth" if s == 200 else str(run))
    alert_id = (run.get("alert_ids") or [None])[-1] if s == 200 else None

    print("4. Forensics (native PHP) on engine-created alert")
    s, case, _ = gw.req("POST", "/api/forensics/cases", {"title": "Rogue transmitter trace (lab)", "purpose": "Interop test",
                                                          "authorization_ref": "LAB-AUTH-INTEROP", "scope": "Synthetic data"})
    check("create case", s == 200, case.get("case_number", str(case)))
    cid = case["id"]
    payload = b"SIMULATED IQ capture header\x00" + bytes(range(256)) * 64
    s, ev, _ = gw.req("POST", f"/api/forensics/cases/{cid}/evidence",
                      {"description": "Synthetic IQ capture", "source": "Digital twin", "collection_method": "upload",
                       "data_status": "SIMULATED"}, files={"file": ("capture.iq", payload)})
    check("evidence upload via PHP", s == 200 and ev.get("tool", "").startswith("CELLGUARD gateway (Laravel)"), ev.get("sha256", "")[:16])
    if alert_id:
        s, ev2, _ = gw.req("POST", f"/api/forensics/cases/{cid}/evidence/from-alert/{alert_id}")
        check("evidence from engine alert", s == 200, ev2.get("evidence_number", str(ev2)))
    s, v, _ = gw.req("POST", f"/api/forensics/evidence/{ev['id']}/verify")
    check("PHP verify: hash match + custody chain", s == 200 and v["match"] and v["custody_chain"]["valid"])
    gw.req("POST", f"/api/forensics/cases/{cid}/notes", {"text": "Handed to spectrum monitoring for on-site check."})

    print("5. Engine renders report + signed bundle of PHP-acquired evidence")
    s, pdf, _ = gw.req("GET", f"/api/forensics/cases/{cid}/report.pdf", raw=True)
    check("case PDF (engine) via gateway", s == 200 and pdf[:5] == b"%PDF-", f"{len(pdf)} bytes")
    s, zbytes, hdr = gw.req("GET", f"/api/forensics/cases/{cid}/export.zip", raw=True)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "bundle.zip"
        p.write_bytes(zbytes)
        names = zipfile.ZipFile(io.BytesIO(zbytes)).namelist()
        check("export bundle signature + hashes (verify_bundle.py)", s == 200 and verify_bundle(str(p)),
              f"{len(names)} files, manifest {hdr.get('X-Manifest-SHA256', '')[:12]}…")

    print("6. Mixed-writer chains verified by BOTH implementations")
    db = SessionLocal()
    try:
        ac = verify_audit_chain(db)
        check("audit chain (Python verifier)", ac["valid"], f"{ac['checked']} events")
        ids = [e.id for e in db.query(EvidenceItem).filter(EvidenceItem.case_id == cid)]
        for eid in ids:
            actors = {c.action for c in db.query(CustodyEvent).filter(CustodyEvent.evidence_id == eid)}
            cc = verify_custody_chain(db, eid)
            check(f"custody chain evidence #{eid} (Python verifier)", cc["valid"], f"{cc['events']} events: {sorted(actors)}")
    finally:
        db.close()
    gw.login(a.admin, a.admin_password)
    s, au, _ = gw.req("GET", "/api/admin/audit?limit=5")
    check("audit chain (PHP verifier)", s == 200 and au["chain"]["valid"], f"{au['chain']['checked']} events")
    s, cust, _ = gw.req("GET", f"/api/forensics/evidence/{ev['id']}/custody")
    check("custody chain incl. engine 'accessed'/'exported' events (PHP verifier)", s == 200 and cust["chain"]["valid"],
          ", ".join(e["action"] for e in cust["events"]))

    print("7. User-activity chain (written by PHP, verified by both)")
    db = SessionLocal()
    try:
        from app.core.activity import verify as verify_activity
        av = verify_activity(db)
        check("activity chain (Python verifier)", av["valid"], f"{av['checked']} events")
    finally:
        db.close()
    s, avp, _ = gw.req("GET", "/api/admin/activity/verify")
    check("activity chain (PHP verifier)", s == 200 and avp["valid"], f"{avp.get('checked')} events")
    s, act, _ = gw.req("GET", f"/api/admin/activity?username={inv}&category=download")
    check("investigator's downloads visible to admin with SHA-256", s == 200 and act["total"] >= 2
          and all(len(i["content_sha256"] or "") == 64 for i in act["items"]), f"{act.get('total')} downloads")

    if inv_id:
        s, _, _ = gw.req("PATCH", f"/api/admin/users/{inv_id}", {"is_active": False})
        check("temporary investigator account disabled again", s == 200)

    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} interoperability checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
