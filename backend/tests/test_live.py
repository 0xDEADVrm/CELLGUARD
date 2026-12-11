"""Live mode: device registry/auth, cell-info ingestion + indicator rules, rtl_power sweeps, rise
detection, multi-sensor RSS localization, OpenCelliD API mapping, fresh setup, sensor agent formats."""
from __future__ import annotations

import importlib.util
import json
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from app.core.db import SessionLocal
from app.live import opencellid_api as OA
from app.live import sweeps as LS
from app.localization.geo import LocalFrame
from app.models import Alert, Cell, Measurement

ROOT = Path(__file__).resolve().parents[2]


def _agent():
    spec = importlib.util.spec_from_file_location("cellguard_agent", ROOT / "tools" / "agent" / "cellguard_agent.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _now(dt_s=0):
    return (datetime.now(UTC) + timedelta(seconds=dt_s)).isoformat().replace("+00:00", "Z")


def _register(client, admin_h, name, kind, **kw):
    r = client.post("/api/live/devices", headers=admin_h, json={"name": name, "kind": kind,
                                                                 "authorization_ref": "AUTH-TEST-1", **kw})
    assert r.status_code == 200, r.text
    return r.json()


def test_device_registry_and_token_auth(client, admin_h, viewer_h):
    assert client.post("/api/live/devices", headers=viewer_h, json={"name": "x", "kind": "phone",
                                                                    "authorization_ref": "A1"}).status_code == 403
    d = _register(client, admin_h, "phone-auth", "phone")
    tok = d["token"]
    assert tok.startswith("cgd_") and len(tok) > 40
    listed = client.get("/api/live/devices", headers=viewer_h).json()
    assert all("token" not in x for x in listed) and any(x["name"] == "phone-auth" for x in listed)
    # SDR must have a surveyed position
    assert client.post("/api/live/devices", headers=admin_h, json={"name": "sdr-nopos", "kind": "sdr",
                                                                   "authorization_ref": "A1"}).status_code == 422
    body = {"observations": []}
    assert client.post("/api/live/ingest/cells", json=body).status_code == 401
    assert client.post("/api/live/ingest/cells", json=body, headers={"X-Device-Token": "cgd_wrong"}).status_code == 401
    assert client.post("/api/live/ingest/cells", json=body, headers={"X-Device-Token": tok}).status_code == 200
    # rotate → old token dead
    r = client.patch(f"/api/live/devices/{d['id']}", headers=admin_h, json={"rotate_token": True}).json()
    assert client.post("/api/live/ingest/cells", json=body, headers={"X-Device-Token": tok}).status_code == 401
    assert client.post("/api/live/ingest/cells", json=body, headers={"X-Device-Token": r["token"]}).status_code == 200
    client.patch(f"/api/live/devices/{d['id']}", headers=admin_h, json={"is_active": False})
    assert client.post("/api/live/ingest/cells", json=body, headers={"X-Device-Token": r["token"]}).status_code == 403


def test_cell_ingest_validation_measurements_and_rules(client, admin_h, viewer_h):
    tok = _register(client, admin_h, "phone-rules", "phone")["token"]
    h = {"X-Device-Token": tok}
    db = SessionLocal()
    ref = db.query(Cell).filter(Cell.rat == "4G").first()
    n_meas0 = db.query(Measurement).filter(Measurement.data_status == "VERIFIED_SOURCE").count()
    db.close()
    base = {"rat": "4G", "registered": True, "mcc": ref.mcc, "mnc": ref.mnc, "lac_tac": ref.lac_tac,
            "cell_identity": ref.cell_identity, "pci": ref.pci, "lat": 0.5, "lon": 0.5, "loc_accuracy_m": 10}
    # 25 normal reports on a reference cell → measurements stored, no alerts
    obs = [base | {"observed_at": _now(-600 + 20 * i), "rsrp": -95 + (i % 3), "rsrq": -11, "sinr": 9} for i in range(25)]
    bad = [base | {"observed_at": _now(), "rat": "6G"}, base | {"observed_at": "2020-01-01T00:00:00Z"},
           base | {"observed_at": _now(), "pci": 900}, base | {"observed_at": "2026-01-01T00:00:00"}]
    r = client.post("/api/live/ingest/cells", headers=h, json={"observations": obs + bad}).json()
    assert r["accepted"] == 25 and r["rejected"] == 4 and r["indicators_raised"] == []
    db = SessionLocal()
    assert db.query(Measurement).filter(Measurement.data_status == "VERIFIED_SOURCE").count() == n_meas0 + 25 * 3
    m = db.query(Measurement).filter(Measurement.data_status == "VERIFIED_SOURCE", Measurement.metric == "RSRP").first()
    assert m.uncertainty == 3.0 and m.cell_id == ref.id
    db.close()
    # identity conflict: same global id, different PCI
    r = client.post("/api/live/ingest/cells", headers=h, json={"observations": [
        base | {"observed_at": _now(-5), "pci": (ref.pci + 7) % 504, "rsrp": -94}]}).json()
    assert "identity_conflict" in r["indicators_raised"]
    # RSRP jump on the reference cell (history ≈ -95, now -60)
    r = client.post("/api/live/ingest/cells", headers=h, json={"observations": [
        base | {"observed_at": _now(-4), "rsrp": -60}]}).json()
    assert "rsrp_jump" in r["indicators_raised"]
    # unknown strong cell, then 2G downgrade on it → unknown_cell + combined
    unk = base | {"cell_identity": 0xABCDE01, "lac_tac": 4242, "pci": 77, "rsrp": -62}
    r = client.post("/api/live/ingest/cells", headers=h, json={"observations": [unk | {"observed_at": _now(-3)}]}).json()
    assert "unknown_cell" in r["indicators_raised"] and "combined" in r["indicators_raised"]
    r = client.post("/api/live/ingest/cells", headers=h, json={"observations": [
        {"observed_at": _now(-2), "rat": "2G", "registered": True, "mcc": ref.mcc, "mnc": ref.mnc, "lac_tac": 4242,
         "cell_identity": 31337, "rssi": -70}]}).json()
    assert "rat_downgrade" in r["indicators_raised"]
    # dedup: same unknown cell again → no new alert
    r = client.post("/api/live/ingest/cells", headers=h, json={"observations": [unk | {"observed_at": _now(-1)}]}).json()
    assert "unknown_cell" not in r["indicators_raised"]
    db = SessionLocal()
    a = db.query(Alert).filter(Alert.detector == "live:unknown_cell").first()
    assert a.classification == "UNCLASSIFIED_OBSERVATION" and a.data_status == "VERIFIED_SOURCE"
    c = db.query(Cell).filter(Cell.cell_identity == 0xABCDE01).first()
    assert c.data_status == "ESTIMATED" and c.site.coord_precision_m == 5000.0
    db.close()
    st = client.get("/api/live/status", headers=viewer_h).json()
    assert st["counts"]["observations_total"] >= 29 and any(x["name"] == "phone-rules" and x["online"] for x in st["devices"])
    assert st["alerts"] and all(x["detector"].startswith("live:") for x in st["alerts"])


def _csv_sweep(ts: datetime, floor: float, rng, carrier=None):
    """rtl_power-style rows: 2 hops of 1 MHz, 200 bins each (5 kHz)."""
    rows = []
    for hop in range(2):
        lo = 925e6 + hop * 1e6
        p = floor + rng.normal(0, 0.3, 200)
        if carrier:
            f = lo + 5e3 * np.arange(200)
            p = np.where(np.abs(f - carrier[0]) < 100e3, np.maximum(p, carrier[1]), p)
        rows.append(f"{ts:%Y-%m-%d}, {ts:%H:%M:%S}, {lo:.0f}, {lo + 1e6:.0f}, 5000.00, 16, " +
                    ", ".join(f"{v:.2f}" for v in p))
    return "\n".join(rows) + "\n"


def test_rtl_power_parse_summary_and_floor_accuracy():
    rng = np.random.default_rng(1)
    ts = datetime.now(UTC).replace(microsecond=0, tzinfo=None)
    sw = LS.parse_rtl_power_csv(_csv_sweep(ts, -42.0, rng, (925.5e6, -12.0)), utc_offset_minutes=330)
    assert len(sw) == 1 and len(sw[0]["power_db"]) == 400 and sw[0]["bin_hz"] == 5000
    assert datetime.fromisoformat(sw[0]["observed_at"]) == (ts - timedelta(minutes=330)).replace(tzinfo=UTC)
    s = LS.summarise(sw[0]["f_start_hz"], sw[0]["bin_hz"], np.asarray(sw[0]["power_db"]))
    assert abs(s["noise_floor_db"] - (-42.0 - 0.3 * 0.84)) < 0.15  # P20 of N(μ,0.3): μ − 0.84σ
    assert abs(s["occupancy"] - 40 / 400) < 0.01 and abs(s["peak_hz"] - 925.5e6) < 100e3
    with pytest.raises(ValueError):
        LS.parse_rtl_power_csv("2026-01-01, 00:00:00, 10, 5, 1, 1, -3\n")


def test_sweep_rise_detection_and_three_sensor_localization(client, admin_h, viewer_h):
    lat0, lon0 = 12.9716, 77.5946
    fr = LocalFrame(lat0, lon0)
    pos = [(-1500, -1200), (1600, -1000), (200, 1700), (-1400, 1300)]
    emitter = np.array([250.0, -150.0])
    devs = []
    for i, (e, n) in enumerate(pos):
        lat, lon = fr.latlon(e, n)
        devs.append((_register(client, admin_h, f"sdr-{i}", "sdr", latitude=lat, longitude=lon)["token"], np.array([e, n])))
    rng = np.random.default_rng(5)
    t0 = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=30)
    for k in range(12):  # quiet baseline
        for tok, _ in devs:
            ts = (t0 + timedelta(minutes=k)).replace(tzinfo=None)
            r = client.post("/api/live/ingest/sweeps", headers={"X-Device-Token": tok, "Content-Type": "text/csv"},
                            content=_csv_sweep(ts, -42.0, rng))
            assert r.status_code == 200 and r.json()["indicators_raised"] == [], r.text
    ts = (t0 + timedelta(minutes=20)).replace(tzinfo=None)
    fired = []
    for tok, xy in devs:  # emitter at 925.5 MHz, log-distance n=3 from P0 = +80 dB (rel.) at 1 m
        d = float(np.hypot(*(xy - emitter)))
        lvl = 80 - 30 * math.log10(d)
        r = client.post("/api/live/ingest/sweeps", headers={"X-Device-Token": tok, "Content-Type": "text/csv"},
                        content=_csv_sweep(ts, -42.0, rng, (925.5e6, lvl)))
        fired += r.json()["indicators_raised"]
    assert fired.count("spectrum_rise") == 4 and "source_localization" in fired
    db = SessionLocal()
    a = db.query(Alert).filter(Alert.detector == "live:source_localization").first()
    est = a.telemetry["estimate"]
    db.close()
    err = float(np.hypot(*(fr.to_enu(est["lat"], est["lon"])[:2] - emitter)))
    assert a.data_status == "ESTIMATED" and len(est["sensors"]) >= 3
    assert err < max(150.0, est["ellipse"]["semi_major_m"]), (err, est["ellipse"])
    st = client.get("/api/live/status", headers=viewer_h).json()
    assert len(st["latest_sweeps"]) >= 4 and st["noise_floor_history"]["sdr-0"]
    # phones cannot post sweeps
    ptok = _register(client, admin_h, "phone-nosweep", "phone")["token"]
    assert client.post("/api/live/ingest/sweeps", headers={"X-Device-Token": ptok},
                       json={"sweeps": []}).status_code == 422


def test_opencellid_api_mapping_paging_and_errors(client, admin_h, monkeypatch):
    assert client.post("/api/live/opencellid/fetch", headers=admin_h, json={"lat_min": 1, "lon_min": 1, "lat_max": 1.01,
                                                                            "lon_max": 1.01}).status_code == 503
    monkeypatch.setattr(OA.get_settings(), "opencellid_key", "pk.test")
    calls = []

    def fake(url):
        calls.append(url)
        off = int(url.split("offset=")[1].split("&")[0])
        cells = [{"lat": 1.001 + i * 1e-4, "lon": 1.002, "mcc": 404, "mnc": 45, "lac": 1234, "cellid": 26453761 + off + i,
                  "radio": "LTE", "range": 800, "samples": 12, "averageSignalStrength": 0, "changeable": 1}
                 for i in range(50 if off == 0 else 7)]
        return {"count": 57, "cells": cells}
    rows, meta = OA.fetch_area(1.0, 1.0, 1.01, 1.01, getter=fake)
    assert len(rows) == 57 and meta["pages"] == 2 and "key=pk.test" in calls[0]
    assert rows[0]["net"] == "45" and rows[0]["area"] == "1234" and rows[0]["radio"] == "LTE"
    with pytest.raises(ValueError):
        OA.fetch_area(0, 0, 1, 1, getter=fake)
    with pytest.raises(RuntimeError):
        OA.fetch_area(1.0, 1.0, 1.01, 1.01, getter=lambda u: {"error": "API key invalid", "code": 2})
    monkeypatch.setattr(OA, "_get", fake)
    r = client.post("/api/live/opencellid/fetch", headers=admin_h,
                    json={"lat_min": 1.0, "lon_min": 1.0, "lat_max": 1.01, "lon_max": 1.01}).json()
    assert r["imported"] == 57 and r["rejected"] == 0 and "CC BY-SA" in r["attribution"]
    db = SessionLocal()
    c = db.query(Cell).filter(Cell.mcc == "404", Cell.cell_identity == 26453761).first()
    assert c.data_status == "ESTIMATED" and c.site.coord_precision_m == 800
    db.close()


def test_agent_termux_mapping_and_rtl_power_parser():
    ag = _agent()
    termux = json.loads((ROOT / "tools" / "agent" / "samples" / "termux_cellinfo.json").read_text())
    loc = {"latitude": 12.97, "longitude": 77.59, "accuracy": 12.5}
    out = ag.map_termux(termux, loc, now="2026-12-11T10:00:00Z")
    lte = [o for o in out if o["rat"] == "4G" and o["registered"]][0]
    assert lte["mcc"] == "404" and lte["mnc"] == "45" and lte["cell_identity"] == 26453761 and lte["pci"] == 101
    assert lte["rsrp"] == -97 and lte["lat"] == 12.97 and lte["loc_accuracy_m"] == 12.5
    nb = [o for o in out if not o["registered"] and o["rat"] == "4G"]
    assert nb and nb[0]["cell_identity"] is None and nb[0]["pci"] == 233  # LTE neighbours carry PCI/EARFCN only
    nr = [o for o in out if o["rat"] == "5G"]
    assert nr and nr[0]["rsrp"] == -88
    for o in out:
        assert not ({"imsi", "imei", "msisdn", "iccid"} & set(o))
    ts = datetime(2026, 12, 11, 15, 30, 0)
    rows = _csv_sweep(ts, -40, np.random.default_rng(0))
    a = ag.parse_rtl_power(rows.splitlines(), utc_offset_minutes=330)
    b = LS.parse_rtl_power_csv(rows, utc_offset_minutes=330)
    assert len(a) == 1 and a[0]["observed_at"].replace("Z", "+00:00") == b[0]["observed_at"]
    assert np.allclose(a[0]["power_db"], b[0]["power_db"])


def test_fresh_setup_creates_only_admin(tmp_path, monkeypatch):
    import subprocess
    import sys
    env = {**__import__("os").environ, "CELLGUARD_DATABASE_URL": f"sqlite:///{tmp_path}/fresh.db",
           "CELLGUARD_ADMIN_PASSWORD": "Fresh-Install-Pass-2026", "CELLGUARD_KEYS_DIR": str(tmp_path / "keys")}
    root = Path(__file__).resolve().parents[1]
    r = subprocess.run([sys.executable, "-m", "app.setup", "--admin", "boss"], cwd=root, env=env, capture_output=True,
                       text=True)
    assert r.returncode == 0, r.stderr
    import sqlite3
    con = sqlite3.connect(tmp_path / "fresh.db")
    assert con.execute("select username, role from app_user").fetchall() == [("boss", "admin")]
    for t in ("cell_site", "measurement", "signal_capture", "alert", "case_record", "model_registry", "lab_scenario_run"):
        assert con.execute(f"select count(*) from {t}").fetchone()[0] == 0, t
    assert "\"live\"" in con.execute("select value from system_setting where key='installation'").fetchone()[0]
    con.close()
    r2 = subprocess.run([sys.executable, "-m", "app.setup"], cwd=root, env=env, capture_output=True, text=True)
    assert r2.returncode != 0 and "already set up" in r2.stderr and "--reset-password" in r2.stderr
    env["CELLGUARD_ADMIN_PASSWORD"] = "CellGuard!Admin2026"
    env["CELLGUARD_DATABASE_URL"] = f"sqlite:///{tmp_path}/other.db"
    r3 = subprocess.run([sys.executable, "-m", "app.setup"], cwd=root, env=env, capture_output=True, text=True)
    assert r3.returncode != 0 and "published" in r3.stderr


def test_setup_reprompts_short_password_and_resets(tmp_path, monkeypatch):
    """A short first try is re-prompted instead of silently leaving an install with no account (regression)."""
    import sqlite3
    import subprocess
    import sys

    from app import setup as su
    answers = iter(["short-pw", "Long-Enough-Pass-01", "Long-Enough-Pass-01"])
    monkeypatch.setattr(su.getpass, "getpass", lambda prompt="": next(answers))
    monkeypatch.setattr(su.sys.stdin, "isatty", lambda: True)
    assert su._password(None) == "Long-Enough-Pass-01"
    bad = iter(["CellGuard!Admin2026", "x" * 5, "Long-Enough-Pass-01", "different-pass-0001"])
    monkeypatch.setattr(su.getpass, "getpass", lambda prompt="": next(bad))
    with pytest.raises(SystemExit, match="nothing was changed"):
        su._password(None)
    assert su._problem("CellGuard!Demo2026") and su._problem("a" * 11) and not su._problem("a" * 12)

    root = Path(__file__).resolve().parents[1]
    env = {**__import__("os").environ, "CELLGUARD_DATABASE_URL": f"sqlite:///{tmp_path}/r.db",
           "CELLGUARD_ADMIN_PASSWORD": "First-Admin-Pass-01", "CELLGUARD_KEYS_DIR": str(tmp_path / "keys")}
    run = lambda *a: subprocess.run([sys.executable, "-m", "app.setup", *a], cwd=root, env=env,  # noqa: E731
                                    capture_output=True, text=True)
    assert run("--admin", "admin").returncode == 0
    con = sqlite3.connect(tmp_path / "r.db")
    old = con.execute("select password_hash from app_user").fetchone()[0]
    con.execute("update app_user set failed_logins=3, locked_until='2099-01-01 00:00:00', is_active=0")
    con.commit()
    env["CELLGUARD_ADMIN_PASSWORD"] = "Second-Admin-Pass-02"
    r = run("--reset-password", "admin")
    assert r.returncode == 0, r.stderr
    h, f, lk, act = con.execute("select password_hash, failed_logins, locked_until, is_active from app_user").fetchone()
    assert h != old and h.startswith("$argon2id$") and f == 0 and lk is None and act == 1
    from app.core.security import verify_password
    assert verify_password("Second-Admin-Pass-02", h)
    assert con.execute("select count(*) from audit_event where action='password_reset'").fetchone()[0] == 1
    r = run("--reset-password", "nobody")
    assert r.returncode != 0 and "no account named 'nobody'" in r.stderr and "admin" in r.stderr
    env["CELLGUARD_ADMIN_PASSWORD"] = "short"
    assert "too short" in run("--reset-password", "admin").stderr
    con.close()


def test_builtin_sources_created_on_first_use(client, admin_h):
    """A fresh install has no data sources: uploads and synthetic captures must create their own (regression)."""
    import numpy as np

    from app.core.db import SessionLocal
    from app.models import NetworkSource
    from app.services.sources import builtin_source

    iq = (np.exp(2j * np.pi * 0.1 * np.arange(4096)) + 0.01).astype("<c8").tobytes()
    r = client.post("/api/spectrum/captures/upload", headers=admin_h, files={"file": ("rx.cf32", iq)},
                    data={"sample_rate_hz": "1920000", "center_frequency_hz": "1842500000", "receiver": "test SDR",
                          "authorization_ref": "LAB-AUTH-TEST"})
    assert r.status_code == 200, r.text
    db = SessionLocal()
    try:
        lab = db.query(NetworkSource).filter(NetworkSource.source_type == "lab").all()
        assert len(lab) == 1
        assert builtin_source(db, "lab").id == lab[0].id  # idempotent
    finally:
        db.close()
    r = client.post("/api/spectrum/captures/synthetic", json={"preset": "clean_lte_1p4", "seed": 2}, headers=admin_h)
    assert r.status_code == 200, r.text


def test_recorded_gps_walk_places_and_refines_cells(client, admin_h):
    """The sample walk (test PLMN 001-01) is replayed as the agent does; a cell known only from the walk gets a
    signal-weighted position whose stated precision covers the generator's true tower position."""
    ag = _agent()
    text = (ROOT / "tools" / "agent" / "samples" / "phone_walk_gps.json").read_text()
    now = datetime.now(UTC)
    batches = ag.replay_batches(text, now)
    assert len(batches) == 16
    t_first = datetime.fromisoformat(batches[0][0]["observed_at"].replace("Z", "+00:00"))
    assert abs((now - t_first).total_seconds() - 450) < 1  # spacing kept, last capture = now
    assert all(o.get("lat") is not None for b in batches for o in b)
    # JSON-lines (as written by `phone --save`) parse identically
    lines = "\n".join(json.dumps(c) for c in json.loads(text))
    assert ag.replay_batches(lines, now) == batches
    tok = _register(client, admin_h, "phone-walk", "phone")["token"]
    for b in batches:
        r = client.post("/api/live/ingest/cells", json={"observations": b}, headers={"X-Device-Token": tok})
        assert r.status_code == 200 and r.json()["rejected"] == 0, r.text
    db = SessionLocal()
    try:
        from app.models import CellSite
        truth = {307457: (12.97359, 77.591374), 308994: (12.969972, 77.599394)}  # printed by the sample generator
        for ci, (tl, tn) in truth.items():
            c = db.query(Cell).filter(Cell.mcc == "001", Cell.cell_identity == ci).one()
            s = db.get(CellSite, c.site_id)
            err = math.hypot((s.latitude - tl) * 110_574, (s.longitude - tn) * 111_320 * math.cos(math.radians(tl)))
            assert s.data_status == "ESTIMATED" and 300 <= s.coord_precision_m < 5000
            assert err < s.coord_precision_m, (ci, err, s.coord_precision_m)
            assert db.query(Measurement).filter(Measurement.cell_id == c.id, Measurement.metric == "RSRP").count() == 8
    finally:
        db.close()


def test_opencellid_area_cap_and_country_filter(tmp_path):
    import gzip
    import subprocess
    import sys
    # 2 km × 2 km near Bengaluru ≈ 4 km²; spherical formula vs. flat approximation
    dlat = 2000 / 111_195.0
    dlon = 2000 / (111_195.0 * math.cos(math.radians(12.97)))
    a = OA.bbox_area_m2(12.97, 77.59, 12.97 + dlat, 77.59 + dlon)
    assert abs(a - 4e6) / 4e6 < 0.002
    assert OA.bbox_area_m2(0, 0, 1, 1) > OA.MAX_AREA_M2
    src = tmp_path / "001.csv.gz"
    with gzip.open(src, "wt") as f:  # country files have no header row
        f.write("LTE,1,1,101,307457,101,77.59129,12.97365,350,42,1,0,0,0\n")
        f.write("LTE,1,1,101,999,7,78.5,13.9,350,4,1,0,0,0\n")
        f.write("GSM,1,2,7,4021,,77.5941,12.971,1200,5,1,0,0,0\n")
    dst = tmp_path / "area.csv"
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "filter_opencellid.py"), str(src), str(dst),
                        "--center", "12.9716,77.5946", "--radius-km", "3", "--mnc", "1"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    lines = dst.read_text().splitlines()
    assert lines[0].startswith("radio,mcc,net") and len(lines) == 2 and ",307457," in lines[1]


def test_real_phone_nr_neighbours_and_missing_reference_list(client, admin_h, viewer_h):
    """Real handset data (regression): NR neighbours report cell id 0 for "not decoded", and a PLMN without a
    reference list must be shown as such, not as "not in reference"."""
    tok = _register(client, admin_h, "phone-nr", "phone")["token"]
    serving = {"rat": "5G", "registered": True, "mcc": "404", "mnc": "49", "lac_tac": 31654,
               "cell_identity": 10332207415, "pci": 389, "rsrp": -96, "rsrq": -11, "sinr": 13,
               "lat": 17.385, "lon": 78.4867, "loc_accuracy_m": 8}
    neigh = {"rat": "5G", "registered": False, "cell_identity": 0, "lac_tac": 0, "pci": 781, "rsrp": -118,
             "rsrq": -17, "sinr": -9}
    r = client.post("/api/live/ingest/cells", headers={"X-Device-Token": tok},
                    json={"observations": [serving | {"observed_at": _now()}, neigh | {"observed_at": _now()}]})
    assert r.status_code == 200 and r.json()["accepted"] == 2, r.text
    st = client.get("/api/live/status", headers=viewer_h).json()
    mine = [o for o in st["observations"] if o["device"] == "phone-nr"]
    nb = next(o for o in mine if not o["registered"])
    sv = next(o for o in mine if o["registered"])
    assert nb["cell_identity"] is None and nb["lac_tac"] is None and nb["pci"] == 781
    assert sv["cell_identity"] == 10332207415 and sv["match_source"] == "observed"
    assert sv["reference_available"] is False and nb["reference_available"] is None
    assert "404-49" in st["plmns_without_reference"]
    # the live-discovered cell is not counted as a reference cell
    n_ref = st["counts"]["reference_cells"]
    csv_text = ("radio,mcc,net,area,cell,unit,lon,lat,range,samples,changeable,created,updated,averageSignal\n"
                "NR,404,49,31654,10332200000,0,78.49,17.39,1000,5,1,1700000000,1700000000,0\n")
    r = client.post("/api/network/import/opencellid?license_ref=test-ref", headers=admin_h,
                    files={"file": ("ref.csv", csv_text, "text/csv")})
    assert r.status_code == 200 and r.json()["imported"] == 1, r.text
    st = client.get("/api/live/status", headers=viewer_h).json()
    assert "404-49" not in st["plmns_without_reference"] and st["counts"]["reference_cells"] == n_ref + 1
    assert next(o for o in st["observations"] if o["device"] == "phone-nr" and o["registered"])["reference_available"]


def test_agent_drops_zero_identity_of_undecoded_neighbours():
    ag = _agent()
    out = ag.map_termux([
        {"type": "nr", "registered": True, "mcc": "404", "mnc": "49", "tac": 31654, "nci": 10332207415, "pci": 389,
         "ss_rsrp": -96},
        {"type": "nr", "registered": False, "nci": 0, "tac": 0, "pci": 781, "ss_rsrp": -118}], None, now=_now())
    assert out[0]["cell_identity"] == 10332207415 and out[0]["lac_tac"] == 31654
    assert out[1]["cell_identity"] is None and out[1]["lac_tac"] is None and out[1]["pci"] == 781


def test_backend_env_file_is_found_from_any_directory(tmp_path, monkeypatch):
    """The engine must read backend/.env even when started from another directory (regression)."""
    from app.core import config
    env_file = config.Settings.model_config["env_file"]
    assert Path(env_file).is_absolute() and Path(env_file) == config.BASE_DIR / ".env"
    f = tmp_path / ".env"
    f.write_text("CELLGUARD_OPENCELLID_KEY=pk.test-key-123\n")
    monkeypatch.chdir(tmp_path.parent)
    monkeypatch.delenv("CELLGUARD_OPENCELLID_KEY", raising=False)
    assert config.Settings(_env_file=f).opencellid_key == "pk.test-key-123"
