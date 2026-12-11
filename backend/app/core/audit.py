from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.hashchain import GENESIS, LOCK_AUDIT, chain_hash, lock_chain
from app.core.timeutil import iso, utcnow
from app.models import AuditEvent


def _record(ev_actor, action, object_type, object_id, outcome, detail, ts) -> dict:
    return {"actor": ev_actor, "action": action, "object_type": object_type,
            "object_id": object_id, "outcome": outcome, "detail": detail, "ts": iso(ts)}


def audit(db: Session, actor: str, action: str, object_type: str, object_id=None,
          outcome: str = "success", detail: dict | None = None, commit: bool = True) -> AuditEvent:
    """Append an audit event. Never put secrets/plaintext/keys in `detail`."""
    lock_chain(db, LOCK_AUDIT)
    last = db.query(AuditEvent).order_by(AuditEvent.id.desc()).first()
    prev = last.event_hash if last else GENESIS
    ts = utcnow()
    oid = None if object_id is None else str(object_id)
    rec = _record(actor, action, object_type, oid, outcome, detail or {}, ts)
    ev = AuditEvent(actor=actor, action=action, object_type=object_type, object_id=oid,
                    outcome=outcome, detail=detail or {}, timestamp_utc=ts,
                    previous_event_hash=prev, event_hash=chain_hash(prev, rec))
    db.add(ev)
    if commit:
        db.commit()
    return ev


def verify_audit_chain(db: Session) -> dict:
    prev = GENESIS
    events = db.query(AuditEvent).order_by(AuditEvent.id).all()
    for ev in events:
        rec = _record(ev.actor, ev.action, ev.object_type, ev.object_id, ev.outcome, ev.detail,
                      ev.timestamp_utc)
        if ev.previous_event_hash != prev or chain_hash(prev, rec) != ev.event_hash:
            return {"valid": False, "broken_at_id": ev.id, "checked": len(events)}
        prev = ev.event_hash
    return {"valid": True, "broken_at_id": None, "checked": len(events), "head": prev}
