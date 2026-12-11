"""Device registry and token authentication for live sensors."""
from __future__ import annotations

import hashlib
import hmac
import secrets

from fastapi import Header, HTTPException, Request
from sqlalchemy.orm import Session

from app.core.security import client_ip
from app.core.timeutil import iso, utcnow
from app.models import LiveDevice, NetworkSource

TOKEN_PREFIX = "cgd_"
ONLINE_WINDOW_S = 90


def new_token() -> tuple[str, str]:
    """Return (token, sha256-hex). The token is shown once; only the hash is stored."""
    tok = TOKEN_PREFIX + secrets.token_urlsafe(32)
    return tok, hashlib.sha256(tok.encode()).hexdigest()


def authenticate(db: Session, request: Request, token: str | None) -> LiveDevice:
    if not token or not token.startswith(TOKEN_PREFIX):
        raise HTTPException(401, "missing or malformed device token")
    h = hashlib.sha256(token.encode()).hexdigest()
    dev = db.query(LiveDevice).filter(LiveDevice.token_sha256 == h).first()
    if not dev or not hmac.compare_digest(dev.token_sha256, h):
        raise HTTPException(401, "unknown device token")
    if not dev.is_active:
        raise HTTPException(403, "device disabled")
    dev.last_seen_at = utcnow()
    dev.last_ip = client_ip(request)
    return dev


def device_token(x_device_token: str | None = Header(default=None)) -> str | None:
    return x_device_token


def live_source(db: Session) -> NetworkSource:
    src = db.query(NetworkSource).filter(NetworkSource.name == "Live device observations").first()
    if not src:
        src = NetworkSource(name="Live device observations", source_type="live", provider="Registered CELLGUARD sensors",
                            license_or_authority_ref="Per-device authorization_ref (see live_device)", trust_level="medium",
                            notes="Receive-only handset modem reports and SDR sweeps from registered devices. Positions of "
                                  "cells first seen live are the observing device's location, not the tower's.")
        db.add(src)
        db.flush()
    return src


def device_dict(d: LiveDevice, now=None) -> dict:
    now = now or utcnow()
    last = d.last_seen_at
    if last is not None and last.tzinfo is None:
        from datetime import UTC
        last = last.replace(tzinfo=UTC)
    online = bool(last and (now - last).total_seconds() <= ONLINE_WINDOW_S and d.is_active)
    return {"id": d.id, "name": d.name, "kind": d.kind, "token_hint": d.token_hint, "authorization_ref": d.authorization_ref,
            "owner": d.owner, "latitude": d.latitude, "longitude": d.longitude,
            "position_precision_m": d.position_precision_m, "notes": d.notes, "is_active": d.is_active,
            "created_at": iso(d.created_at), "last_seen_at": iso(d.last_seen_at), "last_ip": d.last_ip,
            "records_received": d.records_received, "online": online}
