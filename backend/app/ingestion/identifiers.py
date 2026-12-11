"""Cellular identifier semantics (3GPP TS 23.003 / TS 36.101 / TS 38.104 / TS 45.005 / TS 25.101).

Identifiers are technology-specific: a PCI is a *reused* physical-layer ID (0-503 LTE,
0-1007 NR) and never a globally unique cell identity. The global identity is
PLMN (MCC+MNC) + ECI (28 bit) for LTE or NCI (36 bit) for NR.
"""
from __future__ import annotations

PCI_MAX = {"4G": 503, "5G": 1007}


def eci(enb_id: int, local_cell_id: int) -> int:
    if not (0 <= enb_id < 2**20 and 0 <= local_cell_id < 256):
        raise ValueError("macro eNB ID is 20 bits, local cell ID 8 bits")
    return (enb_id << 8) | local_cell_id


def split_eci(value: int) -> tuple[int, int]:
    if not 0 <= value < 2**28:
        raise ValueError("ECI is 28 bits")
    return value >> 8, value & 0xFF


def nci(gnb_id: int, local_cell_id: int, gnb_id_bits: int = 24) -> int:
    if not 22 <= gnb_id_bits <= 32:
        raise ValueError("gNB ID length is 22-32 bits")
    cell_bits = 36 - gnb_id_bits
    if not (0 <= gnb_id < 2**gnb_id_bits and 0 <= local_cell_id < 2**cell_bits):
        raise ValueError("identifier out of range")
    return (gnb_id << cell_bits) | local_cell_id


def lte_dl_freq_mhz(earfcn: int) -> float:
    """E-UTRA DL: F = F_DL_low + 0.1 (N_DL - N_Offs-DL) (TS 36.101 Table 5.7.3-1, subset)."""
    table = {1: (2110.0, 0, 599), 3: (1805.0, 1200, 1949), 5: (869.0, 2400, 2649),
             8: (925.0, 3450, 3799), 40: (2300.0, 38650, 39649), 41: (2496.0, 39650, 41589)}
    for low, offs, hi in table.values():
        if offs <= earfcn <= hi:
            return round(low + 0.1 * (earfcn - offs), 3)
    raise ValueError(f"EARFCN {earfcn} not in supported band table")


def lte_earfcn(band: int, f_mhz: float) -> int:
    table = {1: (2110.0, 0), 3: (1805.0, 1200), 5: (869.0, 2400), 8: (925.0, 3450),
             40: (2300.0, 38650), 41: (2496.0, 39650)}
    low, offs = table[band]
    return int(round((f_mhz - low) * 10 + offs))


def nr_arfcn_freq_mhz(n: int) -> float:
    """NR global raster (TS 38.104 §5.4.2.1)."""
    if 0 <= n < 600000:
        return 0.005 * n
    if 600000 <= n < 2016667:
        return 3000.0 + 0.015 * (n - 600000)
    if 2016667 <= n <= 3279165:
        return 24250.08 + 0.06 * (n - 2016667)
    raise ValueError("NR-ARFCN out of range")


def nr_arfcn(f_mhz: float) -> int:
    if f_mhz < 3000:
        return int(round(f_mhz / 0.005))
    if f_mhz < 24250:
        return int(round(600000 + (f_mhz - 3000) / 0.015))
    return int(round(2016667 + (f_mhz - 24250.08) / 0.06))


def gsm900_dl_freq_mhz(arfcn: int) -> float:
    if 1 <= arfcn <= 124:
        return 935.0 + 0.2 * arfcn
    raise ValueError("P-GSM 900 ARFCN 1-124")


def utra_dl_freq_mhz(uarfcn: int) -> float:
    return uarfcn / 5.0  # general UARFCN relation for bands without additional offset (e.g. Band I)


def validate_plmn(mcc: str, mnc: str) -> None:
    if not (mcc.isdigit() and len(mcc) == 3):
        raise ValueError("MCC is 3 digits")
    if not (mnc.isdigit() and len(mnc) in (2, 3)):
        raise ValueError("MNC is 2 or 3 digits")


# Per-RAT identifier ranges (TS 23.003 §4.1, §4.3.1, §19.6, §19.4.2.3; TS 36.211 §6.11; TS 38.211 §7.4.2;
# TS 25.213 §5.2.2). Reserved LAC values 0x0000 and 0xFFFE are rejected for 2G/3G, as is the
# reserved 4G TAC 0xFFFE.
ID_RULES = {
    "2G": {"area": (1, 0xFFFF), "area_reserved": {0xFFFE}, "cell": (0, 0xFFFF), "unit": None,
           "area_name": "LAC", "cell_name": "CI"},
    "3G": {"area": (1, 0xFFFF), "area_reserved": {0xFFFE}, "cell": (0, 2**28 - 1), "unit": (0, 511),
           "area_name": "LAC", "cell_name": "UTRAN cell id (RNC-id+CI, 28 bit)", "unit_name": "PSC"},
    "4G": {"area": (0, 0xFFFF), "area_reserved": {0xFFFE}, "cell": (0, 2**28 - 1), "unit": (0, 503),
           "area_name": "TAC (16 bit)", "cell_name": "ECI (28 bit)", "unit_name": "PCI"},
    "5G": {"area": (0, 2**24 - 1), "area_reserved": set(), "cell": (0, 2**36 - 1), "unit": (0, 1007),
           "area_name": "TAC (24 bit)", "cell_name": "NCI (36 bit)", "unit_name": "PCI"},
}


def validate_cell_identifiers(rat: str, area: int, cell: int, unit: int | None) -> None:
    """Raise ValueError if an identifier is outside the range defined for its RAT."""
    r = ID_RULES[rat]
    lo, hi = r["area"]
    if not lo <= area <= hi or area in r["area_reserved"]:
        raise ValueError(f"{rat} {r['area_name']} out of range/reserved")
    lo, hi = r["cell"]
    if not lo <= cell <= hi:
        raise ValueError(f"{rat} {r['cell_name']} out of range")
    if unit is not None:
        if r["unit"] is None:
            return  # GSM 'unit' carries no standardised meaning in the OpenCelliD export; ignored
        lo, hi = r["unit"]
        if not lo <= unit <= hi:
            raise ValueError(f"{rat} {r['unit_name']} out of range {lo}-{hi}")
