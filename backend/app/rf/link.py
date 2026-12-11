"""Link budget, sector antenna pattern, interference/SINR and coverage grids."""
from __future__ import annotations

import math

import numpy as np

from app.rf import polarization as pol
from app.rf.propagation import path_loss
from app.signal.units import dbm_to_mw, mw_to_dbm, thermal_noise_dbm

EARTH_R_M = 6_371_008.8


def sector_gain_db(phi_deg, azimuth_deg: float, max_gain_dbi: float = 17.0,
                   beamwidth_deg: float = 65.0, front_back_db: float = 30.0):
    """3GPP TR 36.814 / 38.901 horizontal sector pattern: G = Gmax - min(12(φ/φ3dB)², Am)."""
    d = (np.asarray(phi_deg, dtype=float) - azimuth_deg + 180) % 360 - 180
    return max_gain_dbi - np.minimum(12 * (d / beamwidth_deg) ** 2, front_back_db)


def haversine_m(lat1, lon1, lat2, lon2):
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dphi, dl = p2 - p1, np.radians(np.asarray(lon2) - lon1)
    a = np.sin(dphi / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 2 * EARTH_R_M * np.arcsin(np.sqrt(a))


def bearing_deg(lat1, lon1, lat2, lon2):
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dl = np.radians(np.asarray(lon2) - lon1)
    y = np.sin(dl) * np.cos(p2)
    x = np.cos(p1) * np.sin(p2) - np.sin(p1) * np.cos(p2) * np.cos(dl)
    return (np.degrees(np.arctan2(y, x)) + 360) % 360


def link_budget(tx_power_dbm: float, tx_gain_dbi: float, rx_gain_dbi: float, d_km: float, f_mhz: float,
                model: str = "fspl", h_bs_m: float = 30.0, h_ms_m: float = 1.5, exponent: float = 3.5,
                environment: str = "urban_small", los: bool = False, cable_loss_db: float = 2.0,
                bandwidth_hz: float = 10e6, noise_figure_db: float = 7.0,
                tx_pol: dict | None = None, rx_pol: dict | None = None, xpd_db: float | None = None,
                interferers: list[dict] | None = None, fading_margin_db: float = 0.0) -> dict:
    pl, warnings = path_loss(model, d_km, f_mhz, h_bs_m, h_ms_m, exponent, environment, los)
    pl = float(np.asarray(pl))
    tx_s = pol.state(**(tx_pol or {"kind": "linear", "angle_deg": 90.0}))
    rx_s = pol.state(**(rx_pol or {"kind": "linear", "angle_deg": 90.0}))
    plf = pol.plf_with_xpd(tx_s, rx_s, xpd_db)
    pol_loss = max(0.0, float(-10 * math.log10(max(plf, 1e-12))))
    prx = tx_power_dbm + tx_gain_dbi + rx_gain_dbi - cable_loss_db - pl - pol_loss - fading_margin_db
    noise = thermal_noise_dbm(bandwidth_hz, noise_figure_db)
    i_mw = 0.0
    for it in interferers or []:
        ipl, _ = path_loss(model, it["d_km"], f_mhz, h_bs_m, h_ms_m, exponent, environment, los)
        i_mw += float(dbm_to_mw(it["tx_power_dbm"] + it.get("gain_dbi", tx_gain_dbi) + rx_gain_dbi
                                - cable_loss_db - float(np.asarray(ipl))))
    snr = prx - noise
    sinr = float(prx - mw_to_dbm(float(dbm_to_mw(noise)) + i_mw))
    return {
        "path_loss_db": pl, "polarization_loss_db": pol_loss, "plf": plf, "received_power_dbm": prx,
        "noise_power_dbm": noise, "interference_power_dbm": float(mw_to_dbm(i_mw)) if i_mw > 0 else None,
        "snr_db": snr, "sinr_db": sinr,
        "shannon_capacity_mbps": float(bandwidth_hz * math.log2(1 + 10 ** (sinr / 10)) / 1e6),
        "warnings": warnings, "data_status": "SIMULATED",
    }


def coverage_grid(lat: float, lon: float, azimuth_deg: float, tx_power_dbm: float, f_mhz: float,
                  model: str, h_bs_m: float, radius_km: float = 3.0, n: int = 41,
                  max_gain_dbi: float = 17.0, re_count: int = 600) -> dict:
    """Predicted RSRP (dBm) on a lat/lon grid. RSRP ≈ P_tx/#RE + G(φ) − PL (median, no fading)."""
    dlat = radius_km / 111.32
    dlon = radius_km / (111.32 * math.cos(math.radians(lat)))
    lats = np.linspace(lat - dlat, lat + dlat, n)
    lons = np.linspace(lon - dlon, lon + dlon, n)
    glat, glon = np.meshgrid(lats, lons, indexing="ij")
    d = np.maximum(haversine_m(lat, lon, glat, glon) / 1e3, 0.02)
    brg = bearing_deg(lat, lon, glat, glon)
    pl, warnings = path_loss(model, d, f_mhz, h_bs_m, 1.5, environment="urban_small")
    rsrp = tx_power_dbm - 10 * math.log10(re_count) + sector_gain_db(brg, azimuth_deg, max_gain_dbi) - pl
    return {"lats": lats.tolist(), "lons": lons.tolist(), "rsrp_dbm": np.round(rsrp, 2).tolist(),
            "warnings": sorted(set(warnings)), "data_status": "SIMULATED",
            "assumptions": "median path loss, 3GPP sector pattern, flat terrain, no clutter/fading"}
