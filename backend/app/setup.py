"""Fresh production-style install: schema + ONE administrator. No demo accounts, no synthetic data.

    CELLGUARD_ADMIN_PASSWORD='…' python -m app.setup --admin admin
    python -m app.setup --admin admin          # prompts for the password (twice)
    python -m app.setup --reset-password admin # new password for an existing account; also unlocks it

Afterwards the database is empty: add users (Settings & Admin), register live sensors (Live Monitor),
import or fetch reference towers (OpenCelliD) and, when wanted, train the anomaly models (AI Anomaly
Detection → Evaluate: trained on the documented synthetic training protocol and labelled as such).
Refuses to run when users already exist, so it can never overwrite an installation; use --reset-password then.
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


MIN_LEN = 12
ATTEMPTS = 3


def _problem(password: str) -> str | None:
    if len(password) < MIN_LEN:
        return f"too short: {len(password)} characters, at least {MIN_LEN} needed"
    if password in PUBLISHED:
        return "this password was published with an earlier version; choose your own"
    return None


def _password(env_value: str | None, prompt: str = "New admin password") -> str:
    if env_value:
        if err := _problem(env_value):
            raise SystemExit(f"CELLGUARD_ADMIN_PASSWORD rejected: {err}")
        return env_value
    if not sys.stdin.isatty():
        raise SystemExit("set CELLGUARD_ADMIN_PASSWORD or run interactively")
    for left in range(ATTEMPTS - 1, -1, -1):
        p1 = getpass.getpass(f"{prompt} (at least {MIN_LEN} characters; typing is hidden): ")
        err = _problem(p1)
        if not err:
            if p1 == getpass.getpass("Repeat the password: "):
                return p1
            err = "the two entries differ"
        print(f"  ✗ {err}." + (f" Try again ({left} left)." if left else ""), file=sys.stderr)
    raise SystemExit("no valid password entered: nothing was changed. Run the command again.")


def setup(admin: str, password: str) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,64}", admin):
        raise SystemExit("admin username: 3-64 of A-Z a-z 0-9 _ . -")
    if err := _problem(password):
        raise SystemExit(f"admin password rejected: {err}")
    init_db()
    db = SessionLocal()
    try:
        if db.query(User).count():
            raise SystemExit("CELLGUARD is already set up (accounts exist), so nothing was changed. To set a new "
                             "password for an account: python -m app.setup --reset-password <username>")
        db.add(User(username=admin, role="admin", password_hash=hash_password(password)))
        if not db.get(SystemSetting, "retention_policy"):
            db.add(SystemSetting(key="retention_policy", value=RETENTION, updated_by="setup"))
        db.add(SystemSetting(key="installation", value={"mode": "live", "demo_data": False}, updated_by="setup"))
        db.commit()
        audit(db, "setup", "fresh_install", "system", detail={"admin": admin, "demo_data": False})
        return {"admin": admin, "database": str(get_settings().database_url).split("@")[-1]}
    finally:
        db.close()


def reset_password(username: str, password: str) -> None:
    if err := _problem(password):
        raise SystemExit(f"password rejected: {err}")
    init_db()
    db = SessionLocal()
    try:
        u = db.query(User).filter(User.username == username).first()
        if not u:
            names = ", ".join(x.username for x in db.query(User).order_by(User.id).limit(20)) or "none yet"
            raise SystemExit(f"no account named '{username}' (existing: {names})")
        u.password_hash = hash_password(password)
        u.failed_logins = 0
        u.locked_until = None
        u.is_active = True
        db.commit()
        audit(db, "setup-cli", "password_reset", "user", u.id, detail={"username": username, "unlocked": True})
    finally:
        db.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--admin", default="admin", help="username of the first administrator (fresh install)")
    ap.add_argument("--reset-password", metavar="USERNAME",
                    help="set a new password for an existing account (also unlocks and re-enables it)")
    ap.add_argument("--migrate", action="store_true",
                    help="upgrade an existing database's schema (additive; existing data is kept) and exit")
    ap.add_argument("--migration-status", action="store_true", help="show applied schema migrations and exit")
    a = ap.parse_args()
    if a.migrate or a.migration_status:
        from app.core import migrations
        from app.core.db import engine, init_db
        if a.migrate:
            init_db()
            print("schema up to date (existing data kept).")
        for m in migrations.status(engine):
            print(f"{m['version']}  {'applied ' + str(m['applied_at']) if m['applied'] else 'PENDING'}"
                  f"{'' if m['checksum_ok'] in (None, True) else '  CHECKSUM MISMATCH'}  {m['name']}")
        return
    env_pw = os.environ.get("CELLGUARD_ADMIN_PASSWORD")
    if a.reset_password:
        reset_password(a.reset_password, _password(env_pw, f"New password for '{a.reset_password}'"))
        print(f"Password for '{a.reset_password}' changed and the account unlocked. Sign in at http://localhost:8080")
        return
    r = setup(a.admin, _password(env_pw))
    print(f"CELLGUARD fresh install ready: administrator '{r['admin']}' created, no demo data ({r['database']}).")
    print(f"Sign in at http://localhost:8080 (or :5173 in dev mode) as '{r['admin']}' with the password you just set.")
    print("Next: create users (Settings & Admin) and register sensors (Live Monitor).")


if __name__ == "__main__":
    main()
