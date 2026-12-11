"""Time-difference-of-arrival (TDOA) estimation from captured IQ.

* Band-limited GCC-PHAT (Knapp & Carter, 1976): the cross-spectrum X_i X_ref* is whitened
  (phase transform) only over the bins where the emission was detected, so noise-only bins do
  not dilute the correlation peak. The correlation is evaluated on a ×U zero-padded grid and the
  peak refined with parabolic interpolation, then limited to physically possible lags
  (|τ| ≤ baseline / c + margin).
* Coherent detection: the normalised peak estimates the coherence γ; the threshold for a false-
  alarm probability of 1e-6 over the searched lags is derived analytically (Rayleigh tail).
* Multipath: further correlation peaks ≥ 0.3 × main peak within ±3 µs give an RMS spread that is
  added to the TDOA uncertainty (robust error budget, not a bias correction).
* Cramér–Rao bound for time-delay estimation of a flat-spectrum signal of bandwidth B observed for
  T seconds with in-band SNRs S1, S2 (Carter, 1987):
      var(τ) ≥ 3 / (π² T B³ G),  G = S1·S2 / (1 + S1 + S2).
  For typical bandwidths the bound is sub-nanosecond, so in practice the error budget is dominated
  by receiver time synchronization (GPS-disciplined clocks: ~10–50 ns) and multipath — both are
  modelled explicitly and reported separately.
"""
from __future__ import annotations

import math

import numpy as np

C = 299_792_458.0


def tdoa_crlb_s(bandwidth_hz: float, duration_s: float, snr1_lin: float, snr2_lin: float) -> float:
    g = snr1_lin * snr2_lin / (1.0 + snr1_lin + snr2_lin)
    if g <= 0:
        return float("inf")
    return math.sqrt(3.0 / (math.pi ** 2 * duration_s * bandwidth_hz ** 3 * g))


def gcc_phat(x: np.ndarray, ref: np.ndarray, fs: float, band_mask: np.ndarray | None = None,
             max_lag_s: float | None = None, upsample: int = 16) -> dict:
    """Return the delay of `x` relative to `ref` (positive = x arrives later)."""
    n = len(x)
    X, R = np.fft.fft(x), np.fft.fft(ref)
    cross = X * np.conj(R)
    mag = np.abs(cross)
    w = np.zeros(n) if band_mask is not None else np.ones(n)
    if band_mask is not None:
        w[band_mask] = 1.0
    cross = np.where(mag > 0, cross / np.maximum(mag, 1e-30), 0) * w
    # zero-pad in the (centred) frequency domain -> interpolated correlation
    m = n * upsample
    c_sh = np.fft.fftshift(cross)
    pad = np.zeros(m, dtype=complex)
    start = (m - n) // 2
    pad[start:start + n] = c_sh
    corr = np.fft.ifft(np.fft.ifftshift(pad)) * upsample
    corr = np.fft.fftshift(np.abs(corr))
    lags = (np.arange(m) - m // 2) / (fs * upsample)
    if max_lag_s is not None:
        sel = np.abs(lags) <= max_lag_s
    else:
        sel = np.ones(m, dtype=bool)
    idx_sel = np.flatnonzero(sel)
    k = idx_sel[np.argmax(corr[idx_sel])]
    delta = 0.0
    if 0 < k < m - 1:
        y0, y1, y2 = corr[k - 1], corr[k], corr[k + 1]
        den = y0 - 2 * y1 + y2
        delta = 0.5 * (y0 - y2) / den if den != 0 else 0.0
    tau = (k - m // 2 + delta) / (fs * upsample)
    nb = max(1, int(w.sum()))
    # |c| at the peak normalised so that it estimates the magnitude coherence γ (0..1); under H0
    # (no common signal) each lag is Rayleigh with E|c|² = 1/nb, so the max over L independent lags
    # exceeds t with probability ≈ L·exp(−nb·t²)  → threshold for P_fa = 1e-6:
    coherence = float(corr[k] * n / nb)
    n_lags = max(1, int(sel.sum() / upsample))
    threshold = math.sqrt(math.log(n_lags / 1e-6) / nb)
    # multipath indicator: other significant correlation peaks within ±3 µs of the main peak
    span = int(3e-6 * fs * upsample)
    lo_i, hi_i = max(1, k - span), min(m - 1, k + span)
    seg = corr[lo_i:hi_i]
    is_max = (seg[1:-1] > seg[:-2]) & (seg[1:-1] >= seg[2:]) & (seg[1:-1] >= 0.3 * corr[k])
    pk = np.flatnonzero(is_max) + lo_i + 1
    dt = (pk - k) / (fs * upsample)
    wts = (corr[pk] / corr[k]) ** 2
    spread = float(math.sqrt(np.sum(wts * dt ** 2) / np.sum(wts))) if len(pk) else 0.0
    # secondary peak ratio (outside ±2 original samples) as a reliability indicator
    guard = 2 * upsample
    mask2 = sel.copy()
    mask2[max(0, k - guard):k + guard + 1] = False
    side = float(corr[mask2].max() / corr[k]) if mask2.any() else 0.0
    win = slice(max(0, k - 8 * upsample), min(m, k + 8 * upsample + 1))
    return {"tau_s": float(tau), "coherence": coherence, "detection_threshold": threshold,
            "coherent_detection": bool(coherence > threshold), "multipath_spread_s": spread,
            "significant_peaks": int(len(pk)), "sidelobe_ratio": side,
            "corr_lags_ns": (lags[win] * 1e9).round(3).tolist(),
            "corr": (corr[win] / corr[k]).round(5).tolist()}


def fractional_delay(s: np.ndarray, delay_s: float, fs: float) -> np.ndarray:
    """Delay a (circular, band-limited) signal by an arbitrary amount via an FFT phase ramp."""
    n = len(s)
    f = np.fft.fftfreq(n, 1 / fs)
    return np.fft.ifft(np.fft.fft(s) * np.exp(-2j * np.pi * f * delay_s))
