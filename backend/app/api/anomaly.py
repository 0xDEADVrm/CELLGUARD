import numpy as np
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import analyst, viewer
from app.core.audit import audit
from app.core.db import get_db
from app.core.timeutil import iso
from app.detection import ml as M
from app.detection.evaluation import run_evaluation
from app.detection.features import ML_FEATURES, RULE_FLAGS, build_allowlist, to_matrix, window_features
from app.detection.rules import RULES, RULESET_VERSION, SEV_RANK, evaluate_rules
from app.detection.telemetry import ANOMALY_KINDS, generate_sequence
from app.ingestion.synthetic import build_network
from app.models import Alert, Cell, Measurement, ModelRegistry
from app.services import model_store
from app.services.alerts import create_alert

router = APIRouter(prefix="/api/anomaly", tags=["anomaly"])


class EvalIn(BaseModel):
    seed: int = 20261210
    target_fpr: float = Field(0.01, gt=0, lt=0.2)
    quick: bool = False


@router.post("/evaluate")
def evaluate(body: EvalIn, db: Session = Depends(get_db), user=Depends(analyst)):
    kw = dict(n_train=60, n_val_normal=30, n_val_anom=5, n_test_normal=40, n_test_anom=10) if body.quick else {}
    ev = run_evaluation(seed=body.seed, target_fpr=body.target_fpr, **kw)
    reg = model_store.save(db, ev)
    audit(db, user.username, "train_evaluate_model", "model_registry", reg.id, detail={"selected": ev["selected_detector"]})
    ev.pop("_fitted")
    return {"model_id": reg.id, **ev}


@router.get("/models")
def models(db: Session = Depends(get_db), _=Depends(viewer)):
    return [{"id": m.id, "name": m.name, "version": m.version, "algorithm": m.algorithm, "trained_at": iso(m.trained_at),
             "is_active": m.is_active, "threshold": m.parameters_json.get("threshold"),
             "sha256": m.parameters_json.get("sha256")} for m in db.query(ModelRegistry).order_by(ModelRegistry.id.desc())]


@router.get("/latest-evaluation")
def latest(db: Session = Depends(get_db), _=Depends(viewer)):
    m = db.query(ModelRegistry).filter(ModelRegistry.is_active.is_(True)).order_by(ModelRegistry.id.desc()).first()
    if not m:  # fresh installation: an empty state, not an error
        return {"available": False, "detail": "No model trained yet. Train + evaluate to create one."}
    return {"available": True, "model_id": m.id, "algorithm": m.algorithm, "trained_at": iso(m.trained_at), **m.metrics_json}


@router.get("/catalog")
def catalog(_=Depends(viewer)):
    return {"anomaly_kinds": ANOMALY_KINDS, "ml_features": ML_FEATURES, "rule_flags": RULE_FLAGS, "rules": RULES,
            "ruleset_version": RULESET_VERSION, "detectors": M.DETECTORS}


class StreamIn(BaseModel):
    kind: str = Field("rogue_cell", pattern="^(normal|rogue_cell|rat_downgrade|noise_rise|rsrp_drop|pci_conflict)$")
    seed: int = Field(42, ge=0)
    length: int = Field(120, ge=30, le=600)
    persist_alerts: bool = True


@router.post("/stream-test")
def stream(body: StreamIn, db: Session = Depends(get_db), user=Depends(analyst)):
    """Score one synthetic test-UE telemetry stream with rules + active ML model (persist-2)."""
    det, reg = model_store.active(db)
    if det is None:
        raise HTTPException(409, "no verified active model — run /api/anomaly/evaluate first")
    sites = build_network(reg.metrics_json["seed"])
    allow = build_allowlist(sites)
    seq = generate_sequence(sites, np.random.default_rng(body.seed), body.length, body.kind, body.seed)
    rows, first_alert = [], None
    feats = [window_features(seq.reports, k, allow) for k in range(5, len(seq.reports))]
    scores = det.score(to_matrix(feats))
    run = 0
    for i, (f, s) in enumerate(zip(feats, scores, strict=True)):
        k = i + 5
        hits = evaluate_rules(f)
        run = run + 1 if s > det.threshold else 0
        ml_alert = run >= 2
        r = seq.reports[k]
        rows.append({"t": k, "score": float(s), "threshold": det.threshold, "ml_alert": ml_alert,
                     "rules": [h["rule_id"] for h in hits], "RSRP": r["RSRP"], "SINR": r["SINR"], "RSRQ": r["RSRQ"],
                     "RSSI": r["RSSI"], "cell_identity": r["cell_identity"], "rat": r["rat"], "cipher": r["cipher"],
                     "predicted_rsrp": r["predicted_rsrp"], "anomalous_truth": bool(seq.onset is not None and k >= seq.onset)})
        if (ml_alert or hits) and first_alert is None:
            first_alert = (k, f, s, hits)
    alert_id = None
    if first_alert and body.persist_alerts:
        k, f, s, hits = first_alert
        sev = max([h["severity"] for h in hits] + (["medium"] if s > det.threshold else []), key=SEV_RANK.get)
        expl = det.explain(to_matrix([f])[0])
        a = create_alert(db, category=hits[0]["category"] if hits else "RF_ANOMALY", severity=sev,
                         title=(hits[0]["name"] if hits else "Unusual measurement pattern") + f" — {seq.device_id} (synthetic)",
                         explanation=("Rules: " + ", ".join(h["rule_id"] for h in hits) + ". " if hits else "") +
                                     f"ML score {s:.3f} vs threshold {det.threshold:.3f} ({reg.algorithm}; ranking score, not a probability). "
                                     "Top contributing features: " + "; ".join(f"{e['feature']}={e['value']:.2f} (z={e['robust_z']:.1f})" for e in expl),
                         detector=f"rules+{reg.algorithm}", detector_version=f"{RULESET_VERSION}/{reg.version}",
                         recommended_action=hits[0]["action"] if hits else "Review supporting measurements and history.",
                         telemetry={"device": seq.device_id, "report_index": k, "features": f, "contributions": expl,
                                    "model_id": reg.id}, score=float(s), score_kind="ranking",
                         confidence="high" if len(hits) >= 2 else "medium")
        alert_id = a.id
    onset = seq.onset
    return {"device": seq.device_id, "kind": body.kind, "onset": onset, "rows": rows, "alert_id": alert_id,
            "first_alert_index": first_alert[0] if first_alert else None,
            "latency_reports": (first_alert[0] - onset) if first_alert and onset is not None and first_alert[0] >= onset else None,
            "false_alarm_before_onset": bool(first_alert and (onset is None or first_alert[0] < onset)),
            "model": {"id": reg.id, "algorithm": reg.algorithm, "threshold": det.threshold}, "data_status": "SIMULATED"}


@router.post("/scan-measurements")
def scan(z_threshold: float = 4.0, db: Session = Depends(get_db), user=Depends(analyst)):
    """Statistical scan of stored per-cell time series: hour-of-day robust z on SINR & RSRP."""
    created = []
    for c in db.query(Cell).filter(Cell.rat.in_(["4G", "5G"])).all():
        for metric in ("SINR", "RSRP"):
            rows = (db.query(Measurement).filter(Measurement.cell_id == c.id, Measurement.metric == metric,
                                                 Measurement.value.isnot(None)).order_by(Measurement.observed_at).all())
            if len(rows) < 48:
                continue
            vals = np.array([r.value for r in rows])
            med = np.median(vals)
            sig = max(np.median(np.abs(vals - med)) * 1.4826, 0.5)
            z = (vals - med) / sig
            bad = np.flatnonzero(z < -z_threshold)
            if len(bad) >= 3:
                a = create_alert(db, category="RF_ANOMALY", severity="medium" if metric == "SINR" else "low",
                                 title=f"{metric} depressed on {c.site.site_label} {c.band} PCI {c.pci}",
                                 explanation=f"{len(bad)} samples below median−{z_threshold}·σ_robust "
                                             f"(median {med:.1f}, σ {sig:.2f}). Unclassified observation.",
                                 detector="stats.robust_z_timeseries", detector_version="1.0.0",
                                 recommended_action="Inspect spectrum captures and neighbouring cells for the same window.",
                                 telemetry={"cell_id": c.id, "metric": metric, "min_z": float(z.min()),
                                            "first": iso(rows[bad[0]].observed_at), "last": iso(rows[bad[-1]].observed_at)},
                                 score=float(-z.min()), score_kind="ranking",
                                 observation_start=rows[bad[0]].observed_at, observation_end=rows[bad[-1]].observed_at,
                                 commit=False)
                created.append(a)
    db.commit()
    audit(db, user.username, "scan_measurements", "alert", detail={"created": len(created)})
    return {"alerts_created": [a.id for a in created]}


# ------------------------------------------------------------------ v2.4 explainability and evaluation reports

FP_REASONS_ML = ["The model was trained on SYNTHETIC telemetry; real handset behaviour differs (device models, "
                 "Android versions, indoor/outdoor).",
                 "Unsupervised scores rank how unusual a window is; unusual is not the same as malicious.",
                 "The threshold was set for a target false-positive rate on synthetic validation data only."]


@router.get("/explain/{alert_id}")
def explain(alert_id: int, db: Session = Depends(get_db), _=Depends(viewer)):
    """Why an alert was raised: rules, measurements, baseline, model version and calibration, data-quality warnings,
    known false-positive causes, and the analyst's verdict so far."""
    a = db.get(Alert, alert_id)
    if not a:
        raise HTTPException(404, "alert not found")
    t = a.telemetry or {}
    base = {"alert_id": a.id, "detector": a.detector, "detector_version": a.detector_version, "severity": a.severity,
            "classification": a.classification, "data_status": a.data_status, "disposition": a.disposition,
            "score": a.score, "score_kind": a.score_kind,
            "score_note": {"rule": "Heuristic rule score: higher = stronger evidence for the rule's condition. Not a "
                                   "probability, and not a probability of malicious activity.",
                           "calibrated_probability": "Calibrated probability."}.get(
                a.score_kind, "Ranking score: higher = more unusual. Not a probability, and not a probability of "
                              "malicious activity.")}
    if isinstance(t.get("explanation"), dict):  # live rules (v2.4)
        return base | {"kind": "live_rule", **t["explanation"], "calibration_status": "not applicable (rule)"}
    if t.get("model_id"):  # ML stream alert
        reg = db.get(ModelRegistry, t["model_id"])
        rules_hit = [r.strip() for r in a.explanation.split("Rules:", 1)[1].split(".", 1)[0].split(",")] \
            if a.explanation.startswith("Rules:") else []
        return base | {"kind": "ml", "triggered_rules": rules_hit,
                       "feature_contributions": t.get("contributions", []), "features": t.get("features", {}),
                       "model": {"id": reg.id, "algorithm": reg.algorithm, "version": reg.version,
                                 "trained_at": iso(reg.trained_at), "sha256": reg.parameters_json.get("sha256"),
                                 "threshold": reg.parameters_json.get("threshold"),
                                 "seed": reg.metrics_json.get("seed")} if reg else None,
                       "baseline": "robust scaler centre (median) of the synthetic training windows",
                       "calibration_status": "uncalibrated (threshold chosen for a target FPR on synthetic validation "
                                             "data)", "data_quality_warnings": ["synthetic test telemetry"],
                       "limitations": FP_REASONS_ML, "measurement_source": "simulated"}
    return base | {"kind": "other", "explanation": a.explanation, "telemetry": t,
                   "calibration_status": "not applicable", "limitations": [], "data_quality_warnings": []}


@router.get("/false-positives")
def false_positives(db: Session = Depends(get_db), _=Depends(viewer)):
    """Per-detector analyst verdicts. FP rate = false_positive+benign over reviewed; unreviewed alerts are excluded,
    so the figure only describes what analysts have reviewed."""
    out: dict = {}
    for det, disp in db.query(Alert.detector, Alert.disposition).all():
        d = out.setdefault(det, {"detector": det, "total": 0, "reviewed": 0, "true_positive": 0, "false_positive": 0,
                                 "benign": 0, "needs_more_data": 0, "confirmed_incident": 0})
        d["total"] += 1
        if disp:
            d["reviewed"] += 1
            d[disp] = d.get(disp, 0) + 1
    for d in out.values():
        neg = d["false_positive"] + d["benign"]
        decided = neg + d["true_positive"] + d["confirmed_incident"]
        d["false_positive_rate_reviewed"] = round(neg / decided, 4) if decided else None
    return {"detectors": sorted(out.values(), key=lambda d: -d["total"]),
            "note": "Computed from analyst dispositions in the Alert Center; not a validated detector accuracy."}


@router.get("/evaluation-report/{model_id}")
def evaluation_report(model_id: int, db: Session = Depends(get_db), _=Depends(viewer)):
    """Reproducible evaluation record of one model version: seed, dataset description and hash, metrics,
    confusion matrix, latency, and the command that reproduces it."""
    import hashlib
    import json as _json
    m = db.get(ModelRegistry, model_id)
    if not m:
        raise HTTPException(404, "model not found")
    ev = m.metrics_json or {}
    ds = m.dataset_json or {}
    return {"model": {"id": m.id, "name": m.name, "version": m.version, "algorithm": m.algorithm,
                      "trained_at": iso(m.trained_at), "active": m.is_active, "sha256": m.parameters_json.get("sha256"),
                      "threshold": m.parameters_json.get("threshold"), "features": m.parameters_json.get("features")},
            "seed": ev.get("seed"), "dataset": ds,
            "dataset_sha256": hashlib.sha256(_json.dumps(ds, sort_keys=True).encode()).hexdigest(),
            "selected_detector": ev.get("selected_detector"), "selection_basis": ev.get("selection_basis"),
            "metrics": (ev.get("results") or {}).get(ev.get("selected_detector")),
            "all_detectors": ev.get("results"), "protocol": ev.get("protocol"),
            "evaluation": ev, "validation_kind": "simulated (synthetic telemetry); not a field validation",
            "reproduce": f"POST /api/anomaly/evaluate {{\"seed\": {ev.get('seed')}, \"target_fpr\": "
                         f"{ev.get('target_fpr_validation', 0.01)}}} → identical metrics (deterministic seed)"}


@router.get("/score-history")
def score_history(limit: int = 500, db: Session = Depends(get_db), _=Depends(viewer)):
    """Anomaly-score history of ML-scored alerts and how often each feature was among the top contributors.

    The importance figure counts the features that drove alerts (largest robust z). It is a description of past
    alerts, not a global model attribution, and the scores are ranking scores, not probabilities."""
    rows = db.query(Alert).filter(Alert.score_kind == "ranking").order_by(Alert.id.desc()).limit(min(limit, 5000)).all()
    hist, imp = [], {}
    for a in reversed(rows):
        t = a.telemetry or {}
        hist.append({"alert_id": a.id, "t": iso(a.created_at), "score": a.score, "detector": a.detector,
                     "model_id": t.get("model_id"), "disposition": a.disposition, "data_status": a.data_status})
        for rank, c in enumerate(t.get("contributions") or []):
            d = imp.setdefault(c["feature"], {"feature": c["feature"], "alerts": 0, "top1": 0, "abs_z_sum": 0.0})
            d["alerts"] += 1
            d["top1"] += rank == 0
            d["abs_z_sum"] += abs(c.get("robust_z") or 0.0)
    feats = [{"feature": d["feature"], "alerts": d["alerts"], "top1": d["top1"],
              "mean_abs_robust_z": round(d["abs_z_sum"] / d["alerts"], 2)} for d in imp.values()]
    return {"history": hist, "feature_importance": sorted(feats, key=lambda d: (-d["alerts"], -d["mean_abs_robust_z"])),
            "note": "Ranking scores (higher = more unusual), not probabilities of malicious activity. Feature importance "
                    "= how often a feature was among the top contributors of an alert (robust z against the training "
                    "baseline); it describes past alerts only."}
