"""API integration tests incl. RBAC, auditing and the end-to-end acceptance path (spec §12.2)."""
import hashlib
import io
import json
import zipfile

from cryptography.hazmat.primitives import serialization

from app.core.hashchain import canonical


def test_auth_required_and_bad_login(client):
    assert client.get("/api/overview").status_code == 401
    assert client.post("/api/auth/login", json={"username": "admin", "password": "wrong"}).status_code == 401


def test_rbac(client, viewer_h):
    assert client.get("/api/alerts", headers=viewer_h).status_code == 200
    assert client.post("/api/lab/scenarios/replay_attempt/run", headers=viewer_h).status_code == 403
    assert client.get("/api/admin/users", headers=viewer_h).status_code == 403
    assert client.post("/api/forensics/cases", json={"title": "x" * 5, "purpose": "abc", "authorization_ref": "abc",
                                                     "scope": "abc"}, headers=viewer_h).status_code == 403


def test_security_headers(client):
    r = client.get("/api/health")
    assert r.headers["X-Content-Type-Options"] == "nosniff" and r.headers["X-Frame-Options"] == "DENY"


def test_map_shows_only_dataset_fields(client, viewer_h):
    sites = client.get("/api/network/sites", headers=viewer_h).json()
    s = client.get(f"/api/network/sites/{sites[0]['id']}", headers=viewer_h).json()
    forbidden = ("imsi", "imei", "msisdn", "subscriber", "ip_address", "sim_")

    def keys(o):
        if isinstance(o, dict):
            for k, v in o.items():
                yield k.lower()
                yield from keys(v)
        elif isinstance(o, list):
            for v in o:
                yield from keys(v)
    assert not [k for k in keys(s) if any(f in k for f in forbidden)]
    assert s["data_status"] in ("SIMULATED", "ESTIMATED") and s["source"]["name"]
    c = s["cells"][0]
    assert c["plmn"] == "001-01" and c["last_updated"]


def test_missing_values_are_null_not_zero(client, viewer_h):
    cells = client.get("/api/signal/cells", headers=viewer_h).json()
    pts = client.get(f"/api/signal/cells/{cells[0]['id']}/measurements?metric=RSRP", headers=viewer_h).json()["points"]
    assert all((p["value"] is None) == (p["missing_reason"] is not None) for p in pts)
    assert all(p["value"] != 0 for p in pts)


def test_end_to_end_acceptance(client, admin_h, inv_h):
    # 1-2 select a virtual cell
    sites = client.get("/api/network/sites", headers=admin_h).json()
    cell = client.get(f"/api/network/sites/{sites[0]['id']}", headers=admin_h).json()["cells"][0]
    assert cell["data_status"] == "SIMULATED"
    # 3-4 load a synthetic IQ sample and verify the tone appears within bin tolerance
    cap = client.post("/api/spectrum/captures/synthetic", json={"preset": "two_tones", "seed": 3}, headers=admin_h).json()
    a = client.get(f"/api/spectrum/captures/{cap['id']}/analyze", headers=admin_h).json()
    assert all(t["within_bin_tolerance"] for t in a["ground_truth_comparison"]["tones"])
    # 5 anomaly scenario -> alert explains the changed feature
    ev = client.post("/api/anomaly/evaluate", json={"quick": True}, headers=admin_h)
    assert ev.status_code == 200
    s = client.post("/api/anomaly/stream-test", json={"kind": "rogue_cell", "seed": 4}, headers=admin_h).json()
    assert s["alert_id"] and s["latency_reports"] is not None
    alert = client.get(f"/api/alerts/{s['alert_id']}", headers=admin_h).json()
    assert alert["classification"] == "UNCLASSIFIED_OBSERVATION" and "R-" in alert["explanation"]
    # 6 tampering scenario
    t = client.post("/api/lab/scenarios/message_tampering/run", headers=admin_h).json()
    assert t["passed"] and t["alerts_created"]
    # 7 open case, attach alert record
    case = client.post("/api/forensics/cases", json={"title": "E2E case", "purpose": "acceptance test",
                                                     "authorization_ref": "TEST-AUTH", "scope": "synthetic"}, headers=inv_h).json()
    e1 = client.post(f"/api/forensics/cases/{case['id']}/evidence/from-alert/{alert['id']}", headers=inv_h).json()
    e2 = client.post(f"/api/forensics/cases/{case['id']}/evidence", headers=inv_h,
                     files={"file": ("capture-notes.txt", b"raw capture reference")},
                     data={"description": "notes", "source": "lab", "collection_method": "upload"}).json()
    assert len(e1["sha256"]) == 64 and e2["sha256"] == hashlib.sha256(b"raw capture reference").hexdigest()
    # 8 export the manifest; recompute SHA-256 and verify signature
    z = client.get(f"/api/forensics/cases/{case['id']}/export.zip", headers=inv_h)
    zf = zipfile.ZipFile(io.BytesIO(z.content))
    manifest = json.loads(zf.read("manifest.json"))
    for item in manifest["evidence"]:
        assert hashlib.sha256(zf.read(item["bundle_path"])).hexdigest() == item["sha256_at_acquisition"]
    pub = serialization.load_pem_public_key(zf.read("manifest_signing_public_key.pem"))
    pub.verify(bytes.fromhex(zf.read("manifest.sig.ed25519.hex").decode()), canonical(manifest))
    # 9 custody/audit timeline: every action has actor + UTC timestamp, chains valid
    cu = client.get(f"/api/forensics/evidence/{e2['id']}/custody", headers=inv_h).json()
    assert cu["chain"]["valid"] and [e["action"] for e in cu["events"]] == ["acquired", "exported"]
    assert all(e["actor"] and e["timestamp_utc"].endswith("Z") for e in cu["events"])
    au = client.get("/api/admin/audit", headers=admin_h).json()
    assert au["chain"]["valid"] and all(e["actor"] and e["timestamp_utc"] for e in au["events"])


def test_audit_chain_detects_tampering(client, admin_h):
    from app.core.audit import verify_audit_chain
    from app.core.db import SessionLocal
    from app.models import AuditEvent
    db = SessionLocal()
    ev = db.query(AuditEvent).order_by(AuditEvent.id).first()
    if db.get_bind().dialect.name == "postgresql":
        # On PostgreSQL the append-only trigger rejects the modification outright.
        import pytest
        from sqlalchemy.exc import DBAPIError
        ev.action = "tampered"
        with pytest.raises(DBAPIError, match="append-only"):
            db.commit()
        db.rollback()
        assert verify_audit_chain(db)["valid"] is True
        db.close()
        return
    original = ev.action
    ev.action = "tampered"
    db.commit()
    assert verify_audit_chain(db)["valid"] is False
    ev.action = original
    db.commit()
    assert verify_audit_chain(db)["valid"] is True
    db.close()


def test_evidence_file_is_read_only_and_tamper_detected(client, inv_h):
    import os
    from pathlib import Path

    from app.core.db import SessionLocal
    from app.models import EvidenceItem
    case = client.post("/api/forensics/cases", json={"title": "Tamper case", "purpose": "test", "authorization_ref": "T-1",
                                                     "scope": "synthetic"}, headers=inv_h).json()
    e = client.post(f"/api/forensics/cases/{case['id']}/evidence", headers=inv_h, files={"file": ("x.bin", b"abc")},
                    data={"description": "tamper test", "source": "lab", "collection_method": "upload"}).json()
    db = SessionLocal()
    p = Path(db.get(EvidenceItem, e["id"]).file_uri)
    assert not os.access(p, os.W_OK) or os.geteuid() == 0  # root bypasses mode bits
    p.chmod(0o600)
    p.write_bytes(b"abd")
    r = client.post(f"/api/forensics/evidence/{e['id']}/verify", headers=inv_h).json()
    assert r["match"] is False
    alerts = client.get("/api/alerts?category=FORENSICS", headers=inv_h).json()
    items = alerts["items"] if isinstance(alerts, dict) else alerts
    assert any(a["severity"] == "critical" and "integrity failure" in a["title"] for a in items)
    db.close()


def test_input_validation(client, admin_h):
    assert client.post("/api/rf/link-budget", json={"d_km": -1}, headers=admin_h).status_code == 422
    assert client.post("/api/crypto/decrypt", json={"key_id": "x", "nonce": "zz", "ciphertext": "", "tag": "00"},
                       headers=admin_h).status_code == 422
    assert client.get("/api/network/sites?bbox=1,2,3", headers=admin_h).status_code == 422


def test_opencellid_import_validates_identifiers(client, admin_h):
    from pathlib import Path
    csv = (Path(__file__).resolve().parents[2] / "samples" / "opencellid_format_sample.csv").read_bytes()
    extra = (b"LTE,001,01,4101,26001537,66,77.61,12.99,850,1,1,1700000000,1760000000,0\n"   # duplicate
             b"NR,001,01,4102,68719476736,5,77.6,12.99,850,1,1,1700000000,1760000000,0\n"   # NCI = 2^36
             b"LTE,001,01,65534,26001599,1,77.6,12.99,850,1,1,1700000000,1760000000,0\n"     # reserved TAC
             b"LTE,001,01,4101,26001600,1,0,0,850,1,1,1700000000,1760000000,0\n")           # null island
    r = client.post("/api/network/import/opencellid?license_ref=test-fictitious", headers=admin_h,
                    files={"file": ("sample.csv", csv + extra, "text/csv")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["imported"] == 5 and body["rejected"] == 6, body
    reasons = " ".join(body["reject_reasons"])
    for needle in ("ECI", "PCI", "duplicate", "NCI", "TAC", "null island"):
        assert needle in reasons, (needle, reasons)


def test_unknown_api_path_is_json_404_not_spa(client, viewer_h):
    r = client.get("/api/does-not-exist", headers=viewer_h)
    assert r.status_code == 404 and r.headers["content-type"].startswith("application/json")


def test_password_hashes_are_argon2id_phc_and_legacy_scrypt_verifies():
    from app.core.security import hash_password, needs_rehash, verify_password
    h = hash_password("Correct-Horse-9")
    assert h.startswith("$argon2id$v=19$m=65536,t=4,p=1$")
    assert verify_password("Correct-Horse-9", h) and not verify_password("wrong", h)
    assert not needs_rehash(h)
    # v1.0 scrypt format still accepted (and flagged for transparent upgrade at login)
    import base64

    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    salt = b"0123456789abcdef"
    key = Scrypt(salt=salt, length=32, n=2**14, r=8, p=1).derive(b"legacy-pw")
    legacy = f"scrypt$16384$8$1${base64.b64encode(salt).decode()}${base64.b64encode(key).decode()}"
    assert verify_password("legacy-pw", legacy) and needs_rehash(legacy)


def test_gateway_token_guard(client, monkeypatch):
    from app.main import settings
    monkeypatch.setattr(settings, "gateway_token", "gw-test-token-0123456789")
    assert client.get("/api/health").status_code == 200  # liveness stays open
    assert client.get("/api/alerts").status_code == 403
    r = client.get("/api/auth/me", headers={"X-Gateway-Token": "gw-test-token-0123456789"})
    assert r.status_code == 401  # token passes the guard; JWT still required


def test_standalone_bundle_verifier_accepts_non_ascii_manifest(client, inv_h, tmp_path):
    """Regression (found by the Laravel interop check): the signer canonicalises with
    ensure_ascii=True; scripts/verify_bundle.py must do the same or non-ASCII titles fail."""
    from scripts.verify_bundle import verify
    case = client.post("/api/forensics/cases", json={"title": "Rogue cell — σ test → site 17", "purpose": "unicode",
                                                     "authorization_ref": "TEST-AUTH", "scope": "synthetic"}, headers=inv_h).json()
    client.post(f"/api/forensics/cases/{case['id']}/evidence", headers=inv_h, files={"file": ("x.txt", b"x")},
                data={"description": "Beschreibung – naïve", "source": "lab", "collection_method": "upload"})
    p = tmp_path / "b.zip"
    p.write_bytes(client.get(f"/api/forensics/cases/{case['id']}/export.zip", headers=inv_h).content)
    assert verify(str(p))
