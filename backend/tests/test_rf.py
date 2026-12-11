import math

import numpy as np
import pytest

from app.rf import fading, polarization as P, propagation as PR
from app.rf.link import haversine_m, link_budget, sector_gain_db


def test_fspl_matches_friis_and_rule_of_thumb():
    assert float(PR.fspl_db(1, 1000)) == pytest.approx(92.4478, abs=1e-3)
    d, f = 3.7, 2350.0
    assert float(PR.fspl_db(d, f)) == pytest.approx(32.4478 + 20 * math.log10(d) + 20 * math.log10(f), abs=1e-3)


def test_hata_reference_values():
    assert float(PR.okumura_hata_db(1, 900, 30, 1.5)) == pytest.approx(126.42, abs=0.05)
    assert float(PR.cost231_hata_db(1, 1800, 30, 1.5)) == pytest.approx(136.20, abs=0.05)
    # slope: 44.9 - 6.55 log10(30) dB/decade
    s = float(PR.okumura_hata_db(10, 900, 30, 1.5) - PR.okumura_hata_db(1, 900, 30, 1.5))
    assert s == pytest.approx(44.9 - 6.55 * math.log10(30), abs=1e-9)


def test_validity_ranges_enforced():
    with pytest.raises(ValueError):
        PR.okumura_hata_db(1, 2500, 30, 1.5)
    pl, w = PR.path_loss("okumura_hata", 1, 2500, 30, 1.5)
    assert w and "extrapolated" in w[0]


def test_two_ray_asymptote():
    pl = float(PR.two_ray_db(20, 900, 30, 1.5))
    assert pl == pytest.approx(40 * math.log10(20e3) - 20 * math.log10(45), abs=0.1)


def test_never_below_free_space():
    d = np.logspace(-2, 1, 50)
    for m in ("log_distance", "cost231_hata", "uma_38901"):
        pl, _ = PR.path_loss(m, d, 1842.5, 30, 1.5)
        assert np.all(np.asarray(pl) >= PR.fspl_db(d, 1842.5) - 1e-9)


@pytest.mark.parametrize("theta", [0, 15, 30, 45, 60, 89, 90, 135])
def test_plf_cos_squared(theta):
    assert P.plf(P.linear(0), P.linear(theta)) == pytest.approx(math.cos(math.radians(theta)) ** 2, abs=1e-12)


def test_circular_cases():
    assert P.plf(P.circular("RHCP"), P.linear(77)) == pytest.approx(0.5)
    assert P.plf(P.circular("RHCP"), P.circular("LHCP")) == pytest.approx(0.0, abs=1e-12)
    assert P.plf(P.circular("LHCP"), P.circular("LHCP")) == pytest.approx(1.0)


def test_xpd_bounds_cross_pol_loss():
    v = P.plf_with_xpd(P.linear(0), P.linear(90), 20.0)
    assert -10 * math.log10(v) == pytest.approx(20.04, abs=0.05)


def test_rayleigh_envelope_distribution():
    from scipy import stats
    h = fading.sum_of_sinusoids(100_000, 5000.0, 40.0, None, 64, np.random.default_rng(1))
    r = np.abs(h)
    om = np.mean(r**2)
    assert stats.kstest(r, lambda x: 1 - np.exp(-x**2 / om)).statistic < 0.02


def test_doppler():
    assert fading.doppler_hz(108, 1000) == pytest.approx(30 * 1e9 / 299_792_458, rel=1e-9)


def test_sector_pattern():
    assert float(sector_gain_db(0, 0)) == 17.0
    assert float(sector_gain_db(32.5, 0)) == pytest.approx(17 - 3, abs=1e-9)
    assert float(sector_gain_db(180, 0)) == pytest.approx(17 - 30)


def test_haversine_known_distance():
    # 1 degree of latitude ≈ 111.195 km on the mean-radius sphere
    assert float(haversine_m(0, 0, 1, 0)) == pytest.approx(111_195, rel=1e-4)


def test_link_budget_consistency():
    r = link_budget(43, 17, 0, 1, 1842.5, "fspl", cable_loss_db=0, bandwidth_hz=10e6, noise_figure_db=7)
    assert r["received_power_dbm"] == pytest.approx(43 + 17 - float(PR.fspl_db(1, 1842.5)), abs=1e-9)
    assert r["snr_db"] == pytest.approx(r["received_power_dbm"] - r["noise_power_dbm"])
    cross = link_budget(43, 17, 0, 1, 1842.5, "fspl", tx_pol={"kind": "linear", "angle_deg": 0},
                        rx_pol={"kind": "linear", "angle_deg": 60})
    assert cross["polarization_loss_db"] == pytest.approx(-10 * math.log10(0.25), abs=1e-9)
