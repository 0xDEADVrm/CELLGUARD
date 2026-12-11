from __future__ import annotations

from sqlalchemy.orm import Session

from app.models import Alert


def create_alert(db: Session, *, category: str, severity: str, title: str, explanation: str, detector: str,
                 detector_version: str, recommended_action: str = "", telemetry: dict | None = None,
                 evidence_refs: list | None = None, score: float | None = None, score_kind: str = "rule",
                 confidence: str = "medium", data_status: str = "SIMULATED", observation_start=None,
                 observation_end=None, commit: bool = True, case_id: int | None = None) -> Alert:
    a = Alert(category=category, severity=severity, title=title[:255], explanation=explanation, detector=detector,
              detector_version=detector_version, recommended_action=recommended_action, telemetry=telemetry or {},
              evidence_refs=evidence_refs or [], score=score, score_kind=score_kind, confidence=confidence,
              data_status=data_status, classification="UNCLASSIFIED_OBSERVATION",
              observation_start=observation_start, observation_end=observation_end, case_id=case_id)
    db.add(a)
    if commit:
        db.commit()
        db.refresh(a)
    return a
