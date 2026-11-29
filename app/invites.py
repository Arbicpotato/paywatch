"""Invite links: an admin picks an email and a role, the person registers through the one-time link.
Run `python -m app.invite someone@company.com admin` to make the first admin's link without signing in."""
import hashlib
import logging
import secrets
import smtplib
import sys
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .config import get_settings
from .models import Invite, User, as_utc

log = logging.getLogger("paywatch.invites")
INVITE_DAYS = 7


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_invite(db: Session, email: str, role: str, created_by: str) -> tuple[str, str]:
    """Returns (link, expires_at). The token exists only in the link; the database keeps its hash."""
    token = secrets.token_urlsafe(32)
    inv = Invite(token_hash=_hash(token), email=email, role=role, created_by=created_by,
                 expires_at=datetime.now(timezone.utc) + timedelta(days=INVITE_DAYS))
    db.add(inv)
    db.flush()
    return f"{get_settings().public_url}/app/#invite={token}", inv.expires_at.isoformat()


def find_invite(db: Session, token: str) -> Invite | None:
    """The invite for this token if it is unused and not expired."""
    inv = db.scalar(select(Invite).where(Invite.token_hash == _hash(token or "")))
    if inv is None or inv.used_at is not None or as_utc(inv.expires_at) < datetime.now(timezone.utc):
        return None
    return inv


def find_invite_for_email(db: Session, email: str) -> Invite | None:
    """The newest valid invite for this (already verified) email, so an invited person can sign in with Google or Firebase."""
    invs = db.scalars(select(Invite).where(Invite.email == email, Invite.used_at.is_(None)).order_by(Invite.id.desc())).all()
    return next((i for i in invs if as_utc(i.expires_at) >= datetime.now(timezone.utc)), None)


def use_invite(db: Session, inv: Invite) -> bool:
    """Mark it used. False if someone else used it a moment ago (the update then matches nothing)."""
    res = db.execute(update(Invite).where(Invite.id == inv.id, Invite.used_at.is_(None)).values(used_at=datetime.now(timezone.utc)))
    return res.rowcount == 1


def send_mail(to: str, subject: str, body: str) -> str:
    """Send through the configured SMTP server. Returns "" on success, otherwise why it did not go."""
    s = get_settings()
    if not (s.smtp_host and s.smtp_from):
        return "SMTP host and From address are not set"
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, s.smtp_from, to
    msg.set_content(body)
    try:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15) as smtp:
            smtp.starttls()
            if s.smtp_user:
                smtp.login(s.smtp_user, s.smtp_password)
            smtp.send_message(msg)
        return ""
    except Exception as e:
        log.warning("email to %s failed: %s", to, e)
        return f"{type(e).__name__}: {e}"[:200]


def send_invite_email(to: str, link: str, role: str, inviter: str) -> bool:
    """True if the email went out. False when SMTP is not set up or fails: the admin then copies the link by hand."""
    return not send_mail(to, "You are invited to PayWatch",
                         f"{inviter} invited you to PayWatch as {role}.\n\nCreate your account here (valid {INVITE_DAYS} days, one use):\n{link}\n")


def main() -> int:
    from . import db as dbm
    from .schemas import _valid_email
    from .security import ROLES
    if len(sys.argv) != 3 or sys.argv[2] not in ROLES:
        print(f"Usage: python -m app.invite <email> <{'|'.join(ROLES)}>", file=sys.stderr)
        return 1
    email = _valid_email(sys.argv[1])
    dbm.init_engine()
    dbm.init_db()
    with dbm.SessionLocal() as db:
        if db.scalar(select(User.id).where(User.email == email)):
            print("That email already has an account", file=sys.stderr)
            return 1
        link, _ = create_invite(db, email, sys.argv[2], "cli")
        db.commit()
    print(f"Registration link for {email} as {sys.argv[2]} (valid {INVITE_DAYS} days, one use):\n{link}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
