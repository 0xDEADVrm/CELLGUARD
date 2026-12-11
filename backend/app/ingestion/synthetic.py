"""Deterministic synthetic cellular network (digital twin) + measurement generator.

* PLMN 001-01 is the 3GPP test network code (TS 23.003 / ITU-T E.212 test MCC 001), so no
  record can be mistaken for a real operator. All records are labelled SIMULATED.
* Site layout: jittered hexagonal-ish grid around a configurable centre (default:
  Bengaluru, India) — locations are synthetic and do NOT correspond to real towers.
* Measurements: per-cell drive-probe time series generated from the link model
  (COST-231 Hata median loss + AR(1)-correlated log-normal shadowing + diurnal load),
  so RSRP/RSRQ/SINR/RSSI are mutually consistent (see app.signal.metrics).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np

from app.ingestion import identifiers as ids
from app.rf.link import haversine_m
from app.rf.propagation import path_loss
from app.signal.metrics import analytic_measurements

CENTER = (12.9716, 77.5946)
TEST_MCC, TEST_MNC = "001", "01"

LAYERS = [
    # rat, band label, channel, dl MHz, bw MHz, tx dBm (total), n_rb, model
    ("4G", "B3", ids.lte_earfcn(3, 1842.5), 1842.5, 10.0, 46.0, 50, "cost231_hata"),
    ("4G", "B40", ids.lte_earfcn(40, 2350.0), 2350.0, 20.0, 46.0, 100, "uma_38901"),
    ("5G", "n78", ids.nr_arfcn(3500.01), 3500.01, 100.0, 49.0, 273, "uma_38901"),
    ("3G", "B1", 10700, 2140.0, 5.0, 43.0, 25, "cost231_hata"),
    ("2G", "GSM900", 62, 947.4, 0.2, 43.0, 1, "okumura_hata"),
]


@dataclass
class SynthSite:
    label: str
    lat: float
    lon: float
    height_m: float
    precision_m: float
    status: str
    cells: list[dict]


def build_network(seed: int, n_sites: int = 24, center=CENTER, spacing_km: float = 1.6) -> list[SynthSite]:
    rng = np.random.default_rng(seed)
    sites: list[SynthSite] = []
    cols = int(math.ceil(math.sqrt(n_sites)))
    groups = rng.permutation(168)  # PCI = 3·N_ID(1) + N_ID(2): group per site, sector -> N_ID(2)
    for i in range(n_sites):
        r, c = divmod(i, cols)
        dx = (c - cols / 2 + (0.5 if r % 2 else 0)) * spacing_km + rng.normal(0, 0.15)
        dy = (r - cols / 2) * spacing_km * 0.866 + rng.normal(0, 0.15)
        lat = center[0] + dy / 111.32
        lon = center[1] + dx / (111.32 * math.cos(math.radians(center[0])))
        estimated = i % 7 == 3  # some sites carry only an estimated location
        site = SynthSite(f"SYN-BLR-{i + 1:03d}", round(lat, 6), round(lon, 6), float(rng.choice([25, 30, 35, 40])),
                         250.0 if estimated else 5.0, "ESTIMATED" if estimated else "SIMULATED", [])
        enb = 100000 + i
        layers = [LAYERS[0]] + ([LAYERS[1]] if i % 2 == 0 else []) + ([LAYERS[2]] if i % 3 == 0 else []) \
            + ([LAYERS[3]] if i % 4 == 1 else []) + ([LAYERS[4]] if i % 5 == 2 else [])
        for rat, band, ch, f, bw, ptx, nrb, model in layers:
            for sector, az in enumerate((0.0, 120.0, 240.0)):
                local = sector + {"B3": 1, "B40": 11, "n78": 21, "B1": 31, "GSM900": 41}[band]
                if rat == "4G":
                    ci, node, pci = ids.eci(enb, local), enb, 3 * int(groups[i % 168]) + sector
                elif rat == "5G":
                    ci, node, pci = ids.nci(enb, local), enb, 3 * (int(groups[i % 168]) + 168) + sector
                elif rat == "3G":
                    ci, node, pci = (enb % 4096) << 16 | local, None, int(rng.integers(0, 512))  # UC-Id; PSC
                else:
                    ci, node, pci = (enb % 60000) + local, None, int(rng.integers(0, 64))  # CI; BSIC
                site.cells.append({
                    "rat": rat, "mcc": TEST_MCC, "mnc": TEST_MNC,
                    "lac_tac": 4100 + (i // 6) if rat in ("4G", "5G") else 210 + (i // 6),
                    "cell_identity": int(ci), "node_id": node, "local_cell_id": local, "pci": pci,
                    "band": band, "arfcn": int(ch), "dl_freq_mhz": f, "bandwidth_mhz": bw,
                    "azimuth_deg": (az + 15 * (i % 3)) % 360, "tx_power_dbm": ptx, "n_rb": nrb, "model": model,
                    "data_status": "SIMULATED",
                })
        sites.append(site)
    return sites


def predicted_rsrp(cell: dict, site_lat: float, site_lon: float, site_h: float, lat: float, lon: float) -> float:
    from app.rf.link import bearing_deg, sector_gain_db
    d_km = max(float(haversine_m(site_lat, site_lon, lat, lon)) / 1e3, 0.03)
    pl, _ = path_loss(cell["model"], d_km, cell["dl_freq_mhz"], site_h, 1.5, environment="urban_small")
    g = float(sector_gain_db(bearing_deg(site_lat, site_lon, lat, lon), cell["azimuth_deg"]))
    re = 12 * cell["n_rb"]
    return float(cell["tx_power_dbm"] - 10 * math.log10(re) + g - float(np.asarray(pl)))


def measurement_series(cell: dict, site: SynthSite, start: datetime, hours: int, step_min: int,
                       rng: np.random.Generator, anomaly: dict | None = None) -> list[dict]:
    """Fixed probe placed 400-900 m from the site inside the sector's main lobe."""
    az = math.radians(cell["azimuth_deg"])
    dist = rng.uniform(0.4, 0.9)
    plat = site.lat + dist * math.cos(az) / 111.32
    plon = site.lon + dist * math.sin(az) / (111.32 * math.cos(math.radians(site.lat)))
    base = predicted_rsrp(cell, site.lat, site.lon, site.height_m, plat, plon)
    n = hours * 60 // step_min
    shadow = 0.0
    rho = math.exp(-step_min / 120.0)  # 2 h decorrelation for a static probe (slow environmental change)
    out = []
    nrb = cell["n_rb"]
    for k in range(n):
        ts = start + timedelta(minutes=k * step_min)
        shadow = rho * shadow + math.sqrt(1 - rho**2) * rng.normal(0, 3.0)
        hour = ts.hour + ts.minute / 60
        load = 0.35 + 0.45 * (0.5 - 0.5 * math.cos(2 * math.pi * (hour - 4) / 24))  # peak ~16:00 UTC
        rsrp = base + shadow + rng.normal(0, 1.0)
        interf = [rsrp - 9 + rng.normal(0, 1.5), rsrp - 13 + rng.normal(0, 1.5)]
        noise_rise = 0.0
        if anomaly and anomaly["start"] <= k < anomaly["start"] + anomaly["length"]:
            if anomaly["kind"] == "noise_rise":
                noise_rise = anomaly.get("magnitude_db", 15.0)
            elif anomaly["kind"] == "rsrp_drop":
                rsrp -= anomaly.get("magnitude_db", 20.0)
        m = analytic_measurements(rsrp, interf, nrb, noise_figure_db=7.0 + noise_rise, load=load)
        sample = {"ts": ts, "RSRP": rsrp, "RSSI": m["RSSI"], "RSRQ": m["RSRQ"], "SINR": m["SINR"],
                  "NOISE_FLOOR": m["NOISE_FLOOR"], "probe_lat": plat, "probe_lon": plon, "load": load}
        if rng.random() < 0.01:
            sample["missing"] = "probe report dropped (synthetic data gap)"
        out.append(sample)
    return out
