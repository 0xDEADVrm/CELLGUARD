"""Polarization using Jones vectors (spec §4.4).

A polarization state is a normalized complex 2-vector [Ex, Ey] (x = horizontal,
y = vertical). The polarization loss factor (PLF) between an incident wave ê_w and a
receive antenna ê_a is |ê_w · ê_a*|² (Balanis, Antenna Theory, §2.12).
* Linear-to-linear with relative angle θ: PLF = cos²θ  (idealized).
* Circular to any linear: PLF = 0.5 (3 dB).
* RHCP to LHCP: PLF = 0 (ideal; real antennas have finite axial ratio / XPD).
A finite cross-polar discrimination (XPD, e.g. from multipath depolarization) is modelled
by mixing a fraction 1/(1+XPD_lin) of power into the orthogonal state, which bounds the
otherwise-infinite mismatch loss — the idealized model is shown alongside.
"""
from __future__ import annotations

import numpy as np


def linear(angle_deg: float) -> np.ndarray:
    a = np.deg2rad(angle_deg)
    return np.array([np.cos(a), np.sin(a)], dtype=complex)


def circular(hand: str = "RHCP") -> np.ndarray:
    # IEEE convention, wave travelling +z, time dependence e^{jωt}: RHCP = (x - j y)/√2
    s = -1j if hand.upper() == "RHCP" else 1j
    return np.array([1, s], dtype=complex) / np.sqrt(2)


def elliptical(tilt_deg: float, axial_ratio_db: float, hand: str = "RHCP") -> np.ndarray:
    ar = 10 ** (axial_ratio_db / 20)
    eps = np.arctan(1 / ar) * (-1 if hand.upper() == "RHCP" else 1)
    tau = np.deg2rad(tilt_deg)
    v = np.array([np.cos(tau) * np.cos(eps) - 1j * np.sin(tau) * np.sin(eps),
                  np.sin(tau) * np.cos(eps) + 1j * np.cos(tau) * np.sin(eps)])
    return v / np.linalg.norm(v)


def state(kind: str, angle_deg: float = 0.0, hand: str = "RHCP", axial_ratio_db: float = 3.0) -> np.ndarray:
    if kind == "linear":
        return linear(angle_deg)
    if kind == "circular":
        return circular(hand)
    if kind == "elliptical":
        return elliptical(angle_deg, axial_ratio_db, hand)
    raise ValueError(kind)


def plf(wave: np.ndarray, antenna: np.ndarray) -> float:
    wave = wave / np.linalg.norm(wave)
    antenna = antenna / np.linalg.norm(antenna)
    return float(np.abs(np.vdot(antenna, wave)) ** 2)


def plf_with_xpd(wave: np.ndarray, antenna: np.ndarray, xpd_db: float | None) -> float:
    ideal = plf(wave, antenna)
    if xpd_db is None:
        return ideal
    leak = 1 / (1 + 10 ** (xpd_db / 10))
    return float((1 - leak) * ideal + leak * (1 - ideal))


def trace(e: np.ndarray, n: int = 100) -> dict:
    """E-field tip trajectory over one period: Re{E e^{jωt}}."""
    wt = np.linspace(0, 2 * np.pi, n)
    ex = np.real(e[0] * np.exp(1j * wt))
    ey = np.real(e[1] * np.exp(1j * wt))
    return {"ex": ex.tolist(), "ey": ey.tolist()}


def sweep_linear(tx_angle_deg: float = 0.0, xpd_db: float | None = None, step: float = 1.0) -> dict:
    angles = np.arange(0, 180 + step, step)
    tx = linear(tx_angle_deg)
    ideal = [plf(tx, linear(a)) for a in angles]
    real = [plf_with_xpd(tx, linear(a), xpd_db) for a in angles] if xpd_db is not None else None
    with np.errstate(divide="ignore"):
        loss_db = (-10 * np.log10(np.maximum(ideal, 1e-12))).tolist()
    return {"rx_angle_deg": angles.tolist(), "plf_ideal": ideal, "plf_with_xpd": real,
            "loss_db_ideal": loss_db}
