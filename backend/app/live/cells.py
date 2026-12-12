"""Ingest modem cell-info observations from a registered phone and apply rogue-cell *indicator* rules.

Input record (CELLGUARD live schema v1; tools/agent converts Termux:API output to this):

    {"observed_at": "2026-12-11T10:00:00Z", "rat": "4G", "registered": true,
     "mcc": "404", "mnc": "45", "lac_tac": 1234, "cell_identity": 26453761, "pci": 101, "arfcn": 1850,
     "rsrp": -95, "rsrq": -11, "sinr": 8.5, "rssi": -65,
     "lat": 12.97, "lon": 77.59, "loc_accuracy_m": 15}

Rules raise UNCLASSIFIED observations, never "attack" verdicts:

* ``unknown_cell``      serving cell absent from the loaded reference list for its PLMN,
* ``identity_conflict`` serving cell known but PCI/ARFCN/TAC differ from the reference,
* ``rat_downgrade``     device fell back from 4G/5G to 2G within 10 minutes,
* ``rsrp_jump``         serving-cell RSRP deviates from this device's own recent history (robust z),
* ``combined``          ≥2 indicators on the same cell within 10 minutes (rogue-cell pattern).

Handset accuracy (3GPP TS 36.133 §9.1): RSRP absolute accuracy ±6 dB (normal conditions) and RSRQ
±2.5 dB, so σ ≈ 3 dB and 1.25 dB are stored as measurement uncertainty. SINR/RSSI reporting accuracy
is not specified for UEs and is stored without an uncertainty value.
"""
from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from statistics import median

from sqlalchemy.orm import Session

from app.ingestion.identifiers import split_eci, validate_cell_identifiers, validate_plmn
from app.core.timeutil import iso
from app.live import baselines as LB
from app.live import explain as LX
from app.live import pipeline as LP
from app.live.devices import live_source
from app.models import Alert, Cell, CellSite, LiveCellObservation, LiveDevice, Measurement, NetworkSource
from app.services.alerts import create_alert

VERSION = "2.4.0"
RATS = ("2G", "3G", "4G", "5G")
RANGES = {"rsrp": (-156.0, -31.0), "rsrq": (-34.0, 3.0), "sinr": (-23.0, 40.0), "rssi": (-120.0, -10.0)}
UNC = {"RSRP": 3.0, "RSRQ": 1.25, "SINR": None, "RSSI": None}
UNIT = {"RSRP": "dBm", "RSRQ": "dB", "SINR": "dB", "RSSI": "dBm"}
DEDUP = timedelta(minutes=30)
OBSERVED_CELL_PRECISION_M = 5000.0
MAX_BATCH = 500


def aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _parse_ts(v) -> datetime:
    if not isinstance(v, str):
        raise ValueError("observed_at must be an ISO-8601 string")
    dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("observed_at needs a UTC offset")
    dt = dt.astimezone(UTC)
    now = datetime.now(UTC)
    if dt > now + timedelta(minutes=5) or dt < now - timedelta(days=7):
        raise ValueError("observed_at outside [now-7d, now+5min]")
    return dt


def _num(r: dict, k: str, lo: float | None = None, hi: float | None = None) -> float | None:
    v = r.get(k)
    if v is None or v == "":
        return None
    v = float(v)
    if v != v or (lo is not None and not (lo <= v <= hi)):  # NaN or outside the reportable range
        return None
    return v


def _int(r: dict, k: str) -> int | None:
    v = r.get(k)
    if v is None or v == "":
        return None
    v = int(v)
    return None if v in (2147483647, -1) else v  # Android CellInfo.UNAVAILABLE / unset


def normalise(r: dict) -> dict:
    rat = str(r.get("rat", "")).upper()
    if rat not in RATS:
        raise ValueError("rat must be 2G/3G/4G/5G")
    o = {"observed_at": _parse_ts(r.get("observed_at")), "rat": rat, "registered": bool(r.get("registered", False))}
    mcc, mnc = r.get("mcc"), r.get("mnc")
    if mcc not in (None, "") and mnc not in (None, ""):
        mcc, mnc = str(mcc).zfill(3), str(mnc)
        mnc = mnc.zfill(2)
        validate_plmn(mcc, mnc)
        o["mcc"], o["mnc"] = mcc, mnc
    else:
        o["mcc"] = o["mnc"] = None
    o["lac_tac"], o["cell_identity"], o["pci"], o["arfcn"] = (_int(r, "lac_tac"), _int(r, "cell_identity"),
                                                              _int(r, "pci"), _int(r, "arfcn"))
    if not o["registered"] and o["mcc"] is None:
        # Neighbour cells: many modems report 0 instead of "unavailable" for identities they did not decode.
        if o["cell_identity"] == 0:
            o["cell_identity"] = None
        if o["lac_tac"] == 0:
            o["lac_tac"] = None
    if o["lac_tac"] is not None and o["cell_identity"] is not None:
        validate_cell_identifiers(rat, o["lac_tac"], o["cell_identity"], o["pci"] if rat in ("3G", "4G", "5G") else None)
    elif o["pci"] is not None:
        hi = {"2G": 63, "3G": 511, "4G": 503, "5G": 1007}[rat]
        if not 0 <= o["pci"] <= hi:
            raise ValueError("PCI/PSC/BSIC out of range")
    for k, (lo, hi) in RANGES.items():
        o[k] = _num(r, k, lo, hi)
    lat, lon = _num(r, "lat", -90, 90), _num(r, "lon", -180, 180)
    if lat is not None and lon is not None and not (lat == 0 and lon == 0):
        o["lat"], o["lon"] = lat, lon
        o["acc"] = _num(r, "loc_accuracy_m", 0, 1e6)
    else:
        o["lat"] = o["lon"] = o["acc"] = None
    return o


def _find_cell(db: Session, o: dict) -> tuple[Cell | None, str | None]:
    if not (o["mcc"] and o["cell_identity"] is not None):
        return None, None
    c = db.query(Cell).filter_by(mcc=o["mcc"], mnc=o["mnc"], rat=o["rat"], cell_identity=o["cell_identity"]).first()
    if not c:
        return None, None
    st = db.query(NetworkSource.source_type).join(CellSite, CellSite.source_id == NetworkSource.id)\
        .filter(CellSite.id == c.site_id).scalar()
    return c, ("observed" if st == "live" else "reference")


def _reference_count(db: Session, mcc: str, mnc: str) -> int:
    return db.query(Cell.id).join(CellSite, Cell.site_id == CellSite.id)\
        .join(NetworkSource, CellSite.source_id == NetworkSource.id)\
        .filter(Cell.mcc == mcc, Cell.mnc == mnc, NetworkSource.source_type != "live").count()


def _observed_cell(db: Session, o: dict, dev: LiveDevice) -> Cell | None:
    """Register a cell first seen live so its measurements can be charted. Its position is the device's,
    labelled ESTIMATED with a 5 km precision: the tower's real location is unknown."""
    if o["lat"] is None or o["lac_tac"] is None:
        return None
    src = live_source(db)
    site = CellSite(site_label=f"LIVE-{o['rat']}-{o['mcc']}{o['mnc']}-{o['cell_identity']}", latitude=o["lat"],
                    longitude=o["lon"], coord_precision_m=OBSERVED_CELL_PRECISION_M, height_m=30.0, source_id=src.id,
                    observed_at=o["observed_at"], data_status="ESTIMATED")
    db.add(site)
    db.flush()
    node, local = split_eci(o["cell_identity"]) if o["rat"] == "4G" else (None, None)
    c = Cell(site_id=site.id, rat=o["rat"], mcc=o["mcc"], mnc=o["mnc"], lac_tac=o["lac_tac"],
             cell_identity=o["cell_identity"], node_id=node, local_cell_id=local, pci=o["pci"], band="unknown",
             arfcn=o["arfcn"], data_status="ESTIMATED", last_updated=o["observed_at"])
    db.add(c)
    db.flush()
    return c


def _refine_site(db: Session, cell: Cell) -> None:
    """Re-estimate the position of a cell that is known only from live observations.

    Signal-weighted centroid of every located, registered observation of the cell (weights ∝ received power in
    mW, so the closest readings dominate). With fewer than 3 located readings the position stays the observing
    device's, at 5 km precision. Otherwise the stated precision is twice the weighted RMS distance of the readings
    from the centroid plus their mean GPS accuracy, bounded to [300 m, 5 km]. A centroid is biased towards where the
    devices were (e.g. one side of the tower along a road), so the result stays ESTIMATED.
    """
    site = db.get(CellSite, cell.site_id)
    rows = db.query(LiveCellObservation.probe_lat, LiveCellObservation.probe_lon, LiveCellObservation.probe_accuracy_m,
                    LiveCellObservation.rsrp, LiveCellObservation.rssi)\
        .filter(LiveCellObservation.matched_cell_id == cell.id, LiveCellObservation.registered.is_(True),
                LiveCellObservation.probe_lat.isnot(None))\
        .order_by(LiveCellObservation.id.desc()).limit(500).all()
    if site is None or len(rows) < 3:
        return
    lat0, lon0 = rows[0][0], rows[0][1]
    kx = 111_320.0 * math.cos(math.radians(lat0))
    pts, ws, accs = [], [], []
    for la, lo, acc, rsrp, rssi in rows:
        p_dbm = rsrp if rsrp is not None else (rssi if rssi is not None else -120.0)
        pts.append(((lo - lon0) * kx, (la - lat0) * 110_574.0))
        ws.append(10 ** (max(min(p_dbm, -40.0), -140.0) / 10.0))
        accs.append(acc if acc is not None else 50.0)
    w = sum(ws)
    cx = sum(wi * x for wi, (x, _) in zip(ws, pts, strict=True)) / w
    cy = sum(wi * y for wi, (_, y) in zip(ws, pts, strict=True)) / w
    rms = math.sqrt(sum(wi * ((x - cx) ** 2 + (y - cy) ** 2) for wi, (x, y) in zip(ws, pts, strict=True)) / w)
    site.latitude = round(lat0 + cy / 110_574.0, 6)
    site.longitude = round(lon0 + cx / kx, 6)
    site.coord_precision_m = round(min(max(2 * rms + sum(accs) / len(accs), 300.0), OBSERVED_CELL_PRECISION_M), 1)


def _recent_alert(db: Session, detector: str, key: str, since: datetime) -> bool:
    for a in db.query(Alert).filter(Alert.detector == detector, Alert.created_at >= since).all():
        if (a.telemetry or {}).get("dedup_key") == key:
            return True
    return False


CATEGORY = {k: v["category"] for k, v in LX.RULES.items()}
MEAS_KEYS = ("rat", "mcc", "mnc", "lac_tac", "cell_identity", "pci", "arfcn", "rsrp_dbm", "rsrq_db", "sinr_db",
             "probe_lat", "probe_lon", "probe_accuracy_m", "location_source")


def _alert(db, dev, rule, key, severity, title, explanation, action, telemetry, confidence, obs_ts, fired,
           baseline=None, triggered=None):
    det = f"live:{rule}"
    if _recent_alert(db, det, key, datetime.now(UTC) - DEDUP):
        return
    replay = bool(telemetry.get("measurement_source") == "replay")
    evidence = ([{"type": "live_cell_observation", "id": telemetry["observation_id"]}]
                if telemetry.get("observation_id") else [])
    if telemetry.get("raw_record_id"):
        evidence.append({"type": "live_raw_record", "id": telemetry["raw_record_id"],
                         "sha256": telemetry.get("raw_record_sha256")})
    xpl = LX.build(rule, severity=severity, confidence=confidence, triggered=triggered,
                   measurements={k: telemetry[k] for k in MEAS_KEYS if telemetry.get(k) is not None} |
                   {k: v for k, v in telemetry.items() if k not in MEAS_KEYS and k not in (
                       "observation_id", "raw_record_id", "raw_record_sha256", "measurement_source",
                       "validation_warnings")},
                   baseline=baseline, evidence=evidence, quality=telemetry.get("validation_warnings") or [],
                   replay=replay)
    create_alert(db, category=CATEGORY.get(rule, "NETWORK_IDENTITY"), severity=severity,
                 title=("[REPLAY] " if replay else "") + title, explanation=explanation, detector=det,
                 detector_version=VERSION, recommended_action=action,
                 telemetry=telemetry | {"dedup_key": key, "device": dev.name, "device_id": dev.id, "explanation": xpl},
                 confidence=confidence, score=xpl["confidence_score"], score_kind="rule",
                 data_status="DERIVED" if replay else "VERIFIED_SOURCE", observation_start=obs_ts,
                 observation_end=obs_ts, commit=False, evidence_refs=evidence)
    fired.append(rule)


def provenance(raw: dict, o: dict, received: datetime) -> dict:
    """v2.4 provenance fields and data-quality warnings for one normalised record."""
    src = raw.get("measurement_source") or "live"
    if src not in LP.MEASUREMENT_SOURCES:
        raise ValueError("measurement_source must be live or replay")
    seq = raw.get("seq")
    if seq is not None and (isinstance(seq, bool) or not isinstance(seq, int) or seq < 0):
        raise ValueError("seq must be a non-negative integer")
    ls = raw.get("location_source")
    if ls is not None and ls not in LP.LOCATION_SOURCES:
        raise ValueError("location_source must be one of " + "/".join(LP.LOCATION_SOURCES))
    if o["lat"] is None:
        ls = "none"
    age = _num(raw, "location_age_s", 0, 7 * 86400)
    tr = raw.get("transition")
    tr = str(tr)[:32] if tr not in (None, "") else None
    warn = []
    if o["acc"] is not None and o["acc"] > 100:
        warn.append(f"low location accuracy ({o['acc']:.0f} m)")
    if age is not None and age > 120:
        warn.append(f"location is {age:.0f} s old")
    if o["registered"] and o["rat"] in ("4G", "5G") and o["rsrp"] is None:
        warn.append("serving cell reported without RSRP")
    if o["observed_at"] > received + timedelta(seconds=30):
        warn.append("observed_at is ahead of the server clock (check the phone's automatic time)")
    if o["registered"] and o["mcc"] is None:
        warn.append("serving cell without PLMN (MCC/MNC not exposed by this modem)")
    lat_ms = round((received - o["observed_at"]).total_seconds() * 1000, 1)
    return {"measurement_source": src, "seq": seq, "location_source": ls, "location_age_s": age, "transition": tr,
            "validation_status": "valid_with_warnings" if warn else "valid", "validation_warnings": warn or None,
            "ingest_latency_ms": lat_ms}


def ingest(db: Session, dev: LiveDevice, records: list[dict], batch_id: str | None = None,
           schema_version: int = 1) -> dict:
    """Validate, store and evaluate a batch of cell records. Idempotent per event_id; every record is accounted
    for as accepted, duplicate or rejected (rejected records are stored with their reason, never dropped)."""
    if len(records) > MAX_BATCH:
        raise ValueError(f"at most {MAX_BATCH} records per batch")
    if schema_version not in LP.SCHEMA_VERSIONS:
        raise ValueError(f"unsupported schema_version {schema_version}")
    batch_id = LP.check_batch_id(batch_id)
    started = datetime.now(UTC)
    accepted, rejected, duplicates, reasons, fired = 0, 0, 0, {}, []
    acked, rejected_list, seqs, latencies, seen = [], [], [], [], set()
    src = live_source(db)

    def _reject(raw_row, eid, reason):
        nonlocal rejected
        rejected += 1
        reasons[reason[:80]] = reasons.get(reason[:80], 0) + 1
        LP.reject(db, dev, raw_row, batch_id, eid, reason)
        rejected_list.append({"event_id": eid, "reason": reason[:200]})
        if eid:
            acked.append(eid)

    for raw in records:
        if not isinstance(raw, dict):
            _reject(LP.store_raw(db, dev, raw, batch_id, None), None, "record is not a JSON object")
            continue
        try:
            eid = LP.check_event_id(raw.get("event_id"))
        except ValueError as e:
            _reject(LP.store_raw(db, dev, raw, batch_id, None), None, str(e))
            continue
        if eid and (eid in seen or LP.event_exists(db, eid)):
            duplicates += 1
            acked.append(eid)
            continue
        if eid:
            seen.add(eid)
        raw_row = LP.store_raw(db, dev, raw, batch_id, eid)
        forb = LP.find_forbidden(raw)
        if forb:
            _reject(raw_row, eid, "subscriber identifier key(s) never accepted: " + ", ".join(forb[:5]) +
                    " (values were redacted before storage)")
            continue
        try:
            o = normalise(raw)
            prov = provenance(raw, o, started)
        except (TypeError, ValueError) as e:
            _reject(raw_row, eid, str(e))
            continue
        replay = prov["measurement_source"] == "replay"
        cell, how = _find_cell(db, o)
        newly_observed = False
        if cell is None and o["registered"] and o["cell_identity"] is not None:
            cell = _observed_cell(db, o, dev)
            how = "observed" if cell else None
            newly_observed = cell is not None
        row = LiveCellObservation(device_id=dev.id, observed_at=o["observed_at"], rat=o["rat"], mcc=o["mcc"], mnc=o["mnc"],
                                  lac_tac=o["lac_tac"], cell_identity=o["cell_identity"], pci=o["pci"], arfcn=o["arfcn"],
                                  registered=o["registered"], rsrp=o["rsrp"], rsrq=o["rsrq"], sinr=o["sinr"],
                                  rssi=o["rssi"], probe_lat=o["lat"], probe_lon=o["lon"], probe_accuracy_m=o["acc"],
                                  matched_cell_id=cell.id if cell else None, match_source=how, event_id=eid,
                                  schema_version=schema_version, batch_id=batch_id, raw_record_id=raw_row.id,
                                  received_at=started, **prov)
        db.add(row)
        db.flush()
        accepted += 1
        if eid:
            acked.append(eid)
        if prov["seq"] is not None:
            seqs.append(prov["seq"])
        if not replay:
            latencies.append(prov["ingest_latency_ms"])
        if cell is not None and o["registered"]:
            how_m = ("replayed recording of UE modem reports" if replay else "UE modem report (Android TelephonyManager)")
            meas = [dict(cell_id=cell.id, metric=m, value=round(o[m.lower()], 2), missing_reason=None, unit=UNIT[m],
                         observed_at=o["observed_at"], method=f"{how_m} via device '{dev.name}'", calibration_ref=None,
                         uncertainty=UNC[m], data_status="DERIVED" if replay else "VERIFIED_SOURCE",
                         source_id=src.id, probe_lat=o["lat"], probe_lon=o["lon"])
                    for m in ("RSRP", "RSRQ", "SINR", "RSSI") if o[m.lower()] is not None]
            if meas:
                db.bulk_insert_mappings(Measurement, meas)
        if how == "observed" and o["registered"] and o["lat"] is not None:
            _refine_site(db, cell)
        o["_replay"], o["_prov"] = replay, prov
        if o["registered"]:
            _rules(db, dev, o, row, cell, how, newly_observed, fired)
        else:
            _neighbour_rules(db, dev, o, row, fired)
    dev.records_received = (dev.records_received or 0) + accepted
    res = {"records": len(records), "accepted": accepted, "duplicates": duplicates, "rejected": rejected}
    LP.record_batch(db, dev, "cells", schema_version, batch_id, res, seqs, started, latencies)
    _sensor_integrity(db, dev, fired)
    db.commit()
    return {"accepted": accepted, "rejected": rejected, "duplicates": duplicates, "reject_reasons": reasons,
            "rejected_records": rejected_list[:100], "acked_event_ids": acked, "batch_id": batch_id,
            "schema_version": schema_version, "indicators_raised": fired, "server_time": iso(started)}


def _rules(db, dev, o, row, cell, how, newly_observed, fired):
    ident = f"{o['rat']} {o['mcc']}-{o['mnc']} TAC/LAC {o['lac_tac']} CI {o['cell_identity']}"
    base = {"observation_id": row.id, "rat": o["rat"], "mcc": o["mcc"], "mnc": o["mnc"], "lac_tac": o["lac_tac"],
            "cell_identity": o["cell_identity"], "pci": o["pci"], "arfcn": o["arfcn"], "rsrp_dbm": o["rsrp"],
            "probe_lat": o["lat"], "probe_lon": o["lon"], "probe_accuracy_m": o["acc"], "rsrq_db": o["rsrq"],
            "sinr_db": o["sinr"]} | _prov_telemetry(o, row)
    ts = o["observed_at"]
    indicators = []
    # unknown cell (only meaningful when a reference list for this PLMN is loaded)
    if o["mcc"] and (newly_observed or how == "observed"):
        nref = _reference_count(db, o["mcc"], o["mnc"])
        if nref:
            indicators.append("unknown_cell")
            _alert(db, dev, "unknown_cell", f"{dev.id}:{ident}", "low", f"Serving cell not in reference list: {ident}",
                   f"Device '{dev.name}' camped on a cell that is not among the {nref} reference cells loaded for PLMN "
                   f"{o['mcc']}-{o['mnc']}. Reference lists (e.g. crowdsourced OpenCelliD) are incomplete and new cells "
                   "are deployed routinely, so on its own this is weak evidence.", "Compare with a fresh reference import "
                   "and other devices nearby; look for co-occurring indicators (downgrade, identity conflict, unusually "
                   "strong signal).", base | {"reference_cells_for_plmn": nref}, "low", ts, fired)
    # identity conflict against the reference
    if how == "reference" and cell is not None:
        diffs = {k: {"reference": getattr(cell, a), "observed": o[k]} for k, a in (("pci", "pci"), ("arfcn", "arfcn"),
                 ("lac_tac", "lac_tac")) if o[k] is not None and getattr(cell, a) is not None and getattr(cell, a) != o[k]}
        if diffs:
            indicators.append("identity_conflict")
            _alert(db, dev, "identity_conflict", f"{dev.id}:{ident}:{sorted(diffs)}", "medium",
                   f"Cell parameters differ from reference: {ident}",
                   f"The serving cell's global identity matches the reference, but {', '.join(sorted(diffs))} "
                   "differ. Operators re-plan PCI/TAC, so check the reference date; an impersonating cell may copy the "
                   "identity but not the radio configuration.", "Re-import the reference for this area and compare "
                   "with other devices.", base | {"differences": diffs}, "medium", ts, fired)
    # downgrade to 2G
    if o["rat"] == "2G":
        prev = db.query(LiveCellObservation).filter(LiveCellObservation.device_id == dev.id,
                                                    LiveCellObservation.registered.is_(True),
                                                    LiveCellObservation.id != row.id,
                                                    LiveCellObservation.observed_at >= ts - timedelta(minutes=10),
                                                    LiveCellObservation.observed_at <= ts,
                                                    LiveCellObservation.rat.in_(("4G", "5G"))).count()
        if prev:
            indicators.append("rat_downgrade")
            _alert(db, dev, "rat_downgrade", f"{dev.id}:{ident}", "medium", f"Fallback from 4G/5G to 2G: {ident}",
                   "The device was on 4G/5G within the last 10 minutes and is now registered on 2G. Coverage gaps and "
                   "voice fallback also cause this; forced downgrade is a known IMSI-catcher technique because 2G lacks "
                   "mutual authentication.", "Check coverage at this location and whether other devices see the same.",
                   base | {"lte_nr_observations_last_10_min": prev}, "low", ts, fired)
    # RSRP jump vs this device's own history on the same cell
    if o["rsrp"] is not None and o["cell_identity"] is not None:
        hist = [r[0] for r in db.query(LiveCellObservation.rsrp).filter(
            LiveCellObservation.device_id == dev.id, LiveCellObservation.cell_identity == o["cell_identity"],
            LiveCellObservation.rsrp.isnot(None), LiveCellObservation.id != row.id)
            .order_by(LiveCellObservation.observed_at.desc()).limit(60).all()]
        if len(hist) >= 20:
            med = median(hist)
            mad = median(abs(h - med) for h in hist) * 1.4826
            z = (o["rsrp"] - med) / max(mad, 1.0)
            if abs(z) > 4 and abs(o["rsrp"] - med) > 15:
                indicators.append("rsrp_jump")
                _alert(db, dev, "rsrp_jump", f"{dev.id}:{ident}:{'up' if z > 0 else 'down'}", "low",
                       f"Serving-cell RSRP {'rise' if z > 0 else 'drop'} of {o['rsrp'] - med:+.1f} dB: {ident}",
                       f"RSRP {o['rsrp']:.1f} dBm vs. this device's median {med:.1f} dBm over {len(hist)} reports "
                       f"(robust z = {z:.1f}). Movement, indoor/outdoor change or load explain most such jumps.",
                       "Correlate with device movement (probe location) and other devices.",
                       base | {"history_median_dbm": med, "history_mad_db": mad, "robust_z": z, "history_n": len(hist)},
                       "low", ts, fired)
    indicators += _rules_v24(db, dev, o, row, cell, how, base, ident, fired)
    strong = o["rsrp"] is not None and o["rsrp"] > -75
    identity = [i for i in indicators if i in IDENTITY_INDICATORS]
    indicators = identity
    if len(indicators) >= 2 or ("unknown_cell" in indicators and strong):
        _alert(db, dev, "combined", f"{dev.id}:{ident}", "high", f"Multiple rogue-cell indicators: {ident}",
               "Several independent indicators co-occur on this cell (" + ", ".join(indicators + (["strong signal"] if
               strong else [])) + "). This pattern matches published rogue-base-station heuristics but is still an "
               "observation, not a confirmed incident.", "Preserve the observations as evidence (Alert Center → attach "
               "to case), repeat with a second device, and escalate per your incident procedure.",
               base | {"indicators": indicators, "strong_signal": strong}, "medium", ts, fired, triggered=indicators)


FAR_M = 15000.0
IDENTITY_INDICATORS = {"unknown_cell", "identity_conflict", "rat_downgrade", "rsrp_jump", "pci_conflict",
                       "location_signal_inconsistency"}


def _prov_telemetry(o: dict, row: LiveCellObservation) -> dict:
    prov = o.get("_prov") or {}
    raw_sha = None
    if row.raw_record_id:
        raw_sha = db_sha(row)
    return {"raw_record_id": row.raw_record_id, "raw_record_sha256": raw_sha,
            "measurement_source": prov.get("measurement_source", "live"),
            "location_source": prov.get("location_source"), "validation_warnings": prov.get("validation_warnings"),
            "event_id": row.event_id, "seq": row.seq}


def db_sha(row: LiveCellObservation) -> str | None:
    from sqlalchemy.orm import object_session

    from app.models import LiveRawRecord
    sess = object_session(row)
    rr = sess.get(LiveRawRecord, row.raw_record_id) if sess else None
    return rr.sha256 if rr else None


def _dist_m(lat1, lon1, lat2, lon2) -> float:
    r = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(h)))


def _live_q(db):
    from sqlalchemy import or_
    return db.query(LiveCellObservation).filter(or_(LiveCellObservation.measurement_source.is_(None),
                                                    LiveCellObservation.measurement_source != "replay"))


def _rules_v24(db, dev, o, row, cell, how, base, ident, fired) -> list[str]:
    """v2.4 serving-cell rules. Each returns an indicator name when it fires; all are observations."""
    ts, out = o["observed_at"], []
    q = _live_q(db) if not o.get("_replay") else db.query(LiveCellObservation)
    # previous serving report from this device
    prev = q.filter(LiveCellObservation.device_id == dev.id, LiveCellObservation.registered.is_(True),
                    LiveCellObservation.id != row.id, LiveCellObservation.observed_at <= ts,
                    LiveCellObservation.observed_at >= ts - timedelta(seconds=120))\
        .order_by(LiveCellObservation.observed_at.desc(), LiveCellObservation.id.desc()).first()
    # 1. cell identity change while stationary, to a cell this device never used before
    if (prev is not None and o["cell_identity"] is not None and prev.cell_identity is not None
            and prev.cell_identity != o["cell_identity"] and prev.rat == o["rat"] and o["lat"] is not None
            and prev.probe_lat is not None):
        moved = _dist_m(prev.probe_lat, prev.probe_lon, o["lat"], o["lon"])
        seen_before = q.filter(LiveCellObservation.device_id == dev.id, LiveCellObservation.registered.is_(True),
                               LiveCellObservation.cell_identity == o["cell_identity"],
                               LiveCellObservation.id != row.id).first() is not None
        if moved < 30 and not seen_before:
            out.append("cell_identity_change")
            _alert(db, dev, "cell_identity_change", f"{dev.id}:{ident}", "low",
                   f"Serving cell changed while stationary: {ident}",
                   f"The serving cell changed from CI {prev.cell_identity} to CI {o['cell_identity']} (never used by "
                   f"this device before) while the phone moved {moved:.0f} m. Load balancing also does this.",
                   "Check whether the new cell is in the reference list and whether the phone returns.",
                   base | {"previous_cell_identity": prev.cell_identity, "previous_observation_id": prev.id,
                           "moved_m": round(moved, 1)}, "low", ts, fired)
    # 2. PCI conflict: same PCI + ARFCN, different identity, within 2 km, last 7 days
    if o["pci"] is not None and o["arfcn"] is not None and o["cell_identity"] is not None and o["lat"] is not None:
        others = q.filter(LiveCellObservation.rat == o["rat"], LiveCellObservation.pci == o["pci"],
                          LiveCellObservation.arfcn == o["arfcn"], LiveCellObservation.registered.is_(True),
                          LiveCellObservation.cell_identity.isnot(None),
                          LiveCellObservation.cell_identity != o["cell_identity"],
                          LiveCellObservation.mcc == o["mcc"], LiveCellObservation.mnc == o["mnc"],
                          LiveCellObservation.probe_lat.isnot(None),
                          LiveCellObservation.observed_at >= ts - timedelta(days=7)).limit(200).all()
        near = [x for x in others if _dist_m(x.probe_lat, x.probe_lon, o["lat"], o["lon"]) < 2000]
        if near:
            other = near[0]
            out.append("pci_conflict")
            _alert(db, dev, "pci_conflict", f"{ident}:{other.cell_identity}", "medium",
                   f"PCI {o['pci']} on ARFCN {o['arfcn']} used by two cells: {ident}",
                   f"CI {o['cell_identity']} and CI {other.cell_identity} were both observed as serving cells with PCI "
                   f"{o['pci']} on ARFCN {o['arfcn']} within 2 km. Operators plan PCIs to avoid this; it can also be "
                   "a modem decoding error.", "Check both cells in the reference list and re-measure here.",
                   base | {"other_cell_identity": other.cell_identity, "other_observation_id": other.id,
                           "distance_m": round(_dist_m(other.probe_lat, other.probe_lon, o["lat"], o["lon"]), 1)},
                   "low", ts, fired)
    # 3. abnormal RSRQ vs the cell's own baseline (RSRP normal)
    bl = LB.for_cell(db, o["mcc"], o["mnc"], o["rat"], o["cell_identity"]) if not o.get("_replay") else None
    if bl is not None and o["rsrq"] is not None:
        st = (bl.stats or {}).get("rsrq") or {}
        sp = (bl.stats or {}).get("rsrp") or {}
        if st.get("n", 0) >= LB.MIN_SAMPLES_FOR_RULES:
            z = (o["rsrq"] - st["median"]) / max(st["mad"], 1.0)
            rsrp_ok = o["rsrp"] is None or not sp or abs(o["rsrp"] - sp["median"]) <= max(2 * sp["mad"], 6)
            if abs(z) > 4 and abs(o["rsrq"] - st["median"]) > 6 and rsrp_ok:
                out.append("abnormal_rsrq")
                _alert(db, dev, "abnormal_rsrq", f"{dev.id}:{ident}", "low",
                       f"RSRQ {o['rsrq']:.1f} dB vs baseline {st['median']:.1f} dB: {ident}",
                       f"RSRQ differs from this cell's baseline ({bl.samples} samples) by {o['rsrq'] - st['median']:+.1f}"
                       f" dB (robust z = {z:.1f}) while RSRP is within its usual range; interference or load is likely.",
                       "Compare with the baseline's hour-of-day profile; check an SDR noise floor if available.",
                       base | {"baseline_rsrq_median_db": st["median"], "baseline_rsrq_mad_db": st["mad"],
                               "robust_z": round(z, 2)}, "low", ts, fired, baseline=LB.ref(bl))
    # 4. the same global cell identity received well at two distant places within 24 h
    if o["cell_identity"] is not None and o["mcc"] and o["lat"] is not None and o["rsrp"] is not None \
            and o["rsrp"] > -100:
        far = None
        for x in q.filter(LiveCellObservation.registered.is_(True), LiveCellObservation.rat == o["rat"],
                          LiveCellObservation.mcc == o["mcc"], LiveCellObservation.mnc == o["mnc"],
                          LiveCellObservation.cell_identity == o["cell_identity"], LiveCellObservation.id != row.id,
                          LiveCellObservation.probe_lat.isnot(None), LiveCellObservation.rsrp > -100,
                          LiveCellObservation.observed_at >= ts - timedelta(hours=24)).limit(500).all():
            d = _dist_m(x.probe_lat, x.probe_lon, o["lat"], o["lon"])
            if d > FAR_M and (far is None or d > far[1]):
                far = (x, d)
        if far is not None:
            x, d = far
            refd = None
            if how == "reference" and cell is not None:
                site = db.get(CellSite, cell.site_id)
                if site is not None and site.latitude is not None:
                    refd = round(_dist_m(site.latitude, site.longitude, o["lat"], o["lon"]))
            out.append("location_signal_inconsistency")
            _alert(db, dev, "location_signal_inconsistency", f"{ident}", "medium",
                   f"Same cell received {d / 1000:.1f} km apart: {ident}",
                   f"This global cell identity was received with RSRP above -100 dBm here and {d / 1000:.1f} km away "
                   f"(observation #{x.id}, {iso(x.observed_at)}). One cell is rarely received well at both places; a "
                   "cell copying another's identity would produce this. GPS errors or a wrong PLMN decode can too.",
                   "Check both positions' GPS accuracy and compare with the reference position and another device.",
                   base | {"other_observation_id": x.id, "other_lat": x.probe_lat, "other_lon": x.probe_lon,
                           "other_rsrp_dbm": x.rsrp, "distance_m": round(d), "limit_m": FAR_M,
                           "reference_distance_m": refd}, "low", ts, fired)
    # 5. flapping: ≥6 serving-cell changes within 5 minutes
    recent = q.filter(LiveCellObservation.device_id == dev.id, LiveCellObservation.registered.is_(True),
                      LiveCellObservation.cell_identity.isnot(None),
                      LiveCellObservation.observed_at >= ts - timedelta(minutes=5),
                      LiveCellObservation.observed_at <= ts).order_by(LiveCellObservation.observed_at).all()
    changes = sum(1 for a, b in zip(recent, recent[1:], strict=False) if a.cell_identity != b.cell_identity)
    if changes >= 6:
        out.append("cell_flapping")
        _alert(db, dev, "cell_flapping", f"{dev.id}:flap", "low", f"Serving cell changed {changes}× in 5 min",
               f"{changes} serving-cell changes among {len({r.cell_identity for r in recent})} cells in 5 minutes.",
               "Check the GPS track and RSRP of the cells involved.",
               base | {"changes_5min": changes, "cells": sorted({r.cell_identity for r in recent})[:20]}, "low", ts, fired)
    return out


def _neighbour_rules(db, dev, o, row, fired) -> None:
    """Suspicious neighbour: new PCI on a channel, very strong, where this device has a neighbour history."""
    if o.get("_replay") or o["pci"] is None or o["rsrp"] is None or o["rsrp"] <= -70:
        return
    ts = o["observed_at"]
    q = _live_q(db).filter(LiveCellObservation.device_id == dev.id, LiveCellObservation.registered.is_(False),
                           LiveCellObservation.rat == o["rat"], LiveCellObservation.id != row.id,
                           LiveCellObservation.observed_at >= ts - timedelta(days=7))
    if o["arfcn"] is not None:
        q = q.filter(LiveCellObservation.arfcn == o["arfcn"])
    if q.count() < 50 or q.filter(LiveCellObservation.pci == o["pci"]).first() is not None:
        return
    ident = f"{o['rat']} neighbour PCI {o['pci']} ARFCN {o['arfcn']}"
    base = {"observation_id": row.id, "rat": o["rat"], "pci": o["pci"], "arfcn": o["arfcn"], "rsrp_dbm": o["rsrp"],
            "rsrq_db": o["rsrq"], "probe_lat": o["lat"], "probe_lon": o["lon"], "probe_accuracy_m": o["acc"],
            "neighbour_history_7d": q.count()} | _prov_telemetry(o, row)
    _alert(db, dev, "suspicious_neighbour", f"{dev.id}:{ident}", "low", f"New very strong neighbour: {ident}",
           f"A neighbour with PCI {o['pci']} (not seen by this device on this channel in 7 days, among "
           f"{base['neighbour_history_7d']} neighbour reports) appeared at {o['rsrp']:.0f} dBm.",
           "Revisit and check whether it persists; look for it in the reference list.", base, "low", ts, fired)


def _sensor_integrity(db, dev, fired) -> None:
    """Data-quality observations about the sensor itself: sequence gaps, clock offset, report bursts."""
    from app.models import LiveIngestBatch
    db.flush()
    now = datetime.now(UTC)
    b = db.query(LiveIngestBatch).filter(LiveIngestBatch.device_id == dev.id).order_by(LiveIngestBatch.id.desc()).first()
    tel = {"device": dev.name, "measurement_source": "live"}
    if b is not None and b.seq_gaps:
        _alert(db, dev, "sensor_integrity", f"{dev.id}:seqgap", "low", f"{b.seq_gaps} records missing from '{dev.name}'",
               f"The agent numbered its records but {b.seq_gaps} sequence numbers before #{b.seq_last} never arrived "
               "(lost queue, agent restarted with a new queue file, or records deleted on the phone).",
               "Check the agent log and queue on the phone.",
               tel | {"seq_gaps": b.seq_gaps, "seq_first": b.seq_first, "seq_last": b.seq_last, "batch_id": b.batch_id},
               "medium", now, fired)
    if dev.clock_offset_s is not None and abs(dev.clock_offset_s) > 30:
        _alert(db, dev, "sensor_integrity", f"{dev.id}:clock", "low", f"Clock of '{dev.name}' off by "
               f"{dev.clock_offset_s:+.0f} s", "Observation timestamps come from the phone's clock; an offset this "
               "large shifts every timestamp and can hide or create gaps.", "Enable automatic date & time on the phone.",
               tel | {"clock_offset_s": dev.clock_offset_s}, "high", now, fired)
    iv = (dev.diagnostics or {}).get("interval_s")
    if isinstance(iv, (int, float)) and iv > 0:
        n = _live_q(db).filter(LiveCellObservation.device_id == dev.id, LiveCellObservation.registered.is_(True),
                               LiveCellObservation.observed_at >= now - timedelta(minutes=10)).count()
        expected = 600 / iv
        if n > 3 * expected + 5:
            _alert(db, dev, "reporting_rate_anomaly", f"{dev.id}:burst", "low",
                   f"'{dev.name}' reported {n} serving-cell records in 10 min (expected ≈{expected:.0f})",
                   "More records than the collection interval allows: several agents may share one token, or the clock "
                   "jumped.", "Check that only one agent uses this device token.",
                   tel | {"records_10min": n, "expected_10min": round(expected, 1), "interval_s": iv}, "medium", now,
                   fired)
