"""Authentication, password hashing and role-based access control.

* Passwords: Argon2id (RFC 9106) via `cryptography`, m=64 MiB, t=4, p=1, 16-byte salt,
  stored in the standard PHC string format ($argon2id$v=19$...). The same format is
  produced and verified by PHP's password_hash(PASSWORD_ARGON2ID), so the Laravel
  gateway and this engine share one credential store. Legacy scrypt hashes
  (scrypt$n$r$p$salt$key, CELLGUARD v1.0) are still verified. No custom primitives.
* Sessions: short-lived JWT (HS256) bearer tokens; secret from environment.
* RBAC: viewer < analyst < investigator < admin (least privilege, hierarchical).
* Account lockout after 5 failed logins for 15 minutes + per-IP login rate limiting.
"""
from __future__ import annotations

import base64
import hmac
import os
import time
from collections import defaultdict, deque
from datetime import timedelta

import jwt
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.timeutil import utcnow
from app.models import User

ROLE_RANK = {"viewer": 0, "analyst": 1, "investigator": 2, "admin": 3}
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**15, 8, 1


_ARGON_M_KIB, _ARGON_T, _ARGON_P = 65536, 4, 1


def hash_password(password: str) -> str:
    kdf = Argon2id(salt=os.urandom(16), length=32, iterations=_ARGON_T, lanes=_ARGON_P,
                   memory_cost=_ARGON_M_KIB)
    return kdf.derive_phc_encoded(password.encode())


def needs_rehash(stored: str) -> bool:
    return not stored.startswith("$argon2id$")


def verify_password(password: str, stored: str) -> bool:
    try:
        if stored.startswith("$argon2id$"):
            Argon2id.verify_phc_encoded(password.encode(), stored)
            return True
        _, n, r, p, salt_b64, key_b64 = stored.split("$")
        salt, expected = base64.b64decode(salt_b64), base64.b64decode(key_b64)
        key = Scrypt(salt=salt, length=len(expected), n=int(n), r=int(r), p=int(p)).derive(password.encode())
        return hmac.compare_digest(key, expected)
    except Exception:
        return False


def create_access_token(username: str, role: str) -> str:
    s = get_settings()
    now = utcnow()
    payload = {"sub": username, "role": role, "iat": int(now.timestamp()),
               "exp": int((now + timedelta(minutes=s.access_token_minutes)).timestamp()),
               "iss": "cellguard"}
    return jwt.encode(payload, s.jwt_secret, algorithm=s.jwt_algorithm)


_bearer = HTTPBearer(auto_error=False)


def get_current_user(creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
                     db: Session = Depends(get_db)) -> User:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated",
                            headers={"WWW-Authenticate": "Bearer"})
    s = get_settings()
    try:
        payload = jwt.decode(creds.credentials, s.jwt_secret, algorithms=[s.jwt_algorithm],
                             issuer="cellguard", options={"require": ["exp", "sub", "iat"]})
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token",
                            headers={"WWW-Authenticate": "Bearer"}) from None
    user = db.query(User).filter(User.username == payload["sub"]).one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User inactive")
    return user


def require_role(min_role: str):
    def dep(user: User = Depends(get_current_user)) -> User:
        if ROLE_RANK.get(user.role, -1) < ROLE_RANK[min_role]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Requires role '{min_role}' or higher")
        return user
    return dep


class RateLimiter:
    """Simple in-process sliding-window limiter (use a shared store behind a load balancer)."""

    def __init__(self, per_minute: int):
        self.per_minute = per_minute
        self.hits: dict[str, deque] = defaultdict(deque)

    def check(self, key: str) -> None:
        now = time.monotonic()
        q = self.hits[key]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= self.per_minute:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts; slow down")
        q.append(now)


login_limiter = RateLimiter(get_settings().login_rate_limit_per_minute)


def client_ip(request: Request) -> str:
    forwarded = getattr(request.state, "client_ip", None)  # set only for authenticated gateway calls
    if forwarded:
        return forwarded
    return request.client.host if request.client else "unknown"
