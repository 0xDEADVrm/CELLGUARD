"""Field-test sessions (v2.4): a named, authorized test with one device over a time window, its data-quality report
and a tamper-evident export.

The session does not change how data is collected; it *selects* the device's observations whose observation time
falls inside [started_at, ended_at] (or now while running).

Export (ZIP): raw.jsonl (records exactly as sent, with SHA-256), observations.jsonl + observations.csv (derived),
alerts.jsonl, quality_report.json, manifest.json (SHA-256 and record count per file, session, software and analysis
parameters) and manifest.sig.ed25519.hex (Ed25519 over the canonical manifest, key shared with forensic exports).
``verify_export`` re-hashes every file, re-checks every raw record hash and the signature.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import zipfile
from datetime import UTC, datetime
from statistics import median

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from sqlalchemy.orm import Session

from app.api.alerts import alert_dict
from app.core.config import get_settings
from app.core.hashchain import canonical as chain_canonical
from app.core.timeutil import iso, utcnow
from app.forensics import signing
from app.live import cells as LC
from app.live import pipeline as LP
from app.models import (Alert, FieldSession, LiveCellObservation, LiveDevice, LiveHeartbeat, LiveRawRecord,
                        LiveRejectedRecord)

FIELDS = ("mcc", "mnc", "lac_tac", "cell_identity", "pci", "arfcn", "rsrp", "rsrq", "sinr", "rssi")
CSV_COLS = ("id", "event_id", "seq", "observed_at", "received_at", "rat", "registered", "mcc", "mnc", "lac_tac",
            "cell_identity", "pci", "arfcn", "rsrp", "rsrq", "sinr", "rssi", "probe_lat", "probe_lon",
            "probe_accuracy_m", "location_source", "location_age_s", "measurement_source", "validation_status",
            "ingest_latency_ms", "transition", "match_source", "raw_record_id", "raw_sha256")
STATIONARY_SPEED_MPS = 0.5
EXPORT_FORMAT = "cellguard-field-session/1"


def _aware(dt):
    return None if dt is None else (dt if dt.tzinfo else dt.replace(tzinfo=UTC))


def window(s: FieldSession) -> tuple[datetime, datetime]:
    return _aware(s.started_at), _aware(s.ended_at) or utcnow()


def session_dict(db: Session, s: FieldSession) -> dict:
    a, b = window(s)
    dev = db.get(LiveDevice, s.device_id)
    n = db.query(LiveCellObservation).filter(LiveCellObservation.device_id == s.device_id,
                                             LiveCellObservation.observed_at >= a,
                                             LiveCellObservation.observed_at <= b).count()
    return {"id": s.id, "name": s.name, "device_id": s.device_id, "device": dev.name if dev else None,
            "mode": s.mode, "test_area": s.test_area, "config": s.config, "authorization_ref": s.authorization_ref,
            "notes": s.notes, "created_by": s.created_by, "started_at": iso(s.started_at), "ended_at": iso(s.ended_at),
            "running": s.ended_at is None, "observations": n, "case_id": s.case_id, "evidence_id": s.evidence_id,
            "last_export_sha256": s.last_export_sha256}


def _obs(db: Session, s: FieldSession) -> list[LiveCellObservation]:
    a, b = window(s)
    return db.query(LiveCellObservation).filter(LiveCellObservation.device_id == s.device_id,
                                                LiveCellObservation.observed_at >= a,
                                                LiveCellObservation.observed_at <= b)\
        .order_by(LiveCellObservation.observed_at, LiveCellObservation.id).all()


def _robust(xs: list[float]) -> dict | None:
    if not xs:
        return None
    m = median(xs)
    return {"n": len(xs), "median": round(m, 2), "mad": round(median(abs(x - m) for x in xs) * 1.4826, 2),
            "min": min(xs), "max": max(xs)}


def movement(serving: list[LiveCellObservation]) -> dict:
    """Split serving-cell reports into stationary / moving by the speed between consecutive GPS-located captures
    (positions with accuracy ≤ 50 m only; speed below 0.5 m/s = stationary)."""
    pts = [o for o in serving if o.probe_lat is not None and (o.probe_accuracy_m or 0) <= 50]
    seg = {"stationary": [], "moving": []}
    dist = 0.0
    for p, q in zip(pts, pts[1:], strict=False):
        dt = (_aware(q.observed_at) - _aware(p.observed_at)).total_seconds()
        if dt <= 0:
            continue
        d = LC._dist_m(p.probe_lat, p.probe_lon, q.probe_lat, q.probe_lon)
        dist += d
        seg["stationary" if d / dt < STATIONARY_SPEED_MPS else "moving"].append(q)
    out = {"located_points_used": len(pts), "distance_m": round(dist, 1),
           "speed_threshold_mps": STATIONARY_SPEED_MPS}
    for k, rows in seg.items():
        changes = sum(1 for a, b in zip(rows, rows[1:], strict=False) if a.cell_identity != b.cell_identity)
        dur = sum(1 for _ in rows)
        out[k] = {"reports": dur, "rsrp_dbm": _robust([r.rsrp for r in rows if r.rsrp is not None]),
                  "rsrq_db": _robust([r.rsrq for r in rows if r.rsrq is not None]),
                  "serving_cell_changes": changes, "distinct_cells": len({r.cell_identity for r in rows})}
    out["note"] = ("Handset RSRP varies ±6 dB even when stationary (fading, body loss); compare the stationary MAD with "
                   "the moving one rather than single readings.")
    return out


def quality_report(db: Session, s: FieldSession) -> dict:
    a, b = window(s)
    dev = db.get(LiveDevice, s.device_id)
    obs = _obs(db, s)
    live = [o for o in obs if o.measurement_source != "replay"]
    serving = [o for o in live if o.registered]
    captures = sorted({_aware(o.observed_at) for o in live})
    cap_with_serving = len({_aware(o.observed_at) for o in serving})
    pipe = LP.device_pipeline(db, dev, a, b) if dev else {}
    hbs = db.query(LiveHeartbeat).filter(LiveHeartbeat.device_id == s.device_id, LiveHeartbeat.received_at >= a,
                                         LiveHeartbeat.received_at <= b).order_by(LiveHeartbeat.received_at).all()
    cellinfo_ok = [bool(((h.status or {}).get("cellinfo") or {}).get("serving")) for h in hbs
                   if (h.status or {}).get("cellinfo") is not None]
    loc_src: dict[str, int] = {}
    for o in serving:
        loc_src[o.location_source or "unknown"] = loc_src.get(o.location_source or "unknown", 0) + 1
    acc = [o.probe_accuracy_m for o in serving if o.probe_accuracy_m is not None]
    interval = (s.config or {}).get("interval_s") or (dev.diagnostics or {}).get("interval_s") if dev else None
    gaps = LP.data_gaps(captures, interval)
    dur = (b - a).total_seconds()
    expected = dur / interval + 1 if interval else None  # n captures span n-1 intervals
    alerts = db.query(Alert).filter(Alert.detector.like("live:%"), Alert.observation_start >= a,
                                    Alert.observation_start <= b).all()
    alerts = [x for x in alerts if (x.telemetry or {}).get("device_id") == s.device_id]
    replayed = len(obs) - len(live)
    return {
        "session": {"id": s.id, "name": s.name, "device": dev.name if dev else None, "mode_declared": s.mode,
                    "started_at": iso(a), "ended_at": iso(s.ended_at), "duration_s": round(dur, 1)},
        "validation_kind": ("live device measurements" if live and not replayed else
                            ("contains replayed data — not a field validation" if replayed else "no data")),
        "validation_note": "Live = sent in real time by the registered sensor's token. CELLGUARD cannot prove the "
                           "sensor ran on real hardware; that rests on the device's authorization record and on "
                           "who held the token.",
        "records": {"total": len(obs), "live": len(live), "replayed": replayed, "serving": len(serving),
                    "neighbour": len(live) - len(serving)},
        "collection": {"captures": len(captures), "interval_s": interval,
                       "expected_captures": round(expected) if expected else None,
                       "capture_completeness": round(len(captures) / expected, 4) if expected else None,
                       "cellular_api_availability": round(cap_with_serving / len(captures), 4) if captures else None,
                       "cellinfo_ok_in_heartbeats": (round(sum(cellinfo_ok) / len(cellinfo_ok), 4)
                                                     if cellinfo_ok else None)},
        "gps": {"availability": round(sum(1 for o in serving if o.probe_lat is not None) / len(serving), 4)
                if serving else None, "by_source": loc_src,
                "accuracy_m": _robust(acc), "stale_fixes": sum(1 for o in serving if (o.location_age_s or 0) > 120)},
        "missing_pct_serving": {f: round(100 * sum(1 for o in serving if getattr(o, f) is None) / len(serving), 1)
                                for f in FIELDS} if serving else {},
        "missing_note": "A field missing for every record is usually not exposed by this phone/Android version.",
        "validation": {"with_warnings": sum(1 for o in live if o.validation_status == "valid_with_warnings")},
        "delivery": {k: pipe.get(k) for k in ("batches", "accepted", "duplicates", "rejected", "ingest_success_rate",
                                              "seq_gaps", "latency_ms", "processing_ms_p95", "reject_reasons")},
        "gaps": gaps,
        "agent": {"heartbeats": len(hbs), "uptime_s_max": max((h.uptime_s or 0 for h in hbs), default=None),
                  "queue_depth_max": max((h.queue_depth or 0 for h in hbs), default=None),
                  "queue_depth_last": hbs[-1].queue_depth if hbs else None,
                  "connectivity_interruptions": sum(1 for h in hbs if (h.status or {}).get("offline_since")),
                  "clock_offset_s_last": hbs[-1].clock_offset_s if hbs else None,
                  "battery_last": (hbs[-1].status or {}).get("battery") if hbs else None,
                  "agent_version": dev.agent_version if dev else None},
        "network": {"distinct_serving_cells": len({(o.mcc, o.mnc, o.cell_identity) for o in serving}),
                    "rats": {r: sum(1 for o in serving if o.rat == r) for r in sorted({o.rat for o in serving})},
                    "transitions": sum(1 for o in serving if o.transition),
                    "rsrp_dbm": _robust([o.rsrp for o in serving if o.rsrp is not None])},
        "movement": movement(serving),
        "alerts": {"total": len(alerts), "by_rule": _count(x.detector for x in alerts),
                   "dispositions": _count(x.disposition or "unreviewed" for x in alerts)},
        "limitations": ["Values are the phone modem's own reports (RSRP ±6 dB per 3GPP TS 36.133/38.133); fields "
                        "the phone does not expose stay empty.",
                        "Timestamps are the phone's clock; see agent.clock_offset_s_last.",
                        "GPS availability counts serving-cell reports with a position, not the GPS hardware state."],
        "generated_at": iso(utcnow()), "software": f"CELLGUARD {get_settings().version}",
    }


def _count(it) -> dict:
    out: dict = {}
    for k in it:
        out[k] = out.get(k, 0) + 1
    return out


def _jsonl(rows) -> bytes:
    return "".join(json.dumps(r, sort_keys=True, ensure_ascii=False, default=str) + "\n" for r in rows).encode()


def _obs_row(o: LiveCellObservation, raw_sha: dict) -> dict:
    d = {c: getattr(o, c, None) for c in CSV_COLS if c not in ("raw_sha256",)}
    d["observed_at"], d["received_at"] = iso(o.observed_at), iso(o.received_at)
    d["raw_sha256"] = raw_sha.get(o.raw_record_id)
    return d


def _clean(v):
    return "" if v is None else (v if not isinstance(v, float) or math.isfinite(v) else "")


def build_export(db: Session, s: FieldSession, actor: str) -> tuple[bytes, dict]:
    obs = _obs(db, s)
    a, b = window(s)
    raw_ids = [o.raw_record_id for o in obs if o.raw_record_id]
    rejected = db.query(LiveRejectedRecord).filter(LiveRejectedRecord.device_id == s.device_id,
                                                   LiveRejectedRecord.received_at >= a,
                                                   LiveRejectedRecord.received_at <= b).all()
    raw_ids += [r.raw_record_id for r in rejected if r.raw_record_id]
    raws = {}
    for i in range(0, len(raw_ids), 500):
        for r in db.query(LiveRawRecord).filter(LiveRawRecord.id.in_(raw_ids[i:i + 500])).all():
            raws[r.id] = r
    raw_rows = [{"raw_record_id": r.id, "event_id": r.event_id, "batch_id": r.batch_id,
                 "received_at": iso(r.received_at), "sha256": r.sha256, "payload": r.payload}
                for r in sorted(raws.values(), key=lambda r: r.id)]
    sha = {r.id: r.sha256 for r in raws.values()}
    obs_rows = [_obs_row(o, sha) for o in obs]
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(CSV_COLS)
    for r in obs_rows:
        w.writerow([_clean(r.get(c)) for c in CSV_COLS])
    alerts = db.query(Alert).filter(Alert.detector.like("live:%"), Alert.observation_start >= a,
                                    Alert.observation_start <= b).all()
    alerts = [alert_dict(x) for x in alerts if (x.telemetry or {}).get("device_id") == s.device_id]
    rej_rows = [{"id": r.id, "event_id": r.event_id, "batch_id": r.batch_id, "received_at": iso(r.received_at),
                 "reason": r.reason, "raw_record_id": r.raw_record_id} for r in rejected]
    report = quality_report(db, s)
    files = {"raw.jsonl": (_jsonl(raw_rows), len(raw_rows)),
             "observations.jsonl": (_jsonl(obs_rows), len(obs_rows)),
             "observations.csv": (out.getvalue().encode(), len(obs_rows)),
             "rejected.jsonl": (_jsonl(rej_rows), len(rej_rows)),
             "alerts.jsonl": (_jsonl(alerts), len(alerts)),
             "quality_report.json": (json.dumps(report, indent=2, sort_keys=True, default=str).encode(), 1)}
    dev = db.get(LiveDevice, s.device_id)
    manifest = {
        "format": EXPORT_FORMAT, "generated_at_utc": iso(utcnow()), "generated_by": actor,
        "software": f"CELLGUARD {get_settings().version}",
        "session": session_dict(db, s) | {"window_start": iso(a), "window_end": iso(b)},
        "device": {"id": dev.id, "name": dev.name, "kind": dev.kind, "authorization_ref": dev.authorization_ref,
                   "agent_version": dev.agent_version} if dev else None,
        "files": {n: {"sha256": hashlib.sha256(d).hexdigest(), "bytes": len(d), "records": k}
                  for n, (d, k) in files.items()},
        "analysis": {"live_rules_version": LC.VERSION, "rules": sorted(LC.CATEGORY),
                     "handset_rsrp_accuracy_db": 6.0, "stationary_speed_threshold_mps": STATIONARY_SPEED_MPS,
                     "gap_threshold": "3 × collection interval"},
        "separation": "raw.jsonl holds the records exactly as the sensor sent them (subscriber-identity keys "
                      "redacted); observations.* are derived (validated, normalised) and reference raw_record_id.",
        "statement": "SHA-256 values and the signature show the files are unchanged since export. They do not by "
                     "themselves establish authenticity of the original measurements or legal admissibility.",
    }
    mbytes = json.dumps(manifest, indent=2, sort_keys=True).encode()
    sig = signing.load_or_create().sign(chain_canonical(manifest))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, (d, _) in files.items():
            z.writestr(n, d)
        z.writestr("manifest.json", mbytes)
        z.writestr("manifest.sig.ed25519.hex", sig.hex())
        z.writestr("manifest_signing_public_key.pem", signing.public_key_pem())
        z.writestr("SHA256SUMS", "".join(f"{v['sha256']}  {n}\n" for n, v in manifest["files"].items()) +
                   f"{hashlib.sha256(mbytes).hexdigest()}  manifest.json\n")
    data = buf.getvalue()
    return data, {"manifest_sha256": hashlib.sha256(mbytes).hexdigest(), "zip_sha256": hashlib.sha256(data).hexdigest(),
                  "files": manifest["files"]}


def verify_export(data: bytes, trusted_public_pem: str | None = None) -> dict:
    """Re-check an exported ZIP: per-file SHA-256 against the manifest, every raw record's SHA-256, and the Ed25519
    signature (against the server's key unless another trusted key is given)."""
    checks, ok = [], True
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        mbytes = z.read("manifest.json")
        manifest = json.loads(mbytes)
        sig = bytes.fromhex(z.read("manifest.sig.ed25519.hex").decode().strip())
    except (zipfile.BadZipFile, KeyError, ValueError) as e:
        return {"valid": False, "checks": [{"check": "bundle readable", "ok": False, "detail": str(e)[:200]}]}
    for n, meta in manifest.get("files", {}).items():
        try:
            d = z.read(n)
        except KeyError:
            checks.append({"check": f"{n} present", "ok": False})
            ok = False
            continue
        good = hashlib.sha256(d).hexdigest() == meta["sha256"]
        ok &= good
        checks.append({"check": f"{n} SHA-256", "ok": good, "detail": meta["sha256"][:16]})
    bad_raw = 0
    try:
        for line in z.read("raw.jsonl").decode().splitlines():
            r = json.loads(line)
            bad_raw += hashlib.sha256(r["payload"].encode()).hexdigest() != r["sha256"]
    except (KeyError, ValueError):
        bad_raw = -1
    checks.append({"check": "raw record hashes", "ok": bad_raw == 0,
                   "detail": "all match" if bad_raw == 0 else f"{bad_raw} mismatched" if bad_raw > 0 else "unreadable"})
    ok &= bad_raw == 0
    pem = (trusted_public_pem or signing.public_key_pem()).encode()
    try:
        serialization.load_pem_public_key(pem).verify(sig, chain_canonical(manifest))
        sig_ok = True
    except (InvalidSignature, ValueError):
        sig_ok = False
    checks.append({"check": "manifest Ed25519 signature", "ok": sig_ok,
                   "detail": "server key" if not trusted_public_pem else "given key"})
    ok &= sig_ok
    return {"valid": bool(ok), "format": manifest.get("format"), "session": manifest.get("session", {}).get("name"),
            "manifest_sha256": hashlib.sha256(mbytes).hexdigest(), "checks": checks,
            "statement": manifest.get("statement")}
