"""v2.4 live ingestion pipeline: provenance, idempotency, raw preservation, heartbeats and delivery statistics.

Delivery model (agent ↔ engine)
  * The agent keeps every observation in a local persistent queue and gives each one a per-device sequence
    number ``seq`` and an ``event_id`` (SHA-256 of device/seq/time/cell). It deletes a queued record only after
    the server has acknowledged its event_id.
  * The server stores each record exactly once (unique ``event_id``); a re-sent record is counted as a
    duplicate and acknowledged again, so retries after a lost response are safe (idempotent).
  * Invalid records are not dropped: the raw record and the reason are stored (``live_rejected_record``) and
    acknowledged so the agent does not retry them forever.
  * The record as sent is kept verbatim (canonical JSON + SHA-256, ``live_raw_record``) separately from the
    derived observation; any subscriber identity key is redacted before storage and the record rejected.

Processing is synchronous inside the async request (validation → store → rules → commit), which keeps the
outcome deterministic and the acknowledgement truthful: an event_id is acknowledged only once it is committed.
"""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from statistics import median

from sqlalchemy.orm import Session

from app.core.timeutil import iso, utcnow
from app.models import (LiveCellObservation, LiveDevice, LiveHeartbeat, LiveIngestBatch, LiveRawRecord,
                        LiveRejectedRecord)

SCHEMA_VERSIONS = (1, 2)
# Subscriber/content identifiers CELLGUARD never accepts (case-insensitive, also inside nested objects).
FORBIDDEN_KEYS = {"imsi", "imei", "imeisv", "msisdn", "iccid", "subscriberid", "subscriber_id", "line1number",
                  "phone_number", "phonenumber", "meid", "esn", "sim_serial", "simserialnumber", "sms", "sms_body",
                  "message_body", "call_log", "calllog", "contacts", "suci", "supi", "tmsi", "guti"}
MEASUREMENT_SOURCES = ("live", "replay")
LOCATION_SOURCES = ("gps", "network", "passive", "fused", "none")


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def find_forbidden(obj, path: str = "") -> list[str]:
    found = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower().replace("-", "_") in FORBIDDEN_KEYS:
                found.append(f"{path}{k}")
            found += find_forbidden(v, f"{path}{k}.")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            found += find_forbidden(v, f"{path}{i}.")
    return found


def redact(obj):
    if isinstance(obj, dict):
        return {k: ("[REDACTED]" if str(k).lower().replace("-", "_") in FORBIDDEN_KEYS else redact(v))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    return obj


def store_raw(db: Session, dev: LiveDevice, raw, batch_id: str | None, event_id: str | None) -> LiveRawRecord:
    payload = canonical(redact(raw))
    r = LiveRawRecord(device_id=dev.id, batch_id=batch_id, event_id=event_id, payload=payload,
                      sha256=hashlib.sha256(payload.encode()).hexdigest())
    db.add(r)
    db.flush()
    return r


def reject(db: Session, dev: LiveDevice, raw_row: LiveRawRecord | None, batch_id, event_id, reason: str) -> None:
    db.add(LiveRejectedRecord(device_id=dev.id, batch_id=batch_id, event_id=event_id, reason=reason[:255],
                              raw_record_id=raw_row.id if raw_row else None))


def event_exists(db: Session, event_id: str) -> bool:
    return db.query(LiveCellObservation.id).filter(LiveCellObservation.event_id == event_id).first() is not None \
        or db.query(LiveRejectedRecord.id).filter(LiveRejectedRecord.event_id == event_id).first() is not None


def check_event_id(v) -> str | None:
    if v is None:
        return None
    v = str(v)
    if not (8 <= len(v) <= 64) or not all(c.isalnum() or c in "-_" for c in v):
        raise ValueError("event_id must be 8-64 characters [A-Za-z0-9_-]")
    return v


def check_batch_id(v) -> str | None:
    return None if v is None else check_event_id(v)


def record_batch(db: Session, dev: LiveDevice, kind: str, schema_version: int, batch_id: str | None, res: dict,
                 seqs: list[int], started: datetime, latencies: list[float]) -> None:
    gaps = 0
    if seqs:
        s = sorted(set(seqs))
        prev = dev.last_seq
        if prev is not None and s[0] > prev + 1:
            gaps += s[0] - prev - 1
        gaps += sum(b - a - 1 for a, b in zip(s, s[1:], strict=False) if b > a + 1)
        dev.last_seq = max(prev or 0, s[-1])
    db.add(LiveIngestBatch(device_id=dev.id, batch_id=batch_id, kind=kind, schema_version=schema_version,
                           records=res.get("records", 0), accepted=res.get("accepted", 0),
                           duplicates=res.get("duplicates", 0), rejected=res.get("rejected", 0),
                           processing_ms=round((utcnow() - started).total_seconds() * 1000, 2),
                           max_latency_ms=max(latencies) if latencies else None,
                           seq_first=min(seqs) if seqs else None, seq_last=max(seqs) if seqs else None, seq_gaps=gaps))


def _parse_dt(v) -> datetime | None:
    if not isinstance(v, str):
        return None
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.astimezone(UTC) if dt.tzinfo else None


HB_KEYS = {"queue_depth", "queue_bytes", "uptime_s", "agent_version", "interval_s", "collected", "sent", "failures",
           "last_error", "battery", "termux_api", "cellinfo", "location", "permissions", "storage_full",
           "last_collect_at", "last_success_at", "consecutive_failures", "offline_since", "platform"}


def heartbeat(db: Session, dev: LiveDevice, body: dict) -> dict:
    """Store an agent heartbeat. The clock offset is the agent's clock minus the server's at receipt (it also
    contains the one-way network delay, so offsets below a few seconds are not meaningful)."""
    if find_forbidden(body):
        raise ValueError("heartbeat contains a subscriber identifier key, which CELLGUARD never accepts")
    now = utcnow()
    sent = _parse_dt(body.get("sent_at"))
    offset = round((sent - now).total_seconds(), 3) if sent else None
    status = {k: body[k] for k in HB_KEYS if k in body}
    if len(canonical(status)) > 16_000:
        raise ValueError("heartbeat too large")
    qd = body.get("queue_depth")
    hb = LiveHeartbeat(device_id=dev.id, sent_at=sent, clock_offset_s=offset,
                       queue_depth=int(qd) if isinstance(qd, (int, float)) else None,
                       uptime_s=float(body["uptime_s"]) if isinstance(body.get("uptime_s"), (int, float)) else None,
                       agent_version=str(body.get("agent_version", ""))[:32] or None, status=status)
    db.add(hb)
    dev.last_heartbeat_at, dev.clock_offset_s = now, offset
    dev.agent_version = hb.agent_version or dev.agent_version
    dev.diagnostics = status
    warnings = []
    if offset is not None and abs(offset) > 30:
        warnings.append(f"device clock differs from the server by {offset:+.0f} s; enable automatic time on the phone")
    db.commit()
    return {"server_time": iso(now), "clock_offset_s": offset, "warnings": warnings}


def _pct(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    k = (len(xs) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 1)


def data_gaps(times: list[datetime], interval_s: float | None) -> dict:
    """Gaps in observation time longer than 3× the collection interval (median spacing if not reported)."""
    ts = sorted({t if t.tzinfo else t.replace(tzinfo=UTC) for t in times})
    if len(ts) < 2:
        return {"interval_s": interval_s, "gaps": [], "gap_count": 0, "longest_gap_s": None}
    d = [(b - a).total_seconds() for a, b in zip(ts, ts[1:], strict=False)]
    iv = interval_s
    if not iv:
        pos = [x for x in d if x > 0]
        iv = median(pos) if pos else None
    thr = 3 * (iv or 15)
    gaps = [{"from": iso(a), "to": iso(b), "seconds": round(s, 1)} for a, b, s in zip(ts, ts[1:], d, strict=False)
            if s > thr]
    return {"interval_s": iv, "threshold_s": thr, "gaps": gaps[-50:], "gap_count": len(gaps),
            "longest_gap_s": round(max(d), 1)}


def device_pipeline(db: Session, dev: LiveDevice, since: datetime, until: datetime | None = None) -> dict:
    until = until or utcnow()
    bq = db.query(LiveIngestBatch).filter(LiveIngestBatch.device_id == dev.id, LiveIngestBatch.received_at >= since,
                                          LiveIngestBatch.received_at <= until)
    batches = bq.all()
    data = [b for b in batches if b.kind != "heartbeat"]
    recs = sum(b.records for b in data)
    acc = sum(b.accepted for b in data)
    dup = sum(b.duplicates for b in data)
    rej = sum(b.rejected for b in data)
    obs = db.query(LiveCellObservation.observed_at, LiveCellObservation.ingest_latency_ms,
                   LiveCellObservation.measurement_source)\
        .filter(LiveCellObservation.device_id == dev.id, LiveCellObservation.received_at >= since,
                LiveCellObservation.received_at <= until).all()
    live_lat = [lat for _, lat, src in obs if lat is not None and src != "replay"]
    reasons: dict[str, int] = {}
    for (r,) in db.query(LiveRejectedRecord.reason).filter(LiveRejectedRecord.device_id == dev.id,
                                                          LiveRejectedRecord.received_at >= since).all():
        reasons[r] = reasons.get(r, 0) + 1
    hbs = db.query(LiveHeartbeat).filter(LiveHeartbeat.device_id == dev.id, LiveHeartbeat.received_at >= since)\
        .order_by(LiveHeartbeat.received_at.desc()).limit(500).all()
    last_hb = hbs[0] if hbs else None
    interval = (dev.diagnostics or {}).get("interval_s")
    interruptions = sum(1 for h in hbs if (h.status or {}).get("offline_since"))
    return {
        "device_id": dev.id, "device": dev.name, "kind": dev.kind,
        "batches": len(data), "records_received": recs, "accepted": acc, "duplicates": dup, "rejected": rej,
        "ingest_success_rate": round(acc / (acc + rej), 4) if acc + rej else None,
        "seq_gaps": sum(b.seq_gaps for b in data),
        "latency_ms": {"p50": _pct(live_lat, 0.5), "p95": _pct(live_lat, 0.95), "max": max(live_lat) if live_lat else None,
                       "n": len(live_lat),
                       "note": "observation time (device clock) → server receipt; includes queueing while offline"},
        "processing_ms_p95": _pct([b.processing_ms for b in data if b.processing_ms is not None], 0.95),
        "replayed_records": sum(1 for _, _, s in obs if s == "replay"),
        "reject_reasons": dict(sorted(reasons.items(), key=lambda kv: -kv[1])[:20]),
        "gaps": data_gaps([t for t, _, s in obs if s != "replay"], interval),
        "heartbeats": len(hbs), "last_heartbeat_at": iso(dev.last_heartbeat_at),
        "queue_depth": last_hb.queue_depth if last_hb else None,
        "clock_offset_s": dev.clock_offset_s, "agent_version": dev.agent_version,
        "uptime_s": last_hb.uptime_s if last_hb else None,
        "connectivity_interruptions_reported": interruptions,
        "diagnostics": dev.diagnostics or {},
        "last_seen_at": iso(dev.last_seen_at),
    }


def overview(db: Session, hours: int = 24) -> dict:
    since = utcnow() - timedelta(hours=hours)
    devs = db.query(LiveDevice).order_by(LiveDevice.id).all()
    per = [device_pipeline(db, d, since) for d in devs]
    acc = sum(p["accepted"] for p in per)
    rej = sum(p["rejected"] for p in per)
    return {"window_hours": hours, "since": iso(since), "devices": per,
            "totals": {"accepted": acc, "rejected": rej, "duplicates": sum(p["duplicates"] for p in per),
                       "seq_gaps": sum(p["seq_gaps"] for p in per),
                       "ingest_success_rate": round(acc / (acc + rej), 4) if acc + rej else None}}
