"""Network baselines from the user's own field observations (v2.4).

Two scopes:
  * ``plmn_rat`` — one network (MCC-MNC) on one radio technology, e.g. "404-49:5G";
  * ``cell``     — one serving cell, e.g. "404-49:5G:10332207415".

Statistics are robust (median, MAD·1.4826, 5th/95th percentiles) over registered (serving-cell), non-replayed
observations, plus an hour-of-day RSRP profile and the geographic extent of the located observations. A baseline
describes *what this user's devices measured*; it is not calibrated against the operator and says nothing about
other places or devices. Frozen baselines (reviewed by a user) are not recomputed.
"""
from __future__ import annotations

from datetime import UTC
from statistics import mean, median

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.timeutil import iso, utcnow
from app.models import LiveCellObservation, NetworkBaseline

METRICS = ("rsrp", "rsrq", "sinr", "rssi")
MIN_SAMPLES_FOR_RULES = 30
MAX_ROWS = 20000
NOTE = ("Derived from your own field observations (serving cell, live data only). Not calibrated against the network "
        "operator; valid only for the devices, places and times sampled.")


def confidence_for(n: int) -> str:
    return "low" if n < MIN_SAMPLES_FOR_RULES else ("medium" if n < 200 else "high")


def _q(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    k = (len(xs) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 2)


def summarize(values: list[float]) -> dict | None:
    if not values:
        return None
    med = median(values)
    return {"n": len(values), "median": round(med, 2), "mad": round(median(abs(v - med) for v in values) * 1.4826, 2),
            "mean": round(mean(values), 2), "p05": _q(values, 0.05), "p95": _q(values, 0.95),
            "min": round(min(values), 2), "max": round(max(values), 2)}


def key_for(scope: str, mcc, mnc, rat, ci=None) -> str:
    return f"{mcc}-{mnc}:{rat}" + (f":{ci}" if scope == "cell" else "")


def _rows(db: Session, mcc, mnc, rat, ci=None):
    q = db.query(LiveCellObservation).filter(LiveCellObservation.registered.is_(True), LiveCellObservation.mcc == mcc,
                                             LiveCellObservation.mnc == mnc, LiveCellObservation.rat == rat,
                                             or_(LiveCellObservation.measurement_source.is_(None),
                                                 LiveCellObservation.measurement_source != "replay"))
    if ci is not None:
        q = q.filter(LiveCellObservation.cell_identity == ci)
    return q.order_by(LiveCellObservation.observed_at.desc()).limit(MAX_ROWS).all()


def compute(db: Session, scope: str, mcc, mnc, rat, ci=None) -> NetworkBaseline | None:
    key = key_for(scope, mcc, mnc, rat, ci)
    b = db.query(NetworkBaseline).filter_by(scope=scope, key=key).first()
    if b is not None and b.frozen:
        return b
    rows = _rows(db, mcc, mnc, rat, ci if scope == "cell" else None)
    if not rows:
        return b
    stats = {m: summarize([getattr(r, m) for r in rows if getattr(r, m) is not None]) for m in METRICS}
    hours: dict[int, list[float]] = {}
    for r in rows:
        if r.rsrp is not None:
            t = r.observed_at if r.observed_at.tzinfo else r.observed_at.replace(tzinfo=UTC)
            hours.setdefault(t.hour, []).append(r.rsrp)
    stats["rsrp_by_hour_utc"] = {str(h): {"n": len(v), "median": round(median(v), 1)} for h, v in sorted(hours.items())}
    loc = [(r.probe_lat, r.probe_lon) for r in rows if r.probe_lat is not None]
    stats["geography"] = ({"located": len(loc), "lat_min": min(a for a, _ in loc), "lat_max": max(a for a, _ in loc),
                           "lon_min": min(o for _, o in loc), "lon_max": max(o for _, o in loc)} if loc else
                          {"located": 0})
    stats["devices"] = len({r.device_id for r in rows})
    if scope == "plmn_rat":
        stats["cells"] = len({r.cell_identity for r in rows if r.cell_identity is not None})
        stats["pcis"] = sorted({r.pci for r in rows if r.pci is not None})[:200]
    else:
        stats["pcis"] = sorted({r.pci for r in rows if r.pci is not None})
        stats["tacs"] = sorted({r.lac_tac for r in rows if r.lac_tac is not None})
        stats["arfcns"] = sorted({r.arfcn for r in rows if r.arfcn is not None})
    stats["truncated_to_latest"] = len(rows) >= MAX_ROWS
    if b is None:
        b = NetworkBaseline(scope=scope, key=key, mcc=mcc, mnc=mnc, rat=rat, cell_identity=ci if scope == "cell" else None)
        db.add(b)
    b.stats, b.samples = stats, len(rows)
    b.first_seen, b.last_seen = rows[-1].observed_at, rows[0].observed_at
    b.confidence, b.computed_at = confidence_for(len(rows)), utcnow()
    db.flush()
    return b


def recompute_all(db: Session) -> dict:
    combos = db.query(LiveCellObservation.mcc, LiveCellObservation.mnc, LiveCellObservation.rat,
                      LiveCellObservation.cell_identity).filter(
        LiveCellObservation.registered.is_(True), LiveCellObservation.mcc.isnot(None)).distinct().all()
    plmn = {(m, n, r) for m, n, r, _ in combos}
    done = frozen = 0
    for m, n, r in sorted(plmn):
        b = compute(db, "plmn_rat", m, n, r)
        frozen += bool(b and b.frozen)
        done += 1
    for m, n, r, ci in combos:
        if ci is None:
            continue
        b = compute(db, "cell", m, n, r, ci)
        frozen += bool(b and b.frozen)
        done += 1
    db.commit()
    return {"baselines": done, "frozen_kept": frozen}


def for_cell(db: Session, mcc, mnc, rat, ci, max_age_s: float = 3600) -> NetworkBaseline | None:
    """The cell's baseline for rules: refreshed at most hourly (unless frozen); None below the sample minimum."""
    if not mcc or ci is None:
        return None
    b = db.query(NetworkBaseline).filter_by(scope="cell", key=key_for("cell", mcc, mnc, rat, ci)).first()
    if b is None or (not b.frozen and (utcnow() - (b.computed_at if b.computed_at.tzinfo else
                                                  b.computed_at.replace(tzinfo=UTC))).total_seconds() > max_age_s):
        b = compute(db, "cell", mcc, mnc, rat, ci)
    return b if b is not None and b.samples >= MIN_SAMPLES_FOR_RULES else None


def to_dict(b: NetworkBaseline) -> dict:
    return {"id": b.id, "scope": b.scope, "key": b.key, "mcc": b.mcc, "mnc": b.mnc, "rat": b.rat,
            "cell_identity": b.cell_identity, "samples": b.samples, "confidence": b.confidence, "frozen": b.frozen,
            "first_seen": iso(b.first_seen), "last_seen": iso(b.last_seen), "computed_at": iso(b.computed_at),
            "reviewed_by": b.reviewed_by, "reviewed_at": iso(b.reviewed_at), "notes": b.notes, "stats": b.stats,
            "usable_by_rules": b.samples >= MIN_SAMPLES_FOR_RULES, "data_status": "DERIVED", "note": NOTE}


def ref(b: NetworkBaseline | None) -> dict | None:
    if b is None:
        return None
    return {"id": b.id, "key": b.key, "samples": b.samples, "confidence": b.confidence, "frozen": b.frozen,
            "computed_at": iso(b.computed_at), "note": NOTE}
