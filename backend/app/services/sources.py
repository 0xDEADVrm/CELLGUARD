"""Built-in provenance records for data CELLGUARD itself produces or receives.

A fresh installation has no data sources; these are created on first use so every
capture still points to an honest source record.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models import NetworkSource

_BUILTIN = {
    "synthetic": dict(name="CELLGUARD synthetic generator", source_type="synthetic", provider="CELLGUARD generator",
                      license_or_authority_ref="Generated data — no external licence required", trust_level="high",
                      notes="Software-generated signals and telemetry (SIMULATED); test PLMN 001-01; no receiver involved"),
    "lab": dict(name="Authorized lab recordings", source_type="lab", provider="Institution lab (uploads)",
                license_or_authority_ref="Uploader must cite written authorization per upload", trust_level="medium",
                notes="Receive-only IQ recordings uploaded by analysts"),
}


def builtin_source(db: Session, kind: str) -> NetworkSource:
    spec = _BUILTIN[kind]
    src = db.query(NetworkSource).filter(NetworkSource.name == spec["name"]).first()
    if src is None and kind == "synthetic":  # databases created by v2.1 or earlier
        src = db.query(NetworkSource).filter(NetworkSource.source_type == "synthetic").first()
    if src is None:
        src = NetworkSource(**spec)
        db.add(src)
        db.flush()
    return src
