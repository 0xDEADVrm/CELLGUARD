"""Seed the database with the synthetic digital twin, measurements, captures, a trained +
evaluated model, validation results, lab runs and a demo case.

    python -m app.seed            # idempotent: skips if data exist
    python -m app.seed --reset    # drop & recreate everything (dev only)
    python -m app.seed --minimal  # users + network only (fast, used by tests)
"""
from __future__ import annotations

import argparse
import shutil
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from app.core.audit import audit
from app.core.config import get_settings
from app.core.db import Base, SessionLocal, engine, init_db
from app.core.security import hash_password
from app.core.timeutil import utcnow
from app.ingestion import synthetic as SY
from app.models import Cell, CellSite, Measurement, NetworkSource, SystemSetting, User

METHOD = "synthetic probe: COST-231/38.901 median loss + AR(1) shadowing (σ=3 dB) + analytic RSRQ/SINR (TS 36.214 defs)"


def seed_users(db):
    s = get_settings()
    for name, role, pw in (("admin", "admin", s.admin_password), ("analyst", "analyst", s.demo_password),
                           ("investigator", "investigator", s.demo_password), ("viewer", "viewer", s.demo_password)):
        if not db.query(User).filter(User.username == name).first():
            db.add(User(username=name, role=role, password_hash=hash_password(pw)))
    db.commit()


def seed_network(db, seed: int, hours: int = 72, step_min: int = 30, measurements: bool = True):
    if db.query(CellSite).count():
        return
    syn = NetworkSource(name="CELLGUARD synthetic digital twin", source_type="synthetic", provider="CELLGUARD generator",
                        license_or_authority_ref="Generated data — no external licence required", trust_level="high",
                        notes=f"Deterministic seed {seed}; test PLMN 001-01; locations are fictitious")
    lab = NetworkSource(name="Authorized lab recordings", source_type="lab", provider="Institution lab (uploads)",
                        license_or_authority_ref="Uploader must cite written authorization per upload",
                        trust_level="medium", notes="Receive-only IQ recordings uploaded by analysts")
    db.add_all([syn, lab])
    db.flush()
    sites = SY.build_network(seed)
    rng = np.random.default_rng(seed + 99)
    start = (utcnow() - timedelta(hours=hours)).replace(minute=0, second=0, microsecond=0)
    anomaly_cells = {3: {"kind": "noise_rise", "start": 110, "length": 10, "magnitude_db": 25.0},
                     17: {"kind": "rsrp_drop", "start": 120, "length": 8, "magnitude_db": 22.0}}
    rows = []
    lte_idx = 0
    for s in sites:
        site = CellSite(site_label=s.label, latitude=s.lat, longitude=s.lon, coord_precision_m=s.precision_m,
                        height_m=s.height_m, source_id=syn.id, observed_at=start, data_status=s.status)
        db.add(site)
        db.flush()
        for c in s.cells:
            cell = Cell(site_id=site.id, **{k: c[k] for k in ("rat", "mcc", "mnc", "lac_tac", "cell_identity", "node_id",
                                                               "local_cell_id", "pci", "band", "arfcn", "dl_freq_mhz",
                                                               "bandwidth_mhz", "azimuth_deg", "tx_power_dbm",
                                                               "data_status")}, last_updated=start)
            db.add(cell)
            db.flush()
            if measurements and c["rat"] in ("4G", "5G"):
                an = anomaly_cells.get(lte_idx)
                lte_idx += 1
                for smp in SY.measurement_series(c, s, start, hours, step_min, rng, an):
                    for metric, unit, unc in (("RSRP", "dBm", 1.0), ("RSRQ", "dB", 0.5), ("SINR", "dB", 1.0),
                                              ("RSSI", "dBm", 1.0), ("NOISE_FLOOR", "dBm", 0.5)):
                        miss = smp.get("missing")
                        rows.append(dict(cell_id=cell.id, metric=metric, value=None if miss else round(smp[metric], 2),
                                         missing_reason=miss, unit=unit, observed_at=smp["ts"], method=METHOD,
                                         calibration_ref=None, uncertainty=unc, data_status="SIMULATED",
                                         source_id=syn.id, probe_lat=smp["probe_lat"], probe_lon=smp["probe_lon"]))
    if rows:
        db.bulk_insert_mappings(Measurement, rows)
    db.commit()


def seed_demo(db):
    from app.api.spectrum import _store
    from app.detection.evaluation import run_evaluation
    from app.forensics import evidence as EV
    from app.lab import scenarios
    from app.models import Alert, CaseRecord, LabScenarioRun
    from app.services import model_store, validation
    from app.services.alerts import create_alert
    from app.signal import waveforms as WF

    syn = db.query(NetworkSource).filter(NetworkSource.source_type == "synthetic").first()
    for i, p in enumerate(WF.PRESETS):
        x, truth = WF.generate(WF.preset(p, 100 + i))
        _store(db, x, f"synthetic:{p}#{100 + i}", truth["sample_rate_hz"], truth["center_frequency_hz"],
               truth["sample_rate_hz"], "software generator (no receiver)", "SIMULATED", truth, syn.id)
    print("  training + evaluating anomaly models (held-out protocol)…")
    ev = run_evaluation(seed=get_settings().synthetic_seed)
    model_store.save(db, ev)
    print("  running scientific validation suite…")
    val = validation.run_all(fast=False)
    val["run_at"] = utcnow().isoformat()
    db.add(SystemSetting(key="last_validation", value=val, updated_by="seed"))
    db.add(SystemSetting(key="installation", value={"mode": "demo", "demo_data": True}, updated_by="seed"))
    db.add(SystemSetting(key="retention_policy", value={"alerts_days": 365, "measurements_days": 180, "audit_days": 2555,
                                                        "evidence": "retain until case closed + legal hold review"},
                         updated_by="seed"))
    db.commit()
    print("  running lab scenarios…")
    for key in scenarios.CATALOG:
        r = scenarios.run(key)
        rec = LabScenarioRun(scenario_key=key, scenario_version=r["version"], completed_at=utcnow(),
                             expected_detection=r["expected_detection"], observed_detection=r["observed_detection"],
                             passed=r["passed"], timeline=r["timeline"], detection_latency_ms=r["detection_latency_ms"],
                             safety_scope=r["safety_scope"], run_by="seed")
        db.add(rec)
        db.flush()
        for a in r["alerts"]:
            create_alert(db, category=a["category"], severity=a["severity"], title=a["title"], explanation=a["explanation"],
                         detector=f"lab:{key}", detector_version=r["version"], recommended_action=a["recommended_action"],
                         telemetry=a["telemetry"] | {"lab_run_id": rec.id}, confidence=a["confidence"],
                         evidence_refs=[{"type": "lab_scenario_run", "id": rec.id}], commit=False)
    db.commit()
    # demo forensic case
    c = CaseRecord(case_number=f"CG-{utcnow():%Y}-0001", title="Demo: rogue-cell indicators in synthetic drive test",
                   purpose="Demonstrate evidence handling for a synthetic lab alert", authorization_ref="LAB-AUTH-DEMO-001",
                   scope="Synthetic telemetry and lab outputs only", investigator_role="investigator", created_by="investigator")
    db.add(c)
    db.flush()
    alert = db.query(Alert).filter(Alert.detector == "lab:rogue_cell_indicators").first()
    if alert:
        import json
        data = json.dumps({"alert_id": alert.id, "title": alert.title, "telemetry": alert.telemetry}, sort_keys=True,
                          indent=2, default=str).encode()
        EV.acquire(db, c, data, f"alert-{alert.id}.json", f"Snapshot of alert #{alert.id}", "CELLGUARD alert store",
                   "Application export", "investigator", "Synthetic data", "SIMULATED")
        alert.case_id = c.id
    db.commit()
    audit(db, "seed", "seed_demo", "system", detail={"case": c.case_number})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--minimal", action="store_true")
    a = ap.parse_args()
    s = get_settings()
    if a.reset:
        if s.env == "prod":
            raise SystemExit("refusing to reset in prod")
        Base.metadata.drop_all(engine)
        data = Path(s.evidence_dir).parent
        for sub in ("evidence", "captures", "models", "reports"):
            p = data / sub
            if p.exists():
                for f in p.rglob("*"):
                    if f.is_file():
                        f.chmod(0o600)
                shutil.rmtree(p)
        s.evidence_dir.mkdir(parents=True, exist_ok=True)
    init_db()
    db = SessionLocal()
    try:
        seed_users(db)
        fresh = db.query(CellSite).count() == 0
        print("seeding network + measurements…" if fresh else "network present; skipping")
        seed_network(db, s.synthetic_seed, measurements=not a.minimal)
        if fresh and not a.minimal:
            seed_demo(db)
        print("done.", datetime.now().isoformat(timespec="seconds"))
        if s.env == "dev":
            print("Dev accounts: admin / CELLGUARD_ADMIN_PASSWORD (default 'CellGuard!Admin2026'); analyst, "
                  "investigator, viewer / CELLGUARD_DEMO_PASSWORD (default 'CellGuard!Demo2026'). Change before any shared use.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
