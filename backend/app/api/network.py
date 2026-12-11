import csv
import io

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session, joinedload

from app.api.deps import admin, viewer
from app.core.audit import audit
from app.core.config import get_settings
from app.core.db import get_db
from app.core.timeutil import iso
from app.ingestion import opencellid
from app.models import Cell, CellSite, NetworkSource
from app.rf.link import bearing_deg, haversine_m

router = APIRouter(prefix="/api/network", tags=["network"])

PCI_NOTE = ("PCI is a reused physical-layer identifier (LTE 0-503, NR 0-1007); it is NOT globally unique. "
            "The global identity is PLMN + ECI (LTE, 28-bit) or NCI (NR, 36-bit).")


def cell_dict(c: Cell) -> dict:
    d = {k: getattr(c, k) for k in ("id", "site_id", "rat", "mcc", "mnc", "lac_tac", "cell_identity", "node_id",
                                    "local_cell_id", "pci", "band", "arfcn", "dl_freq_mhz", "bandwidth_mhz",
                                    "azimuth_deg", "tx_power_dbm", "data_status")}
    d["last_updated"] = iso(c.last_updated)
    d["plmn"] = f"{c.mcc}-{c.mnc}"
    d["area_code_kind"] = "TAC" if c.rat in ("4G", "5G") else "LAC"
    d["identity_kind"] = {"4G": "ECI (28-bit)", "5G": "NCI (36-bit)", "3G": "UC-Id", "2G": "CI"}[c.rat]
    d["channel_kind"] = {"4G": "EARFCN", "5G": "NR-ARFCN", "3G": "UARFCN", "2G": "ARFCN"}[c.rat]
    d["pci_kind"] = {"4G": "PCI", "5G": "PCI", "3G": "PSC", "2G": "BSIC"}[c.rat]
    return d


def site_dict(s: CellSite, with_cells=True) -> dict:
    d = {"id": s.id, "site_label": s.site_label, "latitude": s.latitude, "longitude": s.longitude, "crs": s.crs,
         "coord_precision_m": s.coord_precision_m, "height_m": s.height_m, "data_status": s.data_status,
         "observed_at": iso(s.observed_at),
         "source": {"id": s.source.id, "name": s.source.name, "type": s.source.source_type,
                    "trust_level": s.source.trust_level, "license": s.source.license_or_authority_ref}}
    d["rats"] = sorted({c.rat for c in s.cells})
    if with_cells:
        d["cells"] = [cell_dict(c) for c in s.cells]
    return d


@router.get("/sources")
def sources(db: Session = Depends(get_db), _=Depends(viewer)):
    return [{"id": s.id, "name": s.name, "source_type": s.source_type, "provider": s.provider,
             "license_or_authority_ref": s.license_or_authority_ref, "trust_level": s.trust_level,
             "last_sync": iso(s.last_sync), "notes": s.notes} for s in db.query(NetworkSource).all()]


@router.get("/sites")
def sites(rat: str | None = None, mcc: str | None = None, mnc: str | None = None, status: str | None = None,
          source_id: int | None = None, band: str | None = None,
          bbox: str | None = Query(None, description="minLon,minLat,maxLon,maxLat"),
          db: Session = Depends(get_db), _=Depends(viewer)):
    q = db.query(CellSite).options(joinedload(CellSite.cells), joinedload(CellSite.source))
    if status:
        q = q.filter(CellSite.data_status == status)
    if source_id:
        q = q.filter(CellSite.source_id == source_id)
    if bbox:
        try:
            a, b, c, d = (float(x) for x in bbox.split(","))
        except ValueError:
            raise HTTPException(422, "bbox must be minLon,minLat,maxLon,maxLat") from None
        q = q.filter(CellSite.longitude.between(a, c), CellSite.latitude.between(b, d))
    out = []
    for s in q.all():
        cells = [c for c in s.cells if (not rat or c.rat == rat) and (not mcc or c.mcc == mcc)
                 and (not mnc or c.mnc == mnc) and (not band or c.band == band)]
        if (rat or mcc or mnc or band) and not cells:
            continue
        d = site_dict(s, with_cells=False)
        d["cell_count"] = len(cells)
        out.append(d)
    return out


@router.get("/sites/{site_id}")
def site(site_id: int, db: Session = Depends(get_db), _=Depends(viewer)):
    s = db.get(CellSite, site_id)
    if not s:
        raise HTTPException(404, "site not found")
    d = site_dict(s)
    nearby = []
    for o in db.query(CellSite).filter(CellSite.id != s.id).all():
        dist = float(haversine_m(s.latitude, s.longitude, o.latitude, o.longitude))
        if dist <= 3000:
            nearby.append({"id": o.id, "site_label": o.site_label, "distance_m": round(dist, 1),
                           "bearing_deg": round(float(bearing_deg(s.latitude, s.longitude, o.latitude, o.longitude)), 1),
                           "data_status": o.data_status, "latitude": o.latitude, "longitude": o.longitude})
    d["nearby_sites"] = sorted(nearby, key=lambda x: x["distance_m"])[:8]
    d["notes"] = [PCI_NOTE, "Distances are great-circle (haversine, WGS-84 mean radius) between recorded site "
                            "coordinates and inherit their stated precision."]
    return d


@router.get("/cells/{cell_id}")
def cell(cell_id: int, db: Session = Depends(get_db), _=Depends(viewer)):
    c = db.get(Cell, cell_id)
    if not c:
        raise HTTPException(404, "cell not found")
    d = cell_dict(c)
    d["site"] = site_dict(c.site, with_cells=False)
    same_pci = db.query(Cell).filter(Cell.pci == c.pci, Cell.rat == c.rat, Cell.id != c.id).all()
    d["pci_reuse"] = [{"cell_id": o.id, "site_label": o.site.site_label, "cell_identity": o.cell_identity,
                       "distance_m": round(float(haversine_m(c.site.latitude, c.site.longitude, o.site.latitude,
                                                             o.site.longitude)), 1)} for o in same_pci]
    d["notes"] = [PCI_NOTE]
    return d


@router.get("/stats")
def stats(db: Session = Depends(get_db), _=Depends(viewer)):
    cells = db.query(Cell).all()
    by = lambda attr: {k: sum(1 for c in cells if getattr(c, attr) == k) for k in sorted({getattr(c, attr) for c in cells})}  # noqa: E731
    return {"sites": db.query(CellSite).count(), "cells": len(cells), "by_rat": by("rat"), "by_band": by("band"),
            "by_status": {s: db.query(CellSite).filter(CellSite.data_status == s).count()
                          for s in ("VERIFIED_SOURCE", "DERIVED", "ESTIMATED", "SIMULATED")}}


@router.post("/import/opencellid")
async def import_ocid(file: UploadFile = File(...), license_ref: str = Query(..., min_length=3),
                      db: Session = Depends(get_db), user=Depends(admin)):
    raw = await file.read()
    if len(raw) > get_settings().max_upload_mb * 2**20:
        raise HTTPException(413, "file too large")
    try:
        rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))
        res = opencellid.import_rows(db, rows, license_ref, file.filename or "upload.csv")
    except (UnicodeDecodeError, ValueError, KeyError) as e:
        raise HTTPException(422, f"invalid OpenCelliD CSV: {e}") from None
    audit(db, user.username, "import_opencellid", "network_source", res["source_id"], detail=res)
    return res
