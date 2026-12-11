"""Test-only fixtures: users and a small SIMULATED network for the automated test suite.

These never ship as application data: a real installation starts empty (`python -m app.setup`)
and is filled from live sensors and authorised reference imports.
"""
from __future__ import annotations

from datetime import timedelta

import numpy as np

from app.core.security import hash_password
from app.core.timeutil import utcnow
from app.ingestion import synthetic as SY
from app.models import Cell, CellSite, Measurement, NetworkSource, User

ADMIN_PW = "Test-Admin-Pass-0001"
USER_PW = "Test-User-Pass-0001"
METHOD = "synthetic probe: COST-231/38.901 median loss + AR(1) shadowing (σ=3 dB) + analytic RSRQ/SINR (TS 36.214 defs)"


def seed_users(db):
    for name, role, pw in (("admin", "admin", ADMIN_PW), ("analyst", "analyst", USER_PW),
                           ("investigator", "investigator", USER_PW), ("viewer", "viewer", USER_PW)):
        if not db.query(User).filter(User.username == name).first():
            db.add(User(username=name, role=role, password_hash=hash_password(pw)))
    db.commit()


def seed_network(db, seed: int, hours: int = 72, step_min: int = 30, measurements: bool = True):
    if db.query(CellSite).count():
        return
    syn = NetworkSource(name="CELLGUARD synthetic digital twin", source_type="synthetic", provider="CELLGUARD generator",
                        license_or_authority_ref="Generated data — no external licence required", trust_level="high",
                        notes=f"Deterministic seed {seed}; test PLMN 001-01; locations are fictitious")
    db.add(syn)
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
