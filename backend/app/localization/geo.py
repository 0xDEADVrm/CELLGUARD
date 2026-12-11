"""Exact WGS-84 geodetic <-> local East-North-Up (ENU) conversion (no small-angle approximation).

ENU is a tangent plane at a reference point; positions are converted via ECEF, so the only
approximation in a 2-D solve is ignoring Earth curvature *within* the plane (< 1 cm at 5 km
when heights are handled in 3-D, see solver).
"""
from __future__ import annotations

import math

import numpy as np

A = 6378137.0                 # WGS-84 semi-major axis [m]
F = 1 / 298.257223563         # flattening
E2 = F * (2 - F)              # first eccentricity squared


def geodetic_to_ecef(lat_deg: float, lon_deg: float, h: float = 0.0) -> np.ndarray:
    lat, lon = math.radians(lat_deg), math.radians(lon_deg)
    n = A / math.sqrt(1 - E2 * math.sin(lat) ** 2)
    return np.array([(n + h) * math.cos(lat) * math.cos(lon),
                     (n + h) * math.cos(lat) * math.sin(lon),
                     (n * (1 - E2) + h) * math.sin(lat)])


def ecef_to_geodetic(p: np.ndarray) -> tuple[float, float, float]:
    x, y, z = p
    lon = math.atan2(y, x)
    r = math.hypot(x, y)
    lat = math.atan2(z, r * (1 - E2))
    for _ in range(10):  # converges to < 1e-12 rad in 3-4 iterations
        n = A / math.sqrt(1 - E2 * math.sin(lat) ** 2)
        h = r / math.cos(lat) - n
        lat_new = math.atan2(z, r * (1 - E2 * n / (n + h)))
        if abs(lat_new - lat) < 1e-14:
            lat = lat_new
            break
        lat = lat_new
    n = A / math.sqrt(1 - E2 * math.sin(lat) ** 2)
    h = r / math.cos(lat) - n
    return math.degrees(lat), math.degrees(lon), h


def _rot(lat0: float, lon0: float) -> np.ndarray:
    la, lo = math.radians(lat0), math.radians(lon0)
    return np.array([[-math.sin(lo), math.cos(lo), 0.0],
                     [-math.sin(la) * math.cos(lo), -math.sin(la) * math.sin(lo), math.cos(la)],
                     [math.cos(la) * math.cos(lo), math.cos(la) * math.sin(lo), math.sin(la)]])


class LocalFrame:
    """ENU frame anchored at (lat0, lon0, 0 m ellipsoidal)."""

    def __init__(self, lat0: float, lon0: float):
        self.lat0, self.lon0 = lat0, lon0
        self.origin = geodetic_to_ecef(lat0, lon0, 0.0)
        self.R = _rot(lat0, lon0)

    def to_enu(self, lat: float, lon: float, h: float = 0.0) -> np.ndarray:
        return self.R @ (geodetic_to_ecef(lat, lon, h) - self.origin)

    def to_geodetic(self, e: float, n: float, u: float = 0.0) -> tuple[float, float, float]:
        return ecef_to_geodetic(self.R.T @ np.array([e, n, u]) + self.origin)

    def latlon(self, e: float, n: float, u: float = 0.0) -> list[float]:
        lat, lon, _ = self.to_geodetic(e, n, u)
        return [lat, lon]


def bearing_from(e_from: np.ndarray, e_to: np.ndarray) -> float:
    """Azimuth in degrees clockwise from north (ENU)."""
    d = np.asarray(e_to) - np.asarray(e_from)
    return math.degrees(math.atan2(d[0], d[1])) % 360.0
