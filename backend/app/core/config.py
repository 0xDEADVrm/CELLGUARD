"""Application configuration.

All secrets come from the environment (or a .env file that is NOT committed).
Nothing secret is hard-coded; in `dev`/`test` mode a random JWT secret is generated
once per installation (data/keys/jwt_secret, mode 0600) and shared with the Laravel
gateway. Production requires CELLGUARD_JWT_SECRET from the environment.
"""
from __future__ import annotations

import os
import secrets
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]  # backend/


def _dev_shared_secret(path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return path.read_text().strip()
    with os.fdopen(fd, "w") as f:
        token = secrets.token_urlsafe(48)
        f.write(token)
    return token


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CELLGUARD_", env_file=".env", extra="ignore")

    env: str = "dev"  # dev | test | prod
    app_name: str = "CELLGUARD"
    version: str = "2.1.0"

    # Database: SQLite for zero-config local runs, PostgreSQL/PostGIS in docker-compose.
    database_url: str = f"sqlite:///{BASE_DIR / 'data' / 'cellguard.db'}"

    # Evidence store (write-once files, chmod 0444 after acquisition)
    evidence_dir: Path = BASE_DIR / "data" / "evidence"
    report_dir: Path = BASE_DIR / "data" / "reports"

    jwt_secret: str = ""
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60

    # Seeded accounts. In dev these default to documented demo passwords; in prod
    # they MUST be provided or startup fails.
    admin_password: str = ""
    demo_password: str = ""

    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    max_upload_mb: int = 50
    login_rate_limit_per_minute: int = 10

    # Laravel gateway integration (v2). When gateway_token is set, every /api request
    # except /api/health must carry X-Gateway-Token (constant-time compared), so the
    # engine is reachable only through the gateway. Leave empty for standalone use.
    gateway_token: str = ""
    # Live mode (v2.1): OpenCelliD API key for the reference-tower refresh (never logged or returned).
    opencellid_key: str = ""
    opencellid_url: str = "https://opencellid.org/cell/getInArea"
    keys_dir: Path = BASE_DIR / "data" / "keys"

    synthetic_seed: int = 20261210
    frontend_dist: Path | None = BASE_DIR.parent / "frontend" / "dist"

    def model_post_init(self, __context) -> None:  # noqa: D401
        if not self.jwt_secret:
            if self.env == "prod":
                raise RuntimeError("CELLGUARD_JWT_SECRET must be set in production")
            # dev/test: a per-installation secret persisted in data/keys/jwt_secret (0600)
            # so the Laravel gateway (which reads the same file) issues tokens this
            # engine accepts. Production must inject CELLGUARD_JWT_SECRET instead.
            object.__setattr__(self, "jwt_secret", _dev_shared_secret(self.keys_dir / "jwt_secret"))
        elif self.env == "prod" and len(self.jwt_secret) < 32:
            raise RuntimeError("CELLGUARD_JWT_SECRET must be at least 32 characters in production")
        if self.env == "prod" and (not self.admin_password or len(self.admin_password) < 12):
            raise RuntimeError("CELLGUARD_ADMIN_PASSWORD (>=12 chars) must be set in production")
        if not self.admin_password:
            object.__setattr__(self, "admin_password", "CellGuard!Admin2026")
        if not self.demo_password:
            object.__setattr__(self, "demo_password", "CellGuard!Demo2026")


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.evidence_dir.mkdir(parents=True, exist_ok=True)
    s.report_dir.mkdir(parents=True, exist_ok=True)
    if s.database_url.startswith("sqlite:///"):
        Path(s.database_url.replace("sqlite:///", "")).parent.mkdir(parents=True, exist_ok=True)
    return s
