"""End-to-end synthetic source-localization scenario ("reverse signal tracing").

1. A hidden emitter (rogue base station, jammer or unknown transmitter) is placed in the digital
   twin. Three or more tower sites act as RECEIVE-ONLY monitoring receivers.
2. Each sensor's complex-baseband capture is synthesised from physics: 3GPP TR 38.901 UMa path
   loss + log-normal shadowing, optional ITU multipath (Ped-A / Veh-A taps), propagation delay,
   receiver clock-synchronisation error, thermal noise (−174 dBm/Hz + NF).
3. DETECT: each capture is checked for an emission in the monitored channel (band-energy test
   against the guard-band noise floor, plus the standard spectrum analyser).
4. MEASURE: TDOA by band-limited GCC-PHAT between the reference and every other detecting sensor;
   RSS by band-power integration; AoA from a SIMULATED direction-finding unit (σ configurable).
5. LOCATE: ML solver (app.localization.solver) → position, 95 % ellipse, consistency, ambiguity.
Ground truth is kept separately so the error can be measured. Nothing is transmitted: the
"emitter" exists only as a mathematical signal.
"""
from __future__ import annotations

import math

import numpy as np

from app.localization import solver as S
from app.localization.geo import LocalFrame, bearing_from
from app.localization.tdoa import C, fractional_delay, gcc_phat, tdoa_crlb_s
from app.rf.fading import PROFILES
from app.rf.propagation import path_loss
from app.signal import spectrum

EMITTER_PRESETS = {
    "rogue_base_station": {"tx_power_dbm": 30.0, "bandwidth_hz": 9.0e6, "height_m": 3.0,
                           "label": "Rogue base station (LTE-like, 10 MHz channel)"},
    "jammer": {"tx_power_dbm": 40.0, "bandwidth_hz": 10.0e6, "height_m": 2.0,
               "label": "Wideband jammer / noise source"},
    "unknown_emitter": {"tx_power_dbm": 20.0, "bandwidth_hz": 5.0e6, "height_m": 1.5,
                        "label": "Unknown / unauthorised emitter"},
}
FS = 15.36e6
N = 65536
PAD = 2048
NF_DB = 5.0
RX_GAIN_DBI = 2.0          # omni monitoring antenna
CABLE_DB = 1.0
SHADOW_SIGMA_DB = 6.0
DETECT_Z = 6.0             # band-energy detection threshold (σ of the noise-only statistic)


def _bandlimited(rng, n: int, bw: float) -> np.ndarray:
    f = np.fft.fftfreq(n, 1 / FS)
    spec = (rng.standard_normal(n) + 1j * rng.standard_normal(n)) * (np.abs(f) <= bw / 2)
    x = np.fft.ifft(spec)
    return x / np.sqrt(np.mean(np.abs(x) ** 2))


def _multipath(rng, profile: str):
    p = PROFILES[profile]
    d = np.array(p["delays_ns"]) * 1e-9
    pw = 10 ** (np.array(p["powers_db"]) / 10)
    g = np.sqrt(pw / 2) * (rng.standard_normal(len(d)) + 1j * rng.standard_normal(len(d)))
    g[0] = math.sqrt(pw[0])  # dominant first path (amplitude fixed, so the bias comes from later taps)
    return d, g / math.sqrt(np.sum(np.abs(g) ** 2))


def band_detection(x: np.ndarray, bw: float) -> dict:
    """Energy detection in the monitored channel vs. the guard-band noise floor (Welch PSD)."""
    psd = spectrum.welch_psd(x, FS, 1024)
    f = np.fft.fftshift(psd.freqs_hz) if psd.freqs_hz[0] >= 0 else psd.freqs_hz
    p = np.fft.fftshift(psd.psd_lin) if psd.freqs_hz[0] >= 0 else psd.psd_lin
    inband = np.abs(f) <= 0.95 * bw / 2
    guard = (np.abs(f) >= 0.5 * bw / 2 + 0.55 * bw / 2) & (np.abs(f) <= 0.92 * FS / 2)
    noise = float(np.mean(p[guard]))
    ratio = float(np.mean(p[inband]) / noise)
    # std of the in-band mean / guard mean ratio under H0 (χ² with 2·K_eff dof per bin)
    sd = math.sqrt(1 / (psd.k_effective * inband.sum()) + 1 / (psd.k_effective * guard.sum()))
    z = (ratio - 1) / sd
    snr = max(ratio - 1, 1e-6)
    return {"detected": bool(z > DETECT_Z), "z": z, "rise_db": 10 * math.log10(ratio),
            "inband_snr_db": 10 * math.log10(snr), "noise_dbm_per_hz": 10 * math.log10(noise),
            "band_power_dbm": 10 * math.log10(max(np.mean(p[inband]) - noise, 1e-30) * bw),
            "freqs_mhz": (f[::8] / 1e6).round(4).tolist(), "psd_dbm_hz": (10 * np.log10(p[::8])).round(2).tolist()}


def run(sensors: list[dict], emitter: dict, f_mhz: float = 1842.5, sync_sigma_ns: float = 20.0,
        aoa_sigma_deg: float | None = 5.0, use_rss: bool = True, use_tdoa: bool = True,
        multipath: str = "flat", seed: int = 1, kind: str = "rogue_base_station") -> dict:
    """sensors: [{id,label,lat,lon,height_m}]; emitter: {lat,lon,tx_power_dbm,bandwidth_hz,height_m}."""
    if len(sensors) < 3:
        raise ValueError("at least three sensors are required")
    rng = np.random.default_rng(seed)
    lat0 = float(np.mean([s["lat"] for s in sensors]))
    lon0 = float(np.mean([s["lon"] for s in sensors]))
    frame = LocalFrame(lat0, lon0)
    pos = np.array([frame.to_enu(s["lat"], s["lon"], s["height_m"]) for s in sensors])
    e_true = frame.to_enu(emitter["lat"], emitter["lon"], emitter["height_m"])
    bw = float(emitter["bandwidth_hz"])
    base = _bandlimited(rng, N + 2 * PAD, bw)
    noise_mw = 10 ** ((-174 + 10 * math.log10(FS) + NF_DB) / 10)
    per = []
    caps = []
    for i, s in enumerate(sensors):
        d = float(np.linalg.norm(pos[i] - e_true))
        d2 = float(np.hypot(*(pos[i][:2] - e_true[:2])))
        pl, warns = path_loss("uma_38901", max(d2, 10.0) / 1000, f_mhz, h_bs_m=max(s["height_m"], 10.0),
                              h_ms_m=min(max(emitter["height_m"], 1.5), 22.5), los=False)
        shadow = float(rng.normal(0, SHADOW_SIGMA_DB))
        prx = emitter["tx_power_dbm"] + RX_GAIN_DBI - CABLE_DB - float(np.asarray(pl)) + shadow
        sync = float(rng.normal(0, sync_sigma_ns * 1e-9))
        delays, gains = _multipath(rng, multipath)
        sig = np.zeros(N + 2 * PAD, dtype=complex)
        for dl, g in zip(delays, gains, strict=True):
            sig += g * fractional_delay(base, d / C + dl + sync, FS)
        x = math.sqrt(10 ** (prx / 10)) * sig[PAD:PAD + N]
        x = x + math.sqrt(noise_mw / 2) * (rng.standard_normal(N) + 1j * rng.standard_normal(N))
        det = band_detection(x, bw)
        caps.append(x)
        per.append({"sensor": s, "enu": pos[i].round(3).tolist(), "distance_m": d, "path_loss_db": float(np.asarray(pl)),
                    "shadowing_db": shadow, "rx_power_dbm": prx, "true_inband_snr_db": prx - 10 * math.log10(noise_mw * bw / FS),
                    "clock_error_ns": sync * 1e9, "detection": det, "warnings": warns,
                    "true_bearing_deg": bearing_from(pos[i], e_true)})
    energy = [i for i, p in enumerate(per) if p["detection"]["detected"]]
    detected = list(energy)
    corr_cache: dict[int, dict] = {}
    if energy:
        # Stage 2: confirm at the other sensors by cross-correlation with the strongest detector
        ref = max(energy, key=lambda i: per[i]["detection"]["inband_snr_db"])
        mask = np.abs(np.fft.fftfreq(N, 1 / FS)) <= 0.95 * bw / 2
        for i in range(len(per)):
            if i == ref:
                continue
            base_m = float(np.linalg.norm(pos[i] - pos[ref]))
            g = gcc_phat(caps[i], caps[ref], FS, band_mask=mask, max_lag_s=base_m / C + 2e-6)
            corr_cache[i] = g
            per[i]["detection"]["coherence"] = g["coherence"]
            per[i]["detection"]["coherence_threshold"] = g["detection_threshold"]
            per[i]["detection"]["coherent_detection"] = g["coherent_detection"]
            if g["coherent_detection"] and i not in detected:
                detected.append(i)
        detected.sort()
    for i, p in enumerate(per):
        p["detection"]["method"] = ("band energy" if i in energy else
                                    "cross-correlation with reference" if i in detected else "not detected")
    out = {"frame": {"lat0": lat0, "lon0": lon0}, "per_sensor": per, "detected_sensors": detected, "energy_detected_sensors": energy,
           "parameters": {"kind": kind, "fs_hz": FS, "samples": N, "duration_s": N / FS, "f_mhz": f_mhz,
                          "noise_figure_db": NF_DB, "rx_gain_dbi": RX_GAIN_DBI, "shadowing_sigma_db": SHADOW_SIGMA_DB,
                          "sync_sigma_ns": sync_sigma_ns, "aoa_sigma_deg": aoa_sigma_deg, "multipath": multipath,
                          "path_loss_model": "3GPP TR 38.901 UMa NLOS", "seed": seed,
                          "detection_threshold_z": DETECT_Z},
           "truth": {"lat": emitter["lat"], "lon": emitter["lon"], "enu": e_true.round(3).tolist(), **emitter}}
    if not energy or len(detected) < 2:
        out["status"] = "not_localizable"
        out["message"] = f"emission detected at {len(detected)} sensor(s); at least 2 needed (3 for an unambiguous fix)"
        return out
    meas = _measure(per, caps, detected, energy, corr_cache, pos, bw, sync_sigma_ns, aoa_sigma_deg, use_rss,
                    use_tdoa, e_true, rng)
    m = meas.pop("_m")
    try:
        est = S.solve(m)
    except ValueError as exc:
        out.update(status="not_localizable", measurements=meas,
                   message=f"{exc}: enable AoA/RSS or add sensors (2 detecting sensors give one TDOA hyperbola only)")
        return out
    xy = np.array(est["xy"])
    err = float(np.linalg.norm(xy - e_true[:2]))
    cov = np.array(est["cov"])
    inside = float((xy - e_true[:2]) @ np.linalg.solve(cov, xy - e_true[:2])) <= S.CHI2_95_2D
    cands = [err] + [float(np.linalg.norm(np.array(a["xy"]) - e_true[:2])) for a in est["alternatives"]]
    out.update(status="localized", measurements=meas, estimate=_to_geo(frame, est, m, xy, cov),
               error={"horizontal_error_m": err, "truth_inside_95_ellipse": bool(inside),
                      "best_candidate_error_m": min(cands),
                      "crlb_drms_m": S.crlb_drms(m, e_true[:2])},
               overlays=_overlays(frame, m, pos))
    return out


def _measure(per, caps, detected, energy, corr_cache, pos, bw, sync_ns, aoa_sig, use_rss, use_tdoa, e_true,
             rng) -> dict:
    ref = max(energy, key=lambda i: per[i]["detection"]["inband_snr_db"])
    T = N / FS
    tdoa_rows, idx, taus, pair_sig = [], [], [], []
    if use_tdoa:
        for i in detected:
            if i == ref:
                continue
            g = corr_cache[i]
            # SNR of a correlation-only sensor: from the measured coherence γ² = S1S2/((1+S1)(1+S2))
            s2 = 10 ** (per[ref]["detection"]["inband_snr_db"] / 10)
            if i in energy:
                s1 = 10 ** (per[i]["detection"]["inband_snr_db"] / 10)
            else:
                g2 = min(g["coherence"] ** 2, 0.999)
                s1 = g2 * (1 + s2) / max(s2 - g2 * (1 + s2), 1e-9)
            crlb = tdoa_crlb_s(0.95 * bw, T, s1, s2)
            sig_pair = math.sqrt(crlb ** 2 + g["multipath_spread_s"] ** 2)
            idx.append(i)
            taus.append(g["tau_s"])
            pair_sig.append(sig_pair)
            true_tdoa = (per[i]["distance_m"] - per[ref]["distance_m"]) / C
            tdoa_rows.append({"sensor": i, "ref": ref, "tdoa_ns": g["tau_s"] * 1e9, "crlb_ns": crlb * 1e9,
                              "multipath_spread_ns": g["multipath_spread_s"] * 1e9,
                              "significant_peaks": g["significant_peaks"], "coherence": g["coherence"],
                              "sigma_total_ns": math.sqrt(sig_pair ** 2 + 2 * (sync_ns * 1e-9) ** 2) * 1e9,
                              "range_difference_m": g["tau_s"] * C, "true_tdoa_ns": true_tdoa * 1e9,
                              "sidelobe_ratio": g["sidelobe_ratio"], "corr_lags_ns": g["corr_lags_ns"], "corr": g["corr"]})
    kw = dict(sensors=pos, emitter_height_m=float(e_true[2] + (e_true[0] ** 2 + e_true[1] ** 2) / (2 * S.R_EARTH)))
    if idx:
        sync = np.full(len(per), sync_ns * 1e-9)
        kw.update(tdoa_ref=ref, tdoa_idx=idx, tdoa_s=np.array(taus),
                  tdoa_cov_s2=S.tdoa_covariance(np.array(pair_sig), np.maximum(sync, 1e-12), idx, ref))
    rss_rows = []
    if use_rss:
        # RSS only where the band-energy rise is statistically reliable (energy-detected sensors)
        r = [per[i]["detection"]["band_power_dbm"] for i in energy]
        kw.update(rss_idx=list(energy), rss_dbm=np.array(r), rss_sigma_db=np.full(len(energy), SHADOW_SIGMA_DB),
                  path_loss_exponent=3.9)
        rss_rows = [{"sensor": i, "rss_dbm": v, "sigma_db": SHADOW_SIGMA_DB} for i, v in zip(energy, r, strict=True)]
    aoa_rows = []
    if aoa_sig:
        a = [(per[i]["true_bearing_deg"] + rng.normal(0, aoa_sig)) % 360 for i in detected]
        kw.update(aoa_idx=list(detected), aoa_deg=np.array(a), aoa_sigma_deg=np.full(len(detected), aoa_sig))
        aoa_rows = [{"sensor": i, "bearing_deg": v, "sigma_deg": aoa_sig,
                     "data_status": "SIMULATED (direction-finding unit model)"} for i, v in zip(detected, a, strict=True)]
    m = S.Measurements(**kw)
    return {"reference_sensor": ref, "tdoa": tdoa_rows, "rss": rss_rows, "aoa": aoa_rows, "_m": m,
            "rss_model": "log-distance, n = 3.9 (≈ 38.901 UMa NLOS slope), P0 estimated, σ = 6 dB"}


def _to_geo(frame: LocalFrame, est: dict, m: S.Measurements, xy, cov) -> dict:
    ring = S.ellipse_points(xy, cov)
    est = dict(est)
    est["lat"], est["lon"] = frame.latlon(*xy)
    est["ellipse_latlon"] = [frame.latlon(e, n) for e, n in ring]
    for alt in est["alternatives"]:
        alt["lat"], alt["lon"] = frame.latlon(*alt["xy"])
        alt["ellipse_latlon"] = [frame.latlon(e, n) for e, n in S.ellipse_points(np.array(alt["xy"]), np.array(alt["cov"]))]
    return est


def _overlays(frame: LocalFrame, m: S.Measurements, pos) -> dict:
    hyp = []
    if m.tdoa_s is not None:
        for k, i in enumerate(m.tdoa_idx):
            pts = S.hyperbola_branch(pos[i], pos[m.tdoa_ref], C * m.tdoa_s[k])
            if pts is not None:
                hyp.append({"sensor": i, "ref": m.tdoa_ref, "latlon": [frame.latlon(e, n) for e, n in pts]})
    rays = []
    if m.aoa_deg is not None:
        for i, b in zip(m.aoa_idx, m.aoa_deg, strict=True):
            t = math.radians(b)
            end = pos[i][:2] + 5000 * np.array([math.sin(t), math.cos(t)])
            rays.append({"sensor": i, "bearing_deg": float(b), "latlon": [frame.latlon(*pos[i][:2]), frame.latlon(*end)]})
    return {"hyperbolas": hyp, "bearings": rays}


def accuracy_study(sensors: list[dict], trials: int = 50, seed: int = 100, multipath: str = "flat",
                   sync_sigma_ns: float = 20.0, aoa_sigma_deg: float | None = 5.0, use_rss: bool = True,
                   kind: str = "rogue_base_station", radius_m: float | None = None) -> dict:
    """Monte-Carlo over random emitter positions around the sensor centroid (full IQ pipeline)."""
    rng = np.random.default_rng(seed)
    lat0 = float(np.mean([s["lat"] for s in sensors]))
    lon0 = float(np.mean([s["lon"] for s in sensors]))
    frame = LocalFrame(lat0, lon0)
    pos = np.array([frame.to_enu(s["lat"], s["lon"], s["height_m"]) for s in sensors])
    rad = radius_m or float(np.max(np.linalg.norm(pos[:, :2], axis=1)))
    preset = {k: v for k, v in EMITTER_PRESETS[kind].items() if k != "label"}
    errs, crlbs, inside, located, amb, incons, best_cand = [], [], 0, 0, 0, 0, []
    for t in range(trials):
        r_ = rad * math.sqrt(rng.uniform())
        a_ = rng.uniform(0, 2 * math.pi)
        lat, lon = frame.latlon(r_ * math.sin(a_), r_ * math.cos(a_))
        res = run(sensors, {"lat": lat, "lon": lon, **preset}, sync_sigma_ns=sync_sigma_ns,
                  aoa_sigma_deg=aoa_sigma_deg, use_rss=use_rss, multipath=multipath, seed=seed * 1000 + t, kind=kind)
        if res["status"] != "localized":
            continue
        located += 1
        errs.append(res["error"]["horizontal_error_m"])
        best_cand.append(res["error"]["best_candidate_error_m"])
        crlbs.append(res["error"]["crlb_drms_m"])
        inside += res["error"]["truth_inside_95_ellipse"]
        amb += bool(res["estimate"]["alternatives"])
        incons += res["estimate"]["quality"] == "inconsistent"
    e = np.array(errs)
    return {"trials": trials, "localized": located, "multipath": multipath, "sync_sigma_ns": sync_sigma_ns,
            "aoa_sigma_deg": aoa_sigma_deg, "use_rss": use_rss, "kind": kind, "radius_m": rad,
            "rmse_m": float(np.sqrt(np.mean(e ** 2))) if len(e) else None,
            "median_m": float(np.median(e)) if len(e) else None,
            "p90_m": float(np.percentile(e, 90)) if len(e) else None,
            "mean_crlb_drms_m": float(np.mean(crlbs)) if crlbs else None,
            "ellipse_coverage_95": inside / located if located else None,
            "ambiguous_fraction": amb / located if located else None,
            "inconsistent_fraction": incons / located if located else None,
            "rmse_best_candidate_m": float(np.sqrt(np.mean(np.square(best_cand)))) if best_cand else None,
            "errors_m": e.round(2).tolist(), "data_status": "SIMULATED"}
