"""Scientific validation suite: known-answer tests and error statistics (spec §5 / §6).

Every check compares an estimator against an independent reference (published test vector,
closed-form result or the generator's ground truth) and reports MAE / RMSE / max error with
the number of trials, so accuracy claims are reproducible: `python -m scripts.validate_accuracy`.
"""
from __future__ import annotations

import math
import time

import numpy as np
from scipy import stats

from app.rf import fading, polarization, propagation
from app.signal import metrics, spectrum, waveforms


def _err(est, ref) -> dict:
    e = np.asarray(est, float) - np.asarray(ref, float)
    return {"n": int(e.size), "mae": float(np.mean(np.abs(e))), "rmse": float(np.sqrt(np.mean(e**2))),
            "bias": float(np.mean(e)), "max_abs": float(np.max(np.abs(e)))}


def check(name, passed, tolerance, result, reference):
    return {"check": name, "passed": bool(passed), "tolerance": tolerance, "result": result, "reference": reference}


def fft_frequency_accuracy(trials: int = 200, seed: int = 1) -> dict:
    rng = np.random.default_rng(seed)
    fs, n, nper = 1.92e6, 2**16, 4096
    est_f, true_f, est_p, true_p = [], [], [], []
    for i in range(trials):
        f0 = rng.uniform(-800e3, 800e3)
        p0 = rng.uniform(-40, -15)
        x, _ = waveforms.generate(waveforms.WaveformSpec(fs, n, 0.0, -60.0, [waveforms.ToneSpec(f0, p0, rng.uniform(0, 6.28))], [], seed + i))
        psd = spectrum.welch_psd(x, fs, nper)
        pk = spectrum.find_peaks(psd, 0.0, 10.0)
        top = max(pk, key=lambda d: d["power_dbfs"])
        est_f.append(top["offset_hz"])
        true_f.append(f0)
        est_p.append(top["power_dbfs"])
        true_p.append(p0)
    df = fs / nper
    fe, pe = _err(est_f, true_f), _err(est_p, true_p)
    return {"bin_spacing_hz": df, "frequency_error_hz": fe, "frequency_error_bins_rmse": fe["rmse"] / df,
            "power_error_db": pe, "conditions": f"{trials} random tones, SNR(density) 70-95 dB, Hann, N={nper}, Welch K=31",
            "checks": [check("tone frequency RMSE < 0.01 bin", fe["rmse"] < 0.01 * df, f"{0.01 * df:.2f} Hz", fe["rmse"], 0),
                       check("tone power within 0.2 dB (max)", pe["max_abs"] < 0.2, "0.2 dB", pe["max_abs"], 0)]}


def low_snr_frequency_accuracy(trials: int = 100, seed: int = 7) -> dict:
    """Same estimator at modest SNR to show how error grows (honest characterisation)."""
    rng = np.random.default_rng(seed)
    fs, n, nper = 1.92e6, 2**16, 4096
    out = {}
    for snr_bin_db in (15, 25):
        ef, tf = [], []
        noise_total = -60.0
        nd = noise_total - 10 * math.log10(fs)
        p0 = nd + snr_bin_db + 10 * math.log10(1.5 * fs / nper)  # tone peak density ≈ P/(ENBW)
        for i in range(trials):
            f0 = rng.uniform(-800e3, 800e3)
            x, _ = waveforms.generate(waveforms.WaveformSpec(fs, n, 0.0, noise_total, [waveforms.ToneSpec(f0, p0)], [], seed + 1000 * snr_bin_db + i))
            pk = spectrum.find_peaks(spectrum.welch_psd(x, fs, nper), 0.0, 8.0)
            if pk:
                ef.append(max(pk, key=lambda d: d["power_dbfs"])["offset_hz"])
                tf.append(f0)
        out[f"peak_snr_{snr_bin_db}dB"] = {"detected_fraction": len(ef) / trials, "frequency_error_hz": _err(ef, tf)}
    return out


def noise_floor_accuracy(trials: int = 60, seed: int = 3) -> dict:
    res = {}
    allchecks = []
    for preset in ("two_tones", "clean_lte_1p4", "wideband_noise_rise", "narrowband_spur", "bursty_channel"):
        est, ref, unc = [], [], []
        for i in range(trials):
            x, t = waveforms.generate(waveforms.preset(preset, seed + i))
            nf = spectrum.noise_floor(spectrum.welch_psd(x, t["sample_rate_hz"], 4096))
            est.append(nf["density_dbfs_per_hz"])
            ref.append(t["noise_density_dbfs_per_hz"])
            unc.append(nf["uncertainty_db"])
        e = _err(est, ref)
        e["reported_uncertainty_db_mean"] = float(np.mean(unc))
        e["empirical_std_db"] = float(np.std(np.asarray(est) - np.asarray(ref)))
        res[preset] = e
        if preset == "bursty_channel":
            # Characterisation only (known limitation): rectangular TDMA gating spreads energy
            # (spectral splatter) across the band, raising the apparent floor. Not a pass/fail check.
            e["note"] = "known limitation: gating splatter biases the floor upward; see docs/TESTING_AND_ACCURACY.md"
            continue
        allchecks.append(check(f"noise floor ({preset}) |bias|<0.15 dB, RMSE<0.2 dB",
                               abs(e["bias"]) < 0.15 and e["rmse"] < 0.2, "0.15/0.2 dB", e, 0))
    res["checks"] = allchecks
    return res


def occupancy_accuracy(trials: int = 30, seed: int = 5) -> dict:
    rng = np.random.default_rng(seed)
    est, ref = [], []
    for i in range(trials):
        duty = rng.uniform(0.1, 0.9)
        spec = waveforms.WaveformSpec(1.92e6, 2**17, 0, -70.0, [], [waveforms.BandSpec(-500e3, 200e3, -40.0, duty, 0.004)], seed + i)
        x, t = waveforms.generate(spec)
        nf = spectrum.noise_floor(spectrum.welch_psd(x, 1.92e6, 4096))
        o = spectrum.occupancy(x, 1.92e6, [(-500e3, 200e3)], 10 ** (nf["density_dbfs_per_hz"] / 10))
        est.append(o[0]["occupancy"])
        ref.append(t["bands"][0]["realized_duty_cycle"])
    e = _err(est, ref)
    return {"occupancy_error": e, "conditions": "duty 0.1-0.9, 4 ms period, in-channel SNR 30 dB, 133 µs frames",
            "checks": [check("occupancy MAE < 0.02", e["mae"] < 0.02, 0.02, e["mae"], 0)]}


def propagation_reference() -> dict:
    cases = [
        ("FSPL 1 km 1000 MHz (exact Friis)", float(propagation.fspl_db(1, 1000)), 92.4478, 0.001),
        ("FSPL 32.44 rule-of-thumb 2 km 1800 MHz", float(propagation.fspl_db(2, 1800)), 32.44 + 20 * math.log10(2) + 20 * math.log10(1800), 0.01),
        ("Okumura-Hata urban 900 MHz hb30 hm1.5 1 km", float(propagation.okumura_hata_db(1, 900, 30, 1.5)), 126.42, 0.05),
        ("COST-231 Hata 1800 MHz hb30 hm1.5 1 km", float(propagation.cost231_hata_db(1, 1800, 30, 1.5)), 136.20, 0.05),
        ("Two-ray far-field asymptote 10 km, ht30 hr1.5", float(propagation.two_ray_db(10, 900, 30, 1.5)),
         40 * math.log10(10e3) - 20 * math.log10(30 * 1.5), 0.2),
    ]
    return {"checks": [check(n, abs(v - r) <= tol, tol, v, r) for n, v, r, tol in cases],
            "note": "Hata/COST-231 references computed from the published closed-form equations (Hata 1980; "
                    "COST Action 231 final report, 1999)."}


def polarization_reference() -> dict:
    angles = np.arange(0, 181, 5)
    est = [polarization.plf(polarization.linear(0), polarization.linear(a)) for a in angles]
    ref = np.cos(np.deg2rad(angles)) ** 2
    e = _err(est, ref)
    circ = polarization.plf(polarization.circular("RHCP"), polarization.linear(37))
    cross = polarization.plf(polarization.circular("RHCP"), polarization.circular("LHCP"))
    return {"linear_vs_cos2": e, "checks": [
        check("linear PLF = cos²θ", e["max_abs"] < 1e-12, 1e-12, e["max_abs"], 0),
        check("circular→linear PLF = 0.5 (3 dB)", abs(circ - 0.5) < 1e-12, 1e-12, circ, 0.5),
        check("RHCP→LHCP PLF = 0", cross < 1e-12, 1e-12, cross, 0.0)]}


def rayleigh_reference(seed: int = 11) -> dict:
    rng = np.random.default_rng(seed)
    h = fading.sum_of_sinusoids(200_000, 10_000.0, 50.0, None, 64, rng)
    r = np.abs(h)
    omega = np.mean(r**2)
    ks = stats.kstest(r, lambda x: 1 - np.exp(-x**2 / omega))
    return {"mean_power": float(omega), "ks_statistic": float(ks.statistic),
            "checks": [check("sum-of-sinusoids envelope ~ Rayleigh (KS D < 0.02)", ks.statistic < 0.02, 0.02, ks.statistic, 0),
                       check("unit mean power within 5 %", abs(omega - 1) < 0.05, 0.05, omega, 1.0)]}


def lte_measurement_accuracy(trials: int = 300, seed: int = 9) -> dict:
    rng = np.random.default_rng(seed)
    errs = {k: ([], []) for k in ("RSRP", "RSSI", "RSRQ", "SINR")}
    for _ in range(trials):
        s = rng.uniform(-115, -70)
        i = [s - rng.uniform(3, 15), s - rng.uniform(6, 20)]
        nrb = int(rng.choice([25, 50, 100]))
        load = float(rng.uniform(0.3, 1.0))
        ref = metrics.analytic_measurements(s, i, nrb, 7.0, load)
        est = metrics.simulate_grid_measurement(s, i, nrb, n_symbols=8, load=load, rng=rng, fading=False)
        for k in errs:
            errs[k][0].append(est[k])
            errs[k][1].append(ref[k])
    out = {k: _err(*v) for k, v in errs.items()}
    out["conditions"] = (f"{trials} random links, RSRP -115..-70 dBm, 2 interferers, N_RB∈{{25,50,100}}, load 0.3-1, "
                         "8 measured OFDM symbols, AWGN only (no fading): estimator error vs analytic definition")
    out["checks"] = [check(f"{k} RMSE < 0.5 dB", out[k]["rmse"] < 0.5, 0.5, out[k]["rmse"], 0) for k in ("RSRP", "RSSI", "RSRQ", "SINR")]
    return out


def crypto_kats() -> dict:
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    from app.crypto_lab.aead import AeadKey
    from app.crypto_lab.replay import ReplayWindow
    c = []
    # McGrew & Viega GCM spec / NIST CAVP: test cases 13 and 14 (AES-256, zero key, zero IV)
    c.append(check("AES-256-GCM KAT TC13 (empty PT) tag", AESGCM(bytes(32)).encrypt(bytes(12), b"", None).hex()
                   == "530f8afbc74536b9a963b4f1c4cb738b", "exact", "tag", "530f8afb…"))
    c.append(check("AES-256-GCM KAT TC14 ct||tag", AESGCM(bytes(32)).encrypt(bytes(12), bytes(16), None).hex()
                   == "cea7403d4d606b6e074ec5d3baf39d18d0d1c8a799996bf0265b98b5d48ab919", "exact", "ct||tag", "cea7403d…"))
    a = X25519PrivateKey.from_private_bytes(bytes.fromhex("a546e36bf0527c9d3b16154b82465edd62144c0ac1fc5a18506a2244ba449ac4"))
    out = a.exchange(X25519PublicKey.from_public_bytes(bytes.fromhex("e6db6867583030db3594c1a424b15f7c726624ec26b3353b10a903a6d0ab1c4c")))
    c.append(check("X25519 RFC 7748 §5.2 vector 1", out.hex() == "c3da55379de9c6908e94ea4df28d084f32eccf03491c71f754b4075577a28552",
                   "exact", out.hex()[:16] + "…", "c3da5537…"))
    for alg in ("AES-256-GCM", "ChaCha20-Poly1305"):
        k = AeadKey(alg)
        m = k.encrypt(b"x" * 64, b"hdr")
        flips = 0
        for pos in range(0, 64, 4):
            ct = bytearray(bytes.fromhex(m["ciphertext"]))
            ct[pos] ^= 0x80
            flips += not k.decrypt(m["nonce"], ct.hex(), m["tag"], m["aad"])["authenticated"]
        wrong = AeadKey(alg).decrypt(m["nonce"], m["ciphertext"], m["tag"], m["aad"])["authenticated"]
        bad_nonce = k.decrypt("00" * 12, m["ciphertext"], m["tag"], m["aad"])["authenticated"]
        c.append(check(f"{alg}: 16/16 bit-flips rejected, wrong key & nonce fail closed",
                       flips == 16 and not wrong and not bad_nonce, "all rejected", flips, 16))
        nonces = {k.encrypt(b"a")["nonce"] for _ in range(10000)}
        c.append(check(f"{alg}: 10,000 nonces unique under one key", len(nonces) == 10000, "unique", len(nonces), 10000))
    w = ReplayWindow()
    seq = [w.check_and_update(s)[0] for s in (1, 2, 3, 2, 70, 5, 3)]
    c.append(check("replay window accept/reject pattern", seq == [True, True, True, False, True, False, False],
                   "exact", seq, [True, True, True, False, True, False, False]))
    return {"checks": c}


def localization_accuracy(fast: bool = False, seed: int = 21) -> dict:
    """Source localization: geodesy, TDOA estimator vs CRLB, ML solver efficiency, ellipse calibration,
    and an end-to-end IQ-level characterisation (flat and ITU Veh-A multipath)."""
    import math as _m

    from app.ingestion.synthetic import build_network
    from app.localization import scenario as SC
    from app.localization import solver as LS
    from app.localization.geo import ecef_to_geodetic, geodetic_to_ecef
    from app.localization.tdoa import fractional_delay, gcc_phat, tdoa_crlb_s
    from app.rf.link import haversine_m

    rng = np.random.default_rng(seed)
    out: dict = {}
    # 1. geodesy round trip (WGS-84)
    worst = 0.0
    for _ in range(200):
        lat, lon, h = rng.uniform(-80, 80), rng.uniform(-180, 180), rng.uniform(0, 3000)
        p = geodetic_to_ecef(lat, lon, h)
        worst = max(worst, float(np.linalg.norm(geodetic_to_ecef(*ecef_to_geodetic(p)) - p)))
    out["geodesy_roundtrip_max_m"] = worst
    # 2. GCC-PHAT TDOA vs CRLB
    fs, n, bw = SC.FS, SC.N, 9e6
    mask = np.abs(np.fft.fftfreq(n, 1 / fs)) <= 0.95 * bw / 2
    tdoa_char = {}
    for snr_db in (0, -10, -15):
        s_ = 10 ** (snr_db / 10)
        errs = []
        for _ in range(10 if fast else 30):
            base = SC._bandlimited(rng, n + 4096, bw)
            true = rng.uniform(-3e-6, 3e-6)
            a = base[2048:2048 + n]
            b = fractional_delay(base, true, fs)[2048:2048 + n]
            sd = _m.sqrt((1 / s_) * (fs / bw) / 2)
            g = gcc_phat(b + sd * (rng.standard_normal(n) + 1j * rng.standard_normal(n)),
                         a + sd * (rng.standard_normal(n) + 1j * rng.standard_normal(n)), fs, band_mask=mask,
                         max_lag_s=5e-6)
            errs.append(g["tau_s"] - true)
        rm = float(np.sqrt(np.mean(np.square(errs))))
        cr = tdoa_crlb_s(bw, n / fs, s_, s_)
        tdoa_char[f"snr_{snr_db}dB"] = {"rmse_ns": rm * 1e9, "crlb_ns": cr * 1e9, "ratio": rm / cr}
    out["tdoa_gcc_phat"] = tdoa_char
    # 3. ML solver efficiency and 95 % ellipse calibration (measurement level, TDOA + sync error)
    sens = np.array([[0, 0, 30.0], [1600, 200, 32.0], [700, 1500, 28.0]])
    idx = [1, 2]
    q = LS.tdoa_covariance(np.full(2, 0.5e-9), np.full(3, 20e-9), idx, 0)
    errs2, inside, crlbs = [], 0, []
    trials = 100 if fast else 300
    for _ in range(trials):
        true = rng.uniform([100, 100], [1300, 1100])
        p = np.array([*true, 1.5 - (true @ true) / (2 * LS.R_EARTH)])
        d = np.linalg.norm(sens - p, axis=1)
        t = (d[idx] - d[0]) / LS.C + rng.multivariate_normal(np.zeros(2), q)
        m = LS.Measurements(sensors=sens, tdoa_ref=0, tdoa_idx=idx, tdoa_s=t, tdoa_cov_s2=q)
        r = LS.solve(m, grid_n=31)
        e = np.array(r["xy"]) - true
        errs2.append(float(e @ e))
        m0 = LS.Measurements(sensors=sens, tdoa_ref=0, tdoa_idx=idx, tdoa_s=(d[idx] - d[0]) / LS.C, tdoa_cov_s2=q)
        crlbs.append(LS.crlb_drms(m0, true) ** 2)
        inside += float(e @ np.linalg.solve(np.array(r["cov"]), e)) <= LS.CHI2_95_2D
    eff = float(_m.sqrt(np.mean(errs2)) / _m.sqrt(np.mean(crlbs)))
    cov95 = inside / trials
    out["solver"] = {"trials": trials, "rmse_m": float(_m.sqrt(np.mean(errs2))), "crlb_drms_m": float(_m.sqrt(np.mean(crlbs))),
                     "efficiency_ratio": eff, "ellipse_coverage_95": cov95,
                     "conditions": "3 sensors, TDOA only, σ_sync 20 ns per receiver, emitter uniform in sensor hull"}
    # 4. end-to-end IQ characterisation (reported, not a pass/fail check)
    sites = build_network(20261210)
    c = sites[9]
    near = sorted(sites, key=lambda s: haversine_m(s.lat, s.lon, c.lat + 0.004, c.lon + 0.003))[:3]
    sensors = [{"id": k, "label": s.label, "lat": s.lat, "lon": s.lon, "height_m": s.height_m} for k, s in enumerate(near)]
    e2e = {}
    for mp in ("flat", "itu_veh_a"):
        st = SC.accuracy_study(sensors, trials=8 if fast else 30, seed=seed, multipath=mp)
        e2e[mp] = {k: st[k] for k in ("trials", "localized", "rmse_m", "median_m", "p90_m", "mean_crlb_drms_m",
                                       "ellipse_coverage_95", "ambiguous_fraction")}
    out["end_to_end_iq"] = e2e
    out["end_to_end_conditions"] = ("rogue BS 30 dBm, 9 MHz, 3 nearest towers as receive-only monitors, 38.901 UMa "
                                    "NLOS + 6 dB shadowing, σ_sync 20 ns, AoA σ 5° (simulated DF), RSS n=3.9")
    r10 = tdoa_char["snr_-10dB"]["ratio"]
    out["checks"] = [
        check("WGS-84 geodetic↔ECEF round trip < 1 mm", worst < 1e-3, "1 mm", worst, 0),
        check("GCC-PHAT TDOA RMSE within 1.5× CRLB at −10 dB in-band SNR", 0.7 < r10 < 1.5, "0.7–1.5×", r10, 1.0),
        check("ML position RMSE within 1.25× CRLB (TDOA, 3 sensors)", eff < 1.25, "≤ 1.25×", eff, 1.0),
        check("95 % confidence ellipse coverage in [0.91, 0.99]", 0.91 <= cov95 <= 0.99, "[0.91, 0.99]", cov95, 0.95),
    ]
    return out


def run_all(fast: bool = False) -> dict:
    t0 = time.perf_counter()
    f = 0.25 if fast else 1.0
    sections = {
        "fft_frequency_power": fft_frequency_accuracy(int(200 * f)),
        "fft_low_snr_characterisation": low_snr_frequency_accuracy(int(100 * f)),
        "noise_floor": noise_floor_accuracy(int(60 * f)),
        "channel_occupancy": occupancy_accuracy(int(30 * f)),
        "lte_measurements": lte_measurement_accuracy(int(300 * f)),
        "propagation": propagation_reference(),
        "polarization": polarization_reference(),
        "rayleigh_fading": rayleigh_reference(),
        "cryptography": crypto_kats(),
        "source_localization": localization_accuracy(fast),
    }
    checks = [c for s in sections.values() for c in s.get("checks", [])]
    return {"sections": sections, "summary": {"checks": len(checks), "passed": sum(c["passed"] for c in checks),
                                              "failed": [c["check"] for c in checks if not c["passed"]]},
            "elapsed_s": time.perf_counter() - t0, "fast_mode": fast}
