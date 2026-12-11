"""OpenCelliD-format CSV importer (public, CC BY-SA 4.0 crowdsourced dataset).

Columns: radio,mcc,net,area,cell,unit,lon,lat,range,samples,changeable,created,updated,averageSignal
Crowdsourced positions are *estimates* of cell location derived from measurements, so imported
sites are labelled ESTIMATED with precision = reported `range` (m). Unknown columns are ignored,
rows failing validation are rejected and counted, never silently coerced. Validation covers
PLMN format, per-RAT identifier ranges (LAC/TAC, CI/ECI/NCI, PSC/PCI), coordinates, precision,
timestamp and duplicate global identities. Limitation: the CSV stores MNC as an integer, so a
3-digit MNC with a leading zero (e.g. "010") cannot be distinguished from a 2-digit one.
"""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.ingestion.identifiers import split_eci, validate_cell_identifiers, validate_plmn
from app.models import Cell, CellSite, NetworkSource

RADIO = {"GSM": "2G", "UMTS": "3G", "LTE": "4G", "NR": "5G"}


def import_rows(db: Session, rows: list[dict], license_ref: str, filename: str) -> dict:
    src = NetworkSource(name=f"OpenCelliD import: {filename} @ {datetime.now(UTC).isoformat(timespec='seconds')}",
                        source_type="public", provider="OpenCelliD (Unwired Labs)", license_or_authority_ref=license_ref,
                        trust_level="medium", notes="Crowdsourced estimated cell positions")
    db.add(src)
    db.flush()
    ok, rejected, reasons = 0, 0, {}
    for r in rows:
        try:
            rat = RADIO[r["radio"].strip().upper()]
            mcc, mnc = r["mcc"].strip().zfill(3), r["net"].strip().zfill(2)
            validate_plmn(mcc, mnc)
            area, cell = int(r["area"]), int(r["cell"])
            unit = int(r["unit"]) if (r.get("unit") or "").strip() not in ("", "-1") else None
            validate_cell_identifiers(rat, area, cell, unit)
            if rat == "2G":
                unit = None
            lat, lon = float(r["lat"]), float(r["lon"])
            if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
                raise ValueError("coordinates out of range or null island")
            rng = float(r.get("range") or 0)
            if rng <= 0:
                raise ValueError("missing/invalid range (location precision)")
            if not r.get("updated"):
                raise ValueError("missing updated timestamp")
            updated = datetime.fromtimestamp(int(r["updated"]), UTC)
            if db.query(Cell.id).filter_by(mcc=mcc, mnc=mnc, rat=rat, cell_identity=cell).first():
                raise ValueError("duplicate global cell identity (already present)")
            node_id, local_id = split_eci(cell) if rat == "4G" else (None, None)
            site = CellSite(site_label=f"OCID-{rat}-{r['cell']}", latitude=lat, longitude=lon,
                            coord_precision_m=rng, source_id=src.id, observed_at=updated,
                            data_status="ESTIMATED", height_m=30.0)
            db.add(site)
            db.flush()
            db.add(Cell(site_id=site.id, rat=rat, mcc=mcc, mnc=mnc, lac_tac=area, cell_identity=cell,
                        node_id=node_id, local_cell_id=local_id, pci=unit, band="unknown",
                        data_status="ESTIMATED", last_updated=updated))
            db.flush()  # so duplicates later in the same file are detected
            ok += 1
        except (KeyError, ValueError) as e:
            rejected += 1
            reasons[str(e)[:60]] = reasons.get(str(e)[:60], 0) + 1
    db.commit()
    return {"source_id": src.id, "imported": ok, "rejected": rejected, "reject_reasons": reasons}
