"""Tamper-evident hash chaining for append-only logs (audit + custody)."""
from __future__ import annotations

import hashlib
import json
from typing import Any

GENESIS = "0" * 64

# PostgreSQL advisory-lock keys shared with the Laravel gateway (gateway/app/Support/HashChain.php).
# Both writers take the same transaction-scoped lock before reading the chain head, so the
# Python engine and the PHP gateway can never fork a chain by appending concurrently.
LOCK_AUDIT = 0x43474155      # "CGAU"
LOCK_CUSTODY = 0x43474355    # "CGCU" (second key = evidence id)


def lock_chain(db, key: int, sub: int | None = None) -> None:
    """Serialize chain appends across processes (no-op on SQLite, whose writers are serialized)."""
    if db.get_bind().dialect.name != "postgresql":
        return
    from sqlalchemy import text
    if sub is None:
        db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": key})
    else:
        db.execute(text("SELECT pg_advisory_xact_lock(:k, :s)"), {"k": key, "s": sub})


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode()


def chain_hash(previous_hash: str, record: dict) -> str:
    return hashlib.sha256(previous_hash.encode() + canonical(record)).hexdigest()
