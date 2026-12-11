"""Emitter position estimation from TDOA, RSS and AoA measurements (2-D, known emitter height).

Model (ENU metres, sensors at known 3-D positions s_i):
  TDOA   c·τ_i  = ‖p − s_i‖ − ‖p − s_ref‖ + ε,  ε ~ N(0, c²Q)  (Q has the common-reference
                                                               correlation σ_ref² off-diagonal)
  RSS    P_i    = P0 − 10·n·log10(‖p − s_i‖ / 1 m) + η,  η ~ N(0, σ_sh²),  P0 unknown (nuisance)
  AoA    θ_i    = atan2(p_E − s_iE, p_N − s_iN) + ν,  ν ~ N(0, σ_θ²)
with p = (x, y, h_e − (x² + y²)/(2R)) — emitter at assumed height h_e above the ellipsoid, Earth
curvature included so that 3-D ranges are exact to centimetres.

Estimator
  1. Initial points: closed-form spherical-intersection TDOA solution (Smith & Abel 1987; for three
     sensors this is the exact two-hyperbola intersection, up to two roots), linear least-squares
     AoA triangulation, RSS-weighted centroid, and the best cells of a coarse grid search
     (P0 profiled out analytically).
  2. Maximum-likelihood refinement: Levenberg–Marquardt on the whitened residuals from every start.
  3. Uncertainty: covariance (JᵀJ)⁻¹ at the solution → 95 % confidence ellipse (χ²₂ = 5.991),
     DRMS and CEP50. Consistency: χ² test of the residuals with m − p degrees of freedom.
  4. Ambiguity: a second local minimum with comparable cost (Δχ² < 4) that is well separated is
     reported as an alternative candidate rather than hidden.
The result is an *estimate with uncertainty*. It locates a transmitter, not a person, and never
on its own establishes who operated it.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy import stats

from app.localization.geo import bearing_from

C = 299_792_458.0
R_EARTH = 6_371_000.0
CHI2_95_2D = 5.991464547107979
ALGO_VERSION = "1.0.0"


@dataclass
class Measurements:
    sensors: np.ndarray                      # (M, 3) ENU
    emitter_height_m: float = 1.5
    tdoa_ref: int | None = None              # index of reference sensor
    tdoa_idx: list[int] = field(default_factory=list)
    tdoa_s: np.ndarray | None = None         # (K,) seconds, sensor idx[k] minus ref
    tdoa_cov_s2: np.ndarray | None = None    # (K, K)
    rss_idx: list[int] = field(default_factory=list)
    rss_dbm: np.ndarray | None = None
    rss_sigma_db: np.ndarray | None = None
    path_loss_exponent: float = 3.5
    aoa_idx: list[int] = field(default_factory=list)
    aoa_deg: np.ndarray | None = None
    aoa_sigma_deg: np.ndarray | None = None

    @property
    def has_rss(self) -> bool:
        return self.rss_dbm is not None and len(self.rss_idx) > 0

    @property
    def n_obs(self) -> int:
        return len(self.tdoa_idx) + len(self.rss_idx) + len(self.aoa_idx)


def tdoa_covariance(sigma_pair_s: np.ndarray, sigma_sync_s: np.ndarray, idx: list[int], ref: int) -> np.ndarray:
    """Cov of (τ_i − τ_ref): estimation + both clocks; the reference clock error is shared."""
    k = len(idx)
    q = np.full((k, k), sigma_sync_s[ref] ** 2)
    for a, i in enumerate(idx):
        q[a, a] = sigma_pair_s[a] ** 2 + sigma_sync_s[i] ** 2 + sigma_sync_s[ref] ** 2
    return q


def _pos3(m: Measurements, xy: np.ndarray) -> np.ndarray:
    x, y = xy
    return np.array([x, y, m.emitter_height_m - (x * x + y * y) / (2 * R_EARTH)])


def _ranges(m: Measurements, xy: np.ndarray) -> np.ndarray:
    return np.linalg.norm(m.sensors - _pos3(m, xy), axis=1)


class _Model:
    def __init__(self, m: Measurements):
        self.m = m
        self.np = 3 if m.has_rss else 2
        if m.tdoa_s is not None and len(m.tdoa_idx):
            qm = (C ** 2) * m.tdoa_cov_s2
            self.Lt_inv = np.linalg.inv(np.linalg.cholesky(qm))
        self.aoa_sig = np.radians(m.aoa_sigma_deg) if m.aoa_deg is not None else None

    def residuals(self, th: np.ndarray) -> np.ndarray:
        m = self.m
        d = np.maximum(_ranges(m, th[:2]), 1.0)
        out = []
        if m.tdoa_s is not None and len(m.tdoa_idx):
            pred = d[m.tdoa_idx] - d[m.tdoa_ref]
            out.append(self.Lt_inv @ (C * m.tdoa_s - pred))
        if m.has_rss:
            pred = th[2] - 10 * m.path_loss_exponent * np.log10(d[m.rss_idx])
            out.append((m.rss_dbm - pred) / m.rss_sigma_db)
        if m.aoa_deg is not None and len(m.aoa_idx):
            p = _pos3(m, th[:2])
            pred = np.array([math.radians(bearing_from(m.sensors[i], p)) for i in m.aoa_idx])
            diff = (np.radians(m.aoa_deg) - pred + np.pi) % (2 * np.pi) - np.pi
            out.append(diff / self.aoa_sig)
        return np.concatenate(out) if out else np.zeros(0)

    def jac(self, th: np.ndarray) -> np.ndarray:
        steps = np.array([0.05, 0.05, 0.01])[: len(th)]
        cols = []
        for j in range(len(th)):
            e = np.zeros(len(th))
            e[j] = steps[j]
            cols.append((self.residuals(th + e) - self.residuals(th - e)) / (2 * steps[j]))
        return np.column_stack(cols)

    def profiled_p0(self, xy: np.ndarray) -> float:
        m = self.m
        d = np.maximum(_ranges(m, xy), 1.0)[m.rss_idx]
        w = 1 / m.rss_sigma_db ** 2
        return float(np.sum(w * (m.rss_dbm + 10 * m.path_loss_exponent * np.log10(d))) / np.sum(w))

    def theta(self, xy: np.ndarray) -> np.ndarray:
        return np.array([*xy, self.profiled_p0(xy)]) if self.m.has_rss else np.asarray(xy, float)

    def cost(self, th: np.ndarray) -> float:
        r = self.residuals(th)
        return float(r @ r)


def _lm(model: _Model, th0: np.ndarray, iters: int = 100) -> tuple[np.ndarray, float]:
    th, lam = th0.astype(float).copy(), 1e-3
    cost = model.cost(th)
    for _ in range(iters):
        r, J = model.residuals(th), model.jac(th)
        A, g = J.T @ J, J.T @ r
        improved = False
        for _ in range(12):
            try:
                step = np.linalg.solve(A + lam * np.diag(np.diag(A) + 1e-9), -g)
            except np.linalg.LinAlgError:
                lam *= 10
                continue
            cand = th + step
            c2 = model.cost(cand)
            if c2 < cost:
                th, cost, lam, improved = cand, c2, max(lam / 3, 1e-9), True
                break
            lam *= 4
        if not improved or np.linalg.norm(step[:2]) < 1e-4:
            break
    return th, cost


def closed_form_tdoa(m: Measurements) -> list[np.ndarray]:
    """Spherical-intersection solution on horizontal coordinates (initialisation only)."""
    if m.tdoa_s is None or len(m.tdoa_idx) < 2:
        return []
    s = m.sensors[:, :2]
    s1 = s[m.tdoa_ref]
    rows, u, v = [], [], []
    for k, i in enumerate(m.tdoa_idx):
        ri1 = C * m.tdoa_s[k]
        rows.append(s[i] - s1)
        u.append(0.5 * (s[i] @ s[i] - s1 @ s1 - ri1 ** 2))
        v.append(ri1)
    A, u, v = np.array(rows), np.array(u), np.array(v)
    P = np.linalg.pinv(A)
    p, q = P @ u, -(P @ v)
    a = q @ q - 1
    b = 2 * q @ (p - s1)
    c = (p - s1) @ (p - s1)
    roots = np.roots([a, b, c]) if abs(a) > 1e-12 else np.array([-c / b])
    out = []
    for r1 in roots:
        if abs(np.imag(r1)) < 1e-6 and np.real(r1) >= 0:
            x = p + q * np.real(r1)
            ri = np.array([C * t for t in m.tdoa_s]) + np.real(r1)
            if np.all(ri >= -1.0):
                out.append(x)
    return out


def aoa_triangulation(m: Measurements) -> list[np.ndarray]:
    if m.aoa_deg is None or len(m.aoa_idx) < 2:
        return []
    A, b = [], []
    for i, brg in zip(m.aoa_idx, m.aoa_deg, strict=True):
        t = math.radians(brg)
        nvec = np.array([math.cos(t), -math.sin(t)])
        A.append(nvec)
        b.append(nvec @ m.sensors[i, :2])
    sol, *_ = np.linalg.lstsq(np.array(A), np.array(b), rcond=None)
    return [sol]


def rss_centroid(m: Measurements) -> list[np.ndarray]:
    if not m.has_rss:
        return []
    w = 10 ** (m.rss_dbm / (10 * m.path_loss_exponent))
    return [np.sum(m.sensors[m.rss_idx, :2] * w[:, None], axis=0) / w.sum()]


def _ellipse(cov: np.ndarray, conf_chi2: float = CHI2_95_2D) -> dict:
    vals, vecs = np.linalg.eigh(cov)
    vals = np.maximum(vals, 0)
    a, b = math.sqrt(conf_chi2 * vals[1]), math.sqrt(conf_chi2 * vals[0])
    major = vecs[:, 1]
    orient = math.degrees(math.atan2(major[0], major[1])) % 180.0  # azimuth of major axis
    sx, sy = math.sqrt(max(cov[0, 0], 0)), math.sqrt(max(cov[1, 1], 0))
    return {"semi_major_m": a, "semi_minor_m": b, "major_axis_azimuth_deg": orient,
            "drms_m": math.sqrt(max(np.trace(cov), 0)), "cep50_m": 0.589 * (sx + sy),
            "sigma_east_m": sx, "sigma_north_m": sy, "confidence": 0.95}


def ellipse_points(center: np.ndarray, cov: np.ndarray, n: int = 72, conf_chi2: float = CHI2_95_2D) -> np.ndarray:
    vals, vecs = np.linalg.eigh(cov)
    t = np.linspace(0, 2 * np.pi, n)
    circ = np.stack([np.cos(t), np.sin(t)])
    return (center[:, None] + vecs @ (np.sqrt(np.maximum(vals, 0) * conf_chi2)[:, None] * circ)).T


def covariance_at(m: Measurements, xy: np.ndarray) -> np.ndarray:
    model = _Model(m)
    J = model.jac(model.theta(np.asarray(xy, float)))
    return np.linalg.pinv(J.T @ J)[:2, :2]


def crlb_drms(m: Measurements, true_xy: np.ndarray) -> float:
    """√trace of the Cramér–Rao bound on (x, y) at the true position (Fisher information JᵀJ)."""
    return float(math.sqrt(max(np.trace(covariance_at(m, true_xy)), 0)))


def solve(m: Measurements, grid_n: int = 61, margin_m: float = 2500.0) -> dict:
    if m.n_obs < 2:
        raise ValueError("need at least two measurements")
    model = _Model(m)
    p = model.np
    if m.n_obs < p:
        raise ValueError(f"under-determined: {m.n_obs} measurements for {p} unknowns")
    starts = [("closed_form_tdoa", x) for x in closed_form_tdoa(m)]
    starts += [("aoa_triangulation", x) for x in aoa_triangulation(m)]
    starts += [("rss_centroid", x) for x in rss_centroid(m)]
    lo = m.sensors[:, :2].min(axis=0) - margin_m
    hi = m.sensors[:, :2].max(axis=0) + margin_m
    gx, gy = np.linspace(lo[0], hi[0], grid_n), np.linspace(lo[1], hi[1], grid_n)
    grid = np.array([[model.cost(model.theta(np.array([x, y]))) for x in gx] for y in gy])
    flat = np.argsort(grid, axis=None)
    picked: list[np.ndarray] = []
    for f in flat[:200]:
        iy, ix = np.unravel_index(f, grid.shape)
        cand = np.array([gx[ix], gy[iy]])
        if all(np.linalg.norm(cand - q) > 0.15 * (hi - lo).max() for q in picked):
            picked.append(cand)
        if len(picked) >= 5:
            break
    starts += [("grid", x) for x in picked]
    sols = []
    for name, x0 in starts:
        th, cst = _lm(model, model.theta(np.asarray(x0, float)))
        if np.all(np.isfinite(th)):
            sols.append((cst, th, name))
    # confine to a plausible region (sensor hull + 4× margin): far-field TDOA asymptotes can fit
    # exactly at absurd distances, which is a geometric artefact, not a location.
    lim_lo, lim_hi = lo - 3 * margin_m, hi + 3 * margin_m
    inside_region = [s_ for s_ in sols if np.all(s_[1][:2] >= lim_lo) and np.all(s_[1][:2] <= lim_hi)]
    region_note = None
    if inside_region:
        sols = inside_region
    else:
        region_note = "No solution inside the plausible region around the sensors; estimate unreliable."
    sols.sort(key=lambda s: s[0])
    uniq: list[tuple[float, np.ndarray, str]] = []
    for s in sols:
        if all(np.linalg.norm(s[1][:2] - u[1][:2]) > 1.0 for u in uniq):
            uniq.append(s)
    def _cov(th):
        jj = model.jac(th)
        return np.linalg.pinv(jj.T @ jj)[:2, :2]

    # equally good fits (Δχ² < 1e-6, e.g. the two exact roots of 3-sensor TDOA): prefer the one with the
    # smaller uncertainty; the other is always reported as an alternative below.
    ties = [u for u in uniq if u[0] - uniq[0][0] < 1e-6]
    if len(ties) > 1:
        ties.sort(key=lambda u: np.trace(_cov(u[1])))
        uniq = [ties[0]] + [u for u in uniq if u is not ties[0]]
    best_cost, best, how = uniq[0]
    cov = _cov(best)
    ell = _ellipse(cov)
    dof = m.n_obs - p
    pval = float(stats.chi2.sf(best_cost, dof)) if dof > 0 else None
    alternatives = []
    for cst, th, _name in uniq[1:]:
        sep = float(np.linalg.norm(th[:2] - best[:2]))
        if cst - best_cost >= 4.0:
            continue
        c2 = _cov(th)
        e2 = _ellipse(c2)
        if sep > max(25.0, min(ell["semi_major_m"], e2["semi_major_m"])):
            alternatives.append({"xy": th[:2].tolist(), "chi2": cst, "separation_m": sep, "ellipse": e2,
                                 "cov": c2.tolist()})
    quality = "good"
    notes = []
    if alternatives:
        quality = "ambiguous"
        notes.append("Two or more positions explain the measurements about equally well (typical for 3-sensor "
                     "TDOA without AoA/RSS); add a sensor or a bearing to resolve.")
    if pval is not None and pval < 0.01:
        quality = "inconsistent" if quality == "good" else quality
        notes.append(f"Residuals fail the χ² test (p = {pval:.3g}): possible NLOS/multipath bias, clock error or "
                     "wrong propagation assumptions. Treat the ellipse as optimistic.")
    if ell["semi_major_m"] > 2000:
        quality = "weak" if quality == "good" else quality
        notes.append("Poor geometry or weak measurements: 95 % ellipse exceeds 2 km.")
    if region_note:
        quality = "weak"
        notes.append(region_note)
    if dof == 0:
        notes.append("Exactly determined (0 degrees of freedom): no residual consistency check is possible.")
    return {"xy": best[:2].tolist(), "p0_dbm_at_1m": float(best[2]) if p == 3 else None, "chi2": best_cost, "dof": dof,
            "p_value": pval, "cov": cov.tolist(), "ellipse": ell, "alternatives": alternatives, "quality": quality,
            "notes": notes, "converged_from": how, "starts_tried": len(starts), "algo_version": ALGO_VERSION}


def hyperbola_branch(s_i: np.ndarray, s_ref: np.ndarray, range_diff_m: float, extent_m: float = 4000.0,
                     n: int = 80) -> np.ndarray | None:
    """Points where ‖p − s_i‖ − ‖p − s_ref‖ = range_diff (horizontal plane), for display."""
    s_i, s_ref = np.asarray(s_i[:2], float), np.asarray(s_ref[:2], float)
    cf = np.linalg.norm(s_i - s_ref) / 2
    a = abs(range_diff_m) / 2
    if cf == 0 or a >= cf:
        return None
    b = math.sqrt(cf ** 2 - a ** 2)
    u = (s_i - s_ref) / (2 * cf)
    v = np.array([-u[1], u[0]])
    mid = (s_i + s_ref) / 2
    tmax = math.asinh(extent_m / max(b, 1.0))
    t = np.linspace(-tmax, tmax, n)
    X = (a if range_diff_m < 0 else -a) * np.cosh(t)
    Y = b * np.sinh(t)
    return mid[None, :] + X[:, None] * u[None, :] + Y[:, None] * v[None, :]
