import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="cellguard-test-")
os.environ.setdefault("CELLGUARD_ENV", "test")
# Set CELLGUARD_TEST_DATABASE_URL (e.g. postgresql+psycopg://...) to run the suite on PostgreSQL/PostGIS.
# WARNING: the test database is dropped and recreated.
os.environ["CELLGUARD_DATABASE_URL"] = os.environ.get("CELLGUARD_TEST_DATABASE_URL", f"sqlite:///{_tmp}/test.db")
os.environ["CELLGUARD_EVIDENCE_DIR"] = f"{_tmp}/evidence"
os.environ["CELLGUARD_REPORT_DIR"] = f"{_tmp}/reports"
os.environ["CELLGUARD_KEYS_DIR"] = f"{_tmp}/keys"
os.environ["CELLGUARD_JWT_SECRET"] = "test-secret-not-for-production-use-0123456789"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.db import Base, SessionLocal, engine, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed_network, seed_users  # noqa: E402


@pytest.fixture(scope="session")
def client():
    Base.metadata.drop_all(engine)
    init_db()
    db = SessionLocal()
    seed_users(db)
    seed_network(db, 7, hours=24, step_min=60)
    db.close()
    with TestClient(app) as c:
        yield c


def _token(client, user, pw):
    return {"Authorization": "Bearer " + client.post("/api/auth/login", json={"username": user, "password": pw}).json()["access_token"]}


@pytest.fixture(scope="session")
def admin_h(client):
    return _token(client, "admin", "CellGuard!Admin2026")


@pytest.fixture(scope="session")
def viewer_h(client):
    return _token(client, "viewer", "CellGuard!Demo2026")


@pytest.fixture(scope="session")
def inv_h(client):
    return _token(client, "investigator", "CellGuard!Demo2026")
