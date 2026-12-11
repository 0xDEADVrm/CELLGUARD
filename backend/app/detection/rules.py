"""Transparent rule layer (first line of detection, spec §4.7).

Rules output *indicators*, not verdicts. Every hit carries the rule id/version, the
evidence values and a recommended defensive action. A rogue-cell indicator is only
raised to HIGH when several independent indicators corroborate each other.
"""
from __future__ import annotations

RULESET_VERSION = "1.1.0"

RULES = [
    {"id": "R-ID-01", "name": "Cell identity not in authorized topology", "category": "NETWORK_IDENTITY",
     "severity": "medium", "flag": "unknown_cell",
     "action": "Correlate with neighbour reports and site database; confirm whether a new cell was commissioned."},
    {"id": "R-SEC-01", "name": "Null ciphering indicated", "category": "PROTOCOL_SECURITY", "severity": "high",
     "flag": "null_cipher",
     "action": "Treat session as unprotected; verify network configuration; preserve telemetry as evidence."},
    {"id": "R-ID-02", "name": "RAT downgrade to 2G with good LTE coverage predicted", "category": "NETWORK_IDENTITY",
     "severity": "medium", "flag": "rat_downgrade",
     "action": "Check for LTE outage on serving site; consider 2G-disable policy on test devices."},
    {"id": "R-ID-03", "name": "PCI reported with mismatching global cell identity", "category": "NETWORK_IDENTITY",
     "severity": "medium", "flag": "pci_identity_mismatch",
     "action": "Check for PCI confusion/collision or database staleness before suspecting impersonation."},
    {"id": "R-ID-04", "name": "TAC change without handover / with unknown cell", "category": "NETWORK_IDENTITY",
     "severity": "low", "flag": "tac_change_no_handover",
     "action": "Review tracking-area configuration and neighbouring cell TACs."},
]


def evaluate_rules(f: dict) -> list[dict]:
    hits = []
    for r in RULES:
        if f.get(r["flag"]):
            hits.append({"rule_id": r["id"], "name": r["name"], "category": r["category"],
                         "severity": r["severity"], "action": r["action"]})
    # Continuous-value rules
    if (f["sinr_residual"] < -12 or f["sinr_drop"] < -10) and abs(f["rsrp_residual"]) < 12 and abs(f["rsrp_delta"]) < 6:
        hits.append({"rule_id": "R-RF-01", "name": "SINR collapse with wideband power rise (noise/interference rise)",
                     "category": "RF_ANOMALY", "severity": "medium",
                     "action": "Inspect spectrum for wideband noise rise; compare with neighbouring probes."})
    if f["rsrp_delta"] < -12 and f["rsrp_residual"] < -15:
        hits.append({"rule_id": "R-RF-02", "name": "Abrupt reference-signal power loss", "category": "RF_ANOMALY",
                     "severity": "low", "action": "Check for blockage, site outage or antenna fault; often benign."})
    # Corroboration: rogue-cell indicator set
    rogue_ind = sum([f["unknown_cell"], f["no_neighbors"], f["null_cipher"], f["rsrp_residual"] > 10,
                     f["tac_change_no_handover"]])
    if f["unknown_cell"] and rogue_ind >= 3:
        hits.append({"rule_id": "R-CORR-01", "name": f"Rogue-cell indicator set ({rogue_ind}/5 indicators)",
                     "category": "NETWORK_IDENTITY", "severity": "high",
                     "action": "Escalate to analyst; preserve evidence; do NOT treat as confirmed until verified."})
    return hits


SEV_RANK = {"low": 0, "medium": 1, "high": 2, "critical": 3}


def top_severity(hits: list[dict]) -> str | None:
    return max((h["severity"] for h in hits), key=SEV_RANK.get, default=None)
