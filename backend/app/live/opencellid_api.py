"""Refresh the reference tower list from the OpenCelliD public API (``cell/getInArea``).

OpenCelliD positions are crowdsourced *estimates* (CC BY-SA 4.0, attribution "OpenCelliD Project");
imported sites are labelled ESTIMATED with precision = the reported ``range``. The API key is read
from CELLGUARD_OPENCELLID_KEY and never logged, stored or returned. Records are mapped to the
OpenCelliD CSV layout so the validated importer (app.ingestion.opencellid) is reused unchanged.
"""
from __future__ import annotations

import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request

from app.core.config import get_settings

PAGE = 50
MAX_PAGES = 20
# Each request covers at most 4 km² (e.g. 2 km × 2 km). This is CELLGUARD's own conservative cap; OpenCelliD
# enforces its own limit too, and its error message is passed through if it refuses a box.
MAX_AREA_M2 = 4_000_000.0


def _get(url: str, timeout: float = 20.0) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "CELLGUARD/2.1 (receive-only research platform)",
                                               "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (fixed https URL from settings)
        return json.loads(r.read().decode("utf-8"))


def to_csv_row(c: dict, fetched_at: int) -> dict:
    """Map an API cell (lac/tac, cellid/cid, unit/pci/psc variants) to the CSV column names."""
    radio = str(c.get("radio", "")).upper()
    area = c.get("lac", c.get("tac", c.get("area")))
    cell = c.get("cellid", c.get("cid", c.get("cell")))
    unit = c.get("unit", c.get("pci", c.get("psc")))
    return {"radio": radio, "mcc": str(c.get("mcc", "")), "net": str(c.get("mnc", c.get("net", ""))),
            "area": "" if area is None else str(area), "cell": "" if cell is None else str(cell),
            "unit": "" if unit in (None, "") else str(unit), "lon": str(c.get("lon", "")), "lat": str(c.get("lat", "")),
            "range": str(c.get("range", "")), "samples": str(c.get("samples", "")),
            "updated": str(c.get("updated") or fetched_at)}


def bbox_area_m2(lat_min: float, lon_min: float, lat_max: float, lon_max: float) -> float:
    """Area of a latitude/longitude box on a sphere of radius 6 371 km (exact for the sphere)."""
    r = 6_371_000.0
    return r * r * math.radians(lon_max - lon_min) * abs(math.sin(math.radians(lat_max)) - math.sin(math.radians(lat_min)))


def fetch_area(lat_min: float, lon_min: float, lat_max: float, lon_max: float, mcc: int | None = None,
               mnc: int | None = None, getter=None) -> tuple[list[dict], dict]:
    getter = getter or _get
    s = get_settings()
    if not s.opencellid_key:
        raise PermissionError("CELLGUARD_OPENCELLID_KEY is not configured")
    if not (-90 <= lat_min < lat_max <= 90 and -180 <= lon_min < lon_max <= 180):
        raise ValueError("invalid bounding box")
    if bbox_area_m2(lat_min, lon_min, lat_max, lon_max) > MAX_AREA_M2:
        raise ValueError("bounding box too large: split it into areas of at most 4 km² (e.g. 2 km × 2 km)")
    rows, pages, now = [], 0, int(time.time())
    total = None
    for page in range(MAX_PAGES):
        q = {"key": s.opencellid_key, "BBOX": f"{lat_min},{lon_min},{lat_max},{lon_max}", "format": "json",
             "limit": PAGE, "offset": page * PAGE}
        if mcc is not None:
            q["mcc"] = mcc
        if mnc is not None:
            q["mnc"] = mnc
        try:
            data = getter(f"{s.opencellid_url}?{urllib.parse.urlencode(q)}")
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"OpenCelliD returned HTTP {e.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise RuntimeError(f"OpenCelliD unreachable: {getattr(e, 'reason', e)}") from None
        if not isinstance(data, dict):
            raise RuntimeError("unexpected OpenCelliD response")
        if "error" in data or data.get("code") not in (None, 0):
            raise RuntimeError(f"OpenCelliD error: {str(data.get('error') or data.get('code'))[:120]}")
        cells = data.get("cells") or []
        pages += 1
        total = data.get("count", total)
        rows += [to_csv_row(c, now) for c in cells]
        if len(cells) < PAGE or (total is not None and len(rows) >= int(total)):
            break
    return rows, {"pages": pages, "reported_count": total, "received": len(rows)}
