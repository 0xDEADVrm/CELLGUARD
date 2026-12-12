"""Live (real-time) monitoring API: sensor registry, ingestion from registered receive-only devices,
live status for the dashboard and the OpenCelliD reference refresh."""
from __future__ import annotations

import json
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session

from app.api.alerts import alert_dict
from app.api.deps import admin, analyst, viewer
from app.core.audit import audit
from app.core.db import get_db
from app.core.timeutil import iso, utcnow
from app.ingestion import opencellid
from app.live import cells as LC
from app.live import devices as LD
from app.live import opencellid_api as OA
from app.live import pipeline as LP
from app.live import sweeps as LS
from app.models import (Alert, Cell, CellSite, LiveCellObservation, LiveDevice, LiveRawRecord, LiveRejectedRecord,
                        LiveSpectrumSweep, NetworkSource)

router = APIRouter(prefix="/api/live", tags=["live"])

SCOPE = ("Receive-only. Phones report their own modem's cell information and location; SDR sensors report "
         "power sweeps. No transmission, no decoding of traffic, no subscriber identities (IMSI/IMEI/MSISDN).")
MAX_BODY = 8 * 2**20


class DeviceIn(BaseModel):
    name: str = Field(min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_.\- ]+$")
    kind: str = Field(pattern="^(phone|sdr)$")
    authorization_ref: str = Field(min_length=3, max_length=255)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    position_precision_m: float | None = Field(default=None, gt=0, le=10000)
    notes: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def _pos(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("give both latitude and longitude, or neither")
        return self


class DevicePatch(BaseModel):
    is_active: bool | None = None
    rotate_token: bool = False
    notes: str | None = Field(default=None, max_length=2000)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    position_precision_m: float | None = Field(default=None, gt=0, le=10000)


class FetchIn(BaseModel):
    lat_min: float
    lon_min: float
    lat_max: float
    lon_max: float
    mcc: int | None = Field(default=None, ge=1, le=999)
    mnc: int | None = Field(default=None, ge=0, le=999)


@router.get("/scope")
def scope(_=Depends(viewer)):
    return {"scope": SCOPE, "cell_schema_version": 1, "online_window_s": LD.ONLINE_WINDOW_S,
            "opencellid_configured": bool(OA.get_settings().opencellid_key),
            "rules": {"cells": ["unknown_cell", "identity_conflict", "rat_downgrade", "rsrp_jump", "combined"],
                      "sweeps": ["spectrum_rise", "source_localization (≥3 fixed SDR sensors)"]},
            "thresholds": {"rise_min_db": LS.RISE_MIN_DB, "rise_sigmas": LS.RISE_SIGMAS, "baseline_min_sweeps":
                           LS.BASELINE_MIN, "noise_floor_percentile": LS.FLOOR_PCT, "occupancy_above_floor_db": LS.OCC_DB}}


@router.get("/devices")
def list_devices(db: Session = Depends(get_db), _=Depends(viewer)):
    now = utcnow()
    return [LD.device_dict(d, now) for d in db.query(LiveDevice).order_by(LiveDevice.id).all()]


@router.post("/devices")
def create_device(body: DeviceIn, db: Session = Depends(get_db), user=Depends(admin)):
    if db.query(LiveDevice).filter(LiveDevice.name == body.name).first():
        raise HTTPException(409, "device name exists")
    if body.kind == "sdr" and body.latitude is None:
        raise HTTPException(422, "SDR sensors need their surveyed position (latitude/longitude) for localization")
    tok, h = LD.new_token()
    d = LiveDevice(name=body.name, kind=body.kind, token_sha256=h, token_hint=tok[:10], authorization_ref=body.authorization_ref,
                   owner=user.username, latitude=body.latitude, longitude=body.longitude,
                   position_precision_m=body.position_precision_m or (10.0 if body.latitude is not None else None),
                   notes=body.notes)
    db.add(d)
    db.commit()
    audit(db, user.username, "register_live_device", "live_device", d.id,
          detail={"name": d.name, "kind": d.kind, "authorization_ref": d.authorization_ref})
    return LD.device_dict(d) | {"token": tok, "token_notice": "Shown once. Store it on the device; only its SHA-256 is kept."}


@router.patch("/devices/{dev_id}")
def update_device(dev_id: int, body: DevicePatch, db: Session = Depends(get_db), user=Depends(admin)):
    d = db.get(LiveDevice, dev_id)
    if not d:
        raise HTTPException(404, "device not found")
    changes = body.model_dump(exclude_none=True, exclude={"rotate_token"})
    for k, v in changes.items():
        setattr(d, k, v)
    tok = None
    if body.rotate_token:
        tok, d.token_sha256 = LD.new_token()
        d.token_hint = tok[:10]
        changes["token_rotated"] = True
    db.commit()
    audit(db, user.username, "update_live_device", "live_device", d.id, detail=changes)
    out = LD.device_dict(d)
    return out | ({"token": tok, "token_notice": "Shown once."} if tok else {})


async def _body(request: Request) -> bytes:
    raw = await request.body()
    if len(raw) > MAX_BODY:
        raise HTTPException(413, "batch too large")
    return raw


@router.post("/ingest/cells")
async def ingest_cells(request: Request, db: Session = Depends(get_db), token: str | None = Depends(LD.device_token)):
    dev = LD.authenticate(db, request, token)
    if dev.kind != "phone":
        raise HTTPException(422, "cell observations are accepted from devices of kind 'phone' only")
    try:
        data = json.loads(await _body(request))
        recs = data["observations"] if isinstance(data, dict) else None
        if not isinstance(recs, list):
            raise ValueError
        sv = data.get("schema_version", 1)
        if isinstance(sv, bool) or not isinstance(sv, int):
            raise ValueError
    except (ValueError, KeyError):
        raise HTTPException(422, 'expected JSON {"observations": [...]} (optional "schema_version", "batch_id")') from None
    try:
        return LC.ingest(db, dev, recs, batch_id=data.get("batch_id"), schema_version=sv)
    except ValueError as e:
        db.rollback()
        raise HTTPException(422, str(e)[:200]) from None


@router.post("/ingest/heartbeat")
async def ingest_heartbeat(request: Request, db: Session = Depends(get_db), token: str | None = Depends(LD.device_token)):
    """Agent health: queue depth, collection/API status, battery, clock. Returns the server time."""
    dev = LD.authenticate(db, request, token)
    try:
        data = json.loads(await _body(request))
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object")
        return LP.heartbeat(db, dev, data)
    except ValueError as e:
        db.rollback()
        raise HTTPException(422, str(e)[:200]) from None


@router.get("/pipeline")
def pipeline(hours: int = Query(24, ge=1, le=24 * 31), db: Session = Depends(get_db), _=Depends(viewer)):
    """Delivery statistics per sensor: accepted/duplicate/rejected records, sequence gaps, latency, data gaps,
    heartbeats, queue depth and clock offset."""
    return LP.overview(db, hours)


@router.get("/rejected")
def rejected(device_id: int | None = None, limit: int = Query(100, ge=1, le=1000), db: Session = Depends(get_db),
             _=Depends(analyst)):
    q = db.query(LiveRejectedRecord)
    if device_id:
        q = q.filter(LiveRejectedRecord.device_id == device_id)
    out = []
    for r in q.order_by(LiveRejectedRecord.id.desc()).limit(limit).all():
        raw = db.get(LiveRawRecord, r.raw_record_id) if r.raw_record_id else None
        out.append({"id": r.id, "device_id": r.device_id, "batch_id": r.batch_id, "event_id": r.event_id,
                    "received_at": iso(r.received_at), "reason": r.reason,
                    "raw": json.loads(raw.payload) if raw else None, "raw_sha256": raw.sha256 if raw else None})
    return out


@router.post("/ingest/sweeps")
async def ingest_sweeps(request: Request, utc_offset_minutes: int = Query(0, ge=-840, le=840),
                        db: Session = Depends(get_db), token: str | None = Depends(LD.device_token)):
    dev = LD.authenticate(db, request, token)
    raw = await _body(request)
    try:
        if request.headers.get("content-type", "").startswith("text/csv"):
            sweeps = LS.parse_rtl_power_csv(raw.decode("utf-8"), utc_offset_minutes)
        else:
            data = json.loads(raw)
            sweeps = data["sweeps"] if isinstance(data, dict) else None
            if not isinstance(sweeps, list):
                raise ValueError('expected JSON {"sweeps": [...]} or text/csv rtl_power output')
        started = utcnow()
        res = LS.ingest(db, dev, sweeps)
        LP.record_batch(db, dev, "sweeps", 1, None, {"records": len(sweeps), "accepted": res.get("accepted", 0),
                                                     "rejected": res.get("rejected", 0)}, [], started, [])
        db.commit()
        return res
    except (ValueError, KeyError, UnicodeDecodeError) as e:
        db.rollback()
        raise HTTPException(422, str(e)[:200]) from None


def _has_reference(db: Session, cache: dict, mcc: str | None, mnc: str | None) -> bool | None:
    """Whether a reference list (any non-live source) is loaded for this PLMN; None when the PLMN is unknown."""
    if not mcc:
        return None
    if (mcc, mnc) not in cache:
        cache[(mcc, mnc)] = LC._reference_count(db, mcc, mnc) > 0
    return cache[(mcc, mnc)]


def _obs_dict(o: LiveCellObservation, names: dict, db: Session | None = None, cache: dict | None = None) -> dict:
    ref = _has_reference(db, cache if cache is not None else {}, o.mcc, o.mnc) if db is not None else None
    return {"reference_available": ref, "id": o.id, "device": names.get(o.device_id), "device_id": o.device_id, "observed_at": iso(o.observed_at),
            "rat": o.rat, "mcc": o.mcc, "mnc": o.mnc, "lac_tac": o.lac_tac, "cell_identity": o.cell_identity, "pci": o.pci,
            "arfcn": o.arfcn, "registered": o.registered, "rsrp": o.rsrp, "rsrq": o.rsrq, "sinr": o.sinr, "rssi": o.rssi,
            "probe_lat": o.probe_lat, "probe_lon": o.probe_lon, "probe_accuracy_m": o.probe_accuracy_m,
            "matched_cell_id": o.matched_cell_id, "match_source": o.match_source,
            "received_at": iso(o.received_at), "measurement_source": o.measurement_source or "live",
            "location_source": o.location_source, "location_age_s": o.location_age_s, "seq": o.seq,
            "event_id": o.event_id, "validation_status": o.validation_status,
            "validation_warnings": o.validation_warnings or [], "ingest_latency_ms": o.ingest_latency_ms,
            "transition": o.transition, "schema_version": o.schema_version}


def _sweep_dict(s: LiveSpectrumSweep, names: dict, with_power=True) -> dict:
    d = {"id": s.id, "device": names.get(s.device_id), "device_id": s.device_id, "observed_at": iso(s.observed_at),
         "f_start_hz": s.f_start_hz, "f_stop_hz": s.f_stop_hz, "bin_hz": s.bin_hz, "noise_floor_db": s.noise_floor_db,
         "occupancy": s.occupancy, "peak_hz": s.peak_hz, "peak_db": s.peak_db,
         "units": "dB (uncalibrated, relative)"}
    if with_power:
        d["power_db"] = s.power_db
    return d


@router.get("/observations")
def observations(device_id: int | None = None, limit: int = Query(200, ge=1, le=5000), db: Session = Depends(get_db),
                 _=Depends(viewer)):
    names = dict(db.query(LiveDevice.id, LiveDevice.name).all())
    q = db.query(LiveCellObservation)
    if device_id:
        q = q.filter(LiveCellObservation.device_id == device_id)
    cache: dict = {}
    return [_obs_dict(o, names, db, cache) for o in q.order_by(LiveCellObservation.observed_at.desc()).limit(limit).all()]


@router.get("/status")
def status(db: Session = Depends(get_db), _=Depends(viewer)):
    now = utcnow()
    devs = db.query(LiveDevice).order_by(LiveDevice.id).all()
    names = {d.id: d.name for d in devs}
    latest_sweeps, floor_hist = [], {}
    for d in devs:
        if d.kind != "sdr":
            continue
        s = db.query(LiveSpectrumSweep).filter(LiveSpectrumSweep.device_id == d.id)\
            .order_by(LiveSpectrumSweep.observed_at.desc()).first()
        if s:
            latest_sweeps.append(_sweep_dict(s, names))
        hist = db.query(LiveSpectrumSweep.observed_at, LiveSpectrumSweep.noise_floor_db, LiveSpectrumSweep.occupancy)\
            .filter(LiveSpectrumSweep.device_id == d.id).order_by(LiveSpectrumSweep.observed_at.desc()).limit(120).all()
        floor_hist[d.name] = [{"t": iso(t), "noise_floor_db": f, "occupancy": o} for t, f, o in reversed(hist)]
    since = now - timedelta(hours=24)
    obs = db.query(LiveCellObservation).order_by(LiveCellObservation.observed_at.desc()).limit(50).all()
    alerts = db.query(Alert).filter(Alert.detector.like("live:%")).order_by(Alert.id.desc()).limit(25).all()
    cache: dict = {}
    plmns = db.query(LiveCellObservation.mcc, LiveCellObservation.mnc).filter(
        LiveCellObservation.registered.is_(True), LiveCellObservation.mcc.isnot(None),
        LiveCellObservation.received_at >= since).distinct().all()
    missing = sorted(f"{m}-{n}" for m, n in plmns if not _has_reference(db, cache, m, n))
    n_reference = db.query(Cell).join(CellSite, Cell.site_id == CellSite.id)\
        .join(NetworkSource, CellSite.source_id == NetworkSource.id).filter(NetworkSource.source_type != "live").count()
    return {"now_utc": iso(now), "scope": SCOPE, "devices": [LD.device_dict(d, now) for d in devs],
            "online": sum(1 for d in devs if LD.device_dict(d, now)["online"]),
            "counts": {"observations_24h": db.query(LiveCellObservation).filter(LiveCellObservation.received_at >= since).count(),
                       "observations_total": db.query(LiveCellObservation).count(),
                       "sweeps_24h": db.query(LiveSpectrumSweep).filter(LiveSpectrumSweep.observed_at >= since).count(),
                       "sweeps_total": db.query(LiveSpectrumSweep).count(),
                       "alerts_24h": db.query(Alert).filter(Alert.detector.like("live:%"), Alert.created_at >= since).count(),
                       "observed_cells": db.query(LiveCellObservation.mcc, LiveCellObservation.mnc,
                                                  LiveCellObservation.cell_identity).filter(
                           LiveCellObservation.cell_identity.isnot(None), LiveCellObservation.mcc.isnot(None),
                           LiveCellObservation.cell_identity != 0).distinct().count(),
                       "reference_cells": n_reference},
            "plmns_without_reference": missing,
            "observations": [_obs_dict(o, names, db, cache) for o in obs], "latest_sweeps": latest_sweeps,
            "noise_floor_history": floor_hist, "alerts": [alert_dict(a) for a in alerts],
            "opencellid_configured": bool(OA.get_settings().opencellid_key)}


@router.post("/opencellid/fetch")
def opencellid_fetch(body: FetchIn, db: Session = Depends(get_db), user=Depends(admin)):
    try:
        rows, meta = OA.fetch_area(body.lat_min, body.lon_min, body.lat_max, body.lon_max, body.mcc, body.mnc)
    except PermissionError as e:
        raise HTTPException(503, str(e)) from None
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    except RuntimeError as e:
        raise HTTPException(502, str(e)) from None
    bbox = f"{body.lat_min},{body.lon_min},{body.lat_max},{body.lon_max}"
    res = opencellid.import_rows(db, rows, "OpenCelliD Project, CC BY-SA 4.0 (API getInArea)", f"api bbox {bbox}")
    res |= {"api": meta, "bbox": bbox, "attribution": "Cell data © OpenCelliD Project, CC BY-SA 4.0"}
    audit(db, user.username, "fetch_opencellid", "network_source", res["source_id"],
          detail={"bbox": bbox, "imported": res["imported"], "rejected": res["rejected"]})
    return res
