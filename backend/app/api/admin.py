import os
import platform
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import admin, viewer
from app.core.audit import audit, verify_audit_chain
from app.core.config import get_settings
from app.core.db import get_db
from app.core.security import ROLE_RANK, hash_password
from app.core.timeutil import iso, utcnow
from app.models import (Alert, AuditEvent, CaseRecord, Cell, CellSite, LabScenarioRun, Measurement, ModelRegistry,
                        NetworkSource, SignalCapture, SystemSetting, User)

router = APIRouter(prefix="/api", tags=["admin"])
_START = time.time()


@router.get("/health")
def health(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
        dbok = True
    except Exception:  # noqa: BLE001
        dbok = False
    return {"status": "ok" if dbok else "degraded", "database": dbok, "version": get_settings().version,
            "uptime_s": round(time.time() - _START, 1), "time_utc": iso(utcnow())}


@router.get("/overview")
def overview(db: Session = Depends(get_db), _=Depends(viewer)):
    srcs = db.query(NetworkSource).all()
    now = utcnow()
    last_m = db.query(Measurement).order_by(Measurement.observed_at.desc()).first()
    runs = db.query(LabScenarioRun).order_by(LabScenarioRun.id.desc()).limit(50).all()
    model = db.query(ModelRegistry).filter(ModelRegistry.is_active.is_(True)).first()
    val = db.get(SystemSetting, "last_validation")
    recent = db.query(Alert).order_by(Alert.id.desc()).limit(8).all()
    from app.models import LiveCellObservation, LiveDevice, LiveSpectrumSweep
    from app.live.devices import device_dict
    st = db.get(SystemSetting, "installation")
    has_syn = any(s.source_type == "synthetic" for s in srcs)
    inst = st.value if st else {"mode": "demo" if has_syn else "live", "demo_data": has_syn}
    devs = db.query(LiveDevice).all()
    live = {"devices": len(devs), "online": sum(1 for d in devs if device_dict(d, now)["online"]),
            "observations": db.query(LiveCellObservation).count(), "sweeps": db.query(LiveSpectrumSweep).count()}
    envs = []
    if any(s.source_type in ("public", "licensed") for s in srcs):
        envs.append("Authorized/public reference metadata (ESTIMATED positions)")
    if devs:
        envs.append(f"Live receive-only sensors ({live['online']}/{live['devices']} online)")
    if has_syn:
        envs.append("Digital twin (SIMULATED, test PLMN 001-01)")
    envs.append("Isolated security lab (loopback + in-process toy services)")
    return {
        "sources": [{"name": s.name, "type": s.source_type, "trust_level": s.trust_level, "last_sync": iso(s.last_sync),
                     "age_hours": round((now - s.last_sync.replace(tzinfo=now.tzinfo)).total_seconds() / 3600, 1)} for s in srcs],
        "counts": {"sites": db.query(CellSite).count(), "cells": db.query(Cell).count(),
                   "measurements": db.query(Measurement).count(), "captures": db.query(SignalCapture).count(),
                   "open_alerts": db.query(Alert).filter(Alert.status == "open").count(),
                   "open_cases": db.query(CaseRecord).filter(CaseRecord.status != "closed").count(),
                   "lab_runs": db.query(LabScenarioRun).count()},
        "measurement_latest": iso(last_m.observed_at) if last_m else None,
        "lab": {"runs": len(runs), "passed": sum(bool(r.passed) for r in runs)},
        "model": {"algorithm": model.algorithm, "trained_at": iso(model.trained_at),
                  "test_f1": model.metrics_json["results"][model.algorithm]["combined_rules_or_ml"]["window"]["f1"],
                  "test_fpr": model.metrics_json["results"][model.algorithm]["combined_rules_or_ml"]["window"]["fpr"]} if model else None,
        "validation": val.value["summary"] | {"run_at": val.value.get("run_at")} if val else None,
        "recent_alerts": [{"id": a.id, "severity": a.severity, "title": a.title, "category": a.category,
                           "created_at": iso(a.created_at), "status": a.status} for a in recent],
        "environments": envs,
        "installation": inst,
        "live": live,
    }


@router.get("/admin/users")
def users(db: Session = Depends(get_db), _=Depends(admin)):
    return [{"id": u.id, "username": u.username, "role": u.role, "is_active": u.is_active,
             "created_at": iso(u.created_at)} for u in db.query(User).order_by(User.id)]


class UserIn(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: str = Field(min_length=12, max_length=256)
    role: str = Field(pattern="^(viewer|analyst|investigator|admin)$")


@router.post("/admin/users")
def create_user(body: UserIn, db: Session = Depends(get_db), user=Depends(admin)):
    if db.query(User).filter(User.username == body.username).first():
        raise HTTPException(409, "username exists")
    u = User(username=body.username, password_hash=hash_password(body.password), role=body.role)
    db.add(u)
    db.commit()
    audit(db, user.username, "create_user", "user", u.id, detail={"role": body.role})
    return {"id": u.id, "username": u.username, "role": u.role}


class UserPatch(BaseModel):
    role: str | None = Field(None, pattern="^(viewer|analyst|investigator|admin)$")
    is_active: bool | None = None


@router.patch("/admin/users/{uid}")
def patch_user(uid: int, body: UserPatch, db: Session = Depends(get_db), user=Depends(admin)):
    u = db.get(User, uid)
    if not u:
        raise HTTPException(404, "user not found")
    if u.username == user.username and (body.is_active is False or (body.role and ROLE_RANK[body.role] < 3)):
        raise HTTPException(400, "cannot demote/disable yourself")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(u, k, v)
    db.commit()
    audit(db, user.username, "update_user", "user", u.id, detail=body.model_dump(exclude_none=True))
    return {"id": u.id, "username": u.username, "role": u.role, "is_active": u.is_active}


@router.get("/admin/audit")
def audit_log(limit: int = 200, db: Session = Depends(get_db), _=Depends(admin)):
    return {"chain": verify_audit_chain(db),
            "events": [{"id": e.id, "actor": e.actor, "action": e.action, "object_type": e.object_type,
                        "object_id": e.object_id, "outcome": e.outcome, "detail": e.detail,
                        "timestamp_utc": iso(e.timestamp_utc), "event_hash": e.event_hash}
                       for e in db.query(AuditEvent).order_by(AuditEvent.id.desc()).limit(min(limit, 2000))]}


class SettingIn(BaseModel):
    value: dict


ALLOWED_SETTINGS = {"retention_policy", "calibration_records", "alert_thresholds"}


@router.get("/admin/settings")
def get_settings_(db: Session = Depends(get_db), _=Depends(admin)):
    return {s.key: {"value": s.value, "updated_by": s.updated_by, "updated_at": iso(s.updated_at)}
            for s in db.query(SystemSetting).filter(SystemSetting.key.in_(ALLOWED_SETTINGS))}


@router.put("/admin/settings/{key}")
def put_setting(key: str, body: SettingIn, db: Session = Depends(get_db), user=Depends(admin)):
    if key not in ALLOWED_SETTINGS:
        raise HTTPException(400, f"key must be one of {sorted(ALLOWED_SETTINGS)}")
    for attempt in range(2):  # insert-or-update; a concurrent first insert of the same key is retried as an update
        s = db.get(SystemSetting, key)
        if s:
            s.value, s.updated_by, s.updated_at = body.value, user.username, utcnow()
        else:
            db.add(SystemSetting(key=key, value=body.value, updated_by=user.username))
        try:
            db.commit()
            break
        except IntegrityError:
            db.rollback()
            if attempt:
                raise
    audit(db, user.username, "update_setting", "system_setting", key)
    return {"key": key, "value": body.value}


@router.get("/admin/system")
def system(_=Depends(admin)):
    s = get_settings()
    return {"env": s.env, "version": s.version, "python": platform.python_version(),
            "database": s.database_url.split("://")[0], "evidence_dir_writable": os.access(s.evidence_dir, os.W_OK),
            "token_minutes": s.access_token_minutes}
