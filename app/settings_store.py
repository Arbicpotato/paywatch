"""Runtime settings kept in the database (admin-editable). Secrets are NOT stored here; they stay in env vars."""
import base64
import hashlib
import json
import logging
import os
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import AppSetting

DEFAULTS: dict[str, Any] = {
    "email_intake": False,            # on/off toggle for the mailbox worker
    "poll_seconds": 15,               # mailbox poll interval, 10 to 30 in the feature list
    "repeat_threshold": 80,           # sneaky-duplicate score needed to flag
    "approval_limit": 100000,         # invoices above this always go to a person (rupees)
    "confidence_floor": 0.8,          # below this overall confidence goes to review
    "extractor": None,                # None = use PAYWATCH_EXTRACTOR
    "alert_routes": {                 # failure type -> owner (Slack webhook or email)
        "extraction_failures": "ap-lead@company.example",
        "duplicate_spike": "procurement@company.example",
        "stuck_queue": "devops@company.example",
    },
}
VALID_EXTRACTORS = ("local", "claude", "auto")
log = logging.getLogger("paywatch.settings")

# Integration settings an admin can set in the app. key -> (env var it overrides, is_secret).
# A value saved in the app wins over .env; clearing it falls back to .env. Secrets are encrypted at rest.
INTEGRATIONS = {
    "slack_webhook": ("PAYWATCH_SLACK_WEBHOOK", True),
    "smtp_host": ("PAYWATCH_SMTP_HOST", False),
    "smtp_port": ("PAYWATCH_SMTP_PORT", False),
    "smtp_user": ("PAYWATCH_SMTP_USER", False),
    "smtp_password": ("PAYWATCH_SMTP_PASSWORD", True),
    "smtp_from": ("PAYWATCH_SMTP_FROM", False),
    "public_url": ("PAYWATCH_PUBLIC_URL", False),
    "imap_host": ("PAYWATCH_IMAP_HOST", False),
    "imap_user": ("PAYWATCH_IMAP_USER", False),
    "imap_password": ("PAYWATCH_IMAP_PASSWORD", True),
    "imap_folder": ("PAYWATCH_IMAP_FOLDER", False),
    "anthropic_api_key": ("ANTHROPIC_API_KEY", True),
    "twilio_auth_token": ("TWILIO_AUTH_TOKEN", True),
    "clamav_host": ("PAYWATCH_CLAMAV_HOST", False),
}
_ORIG: dict[str, str | None] = {}  # what .env gave us, so clearing an app value can fall back to it


def get_all(db: Session) -> dict:
    out = json.loads(json.dumps(DEFAULTS))
    for row in db.scalars(select(AppSetting)):
        if row.key == "integrations":  # encrypted secrets: never part of the plain settings
            continue
        try:
            out[row.key] = json.loads(row.value)
        except ValueError:
            continue
    if out.get("extractor") is None:
        out["extractor"] = get_settings().extractor
    return out


def get(db: Session, key: str):
    return get_all(db)[key]


def put(db: Session, key: str, value) -> None:
    row = db.get(AppSetting, key)
    if row is None:
        db.add(AppSetting(key=key, value=json.dumps(value)))
    else:
        row.value = json.dumps(value)


def credentials_status() -> dict:
    """Only says whether each connection is configured. The values themselves never leave the server."""
    import os
    s = get_settings()
    return {
        "mailbox": bool(os.environ.get("PAYWATCH_IMAP_HOST") and os.environ.get("PAYWATCH_IMAP_PASSWORD")) or bool(os.environ.get("PAYWATCH_MAIL_DIR")),
        "twilio": bool(s.twilio_auth_token),
        "slack": bool(s.slack_webhook),
        "claude": bool(s.anthropic_api_key),
        "clamav": bool(s.clamav_host),
    }


def _fernet() -> Fernet:
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(get_settings().secret_key.encode()).digest()))


def _stored(db: Session) -> dict:
    row = db.get(AppSetting, "integrations")
    return json.loads(row.value) if row else {}


def _plain(key: str, raw: str) -> str:
    if not INTEGRATIONS[key][1]:
        return raw
    try:
        return _fernet().decrypt(raw.encode()).decode()
    except InvalidToken:  # the secret key changed since it was saved
        log.warning("integration %s could not be decrypted (PAYWATCH_SECRET_KEY changed?); using .env", key)
        return _ORIG.get(INTEGRATIONS[key][0]) or ""


def apply_integrations(db: Session) -> None:
    """Put the app-saved values into the environment and rebuild the cached settings, so every module sees them.
    shortcut: one process only; with several uvicorn workers the others pick a change up on restart."""
    if not os.environ.get("PAYWATCH_SECRET_KEY"):
        os.environ["PAYWATCH_SECRET_KEY"] = get_settings().secret_key  # dev: keep the same random key across the reset
    stored = _stored(db)
    for key, (env, _) in INTEGRATIONS.items():
        _ORIG.setdefault(env, os.environ.get(env))
        val = _plain(key, stored[key]) if stored.get(key) else _ORIG[env]
        if val:
            os.environ[env] = val
        else:
            os.environ.pop(env, None)
    get_settings.cache_clear()


def save_integrations(db: Session, changes: dict[str, str]) -> None:
    """'' removes the app value (falls back to .env). Call apply_integrations after the commit."""
    stored = _stored(db)
    for k, v in changes.items():
        if v == "":
            stored.pop(k, None)
        else:
            stored[k] = _fernet().encrypt(v.encode()).decode() if INTEGRATIONS[k][1] else v
    put(db, "integrations", stored)


def integrations_view(db: Session) -> dict:
    """Per field: where the value comes from and, for non-secrets, the value. Secrets never leave the server."""
    stored = _stored(db)
    out = {}
    for key, (env, secret) in INTEGRATIONS.items():
        if stored.get(key):
            out[key] = {"source": "app", "value": "" if secret else stored[key]}
        elif _ORIG.get(env):
            out[key] = {"source": "env", "value": "" if secret else _ORIG[env]}
        else:
            out[key] = {"source": "", "value": ""}
    return out
