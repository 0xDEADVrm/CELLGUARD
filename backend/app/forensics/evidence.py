"""Evidence management: write-once storage, SHA-256 at acquisition, re-verification,
hash-chained chain-of-custody events (spec §4.9 / Module 9).

A SHA-256 match shows the stored bytes are identical to the bytes hashed at acquisition.
It does NOT prove who created the file, that its contents are true, or legal admissibility
(see docs/LEGAL_AND_ETHICS.md — Bharatiya Sakshya Adhiniyam, 2023 certification requirements).
"""
from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.hashchain import GENESIS, LOCK_CUSTODY, chain_hash, lock_chain
from app.core.timeutil import iso, utcnow
from app.models import CaseRecord, CustodyEvent, EvidenceItem

TOOL_NAME = "CELLGUARD"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(chunk):
            h.update(b)
    return h.hexdigest()


def _custody_record(e: CustodyEvent) -> dict:
    return {"evidence_id": e.evidence_id, "actor": e.actor, "action": e.action, "ts": iso(e.timestamp_utc),
            "notes": e.notes, "hash_at_event": e.hash_at_event}


def add_custody(db: Session, evidence: EvidenceItem, actor: str, action: str, notes: str = "",
                hash_at_event: str | None = None) -> CustodyEvent:
    lock_chain(db, LOCK_CUSTODY, evidence.id)
    last = (db.query(CustodyEvent).filter(CustodyEvent.evidence_id == evidence.id)
            .order_by(CustodyEvent.id.desc()).first())
    prev = last.event_hash if last else GENESIS
    ev = CustodyEvent(evidence_id=evidence.id, actor=actor, action=action, timestamp_utc=utcnow(),
                      notes=notes, hash_at_event=hash_at_event, previous_event_hash=prev, event_hash="")
    ev.event_hash = chain_hash(prev, _custody_record(ev))
    db.add(ev)
    return ev


def verify_custody_chain(db: Session, evidence_id: int) -> dict:
    prev = GENESIS
    evs = db.query(CustodyEvent).filter(CustodyEvent.evidence_id == evidence_id).order_by(CustodyEvent.id).all()
    for e in evs:
        if e.previous_event_hash != prev or chain_hash(prev, _custody_record(e)) != e.event_hash:
            return {"valid": False, "broken_at_event": e.id, "events": len(evs)}
        prev = e.event_hash
    return {"valid": True, "events": len(evs), "head": prev}


def next_evidence_number(db: Session, case: CaseRecord) -> str:
    n = db.query(EvidenceItem).filter(EvidenceItem.case_id == case.id).count() + 1
    return f"{case.case_number}-E{n:03d}"


def acquire(db: Session, case: CaseRecord, data: bytes, original_filename: str, description: str, source: str,
            collection_method: str, actor: str, limitations: str = "", data_status: str = "SIMULATED") -> EvidenceItem:
    s = get_settings()
    digest = sha256_bytes(data)
    number = next_evidence_number(db, case)
    case_dir = Path(s.evidence_dir) / case.case_number
    case_dir.mkdir(parents=True, exist_ok=True)
    safe = "".join(ch for ch in Path(original_filename).name if ch.isalnum() or ch in "._-")[:80] or "evidence.bin"
    path = case_dir / f"{number}__{safe}"
    if path.exists():
        raise FileExistsError("evidence path already exists (write-once)")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(path, stat.S_IRUSR | stat.S_IRGRP)  # 0440: read-only original
    stored = sha256_file(path)
    if stored != digest:
        raise OSError("hash mismatch immediately after write")
    from app.core.config import get_settings as _gs
    item = EvidenceItem(evidence_number=number, case_id=case.id, description=description, source=source,
                        collection_method=collection_method, tool_name=TOOL_NAME, tool_version=_gs().version,
                        original_filename=original_filename, file_uri=str(path), size_bytes=len(data),
                        hash_sha256=digest, acquired_at=utcnow(), acquired_by=actor, limitations=limitations,
                        data_status=data_status)
    db.add(item)
    db.flush()
    add_custody(db, item, actor, "acquired", f"Acquired via {collection_method}; stored read-only", digest)
    return item


def verify(db: Session, item: EvidenceItem, actor: str) -> dict:
    p = Path(item.file_uri)
    if not p.exists():
        result = {"match": False, "reason": "file missing", "expected": item.hash_sha256, "actual": None}
    else:
        actual = sha256_file(p)
        result = {"match": actual == item.hash_sha256, "expected": item.hash_sha256, "actual": actual,
                  "read_only": not (p.stat().st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))}
    add_custody(db, item, actor, "verified", "match" if result["match"] else "MISMATCH", result.get("actual"))
    result["verified_at"] = iso(utcnow())
    result["note"] = ("Integrity relative to the acquisition hash only; does not establish authorship, truth of "
                      "content, or admissibility.")
    return result
