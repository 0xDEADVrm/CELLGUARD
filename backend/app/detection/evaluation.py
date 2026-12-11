"""Reproducible held-out evaluation of the detection pipeline (spec §5, §6.3).

Protocol
  * Three disjoint datasets from independent RNG seeds (different devices, paths, onsets):
      train      – normal sequences only (fit scalers/models)
      validation – normal + anomalies (threshold set on validation normals at target FPR)
      test       – normal + anomalies, touched once for reporting
  * Window-level labels: 1 from the anomaly onset to the end of an anomalous sequence.
  * Event-level: an anomalous sequence is detected if an alert fires within `event_window`
    reports after onset; latency = first alert index − onset (reports are 1 s apart).
  * 95 % confidence intervals: percentile bootstrap over sequences (1000 resamples).
All numbers describe performance on this *synthetic* benchmark only.
"""
from __future__ import annotations

import time

import numpy as np

from app.detection import ml as M
from app.detection.features import ML_FEATURES, build_allowlist, to_matrix, window_features
from app.detection.rules import RULESET_VERSION, evaluate_rules
from app.detection.telemetry import ANOMALY_KINDS, generate_dataset
from app.ingestion.synthetic import build_network

W = 5


def featurize(seqs, allowlist):
    rows = []
    for si, s in enumerate(seqs):
        for k in range(W, len(s.reports)):
            f = window_features(s.reports, k, allowlist, W)
            y = int(s.label != "normal" and k >= s.onset)
            rows.append((si, k, y, s.label, f))
    return rows


def binary_metrics(y: np.ndarray, p: np.ndarray) -> dict:
    tp = int(np.sum((y == 1) & (p == 1)))
    fp = int(np.sum((y == 0) & (p == 1)))
    tn = int(np.sum((y == 0) & (p == 0)))
    fn = int(np.sum((y == 1) & (p == 0)))
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    return {"tp": tp, "fp": fp, "tn": tn, "fn": fn, "precision": prec, "recall": rec,
            "f1": 2 * prec * rec / (prec + rec) if prec + rec else 0.0,
            "fpr": fp / (fp + tn) if fp + tn else 0.0, "fnr": fn / (fn + tp) if fn + tp else 0.0,
            "accuracy": (tp + tn) / max(tp + tn + fp + fn, 1)}


def _persist(pred: np.ndarray, seq_idx: np.ndarray, n: int = 2) -> np.ndarray:
    """k-of-k persistence: alert only after n consecutive positive windows within a sequence."""
    out = np.zeros_like(pred)
    run = 0
    for i in range(len(pred)):
        if i > 0 and seq_idx[i] != seq_idx[i - 1]:
            run = 0
        run = run + 1 if pred[i] else 0
        out[i] = int(run >= n)
    return out


def _bootstrap(y, p, seq_idx, n_boot=1000, seed=0) -> dict:
    rng = np.random.default_rng(seed)
    uniq = np.unique(seq_idx)
    groups = {u: np.flatnonzero(seq_idx == u) for u in uniq}
    stats = {"precision": [], "recall": [], "f1": [], "fpr": []}
    for _ in range(n_boot):
        pick = rng.choice(uniq, size=len(uniq), replace=True)
        idx = np.concatenate([groups[u] for u in pick])
        m = binary_metrics(y[idx], p[idx])
        for k in stats:
            stats[k].append(m[k])
    return {k: [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))] for k, v in stats.items()}


def _events(rows, pred, seqs, event_window=30):
    by_seq: dict[int, list[tuple[int, int]]] = {}
    for (si, k, _y, _l, _f), p in zip(rows, pred, strict=True):
        by_seq.setdefault(si, []).append((k, int(p)))
    detected, lat, per_class, false_alarm_seqs, normal_seqs = 0, [], {}, 0, 0
    for si, s in enumerate(seqs):
        ks = by_seq.get(si, [])
        if s.label == "normal":
            normal_seqs += 1
            false_alarm_seqs += int(any(p for _, p in ks))
            continue
        hits = [k for k, p in ks if p and s.onset <= k < s.onset + event_window]
        ok = bool(hits)
        detected += ok
        per_class.setdefault(s.label, []).append(ok)
        if ok:
            lat.append(min(hits) - s.onset)
    n_anom = len(seqs) - normal_seqs
    return {"event_detection_rate": detected / max(n_anom, 1),
            "per_class_detection_rate": {k: float(np.mean(v)) for k, v in per_class.items()},
            "normal_sequences_with_false_alarm": false_alarm_seqs / max(normal_seqs, 1),
            "latency_s_median": float(np.median(lat)) if lat else None,
            "latency_s_p90": float(np.percentile(lat, 90)) if lat else None,
            "latency_s_mean": float(np.mean(lat)) if lat else None,
            "report_period_s": 1.0}


def run_evaluation(seed: int = 20261210, n_train: int = 150, n_val_normal: int = 60, n_val_anom: int = 10,
                   n_test_normal: int = 80, n_test_anom: int = 20, target_fpr: float = 0.01,
                   detectors: list[str] | None = None) -> dict:
    t0 = time.perf_counter()
    sites = build_network(seed)
    allow = build_allowlist(sites)
    train = generate_dataset(sites, seed + 1, n_train, 0)
    val = generate_dataset(sites, seed + 2, n_val_normal, n_val_anom)
    test = generate_dataset(sites, seed + 3, n_test_normal, n_test_anom)
    r_tr, r_va, r_te = featurize(train, allow), featurize(val, allow), featurize(test, allow)
    x_tr = to_matrix([r[4] for r in r_tr])
    x_va = to_matrix([r[4] for r in r_va])
    y_va = np.array([r[2] for r in r_va])
    x_te = to_matrix([r[4] for r in r_te])
    y_te = np.array([r[2] for r in r_te])
    seq_te = np.array([r[0] for r in r_te])
    seq_va = np.array([r[0] for r in r_va])
    va_normal_mask = np.array([r[3] == "normal" for r in r_va])

    rule_te = np.array([int(bool(evaluate_rules(r[4]))) for r in r_te])
    results: dict = {}
    results["rules_only"] = {"window": binary_metrics(y_te, rule_te),
                             "ci95": _bootstrap(y_te, rule_te, seq_te),
                             "event": _events(r_te, rule_te, test)}
    fitted = {}
    for name in detectors or M.DETECTORS:
        t1 = time.perf_counter()
        det = M.fit(name, x_tr, seed)
        M.calibrate_threshold(det, x_va[va_normal_mask], target_fpr)
        fit_s = time.perf_counter() - t1
        t2 = time.perf_counter()
        s_te = det.score(x_te)
        infer_ms = (time.perf_counter() - t2) / len(x_te) * 1e3
        raw = (s_te > det.threshold).astype(int)
        pers = _persist(raw, seq_te, 2)
        combined = np.maximum(pers, rule_te)
        val_comb = np.maximum(_persist((det.score(x_va) > det.threshold).astype(int), seq_va, 2),
                              np.array([int(bool(evaluate_rules(r[4]))) for r in r_va]))
        fitted[name] = det
        results[name] = {
            "params": det.params, "threshold": det.threshold, "fit_seconds": fit_s,
            "inference_ms_per_window": infer_ms,
            "window_raw": binary_metrics(y_te, raw),
            "window_persist2": binary_metrics(y_te, pers),
            "combined_rules_or_ml": {"window": binary_metrics(y_te, combined),
                                     "ci95": _bootstrap(y_te, combined, seq_te),
                                     "event": _events(r_te, combined, test),
                                     "validation_window": binary_metrics(y_va, val_comb)},
            "event_ml_only": _events(r_te, pers, test),
        }
    best = max((k for k in results if k != "rules_only"),
                key=lambda k: results[k]["combined_rules_or_ml"]["validation_window"]["f1"])
    return {
        "protocol": __doc__.strip().splitlines()[0],
        "seed": seed, "ruleset_version": RULESET_VERSION, "model_version": M.MODEL_VERSION,
        "features": ML_FEATURES, "window_reports": W, "target_fpr_validation": target_fpr,
        "dataset": {
            "train": {"sequences": len(train), "windows": len(r_tr), "composition": "normal only"},
            "validation": {"sequences": len(val), "windows": len(r_va),
                           "anomalous_windows": int(y_va.sum()), "per_anomaly": n_val_anom},
            "test": {"sequences": len(test), "windows": len(r_te), "anomalous_windows": int(y_te.sum()),
                     "per_anomaly": n_test_anom, "normal_sequences": n_test_normal},
            "anomaly_kinds": ANOMALY_KINDS, "data_status": "SIMULATED",
        },
        "results": results,
        "selected_detector": best,
        "selection_basis": "highest validation F1 of rules OR ML(persist-2) (test set not used)",
        "elapsed_s": time.perf_counter() - t0,
        "_fitted": fitted,
    }
