"""Red-team / blue-team scenario catalogue (spec §4.8 / Module 8).

Every scenario: resets to a known state, runs ONLY against in-process toy services, the
loopback TLS lab or synthetic telemetry, captures a timeline, runs the defensive control
and compares expected vs observed detection. Nothing is transmitted over the air and no
external host is contacted.
"""
from __future__ import annotations

import secrets
import time
from collections.abc import Callable

import numpy as np
from cryptography.hazmat.primitives import serialization

from app.crypto_lab.aead import AeadKey
from app.crypto_lab.kex import handshake
from app.crypto_lab.replay import ReplayWindow
from app.security_monitor import detectors as D
from app.security_monitor import pki, tls_lab
from app.signal import spectrum as S
from app.signal import waveforms as WF

SAFETY = "Isolated: in-process toy services, 127.0.0.1 loopback TLS, synthetic telemetry/IQ only"
VERSION = "1.0.0"


class Timeline:
    def __init__(self):
        self.t0 = time.perf_counter()
        self.events: list[dict] = []
        self.first_detection_ms: float | None = None
        self.attack_ms: float | None = None

    def add(self, actor: str, event: str, detail: dict | None = None, kind: str = "info"):
        ms = round((time.perf_counter() - self.t0) * 1e3, 3)
        if kind == "attack" and self.attack_ms is None:
            self.attack_ms = ms
        if kind == "detect" and self.first_detection_ms is None:
            self.first_detection_ms = ms
        self.events.append({"t_ms": ms, "actor": actor, "event": event, "kind": kind, "detail": detail or {}})

    @property
    def latency_ms(self):
        if self.first_detection_ms is None or self.attack_ms is None:
            return None
        return round(self.first_detection_ms - self.attack_ms, 3)


def _alert(category, severity, title, explanation, action, telemetry, confidence="high"):
    return {"category": category, "severity": severity, "title": title, "explanation": explanation,
            "recommended_action": action, "telemetry": telemetry, "confidence": confidence}


def sc_cert_failure(tl: Timeline) -> tuple[bool, list[dict]]:
    ca = pki.make_ca()
    ca_pem = ca.cert.public_bytes(serialization.Encoding.PEM)
    good = pki.issue(ca)
    tl.add("lab", "Reset: lab CA + legitimate server certificate issued", {"fingerprint": good.fingerprint})
    ok = tls_lab.run_handshake(good, ca_pem)
    tl.add("client", "Baseline TLS handshake", {k: ok.get(k) for k in ("established", "tls_version", "cipher")})
    impostor = pki.issue(None, self_signed=True)
    tl.add("red team", "Interceptor presents self-signed impostor certificate for same hostname",
           {"fingerprint": impostor.fingerprint}, "attack")
    bad = tls_lab.run_handshake(impostor, ca_pem)
    v = D.validate_certificate(impostor.cert, [ca.cert], pki.LAB_HOST, pinned_fingerprint=good.fingerprint)
    alerts = []
    if not bad.get("established"):
        tl.add("blue team", "Strict client rejected connection (fail closed)",
               {"error": bad.get("error"), "verify_message": bad.get("verify_message")}, "detect")
        alerts.append(_alert("CERTIFICATE", "high", "TLS certificate validation failure (lab)",
                             f"Client rejected certificate: {bad.get('verify_message')}; pin mismatch also detected.",
                             "Keep strict validation; investigate the interception point.",
                             {"handshake": bad, "validation": v}))
    lax = tls_lab.run_handshake(impostor, ca_pem, verify=False)
    tl.add("lesson", "Same impostor against a client with verification DISABLED",
           {"established": lax.get("established"), "note": "shows why verify_peer must never be disabled"})
    return (ok.get("established") and not bad.get("established") and not v["valid"]), alerts


def sc_replay(tl: Timeline) -> tuple[bool, list[dict]]:
    key = AeadKey("AES-256-GCM")
    win = ReplayWindow(size=64, freshness_s=30)
    tl.add("lab", "Reset: fresh session key and replay window", {"key_id": key.kid})
    accepted = []
    now = time.time()
    msgs = []
    for seq in range(1, 6):
        m = key.encrypt(f"telemetry #{seq}".encode(), aad=f"seq={seq}".encode())
        msgs.append((seq, m))
        ok, why = win.check_and_update(seq, now, now)
        accepted.append(ok)
        tl.add("client→server", f"message seq={seq}", {"accepted": ok, "reason": why})
    tl.add("red team", "Re-submit captured message seq=3", {}, "attack")
    ok3, why3 = win.check_and_update(3, now, now)
    alerts = []
    if not ok3:
        tl.add("blue team", "Replay rejected by sliding window", {"reason": why3}, "detect")
        alerts.append(_alert("PROTOCOL_SECURITY", "medium", "Replay attempt rejected (lab)",
                             f"Duplicate sequence number 3: {why3}", "No action needed; control worked. Review source.",
                             {"seq": 3, "window_highest": win.highest}))
    stale_ok, stale_why = win.check_and_update(6, now - 120, now)
    tl.add("red team", "Submit message with 120 s old timestamp", {"accepted": stale_ok, "reason": stale_why})
    return all(accepted) and not ok3 and not stale_ok, alerts


def sc_tamper(tl: Timeline) -> tuple[bool, list[dict]]:
    key = AeadKey("ChaCha20-Poly1305")
    m = key.encrypt(b"transfer lab-token=42", aad=b"hdr:v1")
    tl.add("client", "Encrypt + authenticate message", {"key_id": key.kid, "nonce": m["nonce"]})
    ct = bytearray(bytes.fromhex(m["ciphertext"]))
    ct[-1] ^= 0x01
    tl.add("red team", "Flip one ciphertext bit in transit", {"byte_index": len(ct) - 1}, "attack")
    r = key.decrypt(m["nonce"], ct.hex(), m["tag"], m["aad"])
    alerts = []
    if not r["authenticated"]:
        tl.add("blue team", "AEAD tag verification failed – plaintext withheld", {"error": r["error"]}, "detect")
        alerts.append(_alert("PROTOCOL_SECURITY", "medium", "Message tampering detected (lab)",
                             "Poly1305 authentication tag mismatch; no plaintext released.",
                             "Drop message; alert on repeated failures from the same peer.", {"nonce": m["nonce"]}))
    r_aad = key.decrypt(m["nonce"], m["ciphertext"], m["tag"], b"hdr:v2".hex())
    tl.add("red team", "Modify associated data (header) only", {"authenticated": r_aad["authenticated"]})
    return (not r["authenticated"]) and (not r_aad["authenticated"]), alerts


def sc_dns(tl: Timeline) -> tuple[bool, list[dict]]:
    known = {"api.cellguard.test": {"192.0.2.10"}, "updates.cellguard.test": {"192.0.2.20"}}
    tl.add("lab", "Reset: lab resolver baseline (RFC 5737 TEST-NET-1 addresses)", {"known": {k: sorted(v) for k, v in known.items()}})
    obs = [{"qname": "api.cellguard.test", "answers": ["192.0.2.10"], "resolver": "lab-dns", "internal": True}]
    tl.add("red team", "Lab resolver returns forged answer for updates.cellguard.test", {}, "attack")
    obs.append({"qname": "updates.cellguard.test", "answers": ["198.51.100.66"], "resolver": "lab-dns", "internal": True})
    f = D.dns_anomalies(obs, known)
    if f:
        tl.add("blue team", "Known-answer mismatch flagged", {"findings": len(f)}, "detect")
    return len(f) == 1, [_alert(x["category"], x["severity"], x["title"] + " (lab)", x["reason"], x["recommended_action"], x["telemetry"], x["confidence"]) for x in f]


def sc_arp(tl: Timeline) -> tuple[bool, list[dict]]:
    base = {"10.10.0.1": "02:00:00:00:00:01", "10.10.0.20": "02:00:00:00:00:20", "10.10.0.30": "02:00:00:00:00:30"}
    tl.add("lab", "Reset: virtual LAN ARP baseline (locally administered MACs)", {"baseline": base})
    obs = [{"ip": ip, "mac": mac} for ip, mac in base.items()]
    tl.add("red team", "Lab host 10.10.0.30 claims gateway IP (gratuitous ARP in virtual LAN)", {}, "attack")
    obs.append({"ip": "10.10.0.1", "mac": "02:00:00:00:00:30"})
    f = D.arp_anomalies(base, obs, gateway_ip="10.10.0.1")
    if f:
        tl.add("blue team", "Gateway MAC change + MAC with multiple IPs flagged", {"findings": [x["title"] for x in f]}, "detect")
    return len(f) == 2, [_alert(x["category"], x["severity"], x["title"] + " (lab)", x["reason"], x["recommended_action"], x["telemetry"], x["confidence"]) for x in f]


def sc_mitm_kex(tl: Timeline) -> tuple[bool, list[dict]]:
    ok = handshake()
    tl.add("lab", "Baseline authenticated key exchange", {"established": ok["established"]})
    tl.add("red team", "Active MITM substitutes X25519 key share", {}, "attack")
    bad = handshake(mitm_substitute_key=True)
    alerts = []
    if not bad["established"]:
        tl.add("blue team", "Transcript signature check failed against pinned identity – abort", {}, "detect")
        alerts.append(_alert("PROTOCOL_SECURITY", "high", "Key-exchange MITM detected (lab)",
                             "Server Ed25519 signature does not verify over the received transcript.",
                             "Abort session; never fall back to unauthenticated key exchange.", {"steps": bad["steps"][-2:]}))
    return ok["established"] and not bad["established"], alerts


def sc_session_token(tl: Timeline) -> tuple[bool, list[dict]]:
    sessions = {}
    tok = secrets.token_urlsafe(24)
    sessions[tok] = {"user": "lab-user", "bound_ip": "10.10.0.20", "exp": time.time() + 300, "revoked": False}
    tl.add("lab", "Toy app issues short-lived token bound to client 10.10.0.20", {"token_prefix": tok[:6] + "…"})

    def check(token, ip):
        s = sessions.get(token)
        if not s:
            return False, "unknown token"
        if s["revoked"]:
            return False, "revoked"
        if time.time() > s["exp"]:
            return False, "expired"
        if s["bound_ip"] != ip:
            return False, "session binding mismatch"
        return True, "ok"
    a = check(tok, "10.10.0.20")
    tl.add("client", "Legitimate request", {"accepted": a[0]})
    tl.add("red team", "Stolen token replayed from 10.10.0.99", {}, "attack")
    b = check(tok, "10.10.0.99")
    alerts = []
    if not b[0]:
        tl.add("blue team", "Rejected: " + b[1], {}, "detect")
        sessions[tok]["revoked"] = True
        alerts.append(_alert("PROTOCOL_SECURITY", "medium", "Session token misuse rejected (lab)",
                             f"Token presented from unexpected client: {b[1]}; token revoked.",
                             "Force re-authentication; investigate token leakage.", {"reason": b[1]}))
    c = check(tok, "10.10.0.20")
    tl.add("lab", "Original client after revocation", {"accepted": c[0], "reason": c[1]})
    return a[0] and not b[0] and not c[0], alerts


def sc_signal_injection(tl: Timeline) -> tuple[bool, list[dict]]:
    base = [S.welch_psd(WF.generate(WF.preset("clean_lte_1p4", s))[0], 1.92e6, 1024) for s in range(1, 9)]
    bdb = np.stack([b.psd_db for b in base])
    tl.add("lab", "Baseline learned from 8 synthetic clean captures", {"bins": bdb.shape[1]})
    tl.add("red team", "Synthetic capture with injected narrowband component (math only)", {}, "attack")
    x, truth = WF.generate(WF.preset("narrowband_spur", 99))
    cur = S.welch_psd(x, 1.92e6, 1024)
    regions = S.baseline_deviation(cur, bdb.mean(0), bdb.std(0))
    alerts = []
    if regions:
        tl.add("blue team", "Spectral baseline deviation detected", {"regions": regions}, "detect")
        alerts.append(_alert("RF_ANOMALY", "medium", "Unexplained narrowband spectral component (synthetic)",
                             f"{len(regions)} region(s) exceed baseline by >6 dB and z>4 — unclassified observation, "
                             "not attributed to any transmitter.", "Analyst review; compare with other captures.",
                             {"regions": regions, "truth_tone_hz": truth["tones"][0]["freq_offset_hz"]}, "medium"))
    hit = any(r["f_lo_hz"] - 2000 <= truth["tones"][0]["freq_offset_hz"] <= r["f_hi_hz"] + 2000 for r in regions)
    return hit, alerts


def sc_rogue_cell(tl: Timeline) -> tuple[bool, list[dict]]:
    from app.detection.features import build_allowlist, window_features
    from app.detection.rules import evaluate_rules
    from app.detection.telemetry import generate_sequence
    from app.ingestion.synthetic import build_network
    sites = build_network(7)
    allow = build_allowlist(sites)
    rng = np.random.default_rng(11)
    seq = generate_sequence(sites, rng, 90, "rogue_cell", 1)
    tl.add("lab", "Synthetic test UE drive through digital twin", {"device": seq.device_id, "onset_report": seq.onset})
    alerts, detected_at = [], None
    for k in range(5, len(seq.reports)):
        if k == seq.onset:
            tl.add("red team", "Synthetic rogue-cell telemetry begins (unknown identity, strong RSRP)", {}, "attack")
        hits = evaluate_rules(window_features(seq.reports, k, allow))
        corr = [h for h in hits if h["rule_id"] == "R-CORR-01"]
        if corr and detected_at is None:
            detected_at = k
            tl.add("blue team", "Rogue-cell indicator set raised", {"rules": [h["rule_id"] for h in hits],
                                                                     "report_index": k}, "detect")
            r = seq.reports[k]
            alerts.append(_alert("NETWORK_IDENTITY", "high", "Rogue-cell indicators (synthetic telemetry)",
                                 corr[0]["name"] + "; suspicious observation, not a confirmed attack.",
                                 corr[0]["action"], {"cell_identity": r["cell_identity"], "tac": r["tac"],
                                                     "rat": r["rat"], "cipher": r["cipher"], "rules": [h["rule_id"] for h in hits]}))
    tl.add("metric", "Detection latency in reports (1 s period)",
           {"latency_reports": None if detected_at is None else detected_at - seq.onset})
    return detected_at is not None and detected_at >= seq.onset, alerts


def sc_cell_identity_change(tl: Timeline) -> tuple[bool, list[dict]]:
    from app.detection.features import build_allowlist, window_features
    from app.detection.rules import evaluate_rules
    from app.detection.telemetry import generate_sequence
    from app.ingestion.synthetic import build_network
    sites = build_network(7)
    allow = build_allowlist(sites)
    seq = generate_sequence(sites, np.random.default_rng(5), 80, "pci_conflict", 2)
    tl.add("lab", "Synthetic UE; topology allowlist loaded", {"cells": len(allow)})
    alerts = []
    for k in range(5, len(seq.reports)):
        if k == seq.onset:
            tl.add("red team", "Known PCI now reported with unexpected global identity", {}, "attack")
        hits = evaluate_rules(window_features(seq.reports, k, allow))
        if any(h["rule_id"] == "R-ID-03" for h in hits):
            tl.add("blue team", "PCI/identity mismatch flagged", {"report_index": k}, "detect")
            alerts.append(_alert("NETWORK_IDENTITY", "medium", "Cell identity transition not in topology (synthetic)",
                                 "PCI matches a known cell but the global identity does not.",
                                 "Check database freshness / PCI confusion before escalation.",
                                 {"cell_identity": seq.reports[k]["cell_identity"], "pci": seq.reports[k]["pci"]}, "medium"))
            return k >= seq.onset, alerts
    return False, alerts


def sc_auth_failures(tl: Timeline) -> tuple[bool, list[dict]]:
    ev = [{"t": i * 2.0, "source": "10.10.0.20", "outcome": "success" if i % 7 else "failure"} for i in range(20)]
    tl.add("lab", "Normal login pattern on toy app", {"events": len(ev)})
    tl.add("red team", "Credential-guessing burst from 10.10.0.99", {}, "attack")
    ev += [{"t": 40 + i * 0.5, "source": "10.10.0.99", "outcome": "failure"} for i in range(8)]
    f = D.auth_failure_anomalies(ev)
    if f:
        tl.add("blue team", "Failure burst detected", {"source": f[0]["telemetry"]["source"]}, "detect")
    return len(f) == 1 and f[0]["telemetry"]["source"] == "10.10.0.99", [
        _alert(x["category"], x["severity"], x["title"] + " (lab)", x["reason"], x["recommended_action"], x["telemetry"], x["confidence"]) for x in f]


def sc_signal_degradation(tl: Timeline) -> tuple[bool, list[dict]]:
    x0, t0 = WF.generate(WF.preset("clean_lte_1p4", 4))
    a0 = S.analyze(x0, 1.92e6, 1842.5e6)
    tl.add("lab", "Baseline synthetic capture", {"noise_floor_dbfs_hz": a0["noise_floor"]["density_dbfs_per_hz"]})
    tl.add("red team", "Synthetic wideband noise rise (+22 dB, mathematical only)", {}, "attack")
    x1, _ = WF.generate(WF.preset("wideband_noise_rise", 4))
    a1 = S.analyze(x1, 1.92e6, 1842.5e6)
    rise = a1["noise_floor"]["density_dbfs_per_hz"] - a0["noise_floor"]["density_dbfs_per_hz"]
    alerts = []
    if rise > 6:
        tl.add("blue team", f"Noise floor rose {rise:.1f} dB vs baseline", {"rise_db": rise}, "detect")
        alerts.append(_alert("RF_ANOMALY", "medium", "Noise-floor rise (synthetic)",
                             f"Estimated noise density increased {rise:.1f} dB (±{a1['noise_floor']['uncertainty_db']:.2f} dB). "
                             "Benign causes (receiver gain change, nearby equipment) must be ruled out.",
                             "Check receiver configuration; correlate with SINR trends.", {"rise_db": rise}, "medium"))
    return abs(rise - 22.0) < 1.0, alerts


CATALOG: dict[str, dict] = {
    "cert_validation_failure": {"name": "Certificate validation failure", "fn": sc_cert_failure,
                                "observe": "Client receives a deliberately untrusted certificate over loopback TLS 1.3.",
                                "defense": "Strict TLS validation (chain + hostname + pin) and clear error reporting."},
    "mitm_key_exchange": {"name": "MITM on key exchange", "fn": sc_mitm_kex,
                          "observe": "Attacker substitutes the server's X25519 key share.",
                          "defense": "Signed transcript verified against pinned Ed25519 identity."},
    "replay_attempt": {"name": "Replay attempt", "fn": sc_replay,
                       "observe": "A previously accepted lab message is submitted again; a stale message is sent.",
                       "defense": "Sequence-number sliding window + timestamp freshness."},
    "message_tampering": {"name": "Message tampering", "fn": sc_tamper,
                          "observe": "Ciphertext or header is modified in transit.",
                          "defense": "AEAD (ChaCha20-Poly1305) integrity verification, fail closed."},
    "dns_anomaly": {"name": "DNS anomaly", "fn": sc_dns,
                    "observe": "Lab resolver returns an unexpected answer.",
                    "defense": "Known-answer comparison / independent validation."},
    "arp_anomaly": {"name": "ARP mapping change", "fn": sc_arp,
                    "observe": "Virtual-LAN host claims the gateway IP.",
                    "defense": "ARP baseline + multi-IP MAC correlation (not proof on its own)."},
    "session_token_misuse": {"name": "Session token misuse", "fn": sc_session_token,
                             "observe": "Stolen token replayed from another lab client.",
                             "defense": "Short-lived, client-bound tokens with revocation."},
    "auth_failure_burst": {"name": "Authentication failures", "fn": sc_auth_failures,
                           "observe": "Burst of failed logins against toy app.",
                           "defense": "Sliding-window failure detection + lockout."},
    "signal_anomaly_injection": {"name": "Signal anomaly injection (synthetic)", "fn": sc_signal_injection,
                                 "observe": "Synthetic spectrum gains an unexplained narrowband component.",
                                 "defense": "Learned spectral baseline + z-score thresholding + analyst review."},
    "signal_degradation": {"name": "Signal degradation (synthetic)", "fn": sc_signal_degradation,
                           "observe": "Synthetic noise floor rises by 22 dB.",
                           "defense": "Calibrated noise-floor estimator with uncertainty."},
    "rogue_cell_indicators": {"name": "Rogue-cell indicators (synthetic)", "fn": sc_rogue_cell,
                              "observe": "Test UE reports an unknown, unusually strong cell with new TAC.",
                              "defense": "Topology allowlist + corroborated indicator rule set."},
    "cell_identity_change": {"name": "Cell identity change (synthetic)", "fn": sc_cell_identity_change,
                             "observe": "Known PCI is reported with an unexpected global cell identity.",
                             "defense": "Allowlisted topology + transition rules."},
}


def run(key: str) -> dict:
    sc = CATALOG[key]
    tl = Timeline()
    fn: Callable = sc["fn"]
    passed, alerts = fn(tl)
    return {"scenario": key, "name": sc["name"], "version": VERSION, "safety_scope": SAFETY,
            "expected_detection": sc["defense"], "passed": bool(passed),
            "observed_detection": "; ".join(e["event"] for e in tl.events if e["kind"] == "detect") or "none",
            "detection_latency_ms": tl.latency_ms, "timeline": tl.events, "alerts": alerts}
