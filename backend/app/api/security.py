from cryptography.hazmat.primitives import serialization
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import analyst, viewer
from app.core.db import get_db
from app.security_monitor import detectors as D
from app.security_monitor import pki, tls_lab
from app.services.alerts import create_alert

router = APIRouter(prefix="/api/security", tags=["security"])


def _persist(db, findings, persist: bool):
    ids = []
    if persist:
        for f in findings:
            a = create_alert(db, category=f["category"], severity=f["severity"], title=f["title"] + " (lab)",
                             explanation=f["reason"], detector=f["detector"], detector_version=D.DETECTOR_VERSION,
                             recommended_action=f["recommended_action"], telemetry=f["telemetry"],
                             confidence=f["confidence"])
            ids.append(a.id)
    return ids


class TlsIn(BaseModel):
    scenario: str = Field("valid", pattern="^(valid|self_signed|expired|wrong_host|weak_key|verify_disabled)$")
    persist_alerts: bool = False


@router.post("/tls-handshake")
def tls(body: TlsIn, db: Session = Depends(get_db), _=Depends(analyst)):
    """Real TLS 1.3 handshake on 127.0.0.1 between a lab server and a strict client."""
    ca = pki.make_ca()
    ca_pem = ca.cert.public_bytes(serialization.Encoding.PEM)
    good = pki.issue(ca)
    cert = {"valid": good, "verify_disabled": pki.issue(None, self_signed=True),
            "self_signed": pki.issue(None, self_signed=True), "expired": pki.issue(ca, expired=True),
            "wrong_host": pki.issue(ca, host="other.cellguard.test"), "weak_key": pki.issue(ca, weak_rsa=True)}[body.scenario]
    hs = tls_lab.run_handshake(cert, ca_pem, verify=body.scenario != "verify_disabled")
    v = D.validate_certificate(cert.cert, [ca.cert], pki.LAB_HOST, pinned_fingerprint=good.fingerprint)
    findings = list(v["findings"])
    if body.scenario == "verify_disabled":
        findings += D.check_tls_config({"min_version": "TLSv1.3", "verify_peer": False})
    return {"scenario": body.scenario, "handshake": hs, "validation": v, "findings": findings,
            "alerts_created": _persist(db, findings, body.persist_alerts),
            "certificate": {"subject": cert.cert.subject.rfc4514_string(), "issuer": cert.cert.issuer.rfc4514_string(),
                            "fingerprint_sha256": cert.fingerprint,
                            "not_after": cert.cert.not_valid_after_utc.isoformat()},
            "trusted_ca_fingerprint": ca.fingerprint, "scope": "loopback 127.0.0.1 only; ephemeral lab PKI"}


class TlsCfgIn(BaseModel):
    min_version: str = "TLSv1.2"
    ciphers: list[str] = Field(default_factory=list, max_length=50)
    verify_peer: bool = True
    is_web: bool = True
    hsts_max_age: int = 0
    persist_alerts: bool = False


@router.post("/tls-config")
def tls_cfg(body: TlsCfgIn, db: Session = Depends(get_db), _=Depends(viewer)):
    f = D.check_tls_config(body.model_dump(exclude={"persist_alerts"}))
    return {"findings": f, "alerts_created": _persist(db, f, body.persist_alerts)}


class DnsIn(BaseModel):
    observations: list[dict] = Field(max_length=1000)
    known_answers: dict[str, list[str]]
    persist_alerts: bool = False


@router.post("/dns")
def dns(body: DnsIn, db: Session = Depends(get_db), _=Depends(analyst)):
    f = D.dns_anomalies(body.observations, {k: set(v) for k, v in body.known_answers.items()})
    return {"findings": f, "alerts_created": _persist(db, f, body.persist_alerts)}


class ArpIn(BaseModel):
    baseline: dict[str, str]
    observations: list[dict] = Field(max_length=5000)
    gateway_ip: str | None = None
    persist_alerts: bool = False


@router.post("/arp")
def arp(body: ArpIn, db: Session = Depends(get_db), _=Depends(analyst)):
    f = D.arp_anomalies(body.baseline, body.observations, body.gateway_ip)
    return {"findings": f, "alerts_created": _persist(db, f, body.persist_alerts)}


class RouteIn(BaseModel):
    baseline_hops: list[str]
    observed_hops: list[str]
    persist_alerts: bool = False


@router.post("/routes")
def routes(body: RouteIn, db: Session = Depends(get_db), _=Depends(analyst)):
    f = D.route_anomalies(body.baseline_hops, body.observed_hops)
    return {"findings": f, "alerts_created": _persist(db, f, body.persist_alerts)}


class AuthIn(BaseModel):
    events: list[dict] = Field(max_length=10000)
    threshold: int = Field(5, ge=2, le=100)
    window_s: float = Field(60, gt=0, le=86400)
    persist_alerts: bool = False


@router.post("/auth-failures")
def auth_failures(body: AuthIn, db: Session = Depends(get_db), _=Depends(analyst)):
    f = D.auth_failure_anomalies(body.events, body.threshold, body.window_s)
    return {"findings": f, "alerts_created": _persist(db, f, body.persist_alerts)}
