import pytest
from cryptography.hazmat.primitives import serialization

from app.lab.scenarios import CATALOG, run
from app.security_monitor import detectors as D
from app.security_monitor import pki, tls_lab


@pytest.mark.parametrize("key", list(CATALOG))
def test_every_scenario_detects(key):
    r = run(key)
    assert r["passed"], r["timeline"]
    assert r["detection_latency_ms"] is not None and r["detection_latency_ms"] >= 0


def test_real_tls13_loopback():
    ca = pki.make_ca()
    pem = ca.cert.public_bytes(serialization.Encoding.PEM)
    ok = tls_lab.run_handshake(pki.issue(ca), pem)
    assert ok["established"] and ok["tls_version"] == "TLSv1.3"
    bad = tls_lab.run_handshake(pki.issue(ca, expired=True), pem)
    assert not bad["established"] and bad["error"] == "certificate_verify_failed"


def test_tls_config_findings():
    f = D.check_tls_config({"min_version": "TLSv1.0", "ciphers": ["ECDHE-RSA-RC4-SHA"], "verify_peer": False})
    sev = {x["title"]: x["severity"] for x in f}
    assert sev["Certificate verification disabled"] == "critical"
    assert "Deprecated TLS version enabled" in sev and "Weak cipher suites offered" in sev


def test_arp_change_is_not_proof():
    f = D.arp_anomalies({"10.0.0.1": "02:00:00:00:00:01"}, [{"ip": "10.0.0.1", "mac": "02:00:00:00:00:09"}], "10.0.0.1")
    assert f[0]["severity"] == "high" and "Not proof" in f[0]["recommended_action"]
