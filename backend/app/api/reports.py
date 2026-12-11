from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from app.api.deps import analyst, viewer
from app.core.audit import audit
from app.core.db import get_db
from app.core.timeutil import utcnow
from app.forensics import reports as RP
from app.models import Alert, ModelRegistry, SystemSetting
from app.services import validation

router = APIRouter(prefix="/api/reports", tags=["reports"])


@router.get("/alerts.pdf")
def alerts_pdf(severity: str | None = None, db: Session = Depends(get_db), user=Depends(viewer)):
    q = db.query(Alert)
    if severity:
        q = q.filter(Alert.severity.in_(severity.split(",")))
    pdf = RP.alerts_report_pdf(q.order_by(Alert.id.desc()).all())
    audit(db, user.username, "report_alerts_pdf", "report")
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="cellguard-alerts-{utcnow():%Y%m%dT%H%M%SZ}.pdf"'})


@router.get("/alerts.csv")
def alerts_csv(db: Session = Depends(get_db), user=Depends(viewer)):
    data = RP.alerts_csv(db.query(Alert).order_by(Alert.id).all())
    audit(db, user.username, "report_alerts_csv", "report")
    return Response(data, media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="cellguard-alerts-{utcnow():%Y%m%dT%H%M%SZ}.csv"'})


@router.get("/evaluation.pdf")
def evaluation_pdf(db: Session = Depends(get_db), user=Depends(viewer)):
    m = db.query(ModelRegistry).filter(ModelRegistry.is_active.is_(True)).order_by(ModelRegistry.id.desc()).first()
    if not m:
        raise HTTPException(404, "no evaluation available")
    v = db.get(SystemSetting, "last_validation")
    pdf = RP.evaluation_report_pdf(m.metrics_json, v.value if v else None)
    audit(db, user.username, "report_evaluation_pdf", "report")
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="cellguard-accuracy-report.pdf"'})


@router.post("/validation/run")
def run_validation(fast: bool = True, db: Session = Depends(get_db), user=Depends(analyst)):
    r = validation.run_all(fast=fast)
    r["run_at"] = utcnow().isoformat()
    s = db.get(SystemSetting, "last_validation")
    if s:
        s.value, s.updated_by, s.updated_at = r, user.username, utcnow()
    else:
        db.add(SystemSetting(key="last_validation", value=r, updated_by=user.username))
    db.commit()
    audit(db, user.username, "run_validation", "report", detail=r["summary"])
    return r


@router.get("/validation")
def last_validation(db: Session = Depends(get_db), _=Depends(viewer)):
    s = db.get(SystemSetting, "last_validation")
    if not s:  # fresh installation: an empty state, not an error
        return {"available": False, "detail": "The validation suite has not been run on this server yet."}
    return {"available": True, **s.value}
