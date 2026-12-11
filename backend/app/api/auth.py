from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.db import get_db
from app.core.security import client_ip, create_access_token, get_current_user, login_limiter, verify_password
from app.core.security import hash_password, needs_rehash
from app.core.timeutil import utcnow
from app.models import User

router = APIRouter(prefix="/api/auth", tags=["auth"])
LOCK_AFTER, LOCK_MINUTES = 5, 15


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    login_limiter.check(client_ip(request))
    u = db.query(User).filter(User.username == body.username).one_or_none()
    now = utcnow()
    if u and u.locked_until and u.locked_until.replace(tzinfo=now.tzinfo) > now:
        audit(db, body.username, "login", "user", outcome="denied", detail={"reason": "locked"})
        raise HTTPException(423, "Account temporarily locked")
    if not u or not u.is_active or not verify_password(body.password, u.password_hash):
        if u:
            u.failed_logins += 1
            if u.failed_logins >= LOCK_AFTER:
                u.locked_until = now + timedelta(minutes=LOCK_MINUTES)
                u.failed_logins = 0
        audit(db, body.username, "login", "user", outcome="failure", detail={"ip": client_ip(request)})
        raise HTTPException(401, "Invalid credentials")
    u.failed_logins = 0
    u.locked_until = None
    if needs_rehash(u.password_hash):  # transparent upgrade of v1.0 scrypt hashes
        u.password_hash = hash_password(body.password)
    audit(db, u.username, "login", "user", u.id, detail={"ip": client_ip(request)})
    return {"access_token": create_access_token(u.username, u.role), "token_type": "bearer",
            "user": {"username": u.username, "role": u.role}}


@router.get("/me")
def me(user: User = Depends(get_current_user)):
    return {"username": user.username, "role": user.role}
