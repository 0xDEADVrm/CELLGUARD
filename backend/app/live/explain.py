"""Structured, explainable evidence for live detections (v2.4).

Every live alert carries ``telemetry.explanation``: what fired, on which measurements, against which baseline,
how confident the rule is (a *heuristic rule score*, never a probability of malicious activity), what is known to
cause false positives and how an analyst can verify it. ``RULES`` is the single catalogue the API, the UI and the
documentation read.
"""
from __future__ import annotations

CONFIDENCE_SCORE = {"low": 0.3, "medium": 0.6, "high": 0.8}
SCORE_NOTE = ("Heuristic rule score in [0, 1] from the rule's evidence strength. Not a calibrated probability and not "
              "a probability that the activity is malicious.")

RULES: dict[str, dict] = {
    "unknown_cell": {
        "category": "NETWORK_IDENTITY", "title": "Serving cell absent from the reference list",
        "description": "The phone camped on a cell whose global identity is not in the reference list loaded for its "
                       "network (PLMN). Evaluated only when a reference list for that PLMN exists.",
        "limitations": ["Reference lists (OpenCelliD, CSV imports) are incomplete and out of date; new cells are "
                        "deployed routinely.", "Absence from a database alone never indicates malicious activity, so "
                        "this rule never exceeds LOW severity on its own."],
        "verification": ["Fetch a fresh OpenCelliD area or import an up-to-date CSV and check again.",
                         "Check whether other phones (other networks too) see the same cell at the same place.",
                         "Look for co-occurring indicators (downgrade, identity conflict, very strong signal)."]},
    "identity_conflict": {
        "category": "NETWORK_IDENTITY", "title": "Cell parameters differ from the reference",
        "description": "The global cell identity matches the reference but PCI, ARFCN or TAC differ.",
        "limitations": ["Operators re-plan PCI and TAC; an old reference list produces this routinely."],
        "verification": ["Check the reference's last-updated date.", "Re-import the reference for the area.",
                         "Compare with a second device."]},
    "rat_downgrade": {
        "category": "NETWORK_IDENTITY", "title": "Fallback from 4G/5G to 2G",
        "description": "The phone was on 4G/5G within 10 minutes and is now registered on 2G.",
        "limitations": ["Coverage gaps, voice fallback and network maintenance cause most downgrades.",
                        "Some phones are configured to prefer 2G/3G."],
        "verification": ["Check whether 4G/5G coverage normally exists at this place (your baseline, other phones).",
                         "Repeat at the same place; note whether the phone returns to 4G/5G quickly."]},
    "rsrp_jump": {
        "category": "RF_ANOMALY", "title": "Serving-cell RSRP deviates from this device's history",
        "description": "RSRP differs from this phone's median on the same cell by >15 dB and >4 robust σ.",
        "limitations": ["Movement, indoor/outdoor transitions, body loss and cell load explain most jumps.",
                        "Handset RSRP accuracy is ±6 dB (3GPP TS 36.133 / 38.133)."],
        "verification": ["Check whether the phone moved (GPS track) when it happened.",
                         "Compare with a second device at the same spot."]},
    "abnormal_rsrq": {
        "category": "RF_ANOMALY", "title": "RSRQ deviates from the cell's baseline",
        "description": "RSRQ differs from the cell baseline by >6 dB and >4 robust σ while RSRP is normal, which "
                       "points to interference or load rather than distance.",
        "limitations": ["Cell load (busy hour) lowers RSRQ legitimately.", "Baselines from few samples are weak."],
        "verification": ["Check the time of day against the baseline's samples.",
                         "With an SDR sensor, look for a noise-floor rise on the band."]},
    "pci_conflict": {
        "category": "NETWORK_IDENTITY", "title": "Two cells share PCI and channel nearby",
        "description": "Two different cell identities were observed with the same PCI on the same ARFCN within 2 km. "
                       "Operators plan PCIs to avoid this (PCI confusion); an impersonating cell may reuse a PCI.",
        "limitations": ["PCI reuse is normal at larger distances; GPS error and site positions are approximate.",
                        "Modems sometimes misreport identities for weak cells."],
        "verification": ["Check both cells in the reference list and their positions.",
                         "Re-measure at the place where both were seen."]},
    "cell_identity_change": {
        "category": "NETWORK_IDENTITY", "title": "Serving cell changed while the phone was stationary",
        "description": "The serving cell changed to a cell this phone had never used before, on the same RAT, while "
                       "the phone stayed within 30 m.",
        "limitations": ["Load balancing and cell reselection change the serving cell without movement.",
                        "Requires GPS on both reports; indoor GPS is often inaccurate."],
        "verification": ["Check whether the new cell is in the reference list.",
                         "Watch whether the phone returns to the previous cell."]},
    "cell_flapping": {
        "category": "NETWORK_IDENTITY", "title": "Serving cell changing unusually often",
        "description": "The serving cell changed 6 or more times within 5 minutes.",
        "limitations": ["Cell-edge locations and moving vehicles cause frequent reselection."],
        "verification": ["Check the GPS track and the RSRP of the cells involved (similar levels at a cell edge)."]},
    "location_signal_inconsistency": {
        "category": "NETWORK_IDENTITY", "title": "Same cell received far apart",
        "description": "The same global cell identity was received with good signal (RSRP > -100 dBm) at two places "
                       "more than 15 km apart within 24 hours. A cell copying another cell's identity produces this.",
        "limitations": ["GPS errors (especially indoors or a stale network fix) can misplace one report.",
                        "Elevated locations and over-water paths extend coverage."],
        "verification": ["Check the reference position's source and precision.",
                         "Compare with another reference source and another device."]},
    "suspicious_neighbour": {
        "category": "NETWORK_IDENTITY", "title": "New, very strong neighbour cell",
        "description": "A neighbour cell with a PCI this phone has not seen on that channel in 7 days appeared with "
                       "very strong signal (>−70 dBm), at a place with an established neighbour history.",
        "limitations": ["New small cells and temporary sites (events) appear legitimately.",
                        "Neighbour identities are often only partially decoded."],
        "verification": ["Revisit the place; check whether the neighbour persists.",
                         "Look for a matching cell in the reference list."]},
    "combined": {
        "category": "NETWORK_IDENTITY", "title": "Multiple rogue-cell indicators",
        "description": "Two or more identity indicators, or an unknown cell with very strong signal, on one cell.",
        "limitations": ["Each input indicator has benign explanations; co-occurrence raises priority, not certainty."],
        "verification": ["Preserve the observations (attach to a case).", "Repeat with a second device.",
                         "Escalate per your incident procedure."]},
    "reporting_rate_anomaly": {
        "category": "DATA_QUALITY", "title": "Abnormal observation frequency",
        "description": "The device sent far more serving-cell records than its collection interval allows.",
        "limitations": ["Replaying a saved file or flushing a long offline queue produces bursts."],
        "verification": ["Check the agent's queue depth and mode in Live Monitor → sensor diagnostics."]},
    "sensor_integrity": {
        "category": "DATA_QUALITY", "title": "Sensor integrity warning",
        "description": "Missing sequence numbers (records the agent created but the server never received) or a "
                       "device clock far from the server's.",
        "limitations": ["Restarting the agent with a new queue file restarts its sequence."],
        "verification": ["Check the agent log and queue on the phone.", "Enable automatic date & time on the phone."]},
    "source_localization": {
        "category": "RF_ANOMALY", "title": "Transmitter position estimate (SDR)",
        "description": "≥3 fixed SDR sensors saw the same rise; a received-signal-strength position is estimated.",
        "limitations": ["Uncalibrated RSS ranging; the 95 % ellipse is the stated uncertainty."],
        "verification": ["Move or add sensors and repeat; compare ellipses."]},
}


def build(rule: str, *, severity: str, confidence: str, measurements: dict, triggered: list[str] | None = None,
          baseline: dict | None = None, evidence: list[dict] | None = None, quality: list[str] | None = None,
          replay: bool = False, extra_limitations: list[str] | None = None) -> dict:
    meta = RULES.get(rule, {"category": "NETWORK_IDENTITY", "title": rule, "description": "", "limitations": [],
                            "verification": []})
    limitations = list(meta["limitations"]) + (extra_limitations or [])
    if replay:
        limitations.insert(0, "Raised from REPLAYED data (a saved recording), not a real-time field measurement.")
    return {"rule": rule, "category": meta["category"], "rule_title": meta["title"], "description": meta["description"],
            "severity": severity, "confidence": confidence, "confidence_score": CONFIDENCE_SCORE.get(confidence, 0.3),
            "confidence_kind": "heuristic_rule_score", "confidence_note": SCORE_NOTE,
            "triggered_rules": triggered or [rule], "supporting_measurements": measurements,
            "baseline": baseline, "evidence_refs": evidence or [], "data_quality_warnings": quality or [],
            "limitations": limitations, "verification_steps": meta["verification"],
            "classification": "UNCLASSIFIED_OBSERVATION",
            "classification_note": "An observation for analyst review, not a confirmed security incident.",
            "measurement_source": "replay" if replay else "live"}
