import hashlib
from pathlib import Path

import numpy as np
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import analyst, viewer
from app.core.audit import audit
from app.core.config import get_settings
from app.core.db import get_db
from app.core.timeutil import iso, utcnow
from app.models import AnalysisRun, NetworkSource, SignalCapture
from app.services.alerts import create_alert
from app.signal import spectrum as S
from app.signal import waveforms as WF

router = APIRouter(prefix="/api/spectrum", tags=["spectrum"])


def _capture_dir() -> Path:
    p = Path(get_settings().evidence_dir).parent / "captures"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _store(db, x: np.ndarray, label, fs, fc, bw, receiver, status, truth, source_id, gain=None, cal=None) -> SignalCapture:
    data = x.astype(np.complex64).tobytes()
    digest = hashlib.sha256(data).hexdigest()
    path = _capture_dir() / f"{digest[:16]}.cf32"
    if not path.exists():
        path.write_bytes(data)
    cap = SignalCapture(label=label, file_uri=str(path), hash_sha256=digest, sample_rate_hz=fs, center_frequency_hz=fc,
                        bandwidth_hz=bw, sample_format="cf32_le", num_samples=len(x), receiver=receiver,
                        gain_db=gain, calibration_date=cal, data_status=status, ground_truth=truth, source_id=source_id)
    db.add(cap)
    db.commit()
    db.refresh(cap)
    return cap


def _load(cap: SignalCapture) -> np.ndarray:
    data = Path(cap.file_uri).read_bytes()
    if hashlib.sha256(data).hexdigest() != cap.hash_sha256:
        raise HTTPException(409, "capture integrity check failed (hash mismatch)")
    return np.frombuffer(data, dtype=np.complex64)


def cap_dict(c: SignalCapture) -> dict:
    return {"id": c.id, "label": c.label, "sha256": c.hash_sha256, "sample_rate_hz": c.sample_rate_hz,
            "center_frequency_hz": c.center_frequency_hz, "bandwidth_hz": c.bandwidth_hz,
            "sample_format": c.sample_format, "num_samples": c.num_samples, "receiver": c.receiver,
            "gain_db": c.gain_db, "calibration_date": c.calibration_date, "acquired_at": iso(c.acquired_at),
            "data_status": c.data_status, "duration_s": c.num_samples / c.sample_rate_hz,
            "has_ground_truth": bool(c.ground_truth)}


@router.get("/presets")
def presets(_=Depends(viewer)):
    return WF.PRESETS


@router.get("/captures")
def captures(db: Session = Depends(get_db), _=Depends(viewer)):
    return [cap_dict(c) for c in db.query(SignalCapture).order_by(SignalCapture.id.desc()).all()]


class SynthIn(BaseModel):
    preset: str
    seed: int = Field(1, ge=0, le=2**31)


@router.post("/captures/synthetic")
def synth(body: SynthIn, db: Session = Depends(get_db), user=Depends(analyst)):
    if body.preset not in WF.PRESETS:
        raise HTTPException(422, "unknown preset")
    x, truth = WF.generate(WF.preset(body.preset, body.seed))
    src = db.query(NetworkSource).filter(NetworkSource.source_type == "synthetic").first()
    cap = _store(db, x, f"synthetic:{body.preset}#{body.seed}", truth["sample_rate_hz"], truth["center_frequency_hz"],
                 truth["sample_rate_hz"], "software generator (no receiver)", "SIMULATED", truth, src.id)
    audit(db, user.username, "create_capture", "signal_capture", cap.id, detail={"preset": body.preset})
    return cap_dict(cap)


@router.post("/captures/upload")
async def upload(file: UploadFile = File(...), sample_rate_hz: float = Form(..., gt=0, le=1e9),
                 center_frequency_hz: float = Form(..., ge=0, le=1e11), receiver: str = Form(..., max_length=128),
                 authorization_ref: str = Form(..., min_length=3, max_length=200),
                 gain_db: float | None = Form(None), calibration_date: str | None = Form(None),
                 db: Session = Depends(get_db), user=Depends(analyst)):
    """Upload an authorized, receive-only IQ recording (interleaved little-endian float32 I/Q)."""
    raw = await file.read()
    if len(raw) > get_settings().max_upload_mb * 2**20:
        raise HTTPException(413, "file too large")
    if len(raw) % 8 or len(raw) < 8 * 1024:
        raise HTTPException(422, "expected cf32 (8 bytes/sample) with at least 1024 samples")
    x = np.frombuffer(raw, dtype="<c8")
    if not np.all(np.isfinite(x)):
        raise HTTPException(422, "non-finite samples")
    src = db.query(NetworkSource).filter(NetworkSource.name == "Authorized lab recordings").first()
    cap = _store(db, x, file.filename or "upload.cf32", sample_rate_hz, center_frequency_hz, sample_rate_hz,
                 receiver, "VERIFIED_SOURCE" if calibration_date else "DERIVED", {}, src.id, gain_db, calibration_date)
    audit(db, user.username, "upload_capture", "signal_capture", cap.id, detail={"authorization_ref": authorization_ref,
                                                                                   "sha256": cap.hash_sha256})
    return cap_dict(cap)


def _decimate_line(f, y, max_points=2048):
    step = max(1, int(np.ceil(len(f) / max_points)))
    n = len(f) // step
    lin = 10 ** (np.asarray(y[: n * step]) / 10)
    return f[: n * step].reshape(n, step).mean(1), 10 * np.log10(lin.reshape(n, step).mean(1))


@router.get("/captures/{cap_id}/analyze")
def analyze(cap_id: int, nperseg: int = Query(4096, ge=256, le=65536), window: str = Query("hann", pattern="^(hann|hamming|blackmanharris|boxcar|flattop)$"),
            overlap: float = Query(0.5, ge=0.0, le=0.9), threshold_db: float = Query(10.0, ge=3, le=40),
            stft_nperseg: int = Query(256, ge=64, le=4096), persist_alerts: bool = False,
            db: Session = Depends(get_db), user=Depends(viewer)):
    cap = db.get(SignalCapture, cap_id)
    if not cap:
        raise HTTPException(404, "capture not found")
    x = _load(cap)
    t0 = utcnow()
    r = S.analyze(x, cap.sample_rate_hz, cap.center_frequency_hz, nperseg, window, overlap, threshold_db)
    psd = r["psd"]
    f, p = _decimate_line(psd.freqs_hz, psd.psd_db)
    sg = S.spectrogram(x, cap.sample_rate_hz, stft_nperseg)
    nd_lin = 10 ** (r["noise_floor"]["density_dbfs_per_hz"] / 10)
    chans = [(pk["offset_hz"], max(pk.get("occupied_bw_99_hz", pk["width_3db_hz"]), 5 * psd.df))
             for pk in r["peaks"] if pk["kind"] == "wideband"][:6]
    occ = S.occupancy(x, cap.sample_rate_hz, chans, nd_lin, 6.0, stft_nperseg) if chans else []
    # compare with ground truth when the capture is synthetic
    truth_cmp = None
    gt = cap.ground_truth or {}
    if gt:
        truth_cmp = {"noise_density_error_db": r["noise_floor"]["density_dbfs_per_hz"] - gt["noise_density_dbfs_per_hz"],
                     "tones": []}
        for t in gt.get("tones", []):
            cands = [pk for pk in r["peaks"] if pk["kind"].startswith("narrowband")]
            if cands:
                best = min(cands, key=lambda pk: abs(pk["offset_hz"] - t["freq_offset_hz"]))
                truth_cmp["tones"].append({"true_offset_hz": t["freq_offset_hz"], "est_offset_hz": best["offset_hz"],
                                           "freq_error_hz": best["offset_hz"] - t["freq_offset_hz"],
                                           "true_power_dbfs": t["power_dbfs"], "est_power_dbfs": best["power_dbfs"],
                                           "power_error_db": best["power_dbfs"] - t["power_dbfs"],
                                           "within_bin_tolerance": abs(best["offset_hz"] - t["freq_offset_hz"]) <= psd.df / 2})
        truth_cmp["occupancy"] = [{"true_duty": b["realized_duty_cycle"], "center": b["center_offset_hz"]} for b in gt.get("bands", [])]
    # baseline deviation against synthetic clean baseline (same parameters)
    base = np.stack([S.welch_psd(WF.generate(WF.preset("clean_lte_1p4", 1000 + s))[0], cap.sample_rate_hz, nperseg, overlap, window).psd_db
                     for s in range(6)]) if abs(cap.sample_rate_hz - 1.92e6) < 1 else None
    deviations = S.baseline_deviation(psd, base.mean(0), base.std(0)) if base is not None else []
    run = AnalysisRun(capture_id=cap.id, algorithm="welch+stft+orderstat_noise+emission_detect", version=S.ALGO_VERSION,
                      parameters_json=r["parameters"] | {"threshold_db": threshold_db, "stft_nperseg": stft_nperseg},
                      summary_json={"peaks": len(r["peaks"]), "noise_floor": r["noise_floor"]["density_dbfs_per_hz"],
                                    "deviations": len(deviations)},
                      started_at=t0, completed_at=utcnow(), created_by=user.username)
    db.add(run)
    db.commit()
    alerts = []
    if persist_alerts and deviations:
        a = create_alert(db, category="FREQUENCY_ANOMALY", severity="medium",
                         title=f"Spectral baseline deviation in capture #{cap.id}",
                         explanation=f"{len(deviations)} region(s) exceed the learned baseline (z>4, >6 dB). Unclassified "
                                     "observation — no transmitter attribution.",
                         detector="spectrum.baseline_deviation", detector_version=S.ALGO_VERSION,
                         recommended_action="Analyst review; compare with additional captures and receiver configuration.",
                         telemetry={"capture_id": cap.id, "regions": deviations, "analysis_run": run.id},
                         evidence_refs=[{"type": "signal_capture", "id": cap.id, "sha256": cap.hash_sha256}],
                         score=max(d["max_z"] for d in deviations), score_kind="ranking", data_status=cap.data_status)
        alerts.append(a.id)
    return {
        "capture": cap_dict(cap), "analysis_run_id": run.id, "parameters": r["parameters"],
        "psd": {"freqs_hz": f.tolist(), "psd_dbfs_per_hz": np.round(p, 3).tolist(),
                "abs_freqs_hz": (f + cap.center_frequency_hz).tolist()},
        "noise_floor": r["noise_floor"], "total_power_dbfs": r["total_power_dbfs"], "peaks": r["peaks"],
        "spectrogram": {"freqs_hz": sg["freqs_hz"].tolist(), "times_s": sg["times_s"].tolist(),
                        "psd_db": np.round(sg["psd_db"], 2).T.tolist(), "frame_duration_s": sg["frame_duration_s"],
                        "df_hz": sg["df_hz"]},
        "occupancy": [{k: v for k, v in o.items() if k != "busy_timeline"} | {"busy_timeline": o["busy_timeline"][:600]} for o in occ],
        "baseline_deviation": deviations, "ground_truth_comparison": truth_cmp, "alerts_created": alerts,
        "notes": ["Δf = Fs/N is the nominal bin spacing; zero padding is not used to claim resolution.",
                  "Amplitudes are in dBFS (uncalibrated) unless the capture carries a calibration reference.",
                  "A spectral feature is never, by itself, evidence of a malicious transmitter."],
    }
