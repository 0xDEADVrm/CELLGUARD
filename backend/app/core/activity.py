"""Verifier for the user-activity chain written by the Laravel gateway (gateway/app/Support/ActivityLog.php).

    event_hash = SHA-256(previous_event_hash || canonical_json(record))
    record = {username, role, category, module, action, method, path, status, filename, content_sha256,
              detail, ts}
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.hashchain import GENESIS, chain_hash
from app.core.timeutil import iso
from app.models import ActivityEvent

LOCK_ACTIVITY = 0x43474143  # "CGAC"


def record(e: ActivityEvent) -> dict:
    return {"username": e.username, "role": e.role, "category": e.category, "module": e.module, "action": e.action,
            "method": e.method, "path": e.path, "status": e.status, "filename": e.filename,
            "content_sha256": e.content_sha256, "detail": e.detail if e.detail is not None else {},
            "ts": iso(e.timestamp_utc)}


def verify(db: Session) -> dict:
    prev, n = GENESIS, 0
    for e in db.query(ActivityEvent).order_by(ActivityEvent.id).yield_per(1000):
        n += 1
        if e.previous_event_hash != prev or chain_hash(prev, record(e)) != e.event_hash:
            return {"valid": False, "broken_at_id": e.id, "checked": n}
        prev = e.event_hash
    return {"valid": True, "broken_at_id": None, "checked": n, "head": prev}
