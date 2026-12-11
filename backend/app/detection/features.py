"""Sliding-window feature extraction from measurement reports.

Window = last W reports (default 5 s). Continuous features feed the ML layer; identity /
protocol flags feed the rule layer. Missing values (e.g. 2G has no RSRP) are imputed with
a documented neutral value AND exposed as a `missing_lte_metrics` flag, never silently 0.
"""
from __future__ import annotations

import numpy as np

ML_FEATURES = [
    "rsrp_residual",        # measured − predicted RSRP at reported position (dB)
    "sinr_residual",        # measured − digital-twin-predicted SINR (dB)
    "rsrq_mean", "sinr_mean",
    "rssi_minus_rsrp",      # wideband-to-RS power ratio (dB); rises with interference/noise
    "sinr_drop",            # SINR(window) − SINR(previous window)
    "rsrp_delta",           # RSRP(window) − RSRP(previous window)
    "sinr_std",
    "neighbors_mean",
]
RULE_FLAGS = ["unknown_cell", "tac_change_no_handover", "rat_downgrade", "null_cipher",
              "no_neighbors", "pci_identity_mismatch", "missing_lte_metrics"]


def window_features(reports: list[dict], k: int, allowlist: dict, w: int = 5) -> dict:
    """Features at time k using reports[k-w+1 .. k] and previous window."""
    cur = reports[max(0, k - w + 1): k + 1]
    prev = reports[max(0, k - 2 * w + 1): max(1, k - w + 1)]

    def mean(xs, key, default):
        v = [r[key] for r in xs if r.get(key) is not None]
        return float(np.mean(v)) if v else default

    rsrp = mean(cur, "RSRP", -140.0)
    pred = mean(cur, "predicted_rsrp", -110.0)
    sinr = mean(cur, "SINR", -10.0)
    rssi = mean(cur, "RSSI", -90.0)
    last = reports[k]
    known = allowlist.get((last["mcc"], last["mnc"], last["cell_identity"]))
    pci_known = allowlist.get(("pci", last["pci"], last["tac"]))
    prev_r = reports[k - 1] if k > 0 else last
    sinr_vals = [r["SINR"] for r in cur if r.get("SINR") is not None]
    feats = {
        "rsrp_residual": rsrp - pred if last.get("RSRP") is not None else 0.0,
        "sinr_residual": sinr - mean(cur, "predicted_sinr", sinr) if last.get("SINR") is not None else 0.0,
        "rsrq_mean": mean(cur, "RSRQ", -20.0),
        "sinr_mean": sinr,
        "rssi_minus_rsrp": rssi - rsrp if last.get("RSRP") is not None else 0.0,
        "sinr_drop": sinr - mean(prev, "SINR", sinr) if prev else 0.0,
        "rsrp_delta": rsrp - mean(prev, "RSRP", rsrp) if prev else 0.0,
        "sinr_std": float(np.std(sinr_vals)) if len(sinr_vals) > 1 else 0.0,
        "neighbors_mean": mean(cur, "neighbors", 0.0),
        # rule flags
        "unknown_cell": int(known is None),
        "tac_change_no_handover": int(last["tac"] != prev_r["tac"] and last["cell_identity"] == prev_r["cell_identity"]
                                      or (known is None and last["tac"] != prev_r["tac"])),
        "rat_downgrade": int(last["rat"] == "2G" and prev_r["rat"] in ("4G", "5G")
                             or (last["rat"] == "2G" and pred > -105)),
        "null_cipher": int(last["cipher"] in ("EEA0", "NEA0", "A5/0", "UEA0")),
        "no_neighbors": int(last["neighbors"] == 0),
        "pci_identity_mismatch": int(pci_known is not None and known is None
                                     and pci_known != last["cell_identity"]),
        "missing_lte_metrics": int(last.get("RSRP") is None),
    }
    return feats


def build_allowlist(sites) -> dict:
    al = {}
    for s in sites:
        for c in s.cells:
            al[(c["mcc"], c["mnc"], c["cell_identity"])] = c
            if c["rat"] in ("4G", "5G"):
                al[("pci", c["pci"], c["lac_tac"])] = c["cell_identity"]
    return al


def to_matrix(feats: list[dict]) -> np.ndarray:
    return np.array([[f[k] for k in ML_FEATURES] for f in feats], dtype=float)
