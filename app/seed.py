"""Create the three demo accounts (same people as the clickable prototype).
Does nothing unless PAYWATCH_SEED_DEMO=true. Safe to run many times. Refuses to run in prod unless a password is given explicitly.

    python -m app.seed
"""
import os
import secrets
import sys

from sqlalchemy import select

from . import db as dbm
from .audit import append_audit
from .config import get_settings
from .models import User
from .security import hash_password

DEMO = [
    ("Asha Rao", "admin@paywatch.demo", "admin"),
    ("Priya Nair", "reviewer@paywatch.demo", "reviewer"),
    ("Dev Shah", "uploader@paywatch.demo", "uploader"),
]


def seed(db, password: str) -> int:
    created = 0
    for name, email, role in DEMO:
        if db.scalar(select(User.id).where(User.email == email)):
            continue
        user = User(name=name, email=email, role=role, password_hash=hash_password(password))
        db.add(user)
        db.flush()
        append_audit(db, actor="system", action="seed.user_created", target=f"user:{user.id}",
                     detail={"email": email, "role": role})
        created += 1
    db.commit()
    return created


def main() -> int:
    if os.environ.get("PAYWATCH_SEED_DEMO", "").strip().lower() not in {"1", "true", "yes", "on"}:
        return 0  # the owner creates the first admin in the browser; demo accounts are only for trying the product out
    s = get_settings()
    password = os.environ.get("PAYWATCH_SEED_PASSWORD", "")
    generated = not password
    if generated:
        if s.env == "prod":
            print("Refusing to seed in prod without PAYWATCH_SEED_PASSWORD", file=sys.stderr)
            return 1
        password = secrets.token_urlsafe(12)
    dbm.init_engine()
    dbm.init_db()
    with dbm.SessionLocal() as db:
        n = seed(db, password)
    print(f"Seeded {n} new demo account(s).")
    if n and generated:
        print(f"Generated password for all demo accounts (shown once): {password}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
