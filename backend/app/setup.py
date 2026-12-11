"""Fresh production-style install: schema + ONE administrator. No demo accounts, no synthetic data.

    CELLGUARD_ADMIN_PASSWORD='…' python -m app.setup --admin admin
    python -m app.setup --admin admin          # prompts for the password (twice)

Afterwards the database is empty: add users (Settings & Admin), register live sensors (Live Monitor),
import or fetch reference towers (OpenCelliD) and, when wanted, train the anomaly models (AI Anomaly
Detection → Evaluate: trained on the documented synthetic training protocol and labelled as such).
Refuses to run when users already exist, so it can never overwrite an installation.
"""
from __future__ import annotations

import argparse
import getpass
import os
import re
import sys

from app.core.audit import audit
from app.core.config import get_settings
from app.core.db import SessionLocal, init_db
from app.core.security import hash_password
from app.models import SystemSetting, User

# Passwords that appeared in earlier public versions of this project: never accept them.
PUBLISHED = {"CellGuard!Admin2026", "CellGuard!Demo2026"}

RETENTION = {"alerts_days": 365, "measurements_days": 180, "audit_days": 2555, "activity_days": 365,
             "evidence": "retain until case closed + legal hold review"}


def _password(env_value: str | None) -> str:
    if env_value:
        return env_value
    if not sys.stdin.isatty():
        raise SystemExit("set CELLGUARD_ADMIN_PASSWORD or run interactively")
    p1 = getpass.getpass("New admin password (min 12 chars): ")
    if p1 != getpass.getpass("Repeat: "):
        raise SystemExit("passwords differ")
    return p1


def setup(admin: str, password: str) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,64}", admin):
        raise SystemExit("admin username: 3-64 of A-Z a-z 0-9 _ . -")
    if len(password) < 12:
        raise SystemExit("admin password must be at least 12 characters")
    init_db()
    db = SessionLocal()
    try:
        if db.query(User).count():
            raise SystemExit("users already exist: refusing to touch an existing installation")
        db.add(User(username=admin, role="admin", password_hash=hash_password(password)))
        if not db.get(SystemSetting, "retention_policy"):
            db.add(SystemSetting(key="retention_policy", value=RETENTION, updated_by="setup"))
        db.add(SystemSetting(key="installation", value={"mode": "live", "demo_data": False}, updated_by="setup"))
        db.commit()
        audit(db, "setup", "fresh_install", "system", detail={"admin": admin, "demo_data": False})
        return {"admin": admin, "database": str(get_settings().database_url).split("@")[-1]}
    finally:
        db.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--admin", default="admin")
    a = ap.parse_args()
    env_pw = os.environ.get("CELLGUARD_ADMIN_PASSWORD")
    if env_pw in PUBLISHED:
        raise SystemExit("refusing a formerly published default password; choose your own")
    r = setup(a.admin, _password(env_pw))
    print(f"CELLGUARD fresh install ready: administrator '{r['admin']}' created, no demo data ({r['database']}).")
    print("Next: start the engine + gateway, sign in, create users, register sensors in Live Monitor.")


if __name__ == "__main__":
    main()
