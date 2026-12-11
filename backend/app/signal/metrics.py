"""LTE/NR downlink measurement quantities (3GPP TS 36.214 §5.1 / TS 38.215 §5.1 concepts).

* RSRP  – linear average power of resource elements (REs) carrying cell-specific reference
          signals, per RE (15 kHz), within the measurement bandwidth.            [dBm]
* RSSI  – (E-UTRA carrier RSSI) linear average of total received power over N resource
          blocks in measurement OFDM symbols, incl. serving+non-serving cells, interference
          and thermal noise.                                                       [dBm]
* RSRQ  – N × RSRP / RSSI, N = number of RBs of the RSSI measurement bandwidth.   [dB]
* SINR  – reference-signal power / (interference + noise) on the same REs.         [dB]

This module provides (1) the analytic relations and (2) an OFDM resource-grid simulator
that *measures* these quantities from synthetic RE samples so estimator error can be
quantified (MAE/RMSE) against the known ground truth.
"""
from __future__ import annotations

import numpy as np

from app.signal.units import dbm_to_mw, mw_to_dbm, thermal_noise_dbm

SUBCARRIER_HZ = 15_000.0
RE_PER_RB = 12


def rsrq_db(rsrp_dbm: float, rssi_dbm: float, n_rb: int) -> float:
    return float(10 * np.log10(n_rb) + rsrp_dbm - rssi_dbm)


def analytic_measurements(serving_rsrp_dbm: float, interferer_rsrp_dbm: list[float], n_rb: int,
                          noise_figure_db: float = 7.0, load: float = 1.0) -> dict:
    """Expected (noise-free estimator) RSRP/RSSI/RSRQ/SINR for a fully specified link.

    `load` = fraction of *data* REs occupied in measured symbols (all cells). Reference-signal
    REs (2 of 12 per RB per RS-bearing symbol, port 0) are always transmitted, so the mean
    RE activity is a = 2/12 + (10/12)·load. Interferer RS use a different frequency shift
    (v-shift), so on the serving RS REs the interference activity is `load`.
    RSSI = 12·N·((S + ΣI)·a + N_RE).
    """
    noise_re_mw = float(dbm_to_mw(thermal_noise_dbm(SUBCARRIER_HZ, noise_figure_db)))
    s_mw = float(dbm_to_mw(serving_rsrp_dbm))
    i_mw = float(np.sum(dbm_to_mw(interferer_rsrp_dbm))) if interferer_rsrp_dbm else 0.0
    activity = 2 / 12 + 10 / 12 * load
    rssi_mw = RE_PER_RB * n_rb * ((s_mw + i_mw) * activity + noise_re_mw)
    rssi = float(mw_to_dbm(rssi_mw))
    return {
        "RSRP": serving_rsrp_dbm, "RSSI": rssi, "RSRQ": rsrq_db(serving_rsrp_dbm, rssi, n_rb),
        "SINR": float(10 * np.log10(s_mw / (i_mw * load + noise_re_mw))),
        "NOISE_FLOOR": float(mw_to_dbm(noise_re_mw * RE_PER_RB * n_rb)),
        "noise_per_re_dbm": float(mw_to_dbm(noise_re_mw)),
    }


def simulate_grid_measurement(serving_rsrp_dbm: float, interferer_rsrp_dbm: list[float], n_rb: int,
                              n_symbols: int = 4, noise_figure_db: float = 7.0, load: float = 1.0,
                              rng: np.random.Generator | None = None, fading: bool = True) -> dict:
    """Measure RSRP/RSSI/RSRQ/SINR from a synthetic OFDM RE grid.

    Each RE = h_s·s + Σ h_i·i + n with unit-power QPSK symbols, Rayleigh block fading per RB
    when `fading` is True (mean power preserved), complex AWGN at kTB·NF per RE.
    CRS positions: 2 REs per RB per measured symbol (antenna port 0 pattern abstraction).
    """
    rng = rng or np.random.default_rng()
    n_re = n_rb * RE_PER_RB
    noise_re = float(dbm_to_mw(thermal_noise_dbm(SUBCARRIER_HZ, noise_figure_db)))

    def chan(p_mw):
        if fading:
            h = (rng.standard_normal(n_rb) + 1j * rng.standard_normal(n_rb)) / np.sqrt(2)
            h = np.repeat(h, RE_PER_RB)
        else:
            h = np.ones(n_re, dtype=complex)
        return np.sqrt(p_mw) * h

    def qpsk(shape):
        return ((rng.integers(0, 2, shape) * 2 - 1) + 1j * (rng.integers(0, 2, shape) * 2 - 1)) / np.sqrt(2)

    hs = chan(float(dbm_to_mw(serving_rsrp_dbm)))
    his = [chan(float(dbm_to_mw(p))) for p in interferer_rsrp_dbm]
    crs_idx = np.concatenate([np.array([0, 6]) + RE_PER_RB * rb for rb in range(n_rb)])
    # interferer j uses v-shift (j+1): its RS REs never coincide with serving RS REs
    i_crs = [np.concatenate([np.array([1 + j % 5, 7 + j % 5]) + RE_PER_RB * rb for rb in range(n_rb)])
             for j in range(len(his))]
    rsrp_acc, rssi_acc, sig_acc, int_acc = [], [], [], []
    for _ in range(n_symbols):
        occ = rng.random(n_re) < load
        occ[crs_idx] = True  # RS always transmitted
        y_s = hs * qpsk(n_re) * occ
        y_i = np.zeros(n_re, complex)
        for j, h in enumerate(his):
            occ_i = rng.random(n_re) < load
            occ_i[crs_idx] = rng.random(len(crs_idx)) < load  # data on serving-RS positions
            occ_i[i_crs[j]] = True
            y_i += h * qpsk(n_re) * occ_i
        n = np.sqrt(noise_re / 2) * (rng.standard_normal(n_re) + 1j * rng.standard_normal(n_re))
        y = y_s + y_i + n
        # RSRP estimator (realistic UE-style): least-squares channel estimates on the RS REs using
        # the known RS symbols, h_ls = y/x. Because the channel is flat within an RB, the two RS of
        # an RB differ only by interference+noise: σ² ≈ E|h_ls,0 − h_ls,6|² / 2. Bias-corrected
        # RSRP = E|h_ls|² − σ²; SINR = RSRP / σ².
        x_rs = qpsk(len(crs_idx))
        y_rs = (y_i + n)[crs_idx] + hs[crs_idx] * x_rs
        h_ls = y_rs / x_rs
        pair = h_ls.reshape(n_rb, 2)
        sigma2 = np.mean(np.abs(pair[:, 0] - pair[:, 1]) ** 2) / 2
        p_ls = np.mean(np.abs(h_ls) ** 2)
        rsrp_acc.append(max(p_ls - sigma2, p_ls * 1e-3))
        rssi_acc.append(np.sum(np.abs(y) ** 2))
        sig_acc.append(max(p_ls - sigma2, p_ls * 1e-3))
        int_acc.append(sigma2)
    rsrp = float(mw_to_dbm(np.mean(rsrp_acc)))
    rssi = float(mw_to_dbm(np.mean(rssi_acc)))
    return {"RSRP": rsrp, "RSSI": rssi, "RSRQ": rsrq_db(rsrp, rssi, n_rb),
            "SINR": float(10 * np.log10(np.mean(sig_acc) / np.mean(int_acc)))}


METRIC_INFO = {
    "RSRP": {"unit": "dBm", "meaning": "Average power per reference-signal resource element (LTE/NR).",
             "limitation": "Requires correct RS configuration and device calibration; per-RE, so not comparable to RSSI.",
             "typical_range": [-140, -44]},
    "RSRQ": {"unit": "dB", "meaning": "N·RSRP/RSSI – reference power relative to total wideband power.",
             "limitation": "Depends on cell load and the RSSI measurement symbols; technology-specific definition.",
             "typical_range": [-19.5, -3]},
    "RSSI": {"unit": "dBm", "meaning": "Total received wideband power incl. all cells, interference and noise.",
             "limitation": "Not interchangeable across devices/technologies; bandwidth must be stated.",
             "typical_range": [-120, -25]},
    "SINR": {"unit": "dB", "meaning": "Signal to interference-plus-noise ratio on reference REs.",
             "limitation": "Vendor/chipset-specific estimator; method and bandwidth dependent.",
             "typical_range": [-20, 30]},
    "SNR": {"unit": "dB", "meaning": "Signal-to-noise ratio (no interference term).",
            "limitation": "Needs a defined noise bandwidth and noise-floor estimate.", "typical_range": [-10, 40]},
    "NOISE_FLOOR": {"unit": "dBm", "meaning": "Thermal + receiver noise power over the stated bandwidth (kTB·NF).",
                    "limitation": "State bandwidth, detector, averaging and calibration.", "typical_range": [-130, -90]},
}
