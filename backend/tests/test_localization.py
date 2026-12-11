import math

import numpy as np
import pytest

from app.localization import scenario as SC
from app.localization import solver as S
from app.localization.geo import LocalFrame, bearing_from, ecef_to_geodetic, geodetic_to_ecef
from app.localization.tdoa import C, fractional_delay, gcc_phat, tdoa_crlb_s

SENS = np.array([[0, 0, 30.0], [1600, 200, 32.0], [700, 1500, 28.0]])


def test_geodetic_roundtrip_and_enu():
    for lat, lon, h in [(12.9716, 77.5946, 30.0), (-33.9, 151.2, 0.0), (60.0, -150.0, 1200.0)]:
        la, lo, hh = ecef_to_geodetic(geodetic_to_ecef(lat, lon, h))
        assert abs(la - lat) < 1e-10 and abs(lo - lon) < 1e-10 and abs(hh - h) < 1e-6
    fr = LocalFrame(12.97, 77.59)
    e = fr.to_enu(12.98, 77.60, 10.0)
    back = fr.to_geodetic(*e)
    assert abs(back[0] - 12.98) < 1e-10 and abs(back[1] - 77.60) < 1e-10 and abs(back[2] - 10.0) < 1e-6
    # 0.01° of latitude at 13°N is ~1105.9 m on WGS-84 (meridional arc)
    assert abs(fr.to_enu(12.98, 77.59)[1] - 1105.9) < 1.0


def _meas(true, rng=None, sync=20e-9, aoa=True, rss=True):
    p = np.array([*true, 1.5 - (true @ true) / (2 * S.R_EARTH)])
    d = np.linalg.norm(SENS - p, axis=1)
    idx = [1, 2]
    q = S.tdoa_covariance(np.full(2, 0.5e-9), np.full(3, sync), idx, 0)
    t = (d[idx] - d[0]) / C
    if rng is not None:
        t = t + rng.multivariate_normal(np.zeros(2), q)
    kw = dict(sensors=SENS, tdoa_ref=0, tdoa_idx=idx, tdoa_s=t, tdoa_cov_s2=q)
    if rss:
        r = 30 - 35 * np.log10(d) + (rng.normal(0, 6, 3) if rng is not None else 0)
        kw.update(rss_idx=[0, 1, 2], rss_dbm=r, rss_sigma_db=np.full(3, 6.0))
    if aoa:
        a = np.array([bearing_from(SENS[i], p) for i in range(3)]) + (rng.normal(0, 5, 3) if rng is not None else 0)
        kw.update(aoa_idx=[0, 1, 2], aoa_deg=a % 360, aoa_sigma_deg=np.full(3, 5.0))
    return S.Measurements(**kw)


def test_noiseless_solution_is_exact():
    true = np.array([600.0, 500.0])
    for aoa, rss in [(True, True), (False, False), (True, False)]:
        r = S.solve(_meas(true, aoa=aoa, rss=rss))
        assert np.linalg.norm(np.array(r["xy"]) - true) < 1e-3


def test_ml_estimator_is_efficient_and_ellipse_is_calibrated():
    rng = np.random.default_rng(7)
    true = np.array([600.0, 500.0])
    errs, inside = [], 0
    for _ in range(150):
        r = S.solve(_meas(true, rng, aoa=False, rss=False))
        e = np.array(r["xy"]) - true
        errs.append(e @ e)
        inside += e @ np.linalg.solve(np.array(r["cov"]), e) <= S.CHI2_95_2D
    rmse = math.sqrt(np.mean(errs))
    crlb = S.crlb_drms(_meas(true, aoa=False, rss=False), true)
    assert rmse < 1.25 * crlb
    assert 0.90 <= inside / 150 <= 0.99


def test_three_sensor_tdoa_ambiguity_is_reported():
    found = False
    for ang in np.linspace(0, 2 * np.pi, 72, endpoint=False):
        true = np.array([800, 600]) + 1200 * np.array([math.cos(ang), math.sin(ang)])
        m = _meas(true, aoa=False, rss=False)
        roots = S.closed_form_tdoa(m)
        if (len(roots) == 2 and np.linalg.norm(roots[0] - roots[1]) > 200
                and all(np.linalg.norm(r_ - np.array([800, 600])) < 5000 for r_ in roots)):
            r = S.solve(m)
            cands = [np.array(r["xy"])] + [np.array(a["xy"]) for a in r["alternatives"]]
            assert r["quality"] == "ambiguous" and len(r["alternatives"]) >= 1
            assert min(np.linalg.norm(c - true) for c in cands) < 1.0
            found = True
            break
    assert found, "expected at least one ambiguous geometry on the ring"


def test_gcc_phat_subsample_accuracy_and_crlb():
    fs, n, bw = SC.FS, SC.N, 9e6
    rng = np.random.default_rng(3)
    errs = []
    snr_lin = 10 ** (-10 / 10)
    for _ in range(20):
        base = SC._bandlimited(rng, n + 4096, bw)
        true = rng.uniform(-3e-6, 3e-6)
        a = base[2048:2048 + n]
        b = fractional_delay(base, true, fs)[2048:2048 + n]
        # in-band SNR = snr_lin: total noise power over fs is (1/snr)·fs/bw
        noise = lambda: np.sqrt(1 / snr_lin / 2 * (fs / bw)) * (rng.standard_normal(n) + 1j * rng.standard_normal(n))  # noqa: E731
        mask = np.abs(np.fft.fftfreq(n, 1 / fs)) <= 0.95 * bw / 2
        g = gcc_phat(b + noise(), a + noise(), fs, band_mask=mask, max_lag_s=5e-6)
        assert g["coherent_detection"]
        errs.append(g["tau_s"] - true)
    rmse = math.sqrt(np.mean(np.square(errs)))
    crlb = tdoa_crlb_s(bw, n / fs, snr_lin, snr_lin)
    assert rmse < 6e-9                      # few-ns at −10 dB in-band SNR (BT ≈ 38 000)
    assert 0.8 < rmse / crlb < 1.5          # close to the Cramér–Rao bound (measured ≈ 1.05)


def test_noise_only_does_not_trigger_coherent_detection():
    rng = np.random.default_rng(11)
    fa = 0
    for _ in range(30):
        x = rng.standard_normal(SC.N) + 1j * rng.standard_normal(SC.N)
        y = rng.standard_normal(SC.N) + 1j * rng.standard_normal(SC.N)
        mask = np.abs(np.fft.fftfreq(SC.N, 1 / SC.FS)) <= 4.3e6
        fa += gcc_phat(x, y, SC.FS, band_mask=mask, max_lag_s=7e-6)["coherent_detection"]
        assert not SC.band_detection(x, 9e6)["detected"]
    assert fa == 0


@pytest.fixture(scope="module")
def sensors():
    from app.ingestion.synthetic import build_network
    from app.rf.link import haversine_m
    sites = build_network(20261210)
    c = sites[9]
    near = sorted(sites, key=lambda s: haversine_m(s.lat, s.lon, c.lat + 0.004, c.lon + 0.003))[:3]
    return [{"id": k, "label": s.label, "lat": s.lat, "lon": s.lon, "height_m": s.height_m} for k, s in enumerate(near)]


def test_end_to_end_iq_pipeline_detects_and_localizes(sensors):
    em = {"lat": sensors[0]["lat"] + 0.003, "lon": sensors[0]["lon"] - 0.002,
          **{k: v for k, v in SC.EMITTER_PRESETS["rogue_base_station"].items() if k != "label"}}
    r = SC.run(sensors, em, seed=5)
    assert r["status"] == "localized" and len(r["detected_sensors"]) == 3
    assert r["error"]["horizontal_error_m"] < 100
    assert r["estimate"]["ellipse"]["semi_major_m"] > 0
    assert r["parameters"]["path_loss_model"].startswith("3GPP")


def test_far_weak_emitter_is_not_claimed(sensors):
    em = {"lat": sensors[0]["lat"] + 0.2, "lon": sensors[0]["lon"], "tx_power_dbm": -5.0, "bandwidth_hz": 5e6,
          "height_m": 1.5}
    r = SC.run(sensors, em, seed=2)
    assert r["status"] == "not_localizable"


def test_localization_api(client, admin_h, viewer_h):
    assert client.post("/api/localization/scenario", json={}, headers=viewer_h).status_code == 403
    r = client.post("/api/localization/scenario", json={"seed": 4, "kind": "jammer"}, headers=admin_h)
    assert r.status_code == 200, r.text
    run = r.json()
    assert run["data_status"] == "SIMULATED" and run["status"] in ("localized", "not_localizable")
    assert "does not identify a person" in run["safety"]
    if run["status"] == "localized":
        alerts = client.get("/api/alerts?category=SOURCE_LOCALIZATION", headers=admin_h).json()
        items = alerts["items"] if isinstance(alerts, dict) else alerts
        assert any(a["telemetry"].get("localization_run") == run["id"] for a in items)
    # user-supplied (authorized) measurements: three sensors, consistent TDOAs
    fr = LocalFrame(12.97, 77.59)
    sens = [fr.latlon(*SENS[i][:2]) for i in range(3)]
    true = np.array([600.0, 500.0])
    p = np.array([*true, 1.5])
    d = np.linalg.norm(SENS - p, axis=1)
    body = {"sensors": [{"label": f"S{i}", "lat": sens[i][0], "lon": sens[i][1], "height_m": SENS[i][2]} for i in range(3)],
            "tdoa_reference": 0, "reference_sigma_ns": 10,
            "tdoa": [{"sensor": i, "tdoa_ns": (d[i] - d[0]) / C * 1e9, "sigma_ns": 10} for i in (1, 2)],
            "aoa": [{"sensor": i, "bearing_deg": bearing_from(SENS[i], p), "sigma_deg": 3} for i in range(3)],
            "authorization_ref": "TEST-AUTH-1", "source_description": "unit test"}
    r = client.post("/api/localization/solve", json=body, headers=admin_h)
    assert r.status_code == 200, r.text
    est = r.json()["result"]["estimate"]
    e = fr.to_enu(est["lat"], est["lon"])
    assert np.hypot(e[0] - 600, e[1] - 500) < 2.0
    assert r.json()["data_status"] == "ESTIMATED"
    body["tdoa"][0]["sensor"] = 0
    assert client.post("/api/localization/solve", json=body, headers=admin_h).status_code == 422
    assert client.get("/api/localization/runs", headers=viewer_h).status_code == 200
