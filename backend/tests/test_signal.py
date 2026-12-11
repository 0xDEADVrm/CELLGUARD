"""Signal-processing accuracy tests against known ground truth (spec §12.2 step 17)."""
import numpy as np
import pytest

from app.signal import metrics, spectrum as S, waveforms as W
from app.signal.units import thermal_noise_dbm


def test_thermal_noise_reference():
    # kT at 290 K = -173.98 dBm/Hz; 10 MHz, NF 0 -> -103.98 dBm
    assert thermal_noise_dbm(1.0) == pytest.approx(-173.98, abs=0.01)
    assert thermal_noise_dbm(10e6) == pytest.approx(-103.98, abs=0.01)


def test_fft_peak_at_known_offset_within_bin_tolerance():
    x, t = W.generate(W.preset("two_tones", 1))
    r = S.analyze(x, t["sample_rate_hz"], t["center_frequency_hz"])
    df = r["parameters"]["bin_spacing_hz"]
    for tone in t["tones"]:
        best = min(r["peaks"], key=lambda p: abs(p["offset_hz"] - tone["freq_offset_hz"]))
        assert abs(best["offset_hz"] - tone["freq_offset_hz"]) < 0.01 * df
        assert best["power_dbfs"] == pytest.approx(tone["power_dbfs"], abs=0.1)
        assert best["frequency_hz"] == pytest.approx(t["center_frequency_hz"] + tone["freq_offset_hz"], abs=0.01 * df)


def test_psd_integrates_to_mean_power():
    x, _ = W.generate(W.preset("clean_lte_1p4", 2))
    psd = S.welch_psd(x, 1.92e6, 4096)
    total = np.sum(psd.psd_lin) * psd.df
    assert 10 * np.log10(total) == pytest.approx(10 * np.log10(np.mean(np.abs(x) ** 2)), abs=0.1)


@pytest.mark.parametrize("preset", ["two_tones", "clean_lte_1p4", "narrowband_spur", "wideband_noise_rise"])
def test_noise_floor_unbiased(preset):
    errs = []
    for s in range(15):
        x, t = W.generate(W.preset(preset, 50 + s))
        errs.append(S.noise_floor(S.welch_psd(x, 1.92e6, 4096))["density_dbfs_per_hz"] - t["noise_density_dbfs_per_hz"])
    assert abs(np.mean(errs)) < 0.1
    assert np.sqrt(np.mean(np.square(errs))) < 0.15


def test_noise_floor_uncertainty_is_conservative():
    errs, unc = [], []
    for s in range(30):
        x, t = W.generate(W.preset("clean_lte_1p4", 200 + s))
        nf = S.noise_floor(S.welch_psd(x, 1.92e6, 4096))
        errs.append(nf["density_dbfs_per_hz"] - t["noise_density_dbfs_per_hz"])
        unc.append(nf["uncertainty_db"])
    assert np.std(errs) <= 1.5 * np.mean(unc)


def test_wideband_emission_power_and_bandwidth():
    x, t = W.generate(W.preset("clean_lte_1p4", 3))
    r = S.analyze(x, 1.92e6, 0)
    wb = [p for p in r["peaks"] if p["kind"] == "wideband"]
    assert len(wb) == 1
    assert wb[0]["power_dbfs"] == pytest.approx(-40.0, abs=0.2)
    assert wb[0]["occupied_bw_99_hz"] == pytest.approx(1.08e6, rel=0.03)


def test_in_band_spur_detected():
    x, t = W.generate(W.preset("narrowband_spur", 4))
    r = S.analyze(x, 1.92e6, 0)
    spurs = [p for p in r["peaks"] if p["kind"] == "narrowband_in_band"]
    assert spurs and abs(spurs[0]["offset_hz"] - 301_250.0) < 50


def test_occupancy_matches_duty_cycle():
    x, t = W.generate(W.preset("bursty_channel", 5))
    nf = S.noise_floor(S.welch_psd(x, 1.92e6, 4096))
    occ = S.occupancy(x, 1.92e6, [(-500e3, 200e3), (450e3, 200e3)], 10 ** (nf["density_dbfs_per_hz"] / 10))
    assert occ[0]["occupancy"] == pytest.approx(t["bands"][0]["realized_duty_cycle"], abs=0.03)
    assert occ[1]["occupancy"] == pytest.approx(1.0, abs=0.01)


def test_baseline_deviation_flags_injected_tone_only():
    base = np.stack([S.welch_psd(W.generate(W.preset("clean_lte_1p4", s))[0], 1.92e6, 1024).psd_db for s in range(8)])
    clean = S.welch_psd(W.generate(W.preset("clean_lte_1p4", 77))[0], 1.92e6, 1024)
    assert S.baseline_deviation(clean, base.mean(0), base.std(0)) == []
    spur = S.welch_psd(W.generate(W.preset("narrowband_spur", 77))[0], 1.92e6, 1024)
    regs = S.baseline_deviation(spur, base.mean(0), base.std(0))
    assert any(r["f_lo_hz"] - 2000 <= 301_250 <= r["f_hi_hz"] + 2000 for r in regs)


def test_rsrq_definition():
    m = metrics.analytic_measurements(-90, [], 50, 7.0, load=1.0)
    # Fully loaded, no interference, high SNR: RSSI ≈ RSRP + 10log10(12·50) -> RSRQ ≈ -10log10(12) = -10.79 dB
    assert m["RSRQ"] == pytest.approx(-10.79, abs=0.05)
    assert metrics.rsrq_db(-90, -60, 50) == pytest.approx(10 * np.log10(50) - 30)


def test_grid_estimator_unbiased():
    rng = np.random.default_rng(0)
    ref = metrics.analytic_measurements(-95, [-103, -108], 50, 7.0, 0.7)
    est = [metrics.simulate_grid_measurement(-95, [-103, -108], 50, 8, 7.0, 0.7, rng, fading=False) for _ in range(80)]
    for k in ("RSRP", "RSSI", "RSRQ", "SINR"):
        assert np.mean([e[k] for e in est]) == pytest.approx(ref[k], abs=0.3)
