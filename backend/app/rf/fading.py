"""Multipath and fading models.

* Tapped-delay-line channel with Rayleigh/Rician taps → frequency response |H(f)|.
* Time-varying flat fading via Clarke/Jakes sum-of-sinusoids with max Doppler f_D = v·f/c.
* Two-path illustrative model: delayed, phase-shifted copy of a waveform (notches every 1/τ Hz).
Validation: the simulated Rayleigh envelope CDF is compared with 1 - exp(-r²/Ω)
(Kolmogorov–Smirnov statistic reported) in tests.
"""
from __future__ import annotations

import numpy as np

from app.signal.units import SPEED_OF_LIGHT


def doppler_hz(speed_kmh: float, f_mhz: float) -> float:
    return speed_kmh / 3.6 * f_mhz * 1e6 / SPEED_OF_LIGHT


def sum_of_sinusoids(n_samples: int, fs: float, fd: float, k_factor_db: float | None = None,
                     n_paths: int = 64, rng: np.random.Generator | None = None) -> np.ndarray:
    """Unit-mean-power complex fading process (Rayleigh, or Rician with K-factor)."""
    rng = rng or np.random.default_rng()
    t = np.arange(n_samples) / fs
    alpha = rng.uniform(0, 2 * np.pi, n_paths)
    phi = rng.uniform(0, 2 * np.pi, n_paths)
    h = np.sum(np.exp(1j * (2 * np.pi * fd * np.cos(alpha)[:, None] * t[None, :] + phi[:, None])), axis=0)
    h /= np.sqrt(n_paths)
    if k_factor_db is not None:
        k = 10 ** (k_factor_db / 10)
        los = np.exp(1j * (2 * np.pi * fd * 0.7 * t + rng.uniform(0, 2 * np.pi)))
        h = np.sqrt(k / (k + 1)) * los + np.sqrt(1 / (k + 1)) * h
    return h


def tdl_frequency_response(delays_ns: list[float], powers_db: list[float], bandwidth_hz: float,
                           n_freq: int = 512, rician_k_db: float | None = None,
                           rng: np.random.Generator | None = None) -> dict:
    rng = rng or np.random.default_rng()
    p = 10 ** (np.asarray(powers_db) / 10)
    p = p / p.sum()
    taps = np.sqrt(p / 2) * (rng.standard_normal(len(p)) + 1j * rng.standard_normal(len(p)))
    if rician_k_db is not None:
        k = 10 ** (rician_k_db / 10)
        diffuse = (rng.standard_normal() + 1j * rng.standard_normal()) / np.sqrt(2)
        taps[0] = np.sqrt(p[0]) * (np.sqrt(k / (k + 1)) + np.sqrt(1 / (k + 1)) * diffuse)
    f = np.linspace(-bandwidth_hz / 2, bandwidth_hz / 2, n_freq)
    tau = np.asarray(delays_ns) * 1e-9
    h = np.sum(taps[:, None] * np.exp(-2j * np.pi * f[None, :] * tau[:, None]), axis=0)
    mean_delay = float(np.sum(p * tau))
    rms_ds = float(np.sqrt(np.sum(p * tau**2) - mean_delay**2))
    return {"freq_hz": f.tolist(), "gain_db": (20 * np.log10(np.abs(h) + 1e-12)).tolist(),
            "rms_delay_spread_ns": rms_ds * 1e9,
            "coherence_bw_hz_50pct": float(1 / (5 * rms_ds)) if rms_ds > 0 else None}


def two_path(signal: np.ndarray, fs: float, delay_s: float, rel_gain_db: float, phase_deg: float) -> np.ndarray:
    d = int(round(delay_s * fs))
    g = 10 ** (rel_gain_db / 20) * np.exp(1j * np.deg2rad(phase_deg))
    out = signal.astype(complex).copy()
    if d < len(signal):
        out[d:] += g * signal[: len(signal) - d]
    return out


# Power-delay profiles from ITU-R M.1225 (Pedestrian A, Vehicular A).
PROFILES = {
    "itu_ped_a": {"delays_ns": [0, 110, 190, 410], "powers_db": [0.0, -9.7, -19.2, -22.8]},
    "itu_veh_a": {"delays_ns": [0, 310, 710, 1090, 1730, 2510],
                  "powers_db": [0.0, -1.0, -9.0, -10.0, -15.0, -20.0]},
    "flat": {"delays_ns": [0], "powers_db": [0.0]},
}
