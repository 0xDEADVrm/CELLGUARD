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
from app.live.devices import live_source
from app.models import Alert, Cell, CellSite, LiveCellObservation, LiveDevice, Measurement, NetworkSource
from app.services.alerts import create_alert

VERSION = "1.0.0"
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


def _alert(db, dev, rule, key, severity, title, explanation, action, telemetry, confidence, obs_ts, fired):
    det = f"live:{rule}"
    if _recent_alert(db, det, key, datetime.now(UTC) - DEDUP):
        return
    create_alert(db, category="RF_ANOMALY" if rule == "rsrp_jump" else "NETWORK_IDENTITY", severity=severity,
                 title=title, explanation=explanation, detector=det, detector_version=VERSION, recommended_action=action,
                 telemetry=telemetry | {"dedup_key": key, "device": dev.name, "device_id": dev.id},
                 confidence=confidence, data_status="VERIFIED_SOURCE", observation_start=obs_ts, observation_end=obs_ts,
                 commit=False, evidence_refs=[{"type": "live_cell_observation", "id": telemetry.get("observation_id")}])
    fired.append(rule)


def ingest(db: Session, dev: LiveDevice, records: list[dict]) -> dict:
    if len(records) > MAX_BATCH:
        raise ValueError(f"at most {MAX_BATCH} records per batch")
    accepted, rejected, reasons, fired = 0, 0, {}, []
    src = live_source(db)
    for raw in records:
        try:
            o = normalise(raw)
        except (TypeError, ValueError) as e:
            rejected += 1
            reasons[str(e)[:80]] = reasons.get(str(e)[:80], 0) + 1
            continue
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
                                  matched_cell_id=cell.id if cell else None, match_source=how)
        db.add(row)
        db.flush()
        accepted += 1
        if cell is not None and o["registered"]:
            meas = [dict(cell_id=cell.id, metric=m, value=round(o[m.lower()], 2), missing_reason=None, unit=UNIT[m],
                         observed_at=o["observed_at"], method=f"UE modem report (Android TelephonyManager) via device "
                         f"'{dev.name}'", calibration_ref=None, uncertainty=UNC[m], data_status="VERIFIED_SOURCE",
                         source_id=src.id, probe_lat=o["lat"], probe_lon=o["lon"])
                    for m in ("RSRP", "RSRQ", "SINR", "RSSI") if o[m.lower()] is not None]
            if meas:
                db.bulk_insert_mappings(Measurement, meas)
        if how == "observed" and o["registered"] and o["lat"] is not None:
            _refine_site(db, cell)
        if o["registered"]:
            _rules(db, dev, o, row, cell, how, newly_observed, fired)
    dev.records_received = (dev.records_received or 0) + accepted
    db.commit()
    return {"accepted": accepted, "rejected": rejected, "reject_reasons": reasons, "indicators_raised": fired}


def _rules(db, dev, o, row, cell, how, newly_observed, fired):
    ident = f"{o['rat']} {o['mcc']}-{o['mnc']} TAC/LAC {o['lac_tac']} CI {o['cell_identity']}"
    base = {"observation_id": row.id, "rat": o["rat"], "mcc": o["mcc"], "mnc": o["mnc"], "lac_tac": o["lac_tac"],
            "cell_identity": o["cell_identity"], "pci": o["pci"], "arfcn": o["arfcn"], "rsrp_dbm": o["rsrp"],
            "probe_lat": o["lat"], "probe_lon": o["lon"], "probe_accuracy_m": o["acc"]}
    ts = o["observed_at"]
    indicators = []
    # unknown cell (only meaningful when a reference list for this PLMN is loaded)
    if o["mcc"] and (newly_observed or how == "observed"):
        nref = _reference_count(db, o["mcc"], o["mnc"])
        if nref:
            indicators.append("unknown_cell")
            _alert(db, dev, "unknown_cell", f"{dev.id}:{ident}", "medium", f"Serving cell not in reference list: {ident}",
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
    strong = o["rsrp"] is not None and o["rsrp"] > -75
    if len(indicators) >= 2 or ("unknown_cell" in indicators and strong):
        _alert(db, dev, "combined", f"{dev.id}:{ident}", "high", f"Multiple rogue-cell indicators: {ident}",
               "Several independent indicators co-occur on this cell (" + ", ".join(indicators + (["strong signal"] if
               strong else [])) + "). This pattern matches published rogue-base-station heuristics but is still an "
               "observation, not a confirmed incident.", "Preserve the observations as evidence (Alert Center → attach "
               "to case), repeat with a second device, and escalate per your incident procedure.",
               base | {"indicators": indicators, "strong_signal": strong}, "medium", ts, fired)
