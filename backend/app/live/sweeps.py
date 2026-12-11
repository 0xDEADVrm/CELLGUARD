"""Receive-only SDR power sweeps (e.g. ``rtl_power``): parse, summarise, baseline, detect rises and,
when ≥3 fixed sensors see the same rise, estimate the emitter position from received power (RSS).

Per sweep:
* noise floor = 20th percentile of bin powers. With rtl_power's per-bin averaging the noise-only bins
  are nearly constant, so this is unbiased while < 80 % of bins are occupied;
* occupancy   = fraction of bins more than 6 dB above that floor;
* band power  = mean linear power per 1 MHz sub-band, in dB.

Rise detection per (device, sub-band): baseline = median of that sub-band over the device's previous
≤ 30 sweeps (≥ 10 required); robust σ = 1.4826·MAD; a rise is excess > max(10 dB, 5σ).

Localization uses the same maximum-likelihood RSS solver as the Source Localization module with the
transmit power profiled out. rtl_power dB values are uncalibrated: a gain difference between sensors
biases the estimate, which is why the shadowing σ is set to 6 dB and the result is labelled ESTIMATED.
"""
from __future__ import annotations

import csv
import io
from datetime import UTC, datetime, timedelta

import numpy as np
from sqlalchemy.orm import Session

from app.live.cells import _recent_alert, aware
from app.localization import solver as SV
from app.localization.geo import LocalFrame
from app.models import LiveDevice, LiveSpectrumSweep
from app.services.alerts import create_alert

VERSION = "1.0.0"
SUBBAND_HZ = 1e6
FLOOR_PCT = 20
OCC_DB = 6.0
RISE_MIN_DB = 10.0
RISE_SIGMAS = 5.0
BASELINE_N = 30
BASELINE_MIN = 10
LOC_WINDOW = timedelta(seconds=90)
LOC_MIN_EXCESS_DB = 6.0
STORE_MAX_BINS = 2048
MAX_SWEEPS = 200


def parse_rtl_power_csv(text: str, utc_offset_minutes: int = 0) -> list[dict]:
    """rtl_power rows: date, time, Hz low, Hz high, Hz step, samples, dB, dB, … ; one sweep = all rows
    with the same timestamp (one row per tuner hop). rtl_power writes *local* time, so the offset of
    the sensor's clock from UTC is needed."""
    groups: dict[str, list] = {}
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 7 or not row[0].strip():
            continue
        try:
            ts = datetime.strptime(f"{row[0].strip()} {row[1].strip()}", "%Y-%m-%d %H:%M:%S")
            lo, hi, step = float(row[2]), float(row[3]), float(row[4])
            vals = [float(v) for v in row[6:] if v.strip() not in ("", "nan", "-nan")]
        except ValueError as e:
            raise ValueError(f"not rtl_power CSV: {e}") from None
        if step <= 0 or hi <= lo or not vals:
            raise ValueError("invalid rtl_power row (step/frequency range)")
        groups.setdefault(row[0].strip() + " " + row[1].strip(), []).append((lo, step, vals))
        groups[row[0].strip() + " " + row[1].strip()][-1] += (ts,)
    sweeps = []
    for _k, rows in groups.items():
        rows.sort(key=lambda r: r[0])
        f, p = [], []
        for lo, step, vals, _ts in rows:
            f += [lo + i * step for i in range(len(vals))]
            p += vals
        ts = rows[0][3] - timedelta(minutes=utc_offset_minutes)
        sweeps.append({"observed_at": ts.replace(tzinfo=UTC).isoformat(), "f_start_hz": f[0], "bin_hz": rows[0][1],
                       "power_db": p})
    return sweeps


def summarise(f_start: float, bin_hz: float, p: np.ndarray) -> dict:
    floor = float(np.percentile(p, FLOOR_PCT))
    occ = float(np.mean(p > floor + OCC_DB))
    k = int(np.argmax(p))
    f = f_start + bin_hz * np.arange(p.size)
    bands = {}
    edges = np.floor(f / SUBBAND_HZ).astype(np.int64)
    for e in np.unique(edges):
        sel = edges == e
        if sel.sum() >= 2:
            bands[str(int(e * SUBBAND_HZ + SUBBAND_HZ / 2))] = float(10 * np.log10(np.mean(10 ** (p[sel] / 10))))
    return {"noise_floor_db": floor, "occupancy": occ, "peak_hz": float(f[k]), "peak_db": float(p[k]), "bands": bands}


def _validate(s: dict) -> tuple[datetime, float, float, np.ndarray]:
    ts = datetime.fromisoformat(str(s["observed_at"]).replace("Z", "+00:00"))
    if ts.tzinfo is None:
        raise ValueError("observed_at needs a UTC offset")
    ts = ts.astimezone(UTC)
    now = datetime.now(UTC)
    if ts > now + timedelta(minutes=5) or ts < now - timedelta(days=7):
        raise ValueError("observed_at outside [now-7d, now+5min]")
    f0, bw = float(s["f_start_hz"]), float(s["bin_hz"])
    p = np.asarray(s["power_db"], dtype=float)
    if not (0 < f0 < 1e11 and 0 < bw < 1e9) or p.ndim != 1 or not 8 <= p.size <= 200_000 or not np.all(np.isfinite(p)):
        raise ValueError("invalid sweep (frequency, bin width or power array)")
    if np.any(np.abs(p) > 300):
        raise ValueError("power values outside ±300 dB")
    return ts, f0, bw, p


def _decimate(p: np.ndarray, bin_hz: float) -> tuple[list, float]:
    if p.size <= STORE_MAX_BINS:
        return [round(float(v), 2) for v in p], bin_hz
    k = int(np.ceil(p.size / STORE_MAX_BINS))
    n = p.size // k * k
    lin = 10 ** (p[:n].reshape(-1, k) / 10)
    return [round(float(v), 2) for v in 10 * np.log10(lin.mean(axis=1))], bin_hz * k


def baseline(db: Session, dev: LiveDevice, before: datetime, exclude_id: int | None = None) -> dict:
    rows = db.query(LiveSpectrumSweep.band_power_db).filter(LiveSpectrumSweep.device_id == dev.id,
                                                            LiveSpectrumSweep.observed_at < before,
                                                            LiveSpectrumSweep.id != (exclude_id or -1))\
        .order_by(LiveSpectrumSweep.observed_at.desc()).limit(BASELINE_N).all()
    acc: dict[str, list] = {}
    for (bp,) in rows:
        for k, v in (bp or {}).items():
            acc.setdefault(k, []).append(v)
    out = {}
    for k, v in acc.items():
        if len(v) >= BASELINE_MIN:
            a = np.asarray(v)
            med = float(np.median(a))
            out[k] = (med, float(1.4826 * np.median(np.abs(a - med))), len(v))
    return out


def ingest(db: Session, dev: LiveDevice, sweeps: list[dict]) -> dict:
    if dev.kind != "sdr":
        raise ValueError("sweeps are accepted from devices of kind 'sdr' only")
    if len(sweeps) > MAX_SWEEPS:
        raise ValueError(f"at most {MAX_SWEEPS} sweeps per batch")
    accepted, rejected, reasons, fired = 0, 0, {}, []
    for s in sorted(sweeps, key=lambda x: str(x.get("observed_at"))):
        try:
            ts, f0, bw, p = _validate(s)
        except (KeyError, TypeError, ValueError) as e:
            rejected += 1
            reasons[str(e)[:80]] = reasons.get(str(e)[:80], 0) + 1
            continue
        sm = summarise(f0, bw, p)
        stored, sbw = _decimate(p, bw)
        row = LiveSpectrumSweep(device_id=dev.id, observed_at=ts, f_start_hz=f0, f_stop_hz=f0 + bw * p.size, bin_hz=sbw,
                                power_db=stored, noise_floor_db=sm["noise_floor_db"], occupancy=sm["occupancy"],
                                peak_hz=sm["peak_hz"], peak_db=sm["peak_db"], band_power_db=sm["bands"])
        db.add(row)
        db.flush()
        accepted += 1
        base = baseline(db, dev, ts, row.id)
        for band, val in sm["bands"].items():
            if band not in base:
                continue
            med, sig, n = base[band]
            excess = val - med
            if excess > max(RISE_MIN_DB, RISE_SIGMAS * sig):
                key = f"{dev.id}:{band}"
                if not _recent_alert(db, "live:spectrum_rise", key, datetime.now(UTC) - timedelta(minutes=10)):
                    fmhz = float(band) / 1e6
                    create_alert(db, category="FREQUENCY_ANOMALY", severity="medium",
                                 title=f"Power rise of {excess:.1f} dB at {fmhz:.1f} MHz ({dev.name})",
                                 explanation=f"Mean power in the 1 MHz sub-band at {fmhz:.3f} MHz is {excess:.1f} dB above "
                                 f"this sensor's baseline (median of {n} previous sweeps, robust σ {sig:.2f} dB). New "
                                 "legitimate carriers, traffic load and nearby electronics also cause rises; values are "
                                 "uncalibrated relative dB.", detector="live:spectrum_rise", detector_version=VERSION,
                                 recommended_action="Check whether a licensed carrier is expected at this frequency; "
                                 "if several fixed sensors see it, review the automatic position estimate.",
                                 telemetry={"dedup_key": key, "device": dev.name, "device_id": dev.id, "band_hz": float(band),
                                            "band_power_db": val, "baseline_db": med, "baseline_sigma_db": sig,
                                            "baseline_n": n, "excess_db": excess, "sweep_id": row.id},
                                 score=excess, score_kind="excess_db", confidence="medium", data_status="VERIFIED_SOURCE",
                                 observation_start=ts, observation_end=ts, commit=False,
                                 evidence_refs=[{"type": "live_spectrum_sweep", "id": row.id}])
                    fired.append("spectrum_rise")
                loc = try_localize(db, band, ts)
                if loc:
                    fired.append("source_localization")
    dev.records_received = (dev.records_received or 0) + accepted
    db.commit()
    return {"accepted": accepted, "rejected": rejected, "reject_reasons": reasons, "indicators_raised": fired}


def try_localize(db: Session, band: str, ts: datetime) -> dict | None:
    """RSS position estimate when ≥3 fixed SDR sensors see the same sub-band raised within ±90 s."""
    devs = db.query(LiveDevice).filter(LiveDevice.kind == "sdr", LiveDevice.is_active.is_(True),
                                       LiveDevice.latitude.isnot(None), LiveDevice.longitude.isnot(None)).all()
    used = []
    for d in devs:
        sw = db.query(LiveSpectrumSweep).filter(LiveSpectrumSweep.device_id == d.id,
                                                LiveSpectrumSweep.observed_at >= ts - LOC_WINDOW,
                                                LiveSpectrumSweep.observed_at <= ts + LOC_WINDOW)\
            .order_by(LiveSpectrumSweep.observed_at.desc()).first()
        if not sw or band not in (sw.band_power_db or {}):
            continue
        b = baseline(db, d, aware(sw.observed_at), sw.id).get(band)
        if not b:
            continue
        val = sw.band_power_db[band]
        if val - b[0] >= LOC_MIN_EXCESS_DB:
            used.append((d, val, val - b[0], sw.id))
    if len(used) < 3:
        return None
    key = f"loc:{band}"
    if _recent_alert(db, "live:source_localization", key, datetime.now(UTC) - timedelta(minutes=10)):
        return None
    lat0 = float(np.mean([u[0].latitude for u in used]))
    lon0 = float(np.mean([u[0].longitude for u in used]))
    fr = LocalFrame(lat0, lon0)
    sensors = np.array([fr.to_enu(u[0].latitude, u[0].longitude, 10.0) for u in used])
    # P_i(dB) = P0 − 10·n·log10(d_i); the band power is used directly (common gain offset → absorbed in P0)
    m = SV.Measurements(sensors=sensors, rss_idx=list(range(len(used))), rss_dbm=np.array([u[1] for u in used]),
                        rss_sigma_db=np.full(len(used), 6.0), path_loss_exponent=3.0)
    try:
        res = SV.solve(m)
    except ValueError:
        return None
    lat, lon = fr.latlon(res["xy"][0], res["xy"][1])
    fmhz = float(band) / 1e6
    note = ("RSS-only estimate from uncalibrated SDR sensors: gain differences between sensors and shadowing "
            "(σ≈6 dB) dominate the error; 3 sensors leave 0 degrees of freedom (no consistency check).")
    out = {"lat": lat, "lon": lon, "ellipse": res["ellipse"], "quality": res["quality"], "notes": res["notes"] + [note],
           "dof": res["dof"], "p_value": res["p_value"],
           "sensors": [{"device": u[0].name, "lat": u[0].latitude, "lon": u[0].longitude, "band_power_db": u[1],
                        "excess_db": u[2], "sweep_id": u[3]} for u in used]}
    create_alert(db, category="SOURCE_LOCALIZATION", severity="medium",
                 title=f"Estimated emitter position for {fmhz:.1f} MHz rise ({len(used)} sensors)",
                 explanation=f"{len(used)} fixed SDR sensors saw a simultaneous power rise at {fmhz:.3f} MHz. A received-"
                 f"signal-strength fit places the emitter near {lat:.5f}, {lon:.5f} (95 % ellipse semi-major "
                 f"{res['ellipse']['semi_major_m']:.0f} m, quality '{res['quality']}'). This locates a transmitter, "
                 "not a person, and is an estimate.", detector="live:source_localization", detector_version=VERSION,
                 recommended_action="Verify on site with a direction-finding receiver before acting; check licensed "
                 "assignments for this frequency.", telemetry={"dedup_key": key, "band_hz": float(band), "estimate": out},
                 confidence="low" if res["quality"] != "good" else "medium", data_status="ESTIMATED",
                 observation_start=ts - LOC_WINDOW, observation_end=ts + LOC_WINDOW, commit=False,
                 evidence_refs=[{"type": "live_spectrum_sweep", "id": u[3]} for u in used])
    return out
