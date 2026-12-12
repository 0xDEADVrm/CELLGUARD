"""Versioned, additive schema migrations (SQLite and PostgreSQL).

CELLGUARD's engine owns the schema. ``Base.metadata.create_all`` creates *missing tables* but never changes an
existing table, so a database created by an earlier version would never receive new columns. Every schema
change from v2.4 on is therefore a numbered migration here:

* migrations only **add** (columns, tables, indexes); they never drop, rename or rewrite user data, so the
  previous release keeps working against an upgraded database (it ignores the new columns) — see
  docs/MIGRATIONS.md for upgrade and rollback;
* each step checks the live schema first, so it is idempotent and safe on a fresh database where
  ``create_all`` already created the new columns;
* applied steps are recorded in ``schema_migration`` with a checksum of their definition, so an edited
  migration is detected instead of silently diverging.

Run automatically by ``init_db()``; ``python -m app.setup --migration-status`` / ``--migrate`` from the CLI.
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Engine

log = logging.getLogger("cellguard")


@dataclass(frozen=True)
class Migration:
    version: str
    name: str
    add_columns: dict[str, list[tuple[str, str, str]]] = field(default_factory=dict)  # table -> (col, sqlite, pg)
    indexes: list[tuple[str, str, str, bool]] = field(default_factory=list)  # (name, table, columns, unique)

    @property
    def checksum(self) -> str:
        body = json.dumps({"v": self.version, "n": self.name, "c": self.add_columns, "i": self.indexes},
                          sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(body.encode()).hexdigest()


TS = ("DATETIME", "TIMESTAMP WITH TIME ZONE")

MIGRATIONS: list[Migration] = [
    Migration("0001", "v2.3.2 baseline (schema as created by create_all up to v2.3.2)"),
    Migration(
        "0002", "v2.4 live pipeline provenance, agent health and token expiry",
        add_columns={
            "live_device": [
                ("last_heartbeat_at", *TS), ("agent_version", "VARCHAR(32)", "VARCHAR(32)"),
                ("diagnostics", "JSON", "JSON"), ("clock_offset_s", "FLOAT", "DOUBLE PRECISION"),
                ("last_seq", "BIGINT", "BIGINT"), ("token_expires_at", *TS),
            ],
            "live_cell_observation": [
                ("event_id", "VARCHAR(64)", "VARCHAR(64)"), ("seq", "BIGINT", "BIGINT"),
                ("schema_version", "INTEGER", "INTEGER"), ("batch_id", "VARCHAR(64)", "VARCHAR(64)"),
                ("measurement_source", "VARCHAR(16)", "VARCHAR(16)"),
                ("location_source", "VARCHAR(16)", "VARCHAR(16)"),
                ("location_age_s", "FLOAT", "DOUBLE PRECISION"),
                ("validation_status", "VARCHAR(32)", "VARCHAR(32)"), ("validation_warnings", "JSON", "JSON"),
                ("ingest_latency_ms", "FLOAT", "DOUBLE PRECISION"),
                ("raw_record_id", "INTEGER REFERENCES live_raw_record(id)", "INTEGER REFERENCES live_raw_record(id)"),
                ("transition", "VARCHAR(32)", "VARCHAR(32)"),
            ],
        },
        indexes=[("uq_live_obs_event_id", "live_cell_observation", "event_id", True),
                 ("ix_live_obs_batch_id", "live_cell_observation", "batch_id", False),
                 ("ix_live_obs_device_seq", "live_cell_observation", "device_id, seq", False)],
    ),
]


def _ensure_table(conn: Connection) -> None:
    from app.models import SchemaMigration
    SchemaMigration.__table__.create(conn, checkfirst=True)


def applied(engine: Engine) -> dict[str, dict]:
    with engine.begin() as conn:
        _ensure_table(conn)
        rows = conn.execute(text("SELECT version, name, checksum, applied_at FROM schema_migration")).all()
    return {r[0]: {"name": r[1], "checksum": r[2], "applied_at": str(r[3])} for r in rows}


def status(engine: Engine) -> list[dict]:
    done = applied(engine)
    out = []
    for m in MIGRATIONS:
        d = done.get(m.version)
        out.append({"version": m.version, "name": m.name, "applied": d is not None,
                    "applied_at": d["applied_at"] if d else None,
                    "checksum_ok": None if d is None else d["checksum"] == m.checksum})
    return out


def _apply(conn: Connection, m: Migration) -> list[str]:
    pg = conn.dialect.name == "postgresql"
    insp = inspect(conn)
    tables = set(insp.get_table_names())
    did = []
    for table, cols in m.add_columns.items():
        if table not in tables:
            continue  # create_all will create it complete
        have = {c["name"] for c in insp.get_columns(table)}
        for name, sqlite_type, pg_type in cols:
            if name not in have:
                conn.execute(text(f'ALTER TABLE {table} ADD COLUMN "{name}" {pg_type if pg else sqlite_type}'))
                did.append(f"{table}.{name}")
    insp = inspect(conn)
    for name, table, columns, unique in m.indexes:
        if table not in tables:
            continue
        idx = insp.get_indexes(table)
        cols = [c.strip() for c in columns.split(",")]
        same = [i for i in idx if list(i["column_names"]) == cols and (bool(i.get("unique")) or not unique)]
        uniq = [list(u["column_names"]) for u in insp.get_unique_constraints(table)]
        if any(i["name"] == name for i in idx) or same or (unique and cols in uniq) or (not unique and cols in uniq):
            continue
        conn.execute(text(f"CREATE {'UNIQUE ' if unique else ''}INDEX IF NOT EXISTS {name} ON {table} ({columns})"))
        did.append(f"index {name}")
    return did


def migrate(engine: Engine) -> list[dict]:
    """Apply pending migrations in order; returns what was applied. Raises if an applied migration changed."""
    from app.core.timeutil import utcnow
    done = applied(engine)
    report = []
    for m in MIGRATIONS:
        if m.version in done:
            if done[m.version]["checksum"] != m.checksum:
                raise RuntimeError(f"migration {m.version} was edited after it was applied (checksum mismatch)")
            continue
        with engine.begin() as conn:
            changes = _apply(conn, m)
            conn.execute(text("INSERT INTO schema_migration (version, name, checksum, applied_at) "
                              "VALUES (:v, :n, :c, :t)"), {"v": m.version, "n": m.name, "c": m.checksum, "t": utcnow()})
        log.info("migration %s applied: %s", m.version, ", ".join(changes) or "no changes needed")
        report.append({"version": m.version, "name": m.name, "changes": changes})
    return report
