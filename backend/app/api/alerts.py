from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import analyst, viewer
from app.core.audit import audit
from app.core.db import get_db
from app.core.timeutil import iso
from app.models import Alert

router = APIRouter(prefix="/api/alerts", tags=["alerts"])


def alert_dict(a: Alert) -> dict:
    return {"id": a.id, "category": a.category, "severity": a.severity, "title": a.title,
            "classification": a.classification, "score": a.score, "score_kind": a.score_kind,
            "confidence": a.confidence, "explanation": a.explanation, "recommended_action": a.recommended_action,
            "telemetry": a.telemetry, "evidence_refs": a.evidence_refs, "detector": a.detector,
            "detector_version": a.detector_version, "data_status": a.data_status, "status": a.status,
            "disposition": a.disposition, "analyst_note": a.analyst_note, "created_at": iso(a.created_at),
            "observation_start": iso(a.observation_start), "observation_end": iso(a.observation_end), "case_id": a.case_id}


@router.get("")
def list_alerts(severity: str | None = None, category: str | None = None, status: str | None = None,
                confidence: str | None = None, since: datetime | None = None, limit: int = Query(200, le=1000),
                offset: int = Query(0, ge=0), db: Session = Depends(get_db), _=Depends(viewer)):
    q = db.query(Alert)
    for col, val in ((Alert.severity, severity), (Alert.category, category), (Alert.status, status),
                     (Alert.confidence, confidence)):
        if val:
            q = q.filter(col.in_(val.split(",")))
    if since:
        q = q.filter(Alert.created_at >= since)
    total = q.count()
    return {"total": total, "items": [alert_dict(a) for a in q.order_by(Alert.id.desc()).offset(offset).limit(limit)]}


@router.get("/stats")
def stats(db: Session = Depends(get_db), _=Depends(viewer)):
    alerts = db.query(Alert).all()
    cnt = lambda attr, keys: {k: sum(getattr(a, attr) == k for a in alerts) for k in keys}  # noqa: E731
    return {"total": len(alerts), "open": sum(a.status == "open" for a in alerts),
            "by_severity": cnt("severity", ["critical", "high", "medium", "low"]),
            "by_status": cnt("status", ["open", "acknowledged", "resolved"]),
            "by_category": cnt("category", sorted({a.category for a in alerts}))}


@router.get("/{alert_id}")
def get_alert(alert_id: int, db: Session = Depends(get_db), _=Depends(viewer)):
    a = db.get(Alert, alert_id)
    if not a:
        raise HTTPException(404, "alert not found")
    return alert_dict(a)


class Update(BaseModel):
    status: str | None = Field(None, pattern="^(open|acknowledged|resolved)$")
    disposition: str | None = Field(None, pattern="^(true_positive|false_positive|benign|needs_more_data|confirmed_incident)$")
    analyst_note: str | None = Field(None, max_length=5000)


@router.patch("/{alert_id}")
def update(alert_id: int, body: Update, db: Session = Depends(get_db), user=Depends(analyst)):
    a = db.get(Alert, alert_id)
    if not a:
        raise HTTPException(404, "alert not found")
    changes = body.model_dump(exclude_none=True)
    for k, v in changes.items():
        setattr(a, k, v)
    if body.disposition == "confirmed_incident":
        a.classification = "CONFIRMED_INCIDENT"
    elif body.disposition in ("false_positive", "benign"):
        a.classification = "BENIGN_OR_FALSE_POSITIVE"
    elif body.disposition:
        a.classification = "SUSPICIOUS_OBSERVATION"
    db.commit()
    audit(db, user.username, "update_alert", "alert", a.id, detail=changes)
    return alert_dict(a)
