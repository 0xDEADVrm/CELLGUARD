"""v2.4: new live rules with structured explanations, baselines, explain/false-positive APIs, field sessions
(quality report, signed export, tamper detection, link to a forensic case), map layers with access control, and
reproducible ML evaluation. Simulated validation with synthetic records on the 3GPP test network 001-xx."""
from __future__ import annotations

import io
import json
import zipfile
from datetime import UTC, datetime, timedelta

from app.core.db import SessionLocal
from app.models import Alert, EvidenceItem

REQUIRED = {"rule", "category", "severity", "confidence", "confidence_score", "confidence_kind", "evidence_refs",
            "supporting_measurements", "limitations", "verification_steps", "triggered_rules", "classification",
            "data_quality_warnings", "measurement_source"}


def _now(dt_s=0):
    return (datetime.now(UTC) + timedelta(seconds=dt_s)).isoformat().replace("+00:00", "Z")


def _dev(client, admin_h, name):
    r = client.post("/api/live/devices", headers=admin_h, json={"name": name, "kind": "phone",
                                                                 "authorization_ref": "own test handset"}).json()
    return r["id"], {"X-Device-Token": r["token"]}


def _post(client, h, recs):
    r = client.post("/api/live/ingest/cells", headers=h, json={"schema_version": 2, "observations": recs})
    assert r.status_code == 200, r.text
    return r.json()


def _alerts(rule, mnc=None):
    db = SessionLocal()
    try:
        out = db.query(Alert).filter(Alert.detector == f"live:{rule}").all()
        return [a for a in out if mnc is None or (a.telemetry or {}).get("mnc") == mnc]
    finally:
        db.close()


def test_new_rules_fire_with_complete_explanations(client, admin_h, viewer_h):
    _, h = _dev(client, admin_h, "phone-rules24")
    srv = {"rat": "4G", "registered": True, "mcc": "001", "mnc": "41", "lac_tac": 100, "pci": 50, "arfcn": 1850,
           "rsrp": -90, "rsrq": -10, "lat": 12.97, "lon": 77.59, "loc_accuracy_m": 5}
    # cell A, then a never-seen cell B 2 s later at the same place → cell_identity_change
    _post(client, h, [srv | {"cell_identity": 4100001, "observed_at": _now(-300)}])
    r = _post(client, h, [srv | {"cell_identity": 4100002, "pci": 51, "observed_at": _now(-298)}])
    assert "cell_identity_change" in r["indicators_raised"]
    # a third cell with cell B's PCI 51 and ARFCN, within 2 km → pci_conflict
    r = _post(client, h, [srv | {"cell_identity": 4100003, "pci": 51, "observed_at": _now(-200), "lat": 12.975}])
    assert "pci_conflict" in r["indicators_raised"]
    # cell A received well 40 km away → location_signal_inconsistency (+ combined with pci? no: separate cells)
    r = _post(client, h, [srv | {"cell_identity": 4100001, "observed_at": _now(-100), "lat": 13.33}])
    assert "location_signal_inconsistency" in r["indicators_raised"]
    a = _alerts("location_signal_inconsistency", "41")[0]
    x = a.telemetry["explanation"]
    assert REQUIRED <= set(x) and x["confidence_kind"] == "heuristic_rule_score"
    assert "not a calibrated probability" in x["confidence_note"].lower() or "not a" in x["confidence_note"].lower()
    assert any(e["type"] == "live_raw_record" and e["sha256"] for e in x["evidence_refs"])
    assert x["supporting_measurements"]["distance_m"] > 15000 and x["limitations"] and x["verification_steps"]
    e = client.get(f"/api/anomaly/explain/{a.id}", headers=viewer_h).json()
    assert e["kind"] == "live_rule" and e["rule"] == "location_signal_inconsistency" and "Not a probability" in e["score_note"]
    # flapping: 7 alternations within 5 minutes
    recs = [srv | {"cell_identity": 4100010 + (i % 2), "pci": 60 + (i % 2), "observed_at": _now(-90 + 10 * i),
                   "lat": 12.90 + 0.001 * i} for i in range(8)]
    r = _post(client, h, recs)
    assert "cell_flapping" in r["indicators_raised"]


def test_suspicious_neighbour_and_unknown_cell_stays_low(client, admin_h):
    _, h = _dev(client, admin_h, "phone-neigh24")
    nb = {"rat": "4G", "registered": False, "arfcn": 300, "rsrp": -105, "lat": 12.1, "lon": 77.1}
    _post(client, h, [nb | {"pci": 10 + (i % 5), "observed_at": _now(-600 + i)} for i in range(55)])
    r = _post(client, h, [nb | {"pci": 400, "rsrp": -60, "observed_at": _now(-5)}])
    assert "suspicious_neighbour" in r["indicators_raised"]
    a = [x for x in _alerts("suspicious_neighbour") if x.telemetry.get("pci") == 400][0]
    assert a.severity == "low" and a.classification == "UNCLASSIFIED_OBSERVATION"
    for u in _alerts("unknown_cell"):
        assert u.severity == "low"  # absence from a reference list alone never above LOW


def test_baselines_abnormal_rsrq_and_freeze(client, admin_h, viewer_h, inv_h):
    _, h = _dev(client, admin_h, "phone-base24")
    srv = {"rat": "5G", "registered": True, "mcc": "001", "mnc": "42", "lac_tac": 7, "cell_identity": 4200001,
           "pci": 9, "lat": 12.5, "lon": 77.5, "loc_accuracy_m": 6}
    _post(client, h, [srv | {"observed_at": _now(-3000 + 20 * i), "rsrp": -95 + (i % 3), "rsrq": -11 + (i % 2) * 0.5}
                      for i in range(40)])
    r = client.post("/api/field/baselines/recompute", headers=inv_h).json()
    assert r["baselines"] >= 2
    bl = client.get("/api/field/baselines?scope=cell&mnc=42", headers=viewer_h).json()
    b = bl["items"][0]
    assert b["samples"] == 40 and b["usable_by_rules"] and b["stats"]["rsrq"]["median"] <= -10.5
    assert "Not calibrated" in b["note"] and b["data_status"] == "DERIVED"
    assert client.patch(f"/api/field/baselines/{b['id']}", headers=viewer_h, json={"frozen": True}).status_code == 403
    f = client.patch(f"/api/field/baselines/{b['id']}", headers=inv_h, json={"frozen": True, "notes": "reviewed"}).json()
    assert f["frozen"] and f["reviewed_by"]
    r = _post(client, h, [srv | {"observed_at": _now(-5), "rsrp": -95, "rsrq": -22}])
    assert "abnormal_rsrq" in r["indicators_raised"]
    a = _alerts("abnormal_rsrq", "42")[0]
    assert a.telemetry["explanation"]["baseline"]["frozen"] is True
    after = client.get("/api/field/baselines?scope=cell&mnc=42", headers=viewer_h).json()["items"][0]
    assert after["samples"] == 40  # frozen: not recomputed with the new report


def test_false_positive_tracking_from_dispositions(client, admin_h, viewer_h, inv_h):
    a = _alerts("cell_identity_change")[0]
    r = client.patch(f"/api/alerts/{a.id}", headers=inv_h, json={"disposition": "benign", "status": "resolved",
                                                                  "analyst_note": "load balancing"})
    assert r.status_code == 200, r.text
    fp = client.get("/api/anomaly/false-positives", headers=viewer_h).json()
    d = next(x for x in fp["detectors"] if x["detector"] == "live:cell_identity_change")
    assert d["reviewed"] >= 1 and d["false_positive_rate_reviewed"] == 1.0


def test_field_session_report_export_verify_tamper_and_case(tmp_path, client, admin_h, viewer_h, inv_h):
    did, h = _dev(client, admin_h, "phone-session24")
    s = client.post("/api/field/sessions", headers=inv_h, json={
        "name": "Walk test 1", "device_id": did, "mode": "moving", "test_area": "campus",
        "authorization_ref": "own handset, own SIM", "interval_s": 15, "started_at": _now(-900)}).json()
    assert s["running"]
    assert client.post("/api/field/sessions", headers=inv_h, json={
        "name": "dup", "device_id": did, "authorization_ref": "x12"}).status_code == 409
    srv = {"rat": "4G", "registered": True, "mcc": "001", "mnc": "43", "lac_tac": 3, "cell_identity": 4300001,
           "pci": 3, "rsrp": -88, "loc_accuracy_m": 5, "location_source": "gps"}
    recs = [srv | {"observed_at": _now(-800 + 15 * i), "lat": 12.0 + (0.0003 * i if i >= 10 else 0), "lon": 77.0,
                   "seq": i + 1, "event_id": f"evt-sess-{i:04d}"} for i in range(20)]
    recs[5].pop("lat")  # one report without GPS
    _post(client, h, recs[:12])
    _post(client, h, recs[14:])  # seq 13–14 never sent → gap; time gap 45 s > 3×15
    client.post("/api/live/ingest/heartbeat", headers=h, json={"sent_at": _now(), "queue_depth": 0, "interval_s": 15,
                                                                "cellinfo": {"serving": 1}, "uptime_s": 900})
    rep = client.get(f"/api/field/sessions/{s['id']}/report", headers=viewer_h).json()
    assert rep["validation_kind"] == "live device measurements" and rep["records"]["serving"] == 18
    assert rep["gps"]["availability"] == round(17 / 18, 4) and rep["missing_pct_serving"]["sinr"] == 100.0
    assert rep["delivery"]["seq_gaps"] == 2 and rep["gaps"]["gap_count"] >= 1
    mv = rep["movement"]
    assert mv["stationary"]["reports"] >= 5 and mv["moving"]["reports"] >= 5 and mv["distance_m"] > 100
    assert client.get(f"/api/field/sessions/{s['id']}/export.zip", headers=viewer_h).status_code == 403
    ex = client.get(f"/api/field/sessions/{s['id']}/export.zip", headers=inv_h)
    assert ex.status_code == 200 and ex.headers["x-content-sha256"]
    z = zipfile.ZipFile(io.BytesIO(ex.content))
    names = set(z.namelist())
    assert {"raw.jsonl", "observations.jsonl", "observations.csv", "manifest.json", "manifest.sig.ed25519.hex",
            "quality_report.json", "SHA256SUMS"} <= names
    from scripts.verify_bundle import verify as offline_verify  # standalone verifier, no server
    zp = tmp_path / "session_export.zip"
    zp.write_bytes(ex.content)
    assert offline_verify(str(zp))
    raw = [json.loads(x) for x in z.read("raw.jsonl").decode().splitlines()]
    assert len(raw) == 18 and all("event_id" in json.loads(r["payload"]) for r in raw)
    csv_lines = z.read("observations.csv").decode().splitlines()
    assert csv_lines[0].startswith("id,event_id,seq,observed_at") and len(csv_lines) == 19
    v = client.post("/api/field/verify-export", headers=inv_h, files={"file": ("x.zip", ex.content)}).json()
    assert v["valid"] and all(c["ok"] for c in v["checks"])
    # tamper with one derived value → hash check fails
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as out:
        for n in z.namelist():
            d = z.read(n)
            if n == "observations.csv":
                d = d.replace(b"-88", b"-60", 1)
            out.writestr(n, d)
    bad = client.post("/api/field/verify-export", headers=inv_h, files={"file": ("x.zip", buf.getvalue())}).json()
    assert not bad["valid"] and any(not c["ok"] and "observations.csv" in c["check"] for c in bad["checks"])
    # stop and send to a case → write-once evidence with custody
    assert client.post(f"/api/field/sessions/{s['id']}/stop", headers=inv_h).json()["running"] is False
    case = client.post("/api/forensics/cases", headers=inv_h, json={
        "title": "Field test evidence", "purpose": "validation", "authorization_ref": "own device",
        "scope": "test handset"}).json()
    r = client.post(f"/api/field/sessions/{s['id']}/to-case", headers=inv_h, json={"case_id": case["id"]})
    assert r.status_code == 200, r.text
    ev_id = r.json()["evidence_id"]
    vr = client.post(f"/api/forensics/evidence/{ev_id}/verify", headers=inv_h).json()
    assert vr.get("match", vr.get("valid", vr.get("integrity") == "match")) in (True, "match")
    db = SessionLocal()
    e = db.get(EvidenceItem, ev_id)
    assert e.data_status == "VERIFIED_SOURCE" and "field-session" in e.original_filename
    db.close()
    assert client.get(f"/api/field/sessions/{s['id']}", headers=viewer_h).json()["evidence_id"] == ev_id


def test_map_layers_access_control(client, admin_h, viewer_h, inv_h):
    v = client.get("/api/field/map?hours=2", headers=viewer_h).json()
    assert set(v["denied_layers"]) == {"gps_points", "paths"} and "paths" not in v
    assert "heatmap" in v and "legend" in v and "sensors" in v
    i = client.get("/api/field/map?hours=2", headers=inv_h).json()
    assert i["denied_layers"] == [] and i["paths"] and i["gps_points"]
    assert all(p["measurement_source"] in ("live", "replay") for p in i["gps_points"])
    assert all(c["data_status"] == "ESTIMATED" for c in i["live_cells"])


def test_ml_evaluation_is_reproducible(client, inv_h, viewer_h):
    from app.detection.evaluation import run_evaluation
    kw = dict(n_train=60, n_val_normal=30, n_val_anom=5, n_test_normal=40, n_test_anom=10)
    a, b = run_evaluation(seed=7, **kw), run_evaluation(seed=7, **kw)
    timing = {"fit_seconds", "inference_ms_per_window"}
    for det in a["results"]:
        ra = {k: v for k, v in a["results"][det].items() if k not in timing}
        rb = {k: v for k, v in b["results"][det].items() if k not in timing}
        assert json.dumps(ra, sort_keys=True, default=str) == json.dumps(rb, sort_keys=True, default=str)
    r = client.post("/api/anomaly/evaluate", headers=inv_h, json={"seed": 7, "quick": True}).json()
    rep = client.get(f"/api/anomaly/evaluation-report/{r['model_id']}", headers=viewer_h).json()
    m = rep["metrics"].get("window_persist2") or rep["metrics"]["window"]
    assert {"precision", "recall", "f1", "fpr", "fnr", "tp", "fp", "tn", "fn"} <= set(m)
    assert rep["seed"] == 7 and len(rep["dataset_sha256"]) == 64 and "simulated" in rep["validation_kind"]


def test_score_history_and_feature_importance(client, inv_h, viewer_h):
    client.post("/api/anomaly/evaluate", headers=inv_h, json={"seed": 11, "quick": True})
    s = client.post("/api/anomaly/stream-test", json={"kind": "rogue_cell", "seed": 4, "persist_alerts": True},
                    headers=inv_h).json()
    h = client.get("/api/anomaly/score-history", headers=viewer_h).json()
    assert "not probabilities" in h["note"]
    if s["alert_id"]:
        assert any(x["alert_id"] == s["alert_id"] for x in h["history"])
        assert h["feature_importance"] and {"feature", "alerts", "top1", "mean_abs_robust_z"} <= set(
            h["feature_importance"][0])


def test_map_layers_label_sources(client, admin_h, viewer_h):
    _, h = _dev(client, admin_h, "phone-map24b")
    _post(client, h, [{"rat": "4G", "mcc": "001", "mnc": "01", "tac": 7, "cell_identity": 4300001, "pci": 9,
                       "rsrp": -90, "registered": True, "lat": 12.97, "lon": 77.59, "accuracy_m": 8,
                       "observed_at": _now(-30)}])
    m = client.get("/api/field/map?layers=sensors,heatmap,live_cells,localization", headers=viewer_h).json()
    assert m["sensors"] and m["sensors"][0]["data_status"] == "MEASURED"
    assert any(c["data_status"] == "ESTIMATED" for c in m["live_cells"])
    assert m["heatmap"] and "localization" in m and "not the real tower" in m["legend"]["live_cells"]
