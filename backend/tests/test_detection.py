import numpy as np
import pytest

from app.detection.evaluation import binary_metrics, run_evaluation
from app.detection.features import build_allowlist, window_features
from app.detection.rules import evaluate_rules
from app.detection.telemetry import generate_sequence
from app.ingestion import identifiers as ids
from app.ingestion.synthetic import build_network


def test_binary_metrics():
    y = np.array([1, 1, 1, 0, 0, 0, 0, 1])
    p = np.array([1, 1, 0, 0, 1, 0, 0, 1])
    m = binary_metrics(y, p)
    assert (m["tp"], m["fp"], m["tn"], m["fn"]) == (3, 1, 3, 1)
    assert m["precision"] == pytest.approx(0.75) and m["recall"] == pytest.approx(0.75)
    assert m["fpr"] == pytest.approx(0.25) and m["fnr"] == pytest.approx(0.25)


def test_identifiers():
    assert ids.split_eci(ids.eci(123456, 7)) == (123456, 7)
    assert ids.lte_dl_freq_mhz(1575) == 1842.5
    assert ids.nr_arfcn_freq_mhz(ids.nr_arfcn(3500.01)) == pytest.approx(3500.01, abs=0.0075)
    assert ids.gsm900_dl_freq_mhz(62) == pytest.approx(947.4)
    with pytest.raises(ValueError):
        ids.eci(2**20, 1)
    with pytest.raises(ValueError):
        ids.validate_plmn("40", "1")


def test_synthetic_network_uses_test_plmn_and_unique_identities():
    sites = build_network(3)
    cells = [c for s in sites for c in s.cells]
    assert {(c["mcc"], c["mnc"]) for c in cells} == {("001", "01")}
    keys = [(c["rat"], c["cell_identity"]) for c in cells]
    assert len(keys) == len(set(keys))
    assert all(0 <= c["pci"] <= 503 for c in cells if c["rat"] == "4G")
    assert all(0 <= c["pci"] <= 1007 for c in cells if c["rat"] == "5G")


def test_rogue_cell_rules_fire_only_after_onset():
    sites = build_network(5)
    allow = build_allowlist(sites)
    seq = generate_sequence(sites, np.random.default_rng(3), 90, "rogue_cell", 1)
    fired = [k for k in range(5, 90) if any(h["rule_id"] == "R-CORR-01" for h in evaluate_rules(window_features(seq.reports, k, allow)))]
    assert fired and min(fired) >= seq.onset


def test_normal_sequence_has_no_identity_rules():
    sites = build_network(5)
    allow = build_allowlist(sites)
    for s in range(5):
        seq = generate_sequence(sites, np.random.default_rng(100 + s), 80, "normal", s)
        for k in range(5, 80):
            hits = evaluate_rules(window_features(seq.reports, k, allow))
            assert not any(h["category"] == "NETWORK_IDENTITY" for h in hits)


def test_quick_evaluation_protocol():
    ev = run_evaluation(seed=99, n_train=40, n_val_normal=20, n_val_anom=4, n_test_normal=20, n_test_anom=6,
                        detectors=["isolation_forest", "robust_z"])
    # threshold set on validation normals at ~1% FPR; test FPR should be of the same order
    for k in ("isolation_forest", "robust_z"):
        assert ev["results"][k]["window_raw"]["fpr"] < 0.05
        c = ev["results"][k]["combined_rules_or_ml"]
        assert c["window"]["f1"] > 0.6
        lo, hi = c["ci95"]["f1"]
        assert lo <= c["window"]["f1"] <= hi
    assert ev["results"]["rules_only"]["event"]["per_class_detection_rate"]["rogue_cell"] == 1.0
