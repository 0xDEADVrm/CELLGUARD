#!/usr/bin/env python3
"""Cut an OpenCelliD CSV (e.g. the per-country file `404.csv.gz` for India) down to the area you monitor,
so it can be imported under Settings & Admin → Import OpenCelliD CSV (upload limit 50 MB by default).

    python tools/filter_opencellid.py 404.csv.gz my_area.csv --bbox 12.90,77.52,13.05,77.68
    python tools/filter_opencellid.py 404.csv.gz my_area.csv --center 12.9716,77.5946 --radius-km 5 --mnc 45

Standard library only. The country files have no header row; the output always has one. The data are
crowdsourced (CC BY-SA 4.0, attribute OpenCelliD) and their positions are estimates.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import math
import sys

COLUMNS = ["radio", "mcc", "net", "area", "cell", "unit", "lon", "lat", "range", "samples", "changeable", "created",
           "updated", "averageSignal"]


def _pair(s: str) -> list[float]:
    return [float(x) for x in s.split(",")]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src", help="OpenCelliD CSV or .csv.gz")
    ap.add_argument("dst", help="output CSV")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--bbox", type=_pair, help="lat_min,lon_min,lat_max,lon_max")
    g.add_argument("--center", type=_pair, help="lat,lon (with --radius-km)")
    ap.add_argument("--radius-km", type=float, default=5.0)
    ap.add_argument("--mcc", type=int)
    ap.add_argument("--mnc", type=int)
    ap.add_argument("--radio", help="comma list, e.g. LTE,NR")
    a = ap.parse_args(argv)
    radios = {r.strip().upper() for r in a.radio.split(",")} if a.radio else None
    opener = gzip.open if a.src.endswith(".gz") else open
    kept = seen = 0
    with opener(a.src, "rt", encoding="utf-8", newline="") as f, open(a.dst, "w", encoding="utf-8", newline="") as out:
        first = f.readline()
        header = first.strip().split(",")[0] == "radio"
        rows = csv.reader(f) if header else csv.reader([first, *f])
        w = csv.writer(out)
        w.writerow(COLUMNS)
        for row in rows:
            seen += 1
            if len(row) < 9:
                continue
            try:
                lon, lat = float(row[6]), float(row[7])
                mcc, net = int(row[1]), int(row[2])
            except ValueError:
                continue
            if (a.mcc is not None and mcc != a.mcc) or (a.mnc is not None and net != a.mnc):
                continue
            if radios and row[0].upper() not in radios:
                continue
            if a.bbox:
                la0, lo0, la1, lo1 = a.bbox
                if not (la0 <= lat <= la1 and lo0 <= lon <= lo1):
                    continue
            else:
                la, lo = a.center
                dy = math.radians(lat - la) * 6371.0
                dx = math.radians(lon - lo) * 6371.0 * math.cos(math.radians(la))
                if math.hypot(dx, dy) > a.radius_km:
                    continue
            w.writerow((row + [""] * 14)[:14])
            kept += 1
    print(f"kept {kept} of {seen} cells → {a.dst}", file=sys.stderr)
    return 0 if kept else 1


if __name__ == "__main__":
    sys.exit(main())
