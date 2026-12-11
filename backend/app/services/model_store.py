"""Persistence of the active anomaly model. Models are serialized with joblib and their SHA-256
is recorded in the model registry; a model file is only loaded if its hash matches the registry
(prevents loading a swapped/untrusted pickle)."""
from __future__ import annotations

import hashlib
from pathlib import Path

import joblib
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import ModelRegistry

_ACTIVE: dict = {}


def _dir() -> Path:
    p = Path(get_settings().evidence_dir).parent / "models"
    p.mkdir(parents=True, exist_ok=True)
    return p


def save(db: Session, ev: dict) -> ModelRegistry:
    best = ev["selected_detector"]
    det = ev["_fitted"][best]
    path = _dir() / f"anomaly_{best}_{ev['seed']}.joblib"
    joblib.dump(det, path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    db.query(ModelRegistry).update({ModelRegistry.is_active: False})
    metrics = {k: v for k, v in ev.items() if k not in ("_fitted",)}
    reg = ModelRegistry(name="cellguard-anomaly", version=ev["model_version"], algorithm=best,
                        parameters_json={"params": det.params, "threshold": det.threshold, "file": path.name,
                                         "sha256": digest, "features": ev["features"]},
                        metrics_json=metrics, dataset_json=ev["dataset"], is_active=True)
    db.add(reg)
    db.commit()
    _ACTIVE.clear()
    _ACTIVE["det"], _ACTIVE["reg_id"] = det, reg.id
    return reg


def active(db: Session):
    reg = db.query(ModelRegistry).filter(ModelRegistry.is_active.is_(True)).order_by(ModelRegistry.id.desc()).first()
    if reg is None:
        return None, None
    if _ACTIVE.get("reg_id") == reg.id:
        return _ACTIVE["det"], reg
    path = _dir() / reg.parameters_json["file"]
    if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != reg.parameters_json["sha256"]:
        return None, reg
    det = joblib.load(path)
    _ACTIVE.update(det=det, reg_id=reg.id)
    return det, reg
