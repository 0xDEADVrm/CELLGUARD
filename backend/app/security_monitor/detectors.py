"""Defensive detectors for the isolated security lab (spec §4.6 / Module 6).

Each detector returns a Finding with severity, reason, confidence, telemetry and a
recommended action. Findings are *observations*; a confirmed incident requires analyst
disposition. Inputs are lab telemetry only (no third-party traffic is ever collected).
"""
from __future__ import annotations

import ipaddress
from dataclasses import asdict, dataclass, field

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.verification import PolicyBuilder, Store, VerificationError

from app.core.timeutil import iso, utcnow

DETECTOR_VERSION = "1.0.0"


@dataclass
class Finding:
    detector: str
    severity: str
    title: str
    reason: str
    confidence: str
    recommended_action: str
    category: str = "PROTOCOL_SECURITY"
    telemetry: dict = field(default_factory=dict)
    timestamp: str = field(default_factory=lambda: iso(utcnow()))

    def dict(self):
        return asdict(self)


def validate_certificate(leaf: x509.Certificate, trust_roots: list[x509.Certificate], hostname: str,
                         pinned_fingerprint: str | None = None, intermediates=None) -> dict:
    """RFC 5280 path validation + hostname check via cryptography's X.509 verifier,
    plus key-strength and certificate-pinning checks."""
    findings: list[Finding] = []
    fp = leaf.fingerprint(hashes.SHA256()).hex()
    tele = {"subject": leaf.subject.rfc4514_string(), "issuer": leaf.issuer.rfc4514_string(),
            "not_before": iso(leaf.not_valid_before_utc), "not_after": iso(leaf.not_valid_after_utc),
            "sha256_fingerprint": fp, "hostname": hostname}
    valid_chain = True
    try:
        verifier = PolicyBuilder().store(Store(trust_roots)).build_server_verifier(x509.DNSName(hostname))
        verifier.verify(leaf, intermediates or [])
    except VerificationError as e:
        valid_chain = False
        msg = str(e)
        findings.append(Finding("cert_validation", "high", "Certificate validation failed",
                                f"Path validation error: {msg}", "high",
                                "Reject the connection (fail closed). Investigate possible interception or misconfiguration.",
                                "CERTIFICATE", tele))
    pk = leaf.public_key()
    if isinstance(pk, rsa.RSAPublicKey) and pk.key_size < 2048:
        findings.append(Finding("cert_key_strength", "medium", "Weak certificate key",
                                f"RSA-{pk.key_size} is below the 2048-bit minimum (NIST SP 800-57)", "high",
                                "Re-issue with RSA-3072 / ECDSA P-256 or stronger.", "CERTIFICATE", tele))
    if pinned_fingerprint and pinned_fingerprint != fp:
        findings.append(Finding("cert_pin", "high", "Unexpected certificate change (pin mismatch)",
                                "Presented certificate differs from the pinned/previously observed fingerprint", "medium",
                                "Verify planned rotation with the service owner before trusting the new certificate.",
                                "CERTIFICATE", {**tele, "expected_fingerprint": pinned_fingerprint}))
    return {"valid": valid_chain and not any(f.severity == "high" for f in findings),
            "chain_valid": valid_chain, "fingerprint": fp, "findings": [f.dict() for f in findings]}


def check_tls_config(cfg: dict) -> list[dict]:
    """Static TLS configuration review against TLS 1.3-first policy (RFC 8446, RFC 8996)."""
    out = []
    minv = cfg.get("min_version", "TLSv1.2")
    if minv in ("SSLv3", "TLSv1", "TLSv1.0", "TLSv1.1"):
        out.append(Finding("tls_config", "high", "Deprecated TLS version enabled",
                           f"min_version={minv}; TLS 1.0/1.1 deprecated by RFC 8996", "high",
                           "Set minimum version to TLS 1.2, prefer TLS 1.3.", telemetry=cfg))
    weak = [c for c in cfg.get("ciphers", []) if any(w in c.upper() for w in ("RC4", "3DES", "NULL", "EXPORT", "MD5", "CBC"))]
    if weak:
        out.append(Finding("tls_config", "medium", "Weak cipher suites offered", f"weak: {', '.join(weak)}", "high",
                           "Offer only AEAD suites (AES-GCM, ChaCha20-Poly1305).", telemetry=cfg))
    if not cfg.get("verify_peer", True):
        out.append(Finding("tls_config", "critical", "Certificate verification disabled",
                           "Client accepts any certificate — trivially vulnerable to MITM", "high",
                           "Enable verification (CERT_REQUIRED + hostname check).", telemetry=cfg))
    if cfg.get("hsts_max_age", 0) < 15552000 and cfg.get("is_web", False):
        out.append(Finding("tls_config", "low", "HSTS missing or short", "max-age < 180 days", "medium",
                           "Send Strict-Transport-Security with max-age >= 15552000.", telemetry=cfg))
    return [f.dict() for f in out]


def dns_anomalies(observations: list[dict], known_answers: dict[str, set[str]]) -> list[dict]:
    """Compare lab resolver answers with a known-answer baseline; flag mismatches, private-IP
    answers for public names (rebinding pattern), and answer flapping."""
    out = []
    seen: dict[str, set[str]] = {}
    for o in observations:
        name, ans = o["qname"].lower().rstrip("."), set(o["answers"])
        seen.setdefault(name, set()).update(ans)
        exp = known_answers.get(name)
        if exp is not None and not ans <= exp:
            out.append(Finding("dns_known_answer", "high", "DNS answer does not match known-answer baseline",
                               f"{name} resolved to {sorted(ans - exp)}; expected subset of {sorted(exp)}", "medium",
                               "Query an independent validating resolver (DNSSEC where available); inspect resolver config.",
                               "NETWORK_SECURITY", {**o, "expected": sorted(exp)}))
        if not o.get("internal", False) and any(ipaddress.ip_address(a).is_private for a in ans):
            out.append(Finding("dns_private_answer", "medium", "Private address returned for external name",
                               f"{name} → {sorted(ans)} (possible DNS rebinding / spoofed answer)", "medium",
                               "Block private answers for external zones at the resolver.", "NETWORK_SECURITY", o))
        if o.get("ad_flag") is False and o.get("dnssec_expected"):
            out.append(Finding("dns_dnssec", "medium", "DNSSEC validation missing", f"{name} answer not authenticated",
                               "medium", "Enable DNSSEC validation on the lab resolver.", "NETWORK_SECURITY", o))
    for name, ips in seen.items():
        if len(ips) > 4 and name not in known_answers:
            out.append(Finding("dns_flapping", "low", "Rapidly changing DNS answers", f"{name}: {len(ips)} distinct IPs",
                               "low", "Check TTLs and CDN behaviour before escalation.", "NETWORK_SECURITY",
                               {"qname": name, "ips": sorted(ips)}))
    return [f.dict() for f in out]


def arp_anomalies(baseline: dict[str, str], observations: list[dict], gateway_ip: str | None = None) -> list[dict]:
    """ARP cache baseline comparison (controlled virtual LAN only)."""
    out = []
    mac_to_ips: dict[str, set[str]] = {}
    for o in observations:
        ip, mac = o["ip"], o["mac"].lower()
        mac_to_ips.setdefault(mac, set()).add(ip)
        exp = baseline.get(ip)
        if exp and exp.lower() != mac:
            sev = "high" if ip == gateway_ip else "medium"
            out.append(Finding("arp_change", sev, "ARP mapping changed",
                               f"{ip} moved {exp} → {mac}{' (default gateway)' if ip == gateway_ip else ''}", "medium",
                               "Verify NIC/VM change; enable dynamic ARP inspection / static gateway entry in the lab. "
                               "Not proof of spoofing by itself.", "NETWORK_SECURITY", o))
    for mac, ips in mac_to_ips.items():
        if len(ips) > 1:
            out.append(Finding("arp_multi_ip", "medium", "One MAC claims several IPs",
                               f"{mac} → {sorted(ips)}", "medium",
                               "Correlate with gateway change; typical of ARP poisoning in the lab.",
                               "NETWORK_SECURITY", {"mac": mac, "ips": sorted(ips)}))
    return [f.dict() for f in out]


def route_anomalies(baseline_hops: list[str], observed_hops: list[str]) -> list[dict]:
    if observed_hops[: len(baseline_hops)] == baseline_hops and len(observed_hops) == len(baseline_hops):
        return []
    extra = [h for h in observed_hops if h not in baseline_hops]
    return [Finding("route_change", "medium" if extra else "low", "Unexpected network route",
                    f"path deviates from baseline; new hops: {extra}", "low",
                    "Compare with routing changes; an extra hop can indicate an inline interceptor.",
                    "NETWORK_SECURITY", {"baseline": baseline_hops, "observed": observed_hops}).dict()]


def auth_failure_anomalies(events: list[dict], threshold: int = 5, window_s: float = 60.0) -> list[dict]:
    """Sliding-window authentication-failure burst detection per source."""
    out = []
    by_src: dict[str, list[float]] = {}
    for e in sorted(events, key=lambda e: e["t"]):
        if e.get("outcome") != "failure":
            continue
        q = by_src.setdefault(e["source"], [])
        q.append(e["t"])
        while q and e["t"] - q[0] > window_s:
            q.pop(0)
        if len(q) == threshold:
            out.append(Finding("auth_burst", "medium", "Authentication failure burst",
                               f"{threshold} failures from {e['source']} within {window_s:g}s", "medium",
                               "Rate-limit/lock the account; check for credential stuffing in the lab app.",
                               "NETWORK_SECURITY", {"source": e["source"], "count": len(q)}).dict())
    return out
