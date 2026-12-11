"""Export fixtures for the Laravel gateway's PHPUnit suite (gateway/tests/fixtures/).

* schema.sqlite.sql — the engine-owned schema (SQLAlchemy metadata compiled for SQLite), so the
  gateway tests run against exactly the tables the engine creates.
* vectors.json — cross-language vectors produced by the *Python* implementation: canonical JSON,
  chain hashes, audit/custody records, an HS256 JWT and an Argon2id PHC hash. The PHP suite must
  reproduce/accept every one of them.

Run from backend/:  python -m scripts.export_gateway_fixtures
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import jwt
from sqlalchemy.dialects import sqlite
from sqlalchemy.schema import CreateIndex, CreateTable

import app.models  # noqa: F401  (registers tables)
from app.core.audit import _record as audit_record
from app.core.db import Base
from app.core.hashchain import GENESIS, canonical, chain_hash
from app.core.security import hash_password
from app.core.timeutil import iso

OUT = Path(__file__).resolve().parents[2] / "gateway" / "tests" / "fixtures"
JWT_SECRET = "vector-secret-0123456789abcdef0123456789"


def schema_sql() -> str:
    d = sqlite.dialect()
    parts = []
    for t in Base.metadata.sorted_tables:
        parts.append(str(CreateTable(t).compile(dialect=d)).strip() + ";")
        for ix in t.indexes:
            parts.append(str(CreateIndex(ix).compile(dialect=d)).strip() + ";")
    return "\n\n".join(parts) + "\n"


def vectors() -> dict:
    values = [
        {}, [], {"b": 1, "a": [1, 2, {"z": None, "y": True}]}, "path/with/slashes", "naïve café — ✓ 𝄞",
        "ctrl\n\t\"q\"\\\x01\x7f", 0, -17, 2**53 + 1, 1.0, 0.1, -2.5, 1e16, 1.5e-7, 1e-05, 123456.789,
        {"nested": {"empty": {}, "list": [], "deep": {"k": [0.25, "x"]}}}, {"10": "a", "9": "b", "B": 1, "a": 2},
    ]
    canon = [{"value": v, "canonical": canonical(v).decode()} for v in values]
    ts0 = datetime(2026, 12, 11, 9, 30, 0, tzinfo=UTC)
    ts1 = datetime(2026, 12, 11, 9, 30, 0, 123456, tzinfo=UTC)
    audits, prev = [], GENESIS
    for i, (ts, detail) in enumerate([(ts0, {}), (ts1, {"ip": "127.0.0.1"}), (ts1, {"match": False, "score": 0.25})]):
        rec = audit_record("admin", "test_action", "case_record", str(i + 1) if i else None, "success", detail, ts)
        h = chain_hash(prev, rec)
        audits.append({"record": rec, "previous": prev, "hash": h, "ts_iso": iso(ts),
                       "ts_sqlite": ts.strftime("%Y-%m-%d %H:%M:%S.%f")})
        prev = h
    custody_rec = {"evidence_id": 7, "actor": "investigator", "action": "acquired", "ts": iso(ts1),
                   "notes": "Acquired via upload; stored read-only", "hash_at_event": "ab" * 32}
    token = jwt.encode({"sub": "analyst", "role": "analyst", "iat": 1765000000, "exp": 4102444800, "iss": "cellguard"},
                       JWT_SECRET, algorithm="HS256")
    return {"canonical": canon, "audit_chain": audits,
            "custody": {"record": custody_rec, "previous": GENESIS, "hash": chain_hash(GENESIS, custody_rec)},
            "jwt": {"secret": JWT_SECRET, "token": token, "sub": "analyst", "role": "analyst"},
            "argon2id": {"password": "Vector-Password-42", "hash": hash_password("Vector-Password-42")}}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "schema.sqlite.sql").write_text(schema_sql())
    (OUT / "vectors.json").write_text(json.dumps(vectors(), indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {OUT}/schema.sqlite.sql and vectors.json")


if __name__ == "__main__":
    main()
