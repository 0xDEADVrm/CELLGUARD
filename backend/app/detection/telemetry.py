"""Synthetic UE measurement-report telemetry with labelled anomaly injections.

Each sequence is one synthetic test device (test PLMN 001-01 identities only) moving along
a random walk through the digital twin. At each 1 s step it reports its serving cell
identity + RSRP/RSRQ/SINR/RSSI, neighbour count and the (synthetic) ciphering indication.

Injected anomaly classes (ground-truth labels, onset index recorded for latency):
  rogue_cell        unknown cell identity, unexpectedly strong RSRP, new TAC, no neighbours,
                    optional RAT downgrade and null ciphering indication
  rat_downgrade     forced 4G→2G while 4G coverage is good
  noise_rise        wideband noise rise of 20-35 dB (SINR↓, RSRQ↓, RSSI↑, RSRP≈). Smaller rises are
                    physically masked when the link is interference-limited.
  rsrp_drop         abrupt loss of RS power (e.g. blockage/outage; often benign)
  pci_conflict      known PCI reported with a cell identity that does not match the database
Benign variations present in normal data: shadowing, fast fading, load changes, handovers.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from app.ingestion.synthetic import SynthSite
from app.rf.link import haversine_m
from app.signal.metrics import analytic_measurements

ANOMALY_KINDS = ["rogue_cell", "rat_downgrade", "noise_rise", "rsrp_drop", "pci_conflict"]


@dataclass
class Sequence:
    device_id: str
    reports: list[dict]
    label: str  # "normal" or anomaly kind
    onset: int | None = None
    meta: dict = field(default_factory=dict)


class _LteLayer:
    """Vectorized predicted RSRP for all B3 cells (identical maths to predicted_rsrp)."""

    def __init__(self, sites: list[SynthSite]):
        self.items = [(s, c) for s in sites for c in s.cells if c["rat"] == "4G" and c["band"] == "B3"]
        self.lat = np.array([s.lat for s, _ in self.items])
        self.lon = np.array([s.lon for s, _ in self.items])
        self.h = np.array([s.height_m for s, _ in self.items])
        self.az = np.array([c["azimuth_deg"] for _, c in self.items])
        self.p_re = np.array([c["tx_power_dbm"] - 10 * math.log10(12 * c["n_rb"]) for _, c in self.items])
        self.f = self.items[0][1]["dl_freq_mhz"]

    def rsrp(self, lat: float, lon: float) -> np.ndarray:
        from app.rf.link import bearing_deg, sector_gain_db
        from app.rf.propagation import fspl_db
        d = np.maximum(haversine_m(self.lat, self.lon, lat, lon) / 1e3, 0.03)
        pl = _hata_vec(d, self.f, self.h)  # COST-231 Hata, urban, hMS = 1.5 m
        pl = np.maximum(pl, fspl_db(d, self.f))
        return self.p_re + sector_gain_db(bearing_deg(self.lat, self.lon, lat, lon), self.az) - pl


def _hata_vec(d_km, f, h_bs):
    a_hm = (1.1 * math.log10(f) - 0.7) * 1.5 - (1.56 * math.log10(f) - 0.8)
    return (46.3 + 33.9 * math.log10(f) - 13.82 * np.log10(h_bs) - a_hm
            + (44.9 - 6.55 * np.log10(h_bs)) * np.log10(d_km))


_LAYER_CACHE: dict[int, _LteLayer] = {}


def _best_server(sites, lat, lon):
    layer = _LAYER_CACHE.setdefault(id(sites), _LteLayer(sites))
    p = layer.rsrp(lat, lon)
    i = int(np.argmax(p))
    s, c = layer.items[i]
    return s, c, float(p[i])


def generate_sequence(sites: list[SynthSite], rng: np.random.Generator, length: int = 120,
                      label: str = "normal", device_idx: int = 0) -> Sequence:
    s0 = sites[rng.integers(len(sites))]
    lat, lon = s0.lat + rng.normal(0, 0.004), s0.lon + rng.normal(0, 0.004)
    speed = rng.choice([1.4, 8.0, 14.0])  # pedestrian / urban vehicle (m/s)
    heading = rng.uniform(0, 2 * math.pi)
    shadow, rho = 0.0, math.exp(-speed / 50.0)  # 50 m decorrelation distance
    onset = int(rng.integers(length // 3, 2 * length // 3)) if label != "normal" else None
    rogue = {"ci": int(rng.integers(2**27, 2**28 - 1)), "tac": int(rng.integers(9000, 9999)),
             "pci": int(rng.integers(0, 504)), "boost": rng.uniform(12, 25),
             "downgrade": rng.random() < 0.5, "null_cipher": rng.random() < 0.6}
    reports = []
    serving = None
    for k in range(length):
        heading += rng.normal(0, 0.1)
        lat += speed * math.cos(heading) / 111_320
        lon += speed * math.sin(heading) / (111_320 * math.cos(math.radians(lat)))
        best = _best_server(sites, lat, lon)
        if best[2] < -115:  # leaving the synthetic coverage area: turn around
            heading += math.pi
        # hysteresis handover (3 dB)
        layer = _LAYER_CACHE[id(sites)]
        p_all = layer.rsrp(lat, lon)
        if serving is not None:
            si = next(i for i, (_, cc) in enumerate(layer.items) if cc is serving[1])
            serving = (serving[0], serving[1], float(p_all[si]))
        if serving is None or best[2] > serving[2] + 3:
            serving = best
        s, c, pred = serving
        si = next(i for i, (_, cc) in enumerate(layer.items) if cc is c)
        others = np.sort(np.delete(p_all, si))[::-1][:3]  # geometry-based co-channel interferers
        shadow = rho * shadow + math.sqrt(1 - rho**2) * rng.normal(0, 6.0)
        fast = 10 * math.log10(max(rng.exponential(1.0), 1e-3)) * 0.35  # L3-filtered fast fading
        rsrp = pred + shadow + fast
        load = float(np.clip(rng.normal(0.55, 0.15), 0.1, 1.0))
        nf_db = 7.0
        pred_m = analytic_measurements(pred, list(others), c["n_rb"], noise_figure_db=7.0, load=0.55)
        rep = {"t": k, "lat": lat, "lon": lon, "rat": "4G", "mcc": "001", "mnc": "01",
               "tac": c["lac_tac"], "cell_identity": c["cell_identity"], "pci": c["pci"],
               "neighbors": int(rng.integers(3, 8)), "cipher": "EEA2", "predicted_rsrp": pred,
               "known_cell": True, "predicted_sinr": pred_m["SINR"]}
        active = onset is not None and k >= onset
        if active and label == "rogue_cell":
            rsrp = pred + rogue["boost"] + rng.normal(0, 1.0)
            rep.update(cell_identity=rogue["ci"], tac=rogue["tac"], pci=rogue["pci"], neighbors=0,
                       known_cell=False)
            if rogue["downgrade"]:
                rep["rat"] = "2G"
            if rogue["null_cipher"]:
                rep["cipher"] = "A5/0" if rep["rat"] == "2G" else "EEA0"
        elif active and label == "rat_downgrade":
            rep["rat"] = "2G"
            rep["cipher"] = "A5/1"
        elif active and label == "noise_rise":
            nf_db += rng.uniform(20, 35)  # strong wideband noise rise (synthetic)
        elif active and label == "rsrp_drop":
            rsrp -= rng.uniform(18, 28)
        elif active and label == "pci_conflict":
            rep["cell_identity"] = c["cell_identity"] ^ 0x5A5  # same PCI, mismatching identity
        interf = list(others + shadow * 0.5 + rng.normal(0, 3.0, len(others)))  # partially correlated shadowing
        m = analytic_measurements(rsrp, interf, c["n_rb"], noise_figure_db=nf_db, load=load)
        rep.update(RSRP=rsrp + rng.normal(0, 1.0), RSRQ=m["RSRQ"] + rng.normal(0, 0.5),
                   SINR=m["SINR"] + rng.normal(0, 1.0), RSSI=m["RSSI"] + rng.normal(0, 1.0))
        if rep["rat"] == "2G":  # 2G reports RxLev-like RSSI only
            rep.update(RSRP=None, RSRQ=None, SINR=None)
        reports.append(rep)
    return Sequence(f"TEST-UE-{device_idx:05d}", reports, label, onset,
                    {"speed_mps": float(speed)})


def generate_dataset(sites, seed: int, n_normal: int, n_per_anomaly: int, length: int = 120) -> list[Sequence]:
    rng = np.random.default_rng(seed)
    seqs = [generate_sequence(sites, rng, length, "normal", i) for i in range(n_normal)]
    for kind in ANOMALY_KINDS:
        seqs += [generate_sequence(sites, rng, length, kind, 10_000 + len(seqs) + j) for j in range(n_per_anomaly)]
    return seqs
