"""v2.4 field APIs: field-test sessions (quality report, signed export, verification, link to a forensic case),
network baselines and the geospatial layers of the Cellular Tower Map."""
from __future__ import annotations

from datetime import timedelta
from statistics import median

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import admin, analyst, investigator, viewer
from app.core.audit import audit
from app.core.db import get_db
from app.core.timeutil import iso, utcnow
from app.forensics import evidence as EV
from app.live import baselines as LB
from app.live import sessions as FS
from app.models import (Alert, CaseRecord, Cell, CellSite, FieldSession, LiveCellObservation, LiveDevice,
                        LocalizationRun, NetworkBaseline, NetworkSource)

router = APIRouter(prefix="/api/field", tags=["field"])


class SessionIn(BaseModel):
    name: str = Field(min_length=3, max_length=128, pattern=r"^[A-Za-z0-9_.,:()/\- ]+$")
    device_id: int
    mode: str = Field("moving", pattern="^(stationary|moving)$")
    test_area: str = Field("", max_length=255)
    authorization_ref: str = Field(min_length=3, max_length=255)
    notes: str = Field("", max_length=4000)
    interval_s: float | None = Field(None, ge=5, le=3600)
    started_at: str | None = None  # ISO-8601 UTC; default now (a session may cover data already collected)


def _session(db, sid) -> FieldSession:
    s = db.get(FieldSession, sid)
    if not s:
        raise HTTPException(404, "field session not found")
    return s


def _ts(v: str):
    from datetime import UTC, datetime
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(422, "started_at must be ISO-8601") from None
    if dt.tzinfo is None:
        raise HTTPException(422, "started_at needs a UTC offset")
    dt = dt.astimezone(UTC)
    if dt > utcnow() + timedelta(minutes=5) or dt < utcnow() - timedelta(days=31):
        raise HTTPException(422, "started_at must be within the last 31 days")
    return dt


@router.get("/sessions")
def list_sessions(db: Session = Depends(get_db), _=Depends(viewer)):
    return [FS.session_dict(db, s) for s in db.query(FieldSession).order_by(FieldSession.id.desc()).limit(200)]


@router.post("/sessions")
def create_session(body: SessionIn, db: Session = Depends(get_db), user=Depends(analyst)):
    dev = db.get(LiveDevice, body.device_id)
    if not dev:
        raise HTTPException(404, "device not found")
    running = db.query(FieldSession).filter(FieldSession.device_id == dev.id, FieldSession.ended_at.is_(None)).first()
    if running:
        raise HTTPException(409, f"device already has a running session (#{running.id} {running.name}); stop it first")
    cfg = {"interval_s": body.interval_s or (dev.diagnostics or {}).get("interval_s"),
           "agent_version": dev.agent_version}
    s = FieldSession(name=body.name, device_id=dev.id, mode=body.mode, test_area=body.test_area, config=cfg,
                     authorization_ref=body.authorization_ref, notes=body.notes, created_by=user.username)
    if body.started_at:
        s.started_at = _ts(body.started_at)
    db.add(s)
    db.commit()
    audit(db, user.username, "create_field_session", "field_session", s.id,
          detail={"name": s.name, "device": dev.name, "authorization_ref": s.authorization_ref})
    return FS.session_dict(db, s)


@router.post("/sessions/{sid}/stop")
def stop_session(sid: int, db: Session = Depends(get_db), user=Depends(analyst)):
    s = _session(db, sid)
    if s.ended_at is not None:
        raise HTTPException(409, "session already ended")
    s.ended_at = utcnow()
    db.commit()
    audit(db, user.username, "stop_field_session", "field_session", s.id)
    return FS.session_dict(db, s)


@router.get("/sessions/{sid}")
def get_session(sid: int, db: Session = Depends(get_db), _=Depends(viewer)):
    return FS.session_dict(db, _session(db, sid))


@router.get("/sessions/{sid}/report")
def session_report(sid: int, db: Session = Depends(get_db), _=Depends(viewer)):
    return FS.quality_report(db, _session(db, sid))


@router.get("/sessions/{sid}/export.zip")
def session_export(sid: int, db: Session = Depends(get_db), user=Depends(investigator)):
    s = _session(db, sid)
    data, meta = FS.build_export(db, s, user.username)
    s.last_export_sha256 = meta["zip_sha256"]
    db.commit()
    audit(db, user.username, "export_field_session", "field_session", s.id, detail=meta | {"files": len(meta["files"])})
    safe = "".join(c if c.isalnum() else "_" for c in s.name)[:40]
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="field-session-{s.id}-{safe}.zip"',
        "X-Content-SHA256": meta["zip_sha256"], "X-Manifest-SHA256": meta["manifest_sha256"]})


@router.post("/verify-export")
async def verify_export(file: UploadFile = File(...), _=Depends(analyst)):
    data = await file.read()
    if len(data) > 200 * 2**20:
        raise HTTPException(413, "file too large")
    return FS.verify_export(data)


class ToCase(BaseModel):
    case_id: int


@router.post("/sessions/{sid}/to-case")
def session_to_case(sid: int, body: ToCase, db: Session = Depends(get_db), user=Depends(investigator)):
    """Acquire the session export as write-once evidence in a forensic case (existing chain-of-custody path)."""
    s = _session(db, sid)
    c = db.get(CaseRecord, body.case_id)
    if not c:
        raise HTTPException(404, "case not found")
    if c.status == "closed":
        raise HTTPException(409, "case is closed")
    data, meta = FS.build_export(db, s, user.username)
    rep = FS.quality_report(db, s)
    live = rep["validation_kind"] == "genuine field measurements"
    item = EV.acquire(db, c, data, f"field-session-{s.id}.zip", f"Field session #{s.id} '{s.name}' export "
                      f"({rep['records']['total']} records, manifest {meta['manifest_sha256'][:16]}…)",
                      f"CELLGUARD live sensor '{rep['session']['device']}' (authorization: {s.authorization_ref})",
                      "Application export: raw records, derived observations, alerts, quality report, signed manifest",
                      user.username, "Handset modem reports (uncalibrated, ±6 dB RSRP). " +
                      ("" if live else "Contains replayed or no data; not a field validation."),
                      "VERIFIED_SOURCE" if live else "DERIVED")
    s.case_id, s.evidence_id, s.last_export_sha256 = c.id, item.id, meta["zip_sha256"]
    EV.add_custody(db, item, user.username, "linked", f"Linked to field session #{s.id}; manifest "
                   f"{meta['manifest_sha256']}", item.hash_sha256)
    db.commit()
    audit(db, user.username, "field_session_to_case", "evidence_item", item.id,
          detail={"session_id": s.id, "case_id": c.id, "sha256": item.hash_sha256})
    return {"evidence_id": item.id, "evidence_number": item.evidence_number, "sha256": item.hash_sha256,
            "manifest_sha256": meta["manifest_sha256"], "case_id": c.id}


# ------------------------------------------------------------------ baselines


@router.get("/baselines")
def list_baselines(scope: str | None = Query(None, pattern="^(plmn_rat|cell)$"), mcc: str | None = None,
                   mnc: str | None = None, rat: str | None = None, limit: int = Query(200, ge=1, le=2000),
                   db: Session = Depends(get_db), _=Depends(viewer)):
    q = db.query(NetworkBaseline)
    for col, v in ((NetworkBaseline.scope, scope), (NetworkBaseline.mcc, mcc), (NetworkBaseline.mnc, mnc),
                   (NetworkBaseline.rat, rat)):
        if v:
            q = q.filter(col == v)
    rows = q.order_by(NetworkBaseline.scope.desc(), NetworkBaseline.samples.desc()).limit(limit).all()
    return {"note": LB.NOTE, "min_samples_for_rules": LB.MIN_SAMPLES_FOR_RULES, "items": [LB.to_dict(b) for b in rows]}


@router.post("/baselines/recompute")
def recompute(db: Session = Depends(get_db), user=Depends(analyst)):
    r = LB.recompute_all(db)
    audit(db, user.username, "recompute_baselines", "network_baseline", None, detail=r)
    return r


class BaselineIn(BaseModel):
    scope: str = Field(pattern="^(plmn_rat|cell)$")
    mcc: str = Field(pattern=r"^\d{3}$")
    mnc: str = Field(pattern=r"^\d{2,3}$")
    rat: str = Field(pattern="^(2G|3G|4G|5G)$")
    cell_identity: int | None = Field(None, ge=0)
    notes: str = Field("", max_length=2000)


@router.post("/baselines")
def define_baseline(body: BaselineIn, db: Session = Depends(get_db), user=Depends(analyst)):
    """Define (compute now) a baseline for one network/RAT or one cell from your own observations."""
    if body.scope == "cell" and body.cell_identity is None:
        raise HTTPException(422, "cell_identity is required for a cell baseline")
    b = LB.compute(db, body.scope, body.mcc, body.mnc, body.rat, body.cell_identity if body.scope == "cell" else None)
    if b is None:
        raise HTTPException(404, "no serving-cell observations for this scope yet")
    if body.notes:
        b.notes = body.notes
    db.commit()
    audit(db, user.username, "define_baseline", "network_baseline", b.id, detail={"key": b.key, "samples": b.samples})
    return LB.to_dict(b)


class ReviewIn(BaseModel):
    frozen: bool
    notes: str | None = Field(None, max_length=2000)


@router.patch("/baselines/{bid}")
def review_baseline(bid: int, body: ReviewIn, db: Session = Depends(get_db), user=Depends(analyst)):
    """Mark a baseline reviewed: frozen baselines are used as-is by the rules and not recomputed."""
    b = db.get(NetworkBaseline, bid)
    if not b:
        raise HTTPException(404, "baseline not found")
    b.frozen = body.frozen
    if body.notes is not None:
        b.notes = body.notes
    b.reviewed_by, b.reviewed_at = user.username, utcnow()
    db.commit()
    audit(db, user.username, "review_baseline", "network_baseline", b.id, detail={"frozen": b.frozen, "key": b.key})
    return LB.to_dict(b)


@router.delete("/baselines/{bid}")
def delete_baseline(bid: int, db: Session = Depends(get_db), user=Depends(admin)):
    b = db.get(NetworkBaseline, bid)
    if not b:
        raise HTTPException(404, "baseline not found")
    audit(db, user.username, "delete_baseline", "network_baseline", b.id, detail={"key": b.key})
    db.delete(b)
    db.commit()
    return {"deleted": bid, "note": "Only the derived statistics were deleted; observations are untouched."}


# ------------------------------------------------------------------ geospatial layers

LAYERS = ("reference_cells", "live_cells", "sensors", "gps_points", "paths", "heatmap", "sdr_sensors",
          "localization", "alerts")
PRIVATE_LAYERS = {"gps_points", "paths"}  # movement of a test device: investigators/admins only


@router.get("/map")
def map_layers(hours: int = Query(24, ge=1, le=24 * 31), device_id: int | None = None, session_id: int | None = None,
               layers: str = Query(",".join(LAYERS)), grid_m: float = Query(150, ge=25, le=5000),
               db: Session = Depends(get_db), user=Depends(viewer)):
    """Map layers, each labelled with its data status. Paths and GPS points (movement of authorized test devices) are
    returned only to investigators and admins; viewers get the aggregated heatmap."""
    want = {x for x in layers.split(",") if x in LAYERS}
    rank = {"viewer": 0, "analyst": 1, "investigator": 2, "admin": 3}.get(user.role, 0)
    denied = sorted(want & PRIVATE_LAYERS) if rank < 2 else []
    want -= set(denied)
    since, until = utcnow() - timedelta(hours=hours), utcnow()
    if session_id:
        s = db.get(FieldSession, session_id)
        if not s:
            raise HTTPException(404, "field session not found")
        since, until = FS.window(s)
        device_id = s.device_id
    out: dict = {"window": {"since": iso(since), "until": iso(until)}, "denied_layers": denied,
                 "legend": {"reference_cells": "reference tower list (imported/OpenCelliD): position as published "
                                               "(VERIFIED_SOURCE or ESTIMATED as labelled)",
                            "live_cells": "cells first seen by your phones: ESTIMATED position (signal-weighted "
                                          "centroid of your readings), circle = stated precision — not the real tower",
                            "sensors": "last GPS position of each phone (MEASURED by the phone, circle = GPS accuracy)",
                            "gps_points": "phone GPS fixes with accuracy circles (MEASURED)",
                            "paths": "movement path of an authorized test device",
                            "heatmap": f"median serving RSRP per {grid_m:.0f} m grid square (your measurements)",
                            "sdr_sensors": "surveyed positions of fixed SDR receivers",
                            "localization": "transmitter position estimates (ESTIMATED from live SDR; SIMULATED "
                                            "from lab scenarios), 95 % ellipse",
                            "alerts": "live observations raised at the phone's position (for review, not verdicts)"}}
    obs_q = db.query(LiveCellObservation).filter(LiveCellObservation.observed_at >= since,
                                                 LiveCellObservation.observed_at <= until,
                                                 LiveCellObservation.registered.is_(True),
                                                 LiveCellObservation.probe_lat.isnot(None))
    if device_id:
        obs_q = obs_q.filter(LiveCellObservation.device_id == device_id)
    names = dict(db.query(LiveDevice.id, LiveDevice.name).all())
    obs = obs_q.order_by(LiveCellObservation.observed_at).limit(20000).all() if (
        want & {"gps_points", "paths", "heatmap", "sensors"}) else []
    if want & {"reference_cells", "live_cells"}:
        rows = db.query(Cell, CellSite, NetworkSource.source_type).join(CellSite, Cell.site_id == CellSite.id)\
            .join(NetworkSource, CellSite.source_id == NetworkSource.id).limit(20000).all()
        ref = [r for r in rows if r[2] != "live"]
        live = [r for r in rows if r[2] == "live"]

        def cell_pt(c, st):
            return {"cell_id": c.id, "site_id": st.id, "lat": st.latitude, "lon": st.longitude,
                    "precision_m": st.coord_precision_m, "rat": c.rat, "plmn": f"{c.mcc}-{c.mnc}",
                    "cell_identity": c.cell_identity, "pci": c.pci, "data_status": st.data_status}
        if "reference_cells" in want:
            if len(ref) > 3000:  # cluster: 0.05° grid
                grid: dict = {}
                for _c, st, _ in ref:
                    k = (round(st.latitude / 0.05), round(st.longitude / 0.05))
                    g = grid.setdefault(k, {"lat": 0.0, "lon": 0.0, "n": 0})
                    g["lat"] += st.latitude
                    g["lon"] += st.longitude
                    g["n"] += 1
                out["reference_clusters"] = [{"lat": g["lat"] / g["n"], "lon": g["lon"] / g["n"], "count": g["n"]}
                                             for g in grid.values()]
            else:
                out["reference_cells"] = [cell_pt(c, st) for c, st, _ in ref]
        if "live_cells" in want:
            out["live_cells"] = [cell_pt(c, st) for c, st, _ in live]
    if "sensors" in want:
        last: dict = {}
        for o in obs:
            last[o.device_id] = o
        out["sensors"] = [{"device_id": d, "device": names.get(d), "lat": o.probe_lat, "lon": o.probe_lon,
                           "accuracy_m": o.probe_accuracy_m, "at": iso(o.observed_at), "location_source": o.location_source,
                           "measurement_source": o.measurement_source or "live", "data_status": "MEASURED"}
                          for d, o in last.items()]
    if "gps_points" in want:
        step = max(1, len(obs) // 3000)
        out["gps_points"] = [{"device_id": o.device_id, "lat": o.probe_lat, "lon": o.probe_lon,
                              "accuracy_m": o.probe_accuracy_m, "rsrp": o.rsrp, "rat": o.rat,
                              "cell_identity": o.cell_identity, "at": iso(o.observed_at),
                              "measurement_source": o.measurement_source or "live"} for o in obs[::step]]
    if "paths" in want:
        paths: dict = {}
        for o in obs:
            paths.setdefault(o.device_id, []).append([round(o.probe_lat, 6), round(o.probe_lon, 6)])
        out["paths"] = [{"device_id": d, "device": names.get(d), "points": p[:: max(1, len(p) // 2000)]}
                        for d, p in paths.items()]
    if "heatmap" in want:
        import math
        bins: dict = {}
        for o in obs:
            if o.rsrp is None:
                continue
            ky = round(o.probe_lat * 110_574 / grid_m)
            kx = round(o.probe_lon * 111_320 * math.cos(math.radians(o.probe_lat)) / grid_m)
            bins.setdefault((ky, kx), []).append((o.probe_lat, o.probe_lon, o.rsrp))
        out["heatmap"] = [{"lat": sum(v[0] for v in vs) / len(vs), "lon": sum(v[1] for v in vs) / len(vs),
                           "rsrp_median": round(median(v[2] for v in vs), 1), "n": len(vs)} for vs in bins.values()]
        out["heatmap_grid_m"] = grid_m
    if "sdr_sensors" in want:
        out["sdr_sensors"] = [{"device_id": d.id, "device": d.name, "lat": d.latitude, "lon": d.longitude,
                               "precision_m": d.position_precision_m}
                              for d in db.query(LiveDevice).filter(LiveDevice.kind == "sdr",
                                                                    LiveDevice.latitude.isnot(None)).all()]
    if "localization" in want:
        locs = []
        for a in db.query(Alert).filter(Alert.detector == "live:source_localization", Alert.created_at >= since)\
                .order_by(Alert.id.desc()).limit(50):
            e = (a.telemetry or {}).get("estimate") or {}
            if e.get("lat") is not None:
                locs.append({"alert_id": a.id, "lat": e["lat"], "lon": e["lon"], "ellipse": e.get("ellipse"),
                             "ellipse_latlon": e.get("ellipse_latlon"), "quality": e.get("quality"),
                             "data_status": "ESTIMATED", "source": "live SDR"})
        for r in db.query(LocalizationRun).filter(LocalizationRun.est_lat.isnot(None)).order_by(LocalizationRun.id.desc())\
                .limit(20):
            locs.append({"run_id": r.id, "lat": r.est_lat, "lon": r.est_lon, "semi_major_95_m": r.semi_major_95_m,
                         "ellipse": (r.result or {}).get("ellipse"),
                         "ellipse_latlon": (r.result or {}).get("ellipse_latlon")
                         or ((r.result or {}).get("estimate") or {}).get("ellipse_latlon"),
                         "quality": r.quality, "data_status": r.data_status,
                         "source": f"localization run ({r.mode})"})
        out["localization"] = locs
    if "alerts" in want:
        al = []
        q = db.query(Alert).filter(Alert.detector.like("live:%"), Alert.created_at >= since).order_by(Alert.id.desc())
        for a in q.limit(500):
            t = a.telemetry or {}
            if device_id and t.get("device_id") != device_id:
                continue
            if t.get("probe_lat") is not None:
                al.append({"alert_id": a.id, "lat": t["probe_lat"], "lon": t["probe_lon"], "severity": a.severity,
                           "title": a.title, "rule": a.detector.split(":", 1)[1], "data_status": a.data_status})
        out["alerts"] = al
    return out


@router.get("/cell-history")
def cell_history(mcc: str, mnc: str, rat: str, cell_identity: int, hours: int = Query(168, ge=1, le=24 * 90),
                 db: Session = Depends(get_db), _=Depends(viewer)):
    """Serving-cell observation history for one cell (live only) with its baseline, for Signal Analytics."""
    since = utcnow() - timedelta(hours=hours)
    rows = db.query(LiveCellObservation).filter(LiveCellObservation.registered.is_(True),
                                                LiveCellObservation.mcc == mcc, LiveCellObservation.mnc == mnc,
                                                LiveCellObservation.rat == rat,
                                                LiveCellObservation.cell_identity == cell_identity,
                                                LiveCellObservation.observed_at >= since)\
        .order_by(LiveCellObservation.observed_at).limit(10000).all()
    b = db.query(NetworkBaseline).filter_by(scope="cell", key=LB.key_for("cell", mcc, mnc, rat, cell_identity)).first()
    return {"points": [{"t": iso(o.observed_at), "rsrp": o.rsrp, "rsrq": o.rsrq, "sinr": o.sinr, "rssi": o.rssi,
                        "device_id": o.device_id, "measurement_source": o.measurement_source or "live",
                        "lat": o.probe_lat, "lon": o.probe_lon} for o in rows],
            "baseline": LB.to_dict(b) if b else None,
            "neighbours_seen": db.query(LiveCellObservation.pci).filter(
                LiveCellObservation.registered.is_(False), LiveCellObservation.rat == rat,
                LiveCellObservation.observed_at >= since,
                LiveCellObservation.device_id.in_({o.device_id for o in rows} or {-1})).distinct().count(),
            "data_status": "VERIFIED_SOURCE (handset modem reports; replayed points are marked)"}


@router.get("/rules")
def rules(_=Depends(viewer)):
    from app.live import explain as LX
    return {"rules": LX.RULES, "confidence_note": LX.SCORE_NOTE}


@router.get("/live-cells")
def live_cells(db: Session = Depends(get_db), _=Depends(viewer)):
    """Distinct serving cells seen live, for pickers (Signal Analytics, baselines)."""
    rows = db.query(LiveCellObservation.mcc, LiveCellObservation.mnc, LiveCellObservation.rat,
                    LiveCellObservation.cell_identity).filter(LiveCellObservation.registered.is_(True),
                                                             LiveCellObservation.mcc.isnot(None),
                                                             LiveCellObservation.cell_identity.isnot(None)).distinct()\
        .limit(2000).all()
    out = []
    for m, n, r, ci in rows:
        cnt = db.query(LiveCellObservation.id).filter(LiveCellObservation.mcc == m, LiveCellObservation.mnc == n,
                                                      LiveCellObservation.rat == r,
                                                      LiveCellObservation.cell_identity == ci,
                                                      LiveCellObservation.registered.is_(True)).count()
        out.append({"mcc": m, "mnc": n, "rat": r, "cell_identity": ci, "reports": cnt})
    return sorted(out, key=lambda x: -x["reports"])

