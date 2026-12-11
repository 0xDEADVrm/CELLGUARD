"""Source localization API ("reverse signal tracing" of anomalous transmitters)."""
from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session

from app.api.deps import analyst, viewer
from app.core.audit import audit
from app.core.db import get_db
from app.core.timeutil import iso
from app.localization import scenario as SC
from app.localization import solver as S
from app.localization.geo import LocalFrame
from app.core.config import get_settings
from app.ingestion import synthetic as SY
from app.models import CellSite, LiveDevice, LocalizationRun
from app.rf.fading import PROFILES
from app.rf.link import haversine_m
from app.services.alerts import create_alert

router = APIRouter(prefix="/api/localization", tags=["localization"])

SAFETY = ("Receive-only analysis. The estimate locates a TRANSMITTER (rogue base station, jammer, unauthorised "
          "emitter) with stated uncertainty; it does not identify a person and is not proof of who operated it. "
          "Hand over to the network operator / WPC monitoring / law enforcement for on-site verification.")


def _sensors(db: Session) -> list:
    """Receiver positions for SIMULATED scenarios, in order of preference:
    1. SIMULATED digital-twin tower sites stored in the database (test fixtures),
    2. the surveyed positions of registered live SDR sensors (plan a real deployment; the signals stay simulated),
    3. the digital-twin layout generated in memory (fresh live installs with < 3 SDR sensors).
    Position ids are site ids (1.), -device id (2.) or -1000-index (3.)."""
    sites = db.query(CellSite).filter(CellSite.data_status == "SIMULATED").order_by(CellSite.id).all()
    if len(sites) >= 3:
        return [SimpleNamespace(id=x.id, site_label=x.site_label, latitude=x.latitude, longitude=x.longitude,
                                height_m=x.height_m, origin="digital-twin site") for x in sites]
    devs = db.query(LiveDevice).filter(LiveDevice.kind == "sdr", LiveDevice.is_active.is_(True),
                                       LiveDevice.latitude.isnot(None)).order_by(LiveDevice.id).all()
    if len(devs) >= 3:
        return [SimpleNamespace(id=-d.id, site_label=f"SDR {d.name}", latitude=d.latitude, longitude=d.longitude,
                                height_m=10.0, origin="live SDR sensor position") for d in devs]
    return [SimpleNamespace(id=-1000 - i, site_label=x.label, latitude=x.lat, longitude=x.lon, height_m=x.height_m,
                            origin="virtual digital-twin layout") for i, x in enumerate(SY.build_network(get_settings().synthetic_seed))]


def _sdict(s) -> dict:
    return {"id": s.id, "label": s.site_label, "lat": s.latitude, "lon": s.longitude, "height_m": s.height_m,
            "origin": s.origin}


@router.get("/presets")
def presets(_=Depends(viewer)):
    return {"emitters": SC.EMITTER_PRESETS, "multipath": list(PROFILES), "safety": SAFETY,
            "receiver": {"fs_hz": SC.FS, "samples": SC.N, "noise_figure_db": SC.NF_DB, "rx_gain_dbi": SC.RX_GAIN_DBI}}


@router.get("/sensors")
def sensors(db: Session = Depends(get_db), _=Depends(viewer)):
    return [_sdict(s) for s in _sensors(db)]


class ScenarioIn(BaseModel):
    kind: str = Field("rogue_base_station", pattern="^(rogue_base_station|jammer|unknown_emitter)$")
    emitter_lat: float | None = Field(None, ge=-90, le=90)
    emitter_lon: float | None = Field(None, ge=-180, le=180)
    tx_power_dbm: float | None = Field(None, ge=-10, le=60)
    sensor_site_ids: list[int] | None = Field(None, min_length=3, max_length=8)
    n_sensors: int = Field(3, ge=3, le=8)
    sync_sigma_ns: float = Field(20.0, ge=0, le=1000)
    aoa_sigma_deg: float | None = Field(5.0, ge=0.5, le=30)
    use_rss: bool = True
    use_tdoa: bool = True
    multipath: str = Field("flat", pattern="^(flat|itu_ped_a|itu_veh_a)$")
    seed: int = Field(1, ge=0, le=2**31 - 1)
    raise_alerts: bool = True

    @model_validator(mode="after")
    def _pair(self):
        if (self.emitter_lat is None) != (self.emitter_lon is None):
            raise ValueError("give both emitter_lat and emitter_lon, or neither")
        return self


def _persist(db, user, mode, kind, params, res, data_status) -> LocalizationRun:
    est = res.get("estimate") or {}
    run = LocalizationRun(created_by=user.username, mode=mode, emitter_kind=kind, status=res["status"],
                          quality=est.get("quality"), est_lat=est.get("lat"), est_lon=est.get("lon"),
                          semi_major_95_m=(est.get("ellipse") or {}).get("semi_major_m"),
                          error_m=(res.get("error") or {}).get("horizontal_error_m"), data_status=data_status,
                          algo_version=S.ALGO_VERSION, params=params, result=_jsonable(res), alert_ids=[])
    db.add(run)
    db.flush()
    return run


def _jsonable(o):
    if isinstance(o, dict):
        return {k: _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, float) and not math.isfinite(o):
        return None
    return o


def run_dict(r: LocalizationRun, full: bool = True) -> dict:
    d = {"id": r.id, "created_at": iso(r.created_at), "created_by": r.created_by, "mode": r.mode,
         "emitter_kind": r.emitter_kind, "status": r.status, "quality": r.quality, "est_lat": r.est_lat,
         "est_lon": r.est_lon, "semi_major_95_m": r.semi_major_95_m, "error_m": r.error_m,
         "data_status": r.data_status, "algo_version": r.algo_version, "alert_ids": r.alert_ids}
    if full:
        d.update(params=r.params, result=r.result, safety=SAFETY)
    return d


def _alerts(db, run: LocalizationRun, res: dict, kind: str) -> list[int]:
    ids = []
    det = res["detected_sensors"]
    per = res["per_sensor"]
    if det:
        a = create_alert(db, category="FREQUENCY_ANOMALY", severity="medium",
                         title=f"Unknown emission detected by {len(det)} tower monitor(s)",
                         explanation="Band-energy and cross-correlation detection found a common emission in the "
                                     "monitored channel that does not belong to the authorised topology (synthetic).",
                         detector="localization.detect", detector_version=S.ALGO_VERSION, score_kind="rule",
                         confidence="high", recommended_action="Localize the source; compare with authorised cells.",
                         telemetry={"localization_run": run.id, "sensors": [
                             {"site": per[i]["sensor"]["label"], "method": per[i]["detection"]["method"],
                              "inband_snr_db": round(per[i]["detection"]["inband_snr_db"], 1)} for i in det]},
                         commit=False)
        db.flush()
        ids.append(a.id)
    if res["status"] == "localized":
        e = res["estimate"]
        good = e["quality"] == "good"
        sev = "high" if kind in ("rogue_base_station", "jammer") and good else "medium"
        a = create_alert(db, category="SOURCE_LOCALIZATION", severity=sev,
                         title=f"Anomalous transmitter localized (estimate, ±{e['ellipse']['semi_major_m']:.0f} m @95 %)",
                         explanation=(f"Estimated at {e['lat']:.6f}, {e['lon']:.6f}; quality {e['quality']}; "
                                      f"{len(e['alternatives'])} alternative candidate(s). " + " ".join(e["notes"]) +
                                      " " + SAFETY),
                         detector="localization.solve", detector_version=S.ALGO_VERSION, score=e["chi2"],
                         score_kind="chi2_residual", confidence="medium" if good else "low",
                         recommended_action="Verify on site with a direction-finding receiver together with the operator "
                                            "/ WPC monitoring; preserve this run as evidence; do not act on the estimate alone.",
                         telemetry={"localization_run": run.id, "lat": e["lat"], "lon": e["lon"],
                                    "ellipse_95": e["ellipse"], "quality": e["quality"],
                                    "alternatives": [{"lat": x["lat"], "lon": x["lon"]} for x in e["alternatives"]]},
                         commit=False)
        db.flush()
        ids.append(a.id)
    return ids


@router.post("/scenario")
def scenario(body: ScenarioIn, db: Session = Depends(get_db), user=Depends(analyst)):
    sites = _sensors(db)
    if len(sites) < 3:
        raise HTTPException(409, "need at least three receiver positions")
    preset = {k: v for k, v in SC.EMITTER_PRESETS[body.kind].items() if k != "label"}
    if body.tx_power_dbm is not None:
        preset["tx_power_dbm"] = body.tx_power_dbm
    if body.emitter_lat is None:
        rng = np.random.default_rng(body.seed)
        lat_c = float(np.mean([s.latitude for s in sites]))
        lon_c = float(np.mean([s.longitude for s in sites]))
        fr = LocalFrame(lat_c, lon_c)
        r_, a_ = 1500 * math.sqrt(rng.uniform()), rng.uniform(0, 2 * math.pi)
        lat, lon = fr.latlon(r_ * math.sin(a_), r_ * math.cos(a_))
    else:
        lat, lon = body.emitter_lat, body.emitter_lon
    if body.sensor_site_ids:
        by_id = {s.id: s for s in sites}
        missing = [i for i in body.sensor_site_ids if i not in by_id]
        if missing:
            raise HTTPException(422, f"unknown or non-synthetic site ids: {missing}")
        chosen = [by_id[i] for i in body.sensor_site_ids]
    else:
        # In operation these are the towers whose monitors reported the anomaly; here: the nearest ones.
        chosen = sorted(sites, key=lambda s: haversine_m(s.latitude, s.longitude, lat, lon))[: body.n_sensors]
    if min(haversine_m(s.latitude, s.longitude, lat, lon) for s in chosen) < 10:
        raise HTTPException(422, "emitter placed on top of a sensor; move it at least 10 m away")
    res = SC.run([_sdict(s) for s in chosen], {"lat": lat, "lon": lon, **preset}, sync_sigma_ns=body.sync_sigma_ns,
                 aoa_sigma_deg=body.aoa_sigma_deg, use_rss=body.use_rss, use_tdoa=body.use_tdoa,
                 multipath=body.multipath, seed=body.seed, kind=body.kind)
    params = body.model_dump()
    run = _persist(db, user, "scenario", body.kind, params, res, "SIMULATED")
    if body.raise_alerts:
        run.alert_ids = _alerts(db, run, res, body.kind)
    db.commit()
    audit(db, user.username, "localization_scenario", "localization_run", run.id,
          detail={"kind": body.kind, "status": res["status"], "quality": run.quality})
    return run_dict(run)


class SensorIn(BaseModel):
    label: str = Field(min_length=1, max_length=64)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    height_m: float = Field(30.0, ge=0, le=500)


class TdoaIn(BaseModel):
    sensor: int = Field(ge=0)
    tdoa_ns: float = Field(ge=-1e6, le=1e6)
    sigma_ns: float = Field(gt=0, le=1e5)


class RssIn(BaseModel):
    sensor: int = Field(ge=0)
    rss_dbm: float = Field(ge=-200, le=50)
    sigma_db: float = Field(6.0, gt=0, le=30)


class AoaIn(BaseModel):
    sensor: int = Field(ge=0)
    bearing_deg: float = Field(ge=0, lt=360)
    sigma_deg: float = Field(gt=0, le=45)


class SolveIn(BaseModel):
    sensors: list[SensorIn] = Field(min_length=2, max_length=16)
    tdoa_reference: int | None = Field(None, ge=0)
    reference_sigma_ns: float = Field(0.0, ge=0, le=1e5)
    tdoa: list[TdoaIn] = Field(default_factory=list, max_length=15)
    rss: list[RssIn] = Field(default_factory=list, max_length=16)
    path_loss_exponent: float = Field(3.5, ge=1.5, le=6)
    aoa: list[AoaIn] = Field(default_factory=list, max_length=16)
    emitter_height_m: float = Field(1.5, ge=0, le=500)
    authorization_ref: str = Field(min_length=3, max_length=128)
    source_description: str = Field(min_length=3, max_length=500)


@router.post("/solve")
def solve_measurements(body: SolveIn, db: Session = Depends(get_db), user=Depends(analyst)):
    n = len(body.sensors)
    for lst in (body.tdoa, body.rss, body.aoa):
        if any(x.sensor >= n for x in lst):
            raise HTTPException(422, "measurement refers to an unknown sensor index")
    if body.tdoa and (body.tdoa_reference is None or body.tdoa_reference >= n
                      or any(x.sensor == body.tdoa_reference for x in body.tdoa)):
        raise HTTPException(422, "tdoa requires a valid tdoa_reference that is not itself in the tdoa list")
    lat0 = float(np.mean([s.lat for s in body.sensors]))
    lon0 = float(np.mean([s.lon for s in body.sensors]))
    fr = LocalFrame(lat0, lon0)
    pos = np.array([fr.to_enu(s.lat, s.lon, s.height_m) for s in body.sensors])
    kw = {"sensors": pos, "emitter_height_m": body.emitter_height_m}
    if body.tdoa:
        sig = np.array([t.sigma_ns for t in body.tdoa]) * 1e-9
        q = np.diag(sig ** 2) + (body.reference_sigma_ns * 1e-9) ** 2
        kw.update(tdoa_ref=body.tdoa_reference, tdoa_idx=[t.sensor for t in body.tdoa],
                  tdoa_s=np.array([t.tdoa_ns for t in body.tdoa]) * 1e-9, tdoa_cov_s2=q)
    if body.rss:
        kw.update(rss_idx=[r.sensor for r in body.rss], rss_dbm=np.array([r.rss_dbm for r in body.rss]),
                  rss_sigma_db=np.array([r.sigma_db for r in body.rss]), path_loss_exponent=body.path_loss_exponent)
    if body.aoa:
        kw.update(aoa_idx=[a.sensor for a in body.aoa], aoa_deg=np.array([a.bearing_deg for a in body.aoa]),
                  aoa_sigma_deg=np.array([a.sigma_deg for a in body.aoa]))
    m = S.Measurements(**kw)
    try:
        est = S.solve(m)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    xy, cov = np.array(est["xy"]), np.array(est["cov"])
    res = {"status": "localized", "frame": {"lat0": lat0, "lon0": lon0},
           "per_sensor": [{"sensor": s.model_dump() | {"id": i}, "enu": pos[i].round(3).tolist()}
                          for i, s in enumerate(body.sensors)],
           "measurements": {"reference_sensor": body.tdoa_reference, "tdoa": [t.model_dump() for t in body.tdoa],
                            "rss": [r.model_dump() for r in body.rss], "aoa": [a.model_dump() for a in body.aoa]},
           "estimate": SC._to_geo(fr, est, m, xy, cov), "overlays": SC._overlays(fr, m, pos),
           "detected_sensors": list(range(n))}
    params = body.model_dump()
    run = _persist(db, user, "measurements", None, params, res, "ESTIMATED")
    db.commit()
    audit(db, user.username, "localization_solve", "localization_run", run.id,
          detail={"authorization_ref": body.authorization_ref, "quality": run.quality})
    return run_dict(run)


class StudyIn(BaseModel):
    sensor_site_ids: list[int] | None = Field(None, min_length=3, max_length=8)
    trials: int = Field(30, ge=5, le=100)
    multipath: str = Field("flat", pattern="^(flat|itu_ped_a|itu_veh_a)$")
    sync_sigma_ns: float = Field(20.0, ge=0, le=1000)
    aoa_sigma_deg: float | None = Field(5.0, ge=0.5, le=30)
    use_rss: bool = True
    kind: str = Field("rogue_base_station", pattern="^(rogue_base_station|jammer|unknown_emitter)$")
    seed: int = Field(100, ge=0, le=2**31 - 1)


@router.post("/accuracy-study")
def study(body: StudyIn, db: Session = Depends(get_db), user=Depends(analyst)):
    sites = _sensors(db)
    if body.sensor_site_ids:
        by_id = {s.id: s for s in sites}
        if any(i not in by_id for i in body.sensor_site_ids):
            raise HTTPException(422, "unknown or non-synthetic site ids")
        chosen = [by_id[i] for i in body.sensor_site_ids]
    else:
        lat_c = float(np.mean([s.latitude for s in sites]))
        lon_c = float(np.mean([s.longitude for s in sites]))
        chosen = sorted(sites, key=lambda s: haversine_m(s.latitude, s.longitude, lat_c, lon_c))[:3]
    r = SC.accuracy_study([_sdict(s) for s in chosen], trials=body.trials, seed=body.seed, multipath=body.multipath,
                          sync_sigma_ns=body.sync_sigma_ns, aoa_sigma_deg=body.aoa_sigma_deg, use_rss=body.use_rss,
                          kind=body.kind)
    r["sensors"] = [_sdict(s) for s in chosen]
    audit(db, user.username, "localization_accuracy_study", "localization", None,
          detail={"trials": body.trials, "multipath": body.multipath})
    return _jsonable(r)


@router.get("/runs")
def runs(limit: int = 50, db: Session = Depends(get_db), _=Depends(viewer)):
    q = db.query(LocalizationRun).order_by(LocalizationRun.id.desc()).limit(min(max(limit, 1), 200))
    return [run_dict(r, full=False) for r in q]


@router.get("/runs/{run_id}")
def run_detail(run_id: int, db: Session = Depends(get_db), _=Depends(viewer)):
    r = db.get(LocalizationRun, run_id)
    if not r:
        raise HTTPException(404, "run not found")
    return run_dict(r)
