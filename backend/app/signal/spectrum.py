"""Spectrum estimation: FFT/Welch PSD, STFT spectrogram, noise floor, peaks, occupancy,
and baseline-deviation anomaly detection.

Scaling conventions (documented so results are reproducible, spec §6.1):
* PSD is a power spectral density in dBFS/Hz (Welch, Hann window, density scaling,
  two-sided because samples are complex). Integrating the linear PSD over frequency
  returns the mean sample power, so band powers are obtained by integration, which
  is immune to window scalloping loss.
* Nominal bin spacing Δf = Fs / nperseg. Zero padding is NOT used to claim resolution.
* Noise floor uses an order-statistic estimator with an exact chi-square correction
  for the effective number of averaged segments (Welch overlap correlation included).
* Tone frequency: closed-form Hann magnitude-ratio interpolation (log-parabolic for other windows);
  tone power: integration of the main lobe, so it is independent of scalloping.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import signal as sps
from scipy import stats

ALGO_VERSION = "1.2.0"


@dataclass
class PsdResult:
    freqs_hz: np.ndarray  # baseband offsets, ascending
    psd_lin: np.ndarray  # FS^2/Hz
    fs: float
    nperseg: int
    noverlap: int
    window: str
    k_segments: int
    k_effective: float

    @property
    def df(self) -> float:
        return self.fs / self.nperseg

    @property
    def psd_db(self) -> np.ndarray:
        return 10 * np.log10(np.maximum(self.psd_lin, 1e-30))


def _effective_segments(window: np.ndarray, k: int, step: int) -> float:
    """Welch (1967) equivalent number of independent segments for overlapped windows."""
    if k <= 1:
        return 1.0
    w2 = np.sum(window**2) ** 2
    acc = 0.0
    n = len(window)
    for j in range(1, k):
        shift = j * step
        if shift >= n:
            break
        rho = np.sum(window[: n - shift] * window[shift:]) ** 2 / w2
        acc += (1 - j / k) * rho
    return k / (1 + 2 * acc)


def welch_psd(x: np.ndarray, fs: float, nperseg: int = 4096, overlap: float = 0.5,
              window: str = "hann") -> PsdResult:
    nperseg = int(min(nperseg, len(x)))
    noverlap = int(nperseg * overlap)
    f, p = sps.welch(x, fs=fs, window=window, nperseg=nperseg, noverlap=noverlap,
                     return_onesided=False, scaling="density", detrend=False)
    order = np.argsort(f)
    step = nperseg - noverlap
    k = 1 + (len(x) - nperseg) // step
    w = sps.get_window(window, nperseg)
    return PsdResult(f[order], p[order].real, fs, nperseg, noverlap, window, k,
                     _effective_segments(w, k, step))


def noise_floor(psd: PsdResult, percentile: float = 10.0, iterations: int = 6) -> dict:
    """Noise density estimate from a low order statistic of PSD bins.

    Each Welch bin of pure noise ~ (σ²/2ν)·χ²(2ν), ν = effective number of averaged
    segments (overlap-corrected). If a fraction φ of bins is noise-only, the overall
    p-th percentile equals the (p/φ)-th percentile of the noise distribution, so
    E[P_noise] = P_p · 2ν / χ²_ppf(p/φ, 2ν). φ is estimated iteratively by classifying
    bins below the 99.9 % noise quantile. Assumption: >= ~2p % of bins are noise-only.
    """
    dof = 2 * psd.k_effective
    p = psd.psd_lin
    q = np.percentile(p, percentile)
    phi = 1.0
    density = q * dof / stats.chi2.ppf(percentile / 100.0, dof)
    for _ in range(iterations):
        thr = density * stats.chi2.ppf(0.999, dof) / dof
        phi = min(1.0, np.mean(p <= thr) / 0.999)
        pp = min(percentile / 100.0 / max(phi, 1e-3), 0.95)
        density = q * dof / stats.chi2.ppf(pp, dof)
    n_used = max(int(len(p) * percentile / 100.0), 1)
    # Approximate standard error (order statistics are ~1.6x less efficient than a mean);
    # validated empirically in tests/test_signal.py.
    rel_se = 1.6 * np.sqrt(2 / dof) / np.sqrt(n_used)
    return {
        "density_dbfs_per_hz": float(10 * np.log10(density)),
        "total_dbfs": float(10 * np.log10(density * psd.fs)),
        "noise_only_fraction": float(phi),
        "uncertainty_db": float(10 * np.log10(1 + rel_se)),
        "method": f"order-statistic p{percentile:g}, chi2(2x{psd.k_effective:.1f}) correction, "
                  f"noise-fraction phi={phi:.2f}",
        "assumption": f">= {2 * percentile:g}% of bins are noise-only",
    }


def band_power(psd: PsdResult, f_lo: float, f_hi: float) -> float:
    m = (psd.freqs_hz >= f_lo) & (psd.freqs_hz <= f_hi)
    return float(np.sum(psd.psd_lin[m]) * psd.df)


def _interp_peak(db: np.ndarray, k: int, window: str = "hann") -> float:
    """Fractional-bin offset of a tone peak.

    Hann: closed-form magnitude-ratio estimator δ = 2(|X₊|−|X₋|)/(|X₋|+2|X₀|+|X₊|), exact for a
    single noiseless tone (Grandke 1983 / Jain et al. 1979); magnitudes taken as √PSD.
    Other windows: log-parabolic (Gaussian) interpolation.
    """
    if k <= 0 or k >= len(db) - 1:
        return 0.0
    if window == "hann":
        am, a0, ap = (10 ** (db[k + i] / 20) for i in (-1, 0, 1))
        den = am + 2 * a0 + ap
        return 0.0 if den == 0 else float(np.clip(2 * (ap - am) / den, -0.5, 0.5))
    a, b, c = db[k - 1], db[k], db[k + 1]
    den = a - 2 * b + c
    return 0.0 if den == 0 else 0.5 * (a - c) / den


def _regions(mask: np.ndarray, merge_gap: int = 2) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for i in np.flatnonzero(mask):
        if out and i - out[-1][1] <= merge_gap + 1:
            out[-1][1] = int(i)
        else:
            out.append([int(i), int(i)])
    return [(a, b) for a, b in out]


def find_peaks(psd: PsdResult, center_frequency_hz: float = 0.0, threshold_db: float = 10.0,
               max_peaks: int = 20, nf: dict | None = None, wideband_threshold_db: float = 6.0) -> list[dict]:
    """Detect emissions: contiguous regions above noise+threshold (wideband or narrowband),
    plus narrowband spurs riding inside wideband emissions.

    Narrowband frequency: log-parabolic interpolation; power: integration of the main lobe
    minus the expected noise (scalloping-free). Wideband: power-weighted centroid and
    integrated power; occupied bandwidth = 99 % power bandwidth (ITU-R SM.328 concept).
    """
    nf = nf or noise_floor(psd)
    nd_db = nf["density_dbfs_per_hz"]
    noise_lin = 10 ** (nd_db / 10)
    db, lin, f = psd.psd_db, psd.psd_lin, psd.freqs_hz
    smooth = sps.medfilt(db, 11)
    out: list[dict] = []

    def narrow(k: int, kind: str, base_lin: float) -> dict:
        delta = _interp_peak(db, k, psd.window)
        a, b = max(0, k - 3), min(len(db), k + 4)
        pw = max(np.sum(lin[a:b] - base_lin) * psd.df, 1e-30)
        snr = db[k] - 10 * np.log10(base_lin)
        return {"offset_hz": float(f[k] + delta * psd.df),
                "frequency_hz": float(center_frequency_hz + f[k] + delta * psd.df),
                "power_dbfs": float(10 * np.log10(pw)), "peak_density_dbfs_per_hz": float(db[k]),
                "snr_db": float(snr), "width_3db_hz": float(1.44 * psd.df), "kind": kind,
                "freq_uncertainty_hz": float(max(0.02 * psd.df,
                                                 psd.df / (2 * np.sqrt(10 ** (snr / 10)))))}

    for a, b in _regions((smooth > nd_db + wideband_threshold_db) | (db > nd_db + threshold_db)):
        width = b - a + 1
        kmax = a + int(np.argmax(db[a:b + 1]))
        lobe = np.sum(lin[max(a, kmax - 3):min(b, kmax + 3) + 1] - noise_lin)
        tonal = lobe >= 0.95 * np.sum(lin[a:b + 1] - noise_lin)
        if width <= 6 or tonal:
            k = a + int(np.argmax(db[a:b + 1]))
            out.append(narrow(k, "narrowband", noise_lin))
            continue
        seg = lin[a:b + 1] - noise_lin
        seg = np.maximum(seg, 0)
        pw = np.sum(seg) * psd.df
        c = float(np.sum(f[a:b + 1] * seg) / max(np.sum(seg), 1e-30))
        cum = np.cumsum(seg) / max(np.sum(seg), 1e-30)
        lo = f[a + int(np.searchsorted(cum, 0.005))]
        hi = f[a + min(int(np.searchsorted(cum, 0.995)), width - 1)]
        out.append({"offset_hz": c, "frequency_hz": center_frequency_hz + c,
                    "power_dbfs": float(10 * np.log10(max(pw, 1e-30))),
                    "peak_density_dbfs_per_hz": float(np.median(db[a:b + 1])),
                    "snr_db": float(np.median(db[a:b + 1]) - nd_db),
                    "width_3db_hz": float(hi - lo + psd.df), "occupied_bw_99_hz": float(hi - lo + psd.df),
                    "kind": "wideband", "freq_uncertainty_hz": float(psd.df)})
        # narrowband spurs inside the emission: bins well above the local (wide median) level
        local = sps.medfilt(db[a:b + 1], 31 if width > 31 else (width // 2) * 2 - 1 or 1)
        spur_mask = (db[a:b + 1] - local) > threshold_db
        for sa, sb in _regions(spur_mask, 0):
            if sb - sa + 1 <= 4:
                k = a + sa + int(np.argmax(db[a + sa:a + sb + 1]))
                out.append(narrow(k, "narrowband_in_band", float(10 ** (local[k - a] / 10))))
    out.sort(key=lambda d: d["power_dbfs"], reverse=True)
    return out[:max_peaks]


def spectrogram(x: np.ndarray, fs: float, nperseg: int = 256, overlap: float = 0.5,
                window: str = "hann", max_freq_bins: int = 256, max_frames: int = 300) -> dict:
    noverlap = int(nperseg * overlap)
    f, t, s = sps.spectrogram(x, fs=fs, window=window, nperseg=nperseg, noverlap=noverlap,
                              return_onesided=False, scaling="density", mode="psd", detrend=False)
    order = np.argsort(f)
    f, s = f[order], s[order, :].real
    # decimate for transport by block-averaging in linear power (never by picking samples)
    fb = max(1, int(np.ceil(len(f) / max_freq_bins)))
    tb = max(1, int(np.ceil(len(t) / max_frames)))
    nf, nt = len(f) // fb, len(t) // tb
    s2 = s[: nf * fb, : nt * tb].reshape(nf, fb, nt, tb).mean(axis=(1, 3))
    return {
        "freqs_hz": f[: nf * fb].reshape(nf, fb).mean(axis=1),
        "times_s": t[: nt * tb].reshape(nt, tb).mean(axis=1),
        "psd_db": 10 * np.log10(np.maximum(s2, 1e-30)),
        "raw": (f, t, s),
        "frame_duration_s": nperseg / fs,
        "df_hz": fs / nperseg,
    }


def occupancy(x: np.ndarray, fs: float, channels: list[tuple[float, float]], noise_density_lin: float,
              threshold_db: float = 6.0, nperseg: int = 256) -> list[dict]:
    """Energy-detection channel occupancy: fraction of STFT frames whose in-channel power
    exceeds the expected noise power in that channel by `threshold_db`."""
    sg = spectrogram(x, fs, nperseg=nperseg, overlap=0.0, max_freq_bins=10**9, max_frames=10**9)
    f, t, s = sg["raw"]
    df = fs / nperseg
    out = []
    for c, bw in channels:
        m = np.abs(f - c) <= bw / 2
        p = s[m, :].sum(axis=0) * df
        expected_noise = noise_density_lin * m.sum() * df
        busy = p > expected_noise * 10 ** (threshold_db / 10)
        out.append({"center_offset_hz": c, "bandwidth_hz": bw, "occupancy": float(busy.mean()),
                    "frames": int(len(busy)), "threshold_db_over_noise": threshold_db,
                    "frame_duration_s": nperseg / fs,
                    "busy_timeline": busy.astype(int).tolist()[:2000]})
    return out


def baseline_deviation(current: PsdResult, baseline_db: np.ndarray, baseline_std_db: np.ndarray,
                       z_threshold: float = 4.0, min_delta_db: float = 6.0, min_bins: int = 1) -> list[dict]:
    """Flag contiguous frequency regions where the current PSD departs from a learned baseline."""
    cur = current.psd_db
    z = (cur - baseline_db) / np.maximum(baseline_std_db, 0.5)
    flag = (z > z_threshold) & ((cur - baseline_db) > min_delta_db)
    regions = []
    i = 0
    while i < len(flag):
        if flag[i]:
            j = i
            while j + 1 < len(flag) and flag[j + 1]:
                j += 1
            if j - i + 1 >= min_bins:
                seg = slice(i, j + 1)
                regions.append({
                    "f_lo_hz": float(current.freqs_hz[i]), "f_hi_hz": float(current.freqs_hz[j]),
                    "bins": j - i + 1, "max_delta_db": float(np.max(cur[seg] - baseline_db[seg])),
                    "max_z": float(np.max(z[seg])),
                    "kind": "narrowband" if (j - i + 1) <= 4 else "wideband",
                })
            i = j + 1
        else:
            i += 1
    return regions


def analyze(x: np.ndarray, fs: float, center_frequency_hz: float, nperseg: int = 4096,
            window: str = "hann", overlap: float = 0.5, peak_threshold_db: float = 10.0) -> dict:
    psd = welch_psd(x, fs, nperseg, overlap, window)
    nf = noise_floor(psd)
    peaks = find_peaks(psd, center_frequency_hz, peak_threshold_db, nf=nf)
    total = float(10 * np.log10(np.mean(np.abs(x) ** 2)))
    return {
        "psd": psd, "noise_floor": nf, "peaks": peaks, "total_power_dbfs": total,
        "snr_total_db": float(total - nf["total_dbfs"]),
        "parameters": {"fs_hz": fs, "nperseg": psd.nperseg, "noverlap": psd.noverlap, "window": window,
                       "bin_spacing_hz": psd.df, "segments": psd.k_segments,
                       "effective_segments": round(psd.k_effective, 2),
                       "scaling": "density (dBFS/Hz), two-sided, Welch", "algo_version": ALGO_VERSION},
    }
