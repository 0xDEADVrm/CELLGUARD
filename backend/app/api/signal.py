from datetime import datetime

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import viewer
from app.core.db import get_db
from app.core.timeutil import iso
from app.models import Cell, CellSite, Measurement
from app.signal import metrics

router = APIRouter(prefix="/api/signal", tags=["signal"])


@router.get("/metrics-info")
def metrics_info(_=Depends(viewer)):
    return metrics.METRIC_INFO


@router.get("/cells/{cell_id}/measurements")
def measurements(cell_id: int, metric: str = Query("RSRP", pattern="^(RSRP|RSRQ|RSSI|SINR|NOISE_FLOOR)$"),
                 start: datetime | None = None, end: datetime | None = None,
                 db: Session = Depends(get_db), _=Depends(viewer)):
    if not db.get(Cell, cell_id):
        raise HTTPException(404, "cell not found")
    q = db.query(Measurement).filter(Measurement.cell_id == cell_id, Measurement.metric == metric)
    if start:
        q = q.filter(Measurement.observed_at >= start)
    if end:
        q = q.filter(Measurement.observed_at <= end)
    rows = q.order_by(Measurement.observed_at).all()
    vals = np.array([r.value for r in rows if r.value is not None])
    summary = None
    if len(vals):
        med = float(np.median(vals))
        mad = float(np.median(np.abs(vals - med)) * 1.4826)
        summary = {"n": int(len(vals)), "missing": sum(r.value is None for r in rows), "mean": float(vals.mean()),
                   "median": med, "std": float(vals.std(ddof=1)) if len(vals) > 1 else None, "robust_sigma": mad,
                   "p05": float(np.percentile(vals, 5)), "p95": float(np.percentile(vals, 95)),
                   "min": float(vals.min()), "max": float(vals.max())}
    return {"cell_id": cell_id, "metric": metric, "unit": metrics.METRIC_INFO[metric]["unit"],
            "points": [{"t": iso(r.observed_at), "value": r.value, "missing_reason": r.missing_reason,
                        "uncertainty": r.uncertainty, "data_status": r.data_status, "method": r.method} for r in rows],
            "summary": summary, "info": metrics.METRIC_INFO[metric]}


@router.get("/cells/{cell_id}/compare")
def compare(cell_id: int, metric: str = "RSRP", baseline_days: int = 2, db: Session = Depends(get_db), _=Depends(viewer)):
    """Historical comparison: hour-of-day baseline (first N days) vs the remainder, as robust z-scores."""
    rows = (db.query(Measurement).filter(Measurement.cell_id == cell_id, Measurement.metric == metric,
                                         Measurement.value.isnot(None)).order_by(Measurement.observed_at).all())
    if not rows:
        raise HTTPException(404, "no measurements")
    t0 = rows[0].observed_at
    base = [r for r in rows if (r.observed_at - t0).days < baseline_days]
    rest = [r for r in rows if (r.observed_at - t0).days >= baseline_days]
    by_hour: dict[int, list[float]] = {}
    for r in base:
        by_hour.setdefault(r.observed_at.hour, []).append(r.value)
    stats = {h: (float(np.median(v)), max(float(np.median(np.abs(np.array(v) - np.median(v))) * 1.4826), 0.5))
             for h, v in by_hour.items()}
    out = []
    for r in rest:
        m, s = stats.get(r.observed_at.hour, (None, None))
        out.append({"t": iso(r.observed_at), "value": r.value, "baseline_median": m,
                    "robust_z": None if m is None else (r.value - m) / s})
    return {"metric": metric, "baseline_days": baseline_days, "method": "hour-of-day median ± 1.4826·MAD",
            "baseline_by_hour": {h: {"median": v[0], "robust_sigma": v[1]} for h, v in sorted(stats.items())},
            "comparison": out}


@router.get("/heatmap")
def heatmap(metric: str = "RSRP", db: Session = Depends(get_db), _=Depends(viewer)):
    """Median of each probe's measurements — plotted at the probe location (not the tower)."""
    out = []
    for c in db.query(Cell).filter(Cell.rat.in_(["4G", "5G"])).all():
        rows = db.query(Measurement).filter(Measurement.cell_id == c.id, Measurement.metric == metric,
                                            Measurement.value.isnot(None)).all()
        if rows:
            out.append({"cell_id": c.id, "band": c.band, "lat": rows[0].probe_lat, "lon": rows[0].probe_lon,
                        "median": float(np.median([r.value for r in rows])), "n": len(rows),
                        "data_status": rows[0].data_status})
    return {"metric": metric, "points": out}


class EstimateIn(BaseModel):
    serving_rsrp_dbm: float = Field(-90, ge=-156, le=-30)
    interferer_rsrp_dbm: list[float] = Field(default_factory=lambda: [-100.0, -105.0], max_length=10)
    n_rb: int = Field(50, ge=6, le=273)
    noise_figure_db: float = Field(7.0, ge=0, le=20)
    load: float = Field(0.6, ge=0.0, le=1.0)
    simulate_trials: int = Field(50, ge=1, le=500)


@router.post("/estimate")
def estimate(body: EstimateIn, _=Depends(viewer)):
    """Analytic RSRP/RSSI/RSRQ/SINR plus Monte-Carlo resource-grid estimator spread (uncertainty)."""
    ref = metrics.analytic_measurements(body.serving_rsrp_dbm, body.interferer_rsrp_dbm, body.n_rb,
                                        body.noise_figure_db, body.load)
    rng = np.random.default_rng(1)
    sims = [metrics.simulate_grid_measurement(body.serving_rsrp_dbm, body.interferer_rsrp_dbm, body.n_rb, 4,
                                              body.noise_figure_db, body.load, rng, fading=False)
            for _ in range(body.simulate_trials)]
    unc = {}
    for k in ("RSRP", "RSSI", "RSRQ", "SINR"):
        e = np.array([s[k] for s in sims]) - ref[k]
        unc[k] = {"estimator_bias_db": float(e.mean()), "estimator_std_db": float(e.std()),
                  "rmse_db": float(np.sqrt(np.mean(e**2)))}
    return {"analytic": ref, "estimator_uncertainty": unc, "data_status": "SIMULATED",
            "assumptions": "AWGN + 2 interferers on other v-shifts, 4 RS-bearing symbols, LS channel estimation"}


@router.get("/cells")
def measured_cells(db: Session = Depends(get_db), _=Depends(viewer)):
    ids = {r[0] for r in db.query(Measurement.cell_id).distinct().all()}
    out = []
    for c in db.query(Cell).filter(Cell.id.in_(ids)).all():
        s = db.get(CellSite, c.site_id)
        out.append({"id": c.id, "label": f"{s.site_label} · {c.rat} {c.band} · PCI {c.pci}", "rat": c.rat,
                    "band": c.band, "site_label": s.site_label})
    return sorted(out, key=lambda x: x["label"])
