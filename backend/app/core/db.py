from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings


class Base(DeclarativeBase):
    pass


_settings = get_settings()
_connect_args = {"check_same_thread": False} if _settings.database_url.startswith("sqlite") else {}
engine = create_engine(_settings.database_url, connect_args=_connect_args, pool_pre_ping=True)

if _settings.database_url.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _):  # pragma: no cover - trivial
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def init_db() -> None:
    """Create tables; on PostgreSQL also apply PostGIS spatial columns and append-only triggers."""
    import logging
    import re
    from pathlib import Path

    from sqlalchemy import text

    import app.models  # noqa: F401  (register models)

    from app.core.migrations import migrate

    Base.metadata.create_all(engine)
    migrate(engine)  # additive v2.4+ column changes for databases created by earlier versions
    if engine.dialect.name != "postgresql":
        return
    sql = (Path(__file__).resolve().parents[2] / "scripts" / "postgis_init.sql").read_text()
    with engine.begin() as conn:
        for stmt in re.split(r"(?m)^--;;\s*$", sql):
            body = "\n".join(line for line in stmt.splitlines() if not line.strip().startswith("--")).strip()
            if body:
                conn.execute(text(body))
    logging.getLogger("cellguard").info("postgis_init applied")


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
