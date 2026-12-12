"""v2.4: agent store-and-forward queue, retry/backoff, outage recovery, idempotent ingestion, provenance, rejected
records, heartbeats, pipeline statistics, schema migrations. Simulated validation (no real phone or network)."""
from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.core.db import SessionLocal
from app.models import Alert, LiveCellObservation, LiveRawRecord, LiveRejectedRecord

ROOT = Path(__file__).resolve().parents[2]


def _agent():
    spec = importlib.util.spec_from_file_location("cellguard_agent_v24", ROOT / "tools" / "agent" / "cellguard_agent.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _now(dt_s=0):
    return (datetime.now(UTC) + timedelta(seconds=dt_s)).isoformat().replace("+00:00", "Z")


def _register(client, admin_h, name):
    r = client.post("/api/live/devices", headers=admin_h, json={"name": name, "kind": "phone",
                                                                 "authorization_ref": "own test handset"})
    assert r.status_code == 200, r.text
    return r.json()["token"]


class FakeClient:
    """The agent's Client interface over the FastAPI TestClient; `down` simulates a network outage and
    `lose_response` a response lost after the server committed (the worst case for duplicates)."""

    def __init__(self, ag, client, token):
        self.ag, self.client, self.token = ag, client, token
        self.down = False
        self.lose_response = False
        self.calls = 0

    def post_once(self, path, payload):
        self.calls += 1
        if self.down:
            raise OSError("network unreachable (simulated)")
        r = self.client.post(path, json=payload, headers={"X-Device-Token": self.token})
        if r.status_code in (401, 403):
            raise self.ag.FatalServerError(r.text)
        if r.status_code in (413, 422):
            raise ValueError(r.text)
        if r.status_code >= 500:
            raise OSError(f"HTTP {r.status_code}")
        if self.lose_response:
            self.lose_response = False
            raise OSError("response lost (simulated)")
        return r.json()


def _capture(ag, i, cell=26453761, lat=12.9716):
    termux = [{"type": "lte", "registered": True, "mcc": 404, "mnc": 45, "tac": 1234, "ci": cell, "pci": 101,
               "earfcn": 1850, "rsrp": -95 - i % 3, "rsrq": -11, "rssnr": 85},
              {"type": "lte", "registered": False, "pci": 233, "earfcn": 1850, "rsrp": -110, "ci": 2147483647}]
    return ag.map_termux(termux, {"latitude": lat, "longitude": 77.5946, "accuracy": 8, "provider": "gps",
                                  "elapsedMs": 1200}, _now(-300 + 10 * i))


def test_agent_queue_survives_outage_restart_and_lost_responses(client, admin_h, tmp_path):
    ag = _agent()
    tok = _register(client, admin_h, "phone-outage")
    fc = FakeClient(ag, client, tok)
    qpath = str(tmp_path / "q" / "queue.db")
    q = ag.Queue(qpath, tok[:10])
    assert oct(os.stat(q.path).st_mode & 0o777) == "0o600"
    fw = ag.Forwarder(fc, q, batch=3, log=lambda *a, **k: None)
    fc.down = True
    for i in range(5):  # 5 captures × 2 cells while offline
        q.put("cells", _capture(ag, i))
        assert fw.flush() is False
        fw.next_try = 0
    assert q.depth() == 10 and fw.offline_since is not None
    q.close()  # Termux killed / phone restarted
    q = ag.Queue(qpath, tok[:10])
    assert q.depth() == 10
    fw = ag.Forwarder(fc, q, batch=3, log=lambda *a, **k: None)
    fc.down = False
    fc.lose_response = True  # first batch is committed but the response never arrives
    assert fw.flush() is False and q.depth() == 10
    fw.next_try = 0
    assert fw.flush() is True and q.depth() == 0
    assert fw.duplicates == 3  # the re-sent batch was recognised, not stored twice
    db = SessionLocal()
    dev_rows = db.query(LiveCellObservation).filter(LiveCellObservation.device_id == _dev_id(db, "phone-outage")).all()
    seqs = sorted(r.seq for r in dev_rows)
    assert seqs == list(range(seqs[0], seqs[0] + 10)), seqs  # every record exactly once, in order
    assert all(r.measurement_source == "live" and r.location_source == "gps" and r.location_age_s == 1.2
               for r in dev_rows)
    assert all(r.raw_record_id and r.ingest_latency_ms is not None for r in dev_rows)
    db.close()
    q.close()


def _dev_id(db, name):
    from app.models import LiveDevice
    return db.query(LiveDevice.id).filter(LiveDevice.name == name).scalar()


def test_backoff_has_full_jitter_and_cap():
    ag = _agent()
    assert ag.backoff_delay(0, rng=lambda: 1.0) == 2.0
    assert ag.backoff_delay(3, rng=lambda: 1.0) == 16.0
    assert ag.backoff_delay(30, rng=lambda: 1.0) == 300.0  # capped
    assert ag.backoff_delay(5, rng=lambda: 0.0) == 0.0  # full jitter down to zero
    import random
    r = random.Random(1)
    xs = [ag.backoff_delay(6, rng=r.random) for _ in range(500)]
    assert 0 <= min(xs) < 10 and 110 < max(xs) <= 128


def test_refused_record_is_kept_locally_and_others_delivered(client, admin_h, tmp_path):
    ag = _agent()
    tok = _register(client, admin_h, "phone-refuse")

    class Picky(FakeClient):
        def post_once(self, path, payload):
            if any(o.get("pci") == 999 for o in payload.get("observations", [])):
                raise ValueError("server rejected the batch (422): test")
            return super().post_once(path, payload)

    fc = Picky(ag, client, tok)
    q = ag.Queue(str(tmp_path / "q.db"), tok[:10])
    good = _capture(ag, 1)
    q.put("cells", good[:1] + [dict(good[0], pci=999)] + good[1:])
    fw = ag.Forwarder(fc, q, log=lambda *a, **k: None)
    assert fw.flush() is True
    assert q.depth() == 0 and q.refused_count() == 1  # nothing silently discarded
    q.close()


def test_runner_storage_limit_pauses_collection_and_signal_flushes(client, admin_h, tmp_path):
    ag = _agent()
    tok = _register(client, admin_h, "phone-runner")
    fc = FakeClient(ag, client, tok)
    q = ag.Queue(str(tmp_path / "r.db"), tok[:10])
    logs = []
    r = ag.Runner(fc, q, interval=5, max_queue_mb=0.000001, log=lambda *a, **k: logs.append(a[0]))
    calls = {"n": 0}

    def collect():
        calls["n"] += 1
        return [("cells", _capture(ag, 0))]
    r.run(collect, once=True)
    assert calls["n"] == 0 and any("collection paused" in m for m in logs)  # full queue: no new collection
    q = ag.Queue(str(tmp_path / "s.db"), tok[:10])
    r = ag.Runner(fc, q, interval=5, log=lambda *a, **k: None)
    fc.down = True

    def collect_then_stop():
        r.stop = True  # as the SIGTERM handler does
        return [("cells", _capture(ag, 2))]
    r.run(collect_then_stop)
    q2 = ag.Queue(str(tmp_path / "s.db"), tok[:10])
    assert q2.depth() == 2  # server down at shutdown: kept for the next start
    fc.down = False
    assert ag.Forwarder(fc, q2, log=lambda *a, **k: None).flush() is True and q2.depth() == 0
    q2.close()


def test_transitions_and_missing_fields_and_no_gps():
    ag = _agent()
    t = ag.Transitions()
    a = ag.map_termux([{"type": "lte", "registered": True, "mcc": 404, "mnc": 45, "tac": 1, "ci": 11, "pci": 1}], None)
    b = ag.map_termux([{"type": "nr", "registered": True, "mcc": 404, "mnc": 45, "tac": 1, "nci": 22, "pci": 2}], None)
    c = ag.map_termux([{"type": "nr", "registered": True, "mcc": 404, "mnc": 45, "tac": 1, "nci": 23, "pci": 3}], None)
    for x in (a, b, c):
        t.mark(x)
    assert "transition" not in a[0] and b[0]["transition"] == "rat:4G>5G" and c[0]["transition"] == "cell_change"
    assert a[0]["location_source"] == "none" and "lat" not in a[0]
    assert a[0]["rsrp"] is None and a[0]["arfcn"] is None  # missing fields stay null, never invented


def test_termux_permission_error_is_reported(monkeypatch):
    ag = _agent()

    class R:
        returncode, stderr = 0, ""
        stdout = json.dumps({"error": "Location permission not granted"})
    monkeypatch.setattr(ag.subprocess, "run", lambda *a, **k: R())
    with pytest.raises(RuntimeError, match="permission"):
        ag._termux(["termux-location"])
    assert ag.read_location("gps") is None


def test_token_file_must_not_be_world_readable(tmp_path):
    ag = _agent()
    p = tmp_path / "tok"
    p.write_text("cgd_x\n")
    os.chmod(p, 0o644)
    with pytest.raises(SystemExit, match="chmod 600"):
        ag.read_token(str(p))
    os.chmod(p, 0o600)
    assert ag.read_token(str(p)) == "cgd_x"


def test_ingest_idempotency_rejects_provenance_and_forbidden_keys(client, admin_h, inv_h):
    tok = _register(client, admin_h, "phone-pipe")
    h = {"X-Device-Token": tok}
    rec = {"observed_at": _now(-20), "rat": "4G", "registered": True, "mcc": "404", "mnc": "45", "lac_tac": 77,
           "cell_identity": 26453761, "pci": 101, "rsrp": -90, "lat": 12.97, "lon": 77.59, "loc_accuracy_m": 250,
           "location_source": "network", "location_age_s": 300, "seq": 1, "event_id": "evt-pipe-0001"}
    body = {"schema_version": 2, "batch_id": "batch-pipe-1", "observations": [
        rec, rec | {"seq": 2, "event_id": "evt-pipe-0002", "rat": "6G"},
        rec | {"seq": 3, "event_id": "evt-pipe-0003", "imsi": "404450000000001"},
        rec | {"seq": 5, "event_id": "evt-pipe-0005", "observed_at": _now(-10)}]}
    r = client.post("/api/live/ingest/cells", headers=h, json=body).json()
    assert r["accepted"] == 2 and r["rejected"] == 2 and r["duplicates"] == 0
    assert set(r["acked_event_ids"]) == {"evt-pipe-0001", "evt-pipe-0002", "evt-pipe-0003", "evt-pipe-0005"}
    assert any("subscriber identifier" in x["reason"] for x in r["rejected_records"])
    r2 = client.post("/api/live/ingest/cells", headers=h, json=body).json()
    assert r2["accepted"] == 0 and r2["duplicates"] == 4  # idempotent re-delivery
    db = SessionLocal()
    o = db.query(LiveCellObservation).filter_by(event_id="evt-pipe-0001").one()
    assert o.validation_status == "valid_with_warnings" and o.location_source == "network"
    assert any("location accuracy" in w for w in o.validation_warnings)
    raw = db.get(LiveRawRecord, o.raw_record_id)
    assert json.loads(raw.payload)["event_id"] == "evt-pipe-0001"
    import hashlib
    assert hashlib.sha256(raw.payload.encode()).hexdigest() == raw.sha256
    rj = db.query(LiveRejectedRecord).filter_by(event_id="evt-pipe-0003").one()
    stored = db.get(LiveRawRecord, rj.raw_record_id).payload
    assert "404450000000001" not in stored and "[REDACTED]" in stored  # never stored
    gap = db.query(Alert).filter(Alert.detector == "live:sensor_integrity").all()
    assert any((a.telemetry or {}).get("seq_gaps") == 1 for a in gap)  # seq 4 never arrived
    db.close()
    rej = client.get("/api/live/rejected", headers=inv_h).json()
    assert any(x["event_id"] == "evt-pipe-0002" and "rat" in x["reason"] for x in rej)
    # pre-2.4 agents (schema v1, no event ids) still work
    v1 = client.post("/api/live/ingest/cells", headers=h, json={"observations": [
        {k: v for k, v in rec.items() if k not in ("seq", "event_id", "location_source", "location_age_s")}
        | {"observed_at": _now(-5)}]}).json()
    assert v1["accepted"] == 1 and v1["schema_version"] == 1
    assert client.post("/api/live/ingest/cells", headers=h, json={"schema_version": 9, "observations": []}).status_code == 422


def test_heartbeat_clock_offset_and_pipeline_stats(client, admin_h, viewer_h):
    tok = _register(client, admin_h, "phone-hb")
    h = {"X-Device-Token": tok}
    r = client.post("/api/live/ingest/heartbeat", headers=h, json={
        "sent_at": _now(120), "agent_version": "2.4.0", "queue_depth": 7, "uptime_s": 60, "interval_s": 15,
        "battery": {"percentage": 80, "plugged": "UNPLUGGED"}})
    assert r.status_code == 200 and r.json()["clock_offset_s"] > 100 and r.json()["warnings"]
    assert client.post("/api/live/ingest/heartbeat", headers=h, json={"imei": "1"}).status_code == 422
    client.post("/api/live/ingest/cells", headers=h, json={"schema_version": 2, "observations": [
        {"observed_at": _now(-30), "rat": "4G", "registered": True, "mcc": "404", "mnc": "45", "lac_tac": 9,
         "cell_identity": 5550001, "pci": 7, "rsrp": -99, "seq": 1, "event_id": "evt-hb-00001"}]})
    p = client.get("/api/live/pipeline?hours=1", headers=viewer_h).json()
    d = next(x for x in p["devices"] if x["device"] == "phone-hb")
    assert d["queue_depth"] == 7 and d["agent_version"] == "2.4.0" and d["accepted"] == 1
    assert d["diagnostics"]["battery"]["percentage"] == 80 and d["latency_ms"]["n"] == 1
    db = SessionLocal()
    assert db.query(Alert).filter(Alert.detector == "live:sensor_integrity", Alert.title.like("%Clock%")).count() >= 1
    db.close()


def test_replay_is_labelled_and_never_counted_as_live(client, admin_h, viewer_h):
    tok = _register(client, admin_h, "phone-replay")
    r = client.post("/api/live/ingest/cells", headers={"X-Device-Token": tok}, json={"observations": [
        {"observed_at": _now(-60), "rat": "4G", "registered": True, "mcc": "001", "mnc": "01", "lac_tac": 5,
         "cell_identity": 777001, "pci": 3, "rsrp": -80, "lat": 1.5, "lon": 2.5, "measurement_source": "replay", "event_id": "rp-test-0001"}]})
    assert r.json()["accepted"] == 1
    db = SessionLocal()
    o = db.query(LiveCellObservation).filter_by(event_id="rp-test-0001").one()
    assert o.measurement_source == "replay"
    from app.models import Measurement
    m = db.query(Measurement).filter(Measurement.method.like("replayed%")).first()
    assert m is not None and m.data_status == "DERIVED"
    db.close()
    p = client.get("/api/live/pipeline", headers=viewer_h).json()
    d = next(x for x in p["devices"] if x["device"] == "phone-replay")
    assert d["replayed_records"] == 1 and d["latency_ms"]["n"] == 0


def test_migration_upgrades_a_v2_3_2_database_without_losing_rows(tmp_path):
    db = tmp_path / "old.db"
    c = sqlite3.connect(db)
    c.executescript((Path(__file__).parent / "data" / "schema_v2_3_2.sqlite.sql").read_text())
    c.execute("INSERT INTO live_device (id, name, kind, token_sha256, token_hint, authorization_ref, owner, notes, "
              "is_active, created_at, records_received) VALUES (1, 'Kevin Mobile', 'phone', 'h', 'cgd_', 'own', "
              "'admin', '', 1, '2026-12-11 09:00:00', 161)")
    for i in range(161):
        c.execute("INSERT INTO live_cell_observation (device_id, observed_at, received_at, rat, registered, pci, rsrp) "
                  "VALUES (1, '2026-12-11 09:00:00', '2026-12-11 09:00:01', '5G', 1, 389, ?)", (-96 - i % 5,))
    c.commit()
    c.close()
    env = {**os.environ, "CELLGUARD_DATABASE_URL": f"sqlite:///{db}"}
    code = ("from app.core.db import init_db, engine; init_db(); init_db(); from app.core import migrations as M; "
            "import json; print(json.dumps(M.status(engine)))")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT / "backend", env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    st = json.loads(out.stdout.strip().splitlines()[-1])
    assert [m["version"] for m in st] == ["0001", "0002"] and all(m["applied"] and m["checksum_ok"] for m in st)
    c = sqlite3.connect(db)
    assert c.execute("SELECT COUNT(*), SUM(rsrp), MIN(pci) FROM live_cell_observation").fetchone()[0] == 161
    assert c.execute("SELECT records_received FROM live_device").fetchone()[0] == 161
    cols = {r[1] for r in c.execute("PRAGMA table_info(live_cell_observation)")}
    assert {"event_id", "seq", "measurement_source", "raw_record_id"} <= cols
    assert c.execute("SELECT COUNT(*) FROM schema_migration").fetchone()[0] == 2
    c.close()
