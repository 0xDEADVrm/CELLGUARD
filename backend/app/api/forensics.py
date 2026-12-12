import json

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import investigator, viewer
from app.core.audit import audit
from app.core.config import get_settings
from app.core.db import get_db
from app.core.timeutil import iso, utcnow
from app.forensics import evidence as EV
from app.forensics import reports as RP
from app.services.alerts import create_alert
from app.models import Alert, CaseNote, CaseRecord, CustodyEvent, EvidenceItem

router = APIRouter(prefix="/api/forensics", tags=["forensics"])


def ev_dict(e: EvidenceItem) -> dict:
    return {"id": e.id, "evidence_number": e.evidence_number, "description": e.description, "source": e.source,
            "collection_method": e.collection_method, "tool": f"{e.tool_name} {e.tool_version}",
            "time_source": e.time_source, "original_filename": e.original_filename, "size_bytes": e.size_bytes,
            "sha256": e.hash_sha256, "acquired_at": iso(e.acquired_at), "acquired_by": e.acquired_by,
            "limitations": e.limitations, "data_status": e.data_status}


def case_dict(c: CaseRecord, full=False) -> dict:
    d = {"id": c.id, "case_number": c.case_number, "title": c.title, "purpose": c.purpose,
         "authorization_ref": c.authorization_ref, "scope": c.scope, "investigator_role": c.investigator_role,
         "created_by": c.created_by, "created_at": iso(c.created_at), "status": c.status, "evidence_count": len(c.evidence)}
    if full:
        d["evidence"] = [ev_dict(e) for e in c.evidence]
        d["notes"] = [{"id": n.id, "author": n.author, "text": n.text, "created_at": iso(n.created_at)} for n in c.notes]
    return d


class CaseIn(BaseModel):
    title: str = Field(min_length=3, max_length=255)
    purpose: str = Field(min_length=3, max_length=4000)
    authorization_ref: str = Field(min_length=3, max_length=255)
    scope: str = Field(min_length=3, max_length=4000)


def _case_or_404(db, case_id) -> CaseRecord:
    c = db.get(CaseRecord, case_id)
    if not c:
        raise HTTPException(404, "case not found")
    return c


@router.post("/cases")
def create_case(body: CaseIn, db: Session = Depends(get_db), user=Depends(investigator)):
    n = db.query(CaseRecord).count() + 1
    c = CaseRecord(case_number=f"CG-{utcnow():%Y}-{n:04d}", title=body.title, purpose=body.purpose,
                   authorization_ref=body.authorization_ref, scope=body.scope, investigator_role=user.role,
                   created_by=user.username)
    db.add(c)
    db.commit()
    audit(db, user.username, "create_case", "case_record", c.id, detail={"case_number": c.case_number})
    return case_dict(c, True)


@router.get("/cases")
def list_cases(db: Session = Depends(get_db), _=Depends(viewer)):
    return [case_dict(c) for c in db.query(CaseRecord).order_by(CaseRecord.id.desc())]


@router.get("/cases/{case_id}")
def get_case(case_id: int, db: Session = Depends(get_db), user=Depends(viewer)):
    c = _case_or_404(db, case_id)
    d = case_dict(c, True)
    d["alerts"] = [{"id": a.id, "title": a.title, "severity": a.severity, "category": a.category,
                    "classification": a.classification, "disposition": a.disposition}
                   for a in db.query(Alert).filter(Alert.case_id == c.id)]
    audit(db, user.username, "view_case", "case_record", c.id)
    return d


class StatusIn(BaseModel):
    status: str = Field(pattern="^(open|under_review|closed)$")


@router.patch("/cases/{case_id}")
def set_status(case_id: int, body: StatusIn, db: Session = Depends(get_db), user=Depends(investigator)):
    c = _case_or_404(db, case_id)
    old = c.status
    c.status = body.status
    db.commit()
    audit(db, user.username, "case_status", "case_record", c.id, detail={"from": old, "to": body.status})
    if old != body.status:
        create_alert(db, category="FORENSICS", severity="low", title=f"Case {c.case_number} status: {old} → {body.status}",
                     explanation="Forensic case update (informational).", detector="case_workflow", detector_version="1.0",
                     score_kind="rule", confidence="high", recommended_action="None required; for awareness.",
                     telemetry={"case_number": c.case_number, "from": old, "to": body.status, "by": user.username},
                     data_status="DERIVED", case_id=c.id)
        db.commit()
    return case_dict(c)


class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=10000)


@router.post("/cases/{case_id}/notes")
def add_note(case_id: int, body: NoteIn, db: Session = Depends(get_db), user=Depends(investigator)):
    c = _case_or_404(db, case_id)
    n = CaseNote(case_id=c.id, author=user.username, text=body.text)
    db.add(n)
    db.commit()
    audit(db, user.username, "add_note", "case_record", c.id)
    return {"id": n.id, "author": n.author, "text": n.text, "created_at": iso(n.created_at)}


@router.post("/cases/{case_id}/evidence")
async def upload_evidence(case_id: int, file: UploadFile = File(...), description: str = Form(..., min_length=3),
                          source: str = Form(..., min_length=3), collection_method: str = Form(..., min_length=3),
                          limitations: str = Form(""), data_status: str = Form("SIMULATED", pattern="^(VERIFIED_SOURCE|DERIVED|ESTIMATED|SIMULATED)$"),
                          db: Session = Depends(get_db), user=Depends(investigator)):
    c = _case_or_404(db, case_id)
    if c.status == "closed":
        raise HTTPException(409, "case is closed")
    data = await file.read()
    if len(data) > get_settings().max_upload_mb * 2**20:
        raise HTTPException(413, "file too large")
    item = EV.acquire(db, c, data, file.filename or "evidence.bin", description, source, collection_method,
                      user.username, limitations, data_status)
    db.commit()
    audit(db, user.username, "acquire_evidence", "evidence_item", item.id, detail={"sha256": item.hash_sha256})
    return ev_dict(item)


@router.post("/cases/{case_id}/evidence/from-alert/{alert_id}")
def evidence_from_alert(case_id: int, alert_id: int, db: Session = Depends(get_db), user=Depends(investigator)):
    c = _case_or_404(db, case_id)
    a = db.get(Alert, alert_id)
    if not a:
        raise HTTPException(404, "alert not found")
    snapshot = {"alert_id": a.id, "created_at": iso(a.created_at), "category": a.category, "severity": a.severity,
                "title": a.title, "classification": a.classification, "score": a.score, "score_kind": a.score_kind,
                "confidence": a.confidence, "explanation": a.explanation, "telemetry": a.telemetry,
                "evidence_refs": a.evidence_refs, "detector": a.detector, "detector_version": a.detector_version,
                "data_status": a.data_status, "snapshot_taken_at": iso(utcnow())}
    from app.models import LiveCellObservation, LiveRawRecord
    raws = []
    for ref in a.evidence_refs or []:  # v2.4: preserve the raw sensor records and original timestamps
        if ref.get("type") == "live_raw_record" and ref.get("id"):
            r = db.get(LiveRawRecord, ref["id"])
            if r:
                raws.append({"raw_record_id": r.id, "sha256": r.sha256, "received_at": iso(r.received_at),
                             "event_id": r.event_id, "payload": r.payload})
        if ref.get("type") == "live_cell_observation" and ref.get("id"):
            o = db.get(LiveCellObservation, ref["id"])
            if o:
                snapshot.setdefault("observations", []).append(
                    {"id": o.id, "observed_at_device": iso(o.observed_at), "received_at_server": iso(o.received_at),
                     "event_id": o.event_id, "seq": o.seq, "measurement_source": o.measurement_source,
                     "location_source": o.location_source, "raw_record_id": o.raw_record_id})
    if raws:
        snapshot["raw_records"] = raws
    data = json.dumps(snapshot, indent=2, sort_keys=True, default=str).encode()
    item = EV.acquire(db, c, data, f"alert-{a.id}.json", f"Snapshot of alert #{a.id}: {a.title}",
                      f"CELLGUARD alert store (detector {a.detector})", "Application export of alert record + telemetry",
                      user.username, "Derived record; refers to underlying telemetry/captures listed in evidence_refs.",
                      a.data_status)
    a.case_id = c.id
    db.commit()
    audit(db, user.username, "evidence_from_alert", "evidence_item", item.id, detail={"alert_id": a.id})
    return ev_dict(item)


@router.post("/evidence/{evidence_id}/verify")
def verify(evidence_id: int, db: Session = Depends(get_db), user=Depends(investigator)):
    e = db.get(EvidenceItem, evidence_id)
    if not e:
        raise HTTPException(404, "evidence not found")
    r = EV.verify(db, e, user.username)
    db.commit()
    r["custody_chain"] = EV.verify_custody_chain(db, e.id)
    audit(db, user.username, "verify_evidence", "evidence_item", e.id, detail={"match": r["match"]})
    if not r["match"] or not r["custody_chain"]["valid"]:
        create_alert(db, category="FORENSICS", severity="critical", title=f"Evidence integrity failure: {e.evidence_number}",
                     explanation="Re-computed SHA-256 differs from the acquisition hash or the custody chain is broken. "
                                 "The stored copy can no longer be shown to be unaltered.",
                     detector="evidence_verify", detector_version="1.0", score_kind="rule", confidence="high",
                     recommended_action="Freeze the case, preserve the storage volume, review custody and audit logs.",
                     telemetry={"evidence_id": e.id, **{k: v for k, v in r.items() if k != "custody_chain"},
                                "custody_chain_valid": r["custody_chain"]["valid"]}, data_status="DERIVED",
                     case_id=e.case_id)
        db.commit()
    return r


@router.get("/evidence/{evidence_id}/custody")
def custody(evidence_id: int, db: Session = Depends(get_db), _=Depends(viewer)):
    evs = db.query(CustodyEvent).filter(CustodyEvent.evidence_id == evidence_id).order_by(CustodyEvent.id).all()
    return {"events": [{"id": c.id, "actor": c.actor, "action": c.action, "timestamp_utc": iso(c.timestamp_utc),
                        "notes": c.notes, "hash_at_event": c.hash_at_event, "previous_event_hash": c.previous_event_hash,
                        "event_hash": c.event_hash} for c in evs],
            "chain": EV.verify_custody_chain(db, evidence_id)}


@router.get("/cases/{case_id}/report.pdf")
def report(case_id: int, db: Session = Depends(get_db), user=Depends(viewer)):
    c = _case_or_404(db, case_id)
    for e in c.evidence:
        EV.add_custody(db, e, user.username, "accessed", "Included in PDF case report")
    db.commit()
    pdf = RP.case_report_pdf(db, c, db.query(Alert).filter(Alert.case_id == c.id).all())
    audit(db, user.username, "case_report", "case_record", c.id)
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{c.case_number}-report.pdf"'})


@router.get("/cases/{case_id}/export.zip")
def export(case_id: int, db: Session = Depends(get_db), user=Depends(investigator)):
    c = _case_or_404(db, case_id)
    data, info = RP.case_bundle_zip(db, c, db.query(Alert).filter(Alert.case_id == c.id).all(), user.username)
    db.commit()
    audit(db, user.username, "export_case", "case_record", c.id, detail=info)
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{c.case_number}-evidence.zip"',
                             "X-Manifest-SHA256": info["manifest_sha256"]})
