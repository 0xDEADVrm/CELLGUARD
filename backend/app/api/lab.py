from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import analyst, viewer
from app.core.audit import audit
from app.core.db import get_db
from app.core.timeutil import iso, utcnow
from app.lab import scenarios
from app.models import LabScenarioRun
from app.services.alerts import create_alert

router = APIRouter(prefix="/api/lab", tags=["lab"])


@router.get("/scenarios")
def catalog(_=Depends(viewer)):
    return [{"key": k, "name": v["name"], "observe": v["observe"], "defense": v["defense"],
             "version": scenarios.VERSION, "safety_scope": scenarios.SAFETY} for k, v in scenarios.CATALOG.items()]


@router.post("/scenarios/{key}/run")
def run(key: str, db: Session = Depends(get_db), user=Depends(analyst)):
    if key not in scenarios.CATALOG:
        raise HTTPException(404, "unknown scenario")
    started = utcnow()
    r = scenarios.run(key)
    rec = LabScenarioRun(scenario_key=key, scenario_version=r["version"], started_at=started, completed_at=utcnow(),
                         expected_detection=r["expected_detection"], observed_detection=r["observed_detection"],
                         passed=r["passed"], timeline=r["timeline"], detection_latency_ms=r["detection_latency_ms"],
                         safety_scope=r["safety_scope"], run_by=user.username)
    db.add(rec)
    db.commit()
    ids = []
    for a in r["alerts"]:
        al = create_alert(db, category=a["category"], severity=a["severity"], title=a["title"], explanation=a["explanation"],
                          detector=f"lab:{key}", detector_version=r["version"], recommended_action=a["recommended_action"],
                          telemetry=a["telemetry"] | {"lab_run_id": rec.id}, confidence=a["confidence"],
                          evidence_refs=[{"type": "lab_scenario_run", "id": rec.id}])
        ids.append(al.id)
    audit(db, user.username, "run_lab_scenario", "lab_scenario_run", rec.id, detail={"key": key, "passed": r["passed"]})
    return {"run_id": rec.id, **{k: v for k, v in r.items() if k != "alerts"}, "alerts_created": ids}


@router.get("/runs")
def runs(db: Session = Depends(get_db), _=Depends(viewer)):
    return [{"id": r.id, "scenario_key": r.scenario_key, "passed": r.passed, "started_at": iso(r.started_at),
             "detection_latency_ms": r.detection_latency_ms, "run_by": r.run_by}
            for r in db.query(LabScenarioRun).order_by(LabScenarioRun.id.desc()).limit(200)]
