from typing import Callable, Iterator, Optional

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from . import db as dbm
from .config import get_settings
from .models import User, as_utc
from .security import decode_claims, role_at_least

COOKIE = "pw_session"


def get_db() -> Iterator[Session]:
    with dbm.SessionLocal() as session:  # rolls back anything uncommitted on exit
        yield session


def trace_id(request: Request) -> str:
    return getattr(request.state, "trace_id", "")


def user_from_request(request: Request, db: Session) -> Optional[User]:
    token = request.cookies.get(COOKIE)
    if not token:
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer "):
            token = header[7:].strip()
    if not token:
        return None
    claims = decode_claims(token, get_settings().secret_key)
    if claims is None:
        return None
    user = db.get(User, int(claims["sub"]))
    # Role and active flag are read fresh on every request, so a role change or a
    # disabled account takes effect immediately, without waiting for the token to expire.
    if user is None or not user.is_active:
        return None
    # Logout and password change set tokens_valid_after; tokens issued before it stop working.
    if user.tokens_valid_after and claims.get("iat", 0) < as_utc(user.tokens_valid_after).timestamp():
        return None
    return user


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    user = user_from_request(request, db)
    if user is None:
        raise HTTPException(status_code=401, detail="Not signed in", headers={"WWW-Authenticate": "Bearer"})
    return user


def require_role(minimum: str) -> Callable[..., User]:
    def dep(user: User = Depends(current_user)) -> User:
        if not role_at_least(user.role, minimum):
            raise HTTPException(status_code=403, detail="Your role cannot do this")
        return user

    return dep
