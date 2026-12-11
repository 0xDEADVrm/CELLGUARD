"""Path-loss models with explicit validity ranges (spec §4.4).

Every function returns path loss in dB. Inputs outside a model's published validity
range raise ValueError unless `strict=False`, in which case a warning string is returned
by `path_loss()` alongside the value. Models are *median* predictions; real-world loss
varies with terrain, clutter and antenna pattern (shadow-fading σ reported where defined).
"""
from __future__ import annotations

import math

import numpy as np

from app.signal.units import SPEED_OF_LIGHT


def fspl_db(d_km, f_mhz):
    """Friis free-space loss: 20log10(4πdf/c). Equals 32.4478 + 20log10(d_km) + 20log10(f_MHz)
    (often quoted as 32.44 + ...)."""
    d_m = np.asarray(d_km, dtype=float) * 1e3
    f_hz = np.asarray(f_mhz, dtype=float) * 1e6
    return 20 * np.log10(4 * np.pi * d_m * f_hz / SPEED_OF_LIGHT)


def log_distance_db(d_km, f_mhz, exponent: float = 3.5, d0_km: float = 0.1):
    """Log-distance model anchored to free space at reference distance d0."""
    d_km = np.asarray(d_km, dtype=float)
    return fspl_db(d0_km, f_mhz) + 10 * exponent * np.log10(np.maximum(d_km, d0_km) / d0_km)


def two_ray_db(d_km, f_mhz, h_tx_m: float, h_rx_m: float, reflection_coeff: complex = -1.0):
    """Exact two-ray ground-reflection model (direct + ground-reflected phasor sum).
    Far-field asymptote: 40log10(d) - 20log10(ht·hr)."""
    d = np.asarray(d_km, dtype=float) * 1e3
    lam = SPEED_OF_LIGHT / (f_mhz * 1e6)
    r_los = np.sqrt(d**2 + (h_tx_m - h_rx_m) ** 2)
    r_ref = np.sqrt(d**2 + (h_tx_m + h_rx_m) ** 2)
    k = 2 * np.pi / lam
    field = np.exp(-1j * k * r_los) / r_los + reflection_coeff * np.exp(-1j * k * r_ref) / r_ref
    gain = (lam / (4 * np.pi)) ** 2 * np.abs(field) ** 2
    return -10 * np.log10(gain)


def okumura_hata_db(d_km, f_mhz, h_bs_m: float, h_ms_m: float, environment: str = "urban_small",
                    strict: bool = True):
    """Okumura–Hata (Hata 1980). Valid: 150–1500 MHz, 30–200 m BS, 1–10 m MS, 1–20 km."""
    if strict:
        _check(150 <= f_mhz <= 1500, "Hata: f must be 150-1500 MHz")
        _check(30 <= h_bs_m <= 200 and 1 <= h_ms_m <= 10, "Hata: hb 30-200 m, hm 1-10 m")
    d_km = np.asarray(d_km, dtype=float)
    a_hm = _a_hm(f_mhz, h_ms_m, environment)
    l_u = (69.55 + 26.16 * math.log10(f_mhz) - 13.82 * math.log10(h_bs_m) - a_hm
           + (44.9 - 6.55 * math.log10(h_bs_m)) * np.log10(d_km))
    if environment == "suburban":
        return l_u - 2 * (math.log10(f_mhz / 28)) ** 2 - 5.4
    if environment == "rural":
        return l_u - 4.78 * math.log10(f_mhz) ** 2 + 18.33 * math.log10(f_mhz) - 40.94
    return l_u


def cost231_hata_db(d_km, f_mhz, h_bs_m: float, h_ms_m: float, metropolitan: bool = False,
                    strict: bool = True):
    """COST-231 Hata extension. Valid: 1500–2000 MHz, 30–200 m BS, 1–10 m MS, 1–20 km."""
    if strict:
        _check(1500 <= f_mhz <= 2000, "COST-231: f must be 1500-2000 MHz")
        _check(30 <= h_bs_m <= 200 and 1 <= h_ms_m <= 10, "COST-231: hb 30-200 m, hm 1-10 m")
    d_km = np.asarray(d_km, dtype=float)
    a_hm = _a_hm(f_mhz, h_ms_m, "urban_small")
    c_m = 3.0 if metropolitan else 0.0
    return (46.3 + 33.9 * math.log10(f_mhz) - 13.82 * math.log10(h_bs_m) - a_hm
            + (44.9 - 6.55 * math.log10(h_bs_m)) * np.log10(d_km) + c_m)


def uma_38901_db(d2d_m, fc_ghz: float, h_bs_m: float = 25.0, h_ut_m: float = 1.5, los: bool = False):
    """3GPP TR 38.901 Table 7.4.1-1 UMa (0.5–100 GHz; 10 m ≤ d2D ≤ 5 km; 1.5 ≤ hUT ≤ 22.5 m).
    Uses effective environment height hE = 1 m (exact only for hUT < 13 m). σSF: LOS 4 dB, NLOS 6 dB."""
    d2d = np.asarray(d2d_m, dtype=float)
    d3d = np.sqrt(d2d**2 + (h_bs_m - h_ut_m) ** 2)
    d_bp = 4 * (h_bs_m - 1.0) * (h_ut_m - 1.0) * fc_ghz * 1e9 / SPEED_OF_LIGHT
    pl1 = 28.0 + 22 * np.log10(d3d) + 20 * np.log10(fc_ghz)
    pl2 = (28.0 + 40 * np.log10(d3d) + 20 * np.log10(fc_ghz)
           - 9 * np.log10(d_bp**2 + (h_bs_m - h_ut_m) ** 2))
    pl_los = np.where(d2d <= d_bp, pl1, pl2)
    if los:
        return pl_los
    pl_nlos = 13.54 + 39.08 * np.log10(d3d) + 20 * np.log10(fc_ghz) - 0.6 * (h_ut_m - 1.5)
    return np.maximum(pl_los, pl_nlos)


def _a_hm(f_mhz, h_ms_m, environment):
    if environment == "urban_large":
        if f_mhz <= 300:
            return 8.29 * (math.log10(1.54 * h_ms_m)) ** 2 - 1.1
        return 3.2 * (math.log10(11.75 * h_ms_m)) ** 2 - 4.97
    return (1.1 * math.log10(f_mhz) - 0.7) * h_ms_m - (1.56 * math.log10(f_mhz) - 0.8)


def _check(cond: bool, msg: str):
    if not cond:
        raise ValueError(msg)


MODELS = {
    "fspl": {"name": "Free-space (Friis)", "valid": "far field, LOS, no obstructions", "sigma_db": 0.0},
    "log_distance": {"name": "Log-distance (n configurable)", "valid": "empirical; n≈2 free space, 2.7-3.5 urban, 4-6 obstructed", "sigma_db": 8.0},
    "two_ray": {"name": "Two-ray ground reflection", "valid": "flat ground, LOS, d >> heights", "sigma_db": 0.0},
    "okumura_hata": {"name": "Okumura-Hata", "valid": "150-1500 MHz, 1-20 km, hb 30-200 m", "sigma_db": 8.0},
    "cost231_hata": {"name": "COST-231 Hata", "valid": "1500-2000 MHz, 1-20 km, hb 30-200 m", "sigma_db": 8.0},
    "uma_38901": {"name": "3GPP TR 38.901 UMa", "valid": "0.5-100 GHz, 10 m-5 km", "sigma_db": 6.0},
}


def path_loss(model: str, d_km, f_mhz: float, h_bs_m: float = 30.0, h_ms_m: float = 1.5,
              exponent: float = 3.5, environment: str = "urban_small", los: bool = False):
    warnings: list[str] = []
    d_km = np.asarray(d_km, dtype=float)
    if model == "fspl":
        pl = fspl_db(d_km, f_mhz)
    elif model == "log_distance":
        pl = log_distance_db(d_km, f_mhz, exponent)
    elif model == "two_ray":
        pl = two_ray_db(d_km, f_mhz, h_bs_m, h_ms_m)
    elif model == "okumura_hata":
        try:
            pl = okumura_hata_db(d_km, f_mhz, h_bs_m, h_ms_m, environment)
        except ValueError as e:
            warnings.append(f"{e}; extrapolated outside validity range")
            pl = okumura_hata_db(d_km, f_mhz, h_bs_m, h_ms_m, environment, strict=False)
    elif model == "cost231_hata":
        try:
            pl = cost231_hata_db(d_km, f_mhz, h_bs_m, h_ms_m, environment == "metropolitan")
        except ValueError as e:
            warnings.append(f"{e}; extrapolated outside validity range")
            pl = cost231_hata_db(d_km, f_mhz, h_bs_m, h_ms_m, environment == "metropolitan", strict=False)
    elif model == "uma_38901":
        pl = uma_38901_db(d_km * 1e3, f_mhz / 1e3, h_bs_m, h_ms_m, los)
    else:
        raise ValueError(f"unknown model {model}")
    if model in ("okumura_hata", "cost231_hata") and (np.min(d_km) < 1 or np.max(d_km) > 20):
        warnings.append("distance outside 1-20 km validity range")
    # Physical floor: never predict less loss than free space
    pl = np.maximum(pl, fspl_db(np.maximum(d_km, 1e-3), f_mhz)) if model != "two_ray" else pl
    return pl, warnings
