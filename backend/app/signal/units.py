"""Unit conversions. All power math is done in linear units and converted at the edges."""
from __future__ import annotations

import numpy as np

BOLTZMANN = 1.380649e-23  # J/K (exact, SI 2019)
T0 = 290.0  # K, IEEE reference noise temperature
SPEED_OF_LIGHT = 299_792_458.0  # m/s (exact)


def dbm_to_mw(dbm):
    return np.power(10.0, np.asarray(dbm, dtype=float) / 10.0)


def mw_to_dbm(mw):
    mw = np.asarray(mw, dtype=float)
    with np.errstate(divide="ignore"):
        return 10.0 * np.log10(mw)


def db_to_lin(db):
    return np.power(10.0, np.asarray(db, dtype=float) / 10.0)


def lin_to_db(x):
    x = np.asarray(x, dtype=float)
    with np.errstate(divide="ignore"):
        return 10.0 * np.log10(x)


def thermal_noise_dbm(bandwidth_hz: float, noise_figure_db: float = 0.0, temp_k: float = T0) -> float:
    """kTB noise power in dBm. At 290 K: -173.98 dBm/Hz + 10log10(B) + NF."""
    return float(10 * np.log10(BOLTZMANN * temp_k * bandwidth_hz * 1e3) + noise_figure_db)
