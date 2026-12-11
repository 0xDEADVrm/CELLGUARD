import numpy as np
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import viewer
from app.core.db import get_db
from app.models import Cell
from app.rf import fading
from app.rf import polarization as pol
from app.rf.link import coverage_grid, link_budget
from app.rf.propagation import MODELS, path_loss

router = APIRouter(prefix="/api/rf", tags=["rf"])
MODEL_PATTERN = "^(fspl|log_distance|two_ray|okumura_hata|cost231_hata|uma_38901)$"


@router.get("/models")
def models(_=Depends(viewer)):
    return MODELS


class PolState(BaseModel):
    kind: str = Field("linear", pattern="^(linear|circular|elliptical)$")
    angle_deg: float = Field(90.0, ge=-360, le=360)
    hand: str = Field("RHCP", pattern="^(RHCP|LHCP)$")
    axial_ratio_db: float = Field(3.0, ge=0, le=40)


class Interferer(BaseModel):
    d_km: float = Field(gt=0, le=100)
    tx_power_dbm: float = Field(ge=-30, le=80)


class LinkIn(BaseModel):
    tx_power_dbm: float = Field(43.0, ge=-30, le=80)
    tx_gain_dbi: float = Field(17.0, ge=-20, le=40)
    rx_gain_dbi: float = Field(0.0, ge=-20, le=40)
    d_km: float = Field(1.0, gt=0.001, le=100)
    f_mhz: float = Field(1842.5, ge=30, le=100000)
    model: str = Field("cost231_hata", pattern=MODEL_PATTERN)
    h_bs_m: float = Field(30.0, ge=1, le=300)
    h_ms_m: float = Field(1.5, ge=0.5, le=30)
    exponent: float = Field(3.5, ge=1.5, le=6)
    environment: str = Field("urban_small", pattern="^(urban_small|urban_large|suburban|rural|metropolitan)$")
    los: bool = False
    cable_loss_db: float = Field(2.0, ge=0, le=30)
    bandwidth_hz: float = Field(10e6, gt=1e3, le=1e9)
    noise_figure_db: float = Field(7.0, ge=0, le=20)
    tx_pol: PolState = PolState()
    rx_pol: PolState = PolState()
    xpd_db: float | None = Field(None, ge=0, le=40)
    interferers: list[Interferer] = Field(default_factory=list, max_length=10)
    fading_margin_db: float = Field(0.0, ge=0, le=40)


@router.post("/link-budget")
def link(body: LinkIn, _=Depends(viewer)):
    r = link_budget(body.tx_power_dbm, body.tx_gain_dbi, body.rx_gain_dbi, body.d_km, body.f_mhz, body.model, body.h_bs_m,
                    body.h_ms_m, body.exponent, body.environment, body.los, body.cable_loss_db, body.bandwidth_hz,
                    body.noise_figure_db, body.tx_pol.model_dump(), body.rx_pol.model_dump(), body.xpd_db,
                    [i.model_dump() for i in body.interferers], body.fading_margin_db)
    r["model_info"] = MODELS[body.model]
    return r


class CurveIn(BaseModel):
    f_mhz: float = Field(1842.5, ge=30, le=100000)
    h_bs_m: float = Field(30.0, ge=1, le=300)
    h_ms_m: float = Field(1.5, ge=0.5, le=30)
    d_min_km: float = Field(0.05, gt=0)
    d_max_km: float = Field(10.0, le=100)
    models: list[str] = Field(default_factory=lambda: ["fspl", "two_ray", "cost231_hata", "uma_38901", "log_distance"])
    exponent: float = 3.5


@router.post("/path-loss-curve")
def curve(body: CurveIn, _=Depends(viewer)):
    if body.d_min_km >= body.d_max_km:
        raise HTTPException(422, "d_min must be < d_max")
    d = np.logspace(np.log10(body.d_min_km), np.log10(body.d_max_km), 200)
    out = {"d_km": d.tolist(), "curves": {}, "warnings": {}}
    for m in body.models:
        if m not in MODELS:
            continue
        pl, w = path_loss(m, d, body.f_mhz, body.h_bs_m, body.h_ms_m, body.exponent)
        out["curves"][m] = np.round(np.asarray(pl), 3).tolist()
        out["warnings"][m] = w
    return out


class PolIn(BaseModel):
    tx: PolState = PolState(kind="linear", angle_deg=0)
    rx: PolState = PolState(kind="linear", angle_deg=30)
    xpd_db: float | None = Field(None, ge=0, le=40)


@router.post("/polarization")
def polarization(body: PolIn, _=Depends(viewer)):
    tx, rx = pol.state(**body.tx.model_dump()), pol.state(**body.rx.model_dump())
    ideal = pol.plf(tx, rx)
    real = pol.plf_with_xpd(tx, rx, body.xpd_db)
    return {"plf_ideal": ideal, "loss_db_ideal": float(-10 * np.log10(max(ideal, 1e-12))),
            "plf_with_xpd": real, "loss_db_with_xpd": float(-10 * np.log10(max(real, 1e-12))),
            "tx_trace": pol.trace(tx), "rx_trace": pol.trace(rx),
            "tx_jones": [[float(z.real), float(z.imag)] for z in tx], "rx_jones": [[float(z.real), float(z.imag)] for z in rx],
            "sweep": pol.sweep_linear(body.tx.angle_deg if body.tx.kind == "linear" else 0.0, body.xpd_db, 2.0),
            "formula": "PLF = |ê_wave · ê_antenna*|²; linear-linear: cos²θ",
            "assumptions": "Idealized plane wave and antennas; XPD models depolarization by mixing power into the orthogonal state.",
            "data_status": "SIMULATED"}


class FadingIn(BaseModel):
    profile: str = Field("itu_ped_a", pattern="^(itu_ped_a|itu_veh_a|flat)$")
    bandwidth_hz: float = Field(10e6, gt=1e4, le=4e8)
    speed_kmh: float = Field(30.0, ge=0, le=500)
    f_mhz: float = Field(1842.5, ge=30, le=100000)
    k_factor_db: float | None = Field(None, ge=-10, le=30)
    seed: int = 1
    two_path_delay_us: float = Field(1.0, ge=0, le=50)
    two_path_gain_db: float = Field(-3.0, ge=-40, le=0)
    two_path_phase_deg: float = Field(180.0, ge=-360, le=360)


@router.post("/multipath")
def multipath(body: FadingIn, _=Depends(viewer)):
    rng = np.random.default_rng(body.seed)
    p = fading.PROFILES[body.profile]
    fr = fading.tdl_frequency_response(p["delays_ns"], p["powers_db"], body.bandwidth_hz, 512, body.k_factor_db, rng)
    fd = fading.doppler_hz(body.speed_kmh, body.f_mhz)
    fs = max(20 * fd, 200.0)
    h = fading.sum_of_sinusoids(int(fs * 2), fs, fd, body.k_factor_db, 64, rng)
    env = 20 * np.log10(np.abs(h) + 1e-9)
    # two-path wideband notch illustration
    f = np.linspace(-body.bandwidth_hz / 2, body.bandwidth_hz / 2, 512)
    g = 10 ** (body.two_path_gain_db / 20) * np.exp(1j * np.deg2rad(body.two_path_phase_deg))
    two = 20 * np.log10(np.abs(1 + g * np.exp(-2j * np.pi * f * body.two_path_delay_us * 1e-6)) + 1e-9)
    return {"frequency_response": fr, "doppler_hz": fd, "time_s": (np.arange(len(h)) / fs).tolist()[:4000],
            "envelope_db": np.round(env, 2).tolist()[:4000],
            "level_crossing_note": "Envelope from Clarke/Jakes sum-of-sinusoids (64 paths)",
            "envelope_stats": {"p01_db": float(np.percentile(env, 1)), "p50_db": float(np.median(env)),
                               "fade_margin_99pct_db": float(np.median(env) - np.percentile(env, 1))},
            "two_path": {"freq_hz": f.tolist(), "gain_db": np.round(two, 3).tolist(),
                         "notch_spacing_hz": (1 / (body.two_path_delay_us * 1e-6)) if body.two_path_delay_us > 0 else None},
            "data_status": "SIMULATED"}


@router.get("/coverage/{cell_id}")
def coverage(cell_id: int, model: str = "cost231_hata", radius_km: float = 3.0, n: int = 41,
             db: Session = Depends(get_db), _=Depends(viewer)):
    c = db.get(Cell, cell_id)
    if not c or c.dl_freq_mhz is None:
        raise HTTPException(404, "cell not found / no frequency")
    n = int(min(max(n, 11), 81))
    nrb = {1.4: 6, 3: 15, 5: 25, 10: 50, 15: 75, 20: 100, 100: 273}.get(c.bandwidth_mhz or 10, 50)
    return coverage_grid(c.site.latitude, c.site.longitude, c.azimuth_deg or 0, c.tx_power_dbm or 43, c.dl_freq_mhz,
                         model, c.site.height_m, min(radius_km, 10), n, re_count=12 * nrb) | {"cell_id": c.id}
