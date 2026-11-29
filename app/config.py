"""Settings come from environment variables only. No secrets live in the repo."""
import logging
import os
import secrets
from dataclasses import dataclass
from functools import lru_cache

log = logging.getLogger("paywatch.config")


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    env: str
    database_url: str
    secret_key: str
    token_ttl_minutes: int
    cookie_secure: bool
    allow_signup: bool
    max_failed_logins: int
    lockout_minutes: int
    cors_origins: tuple
    storage_dir: str
    max_upload_bytes: int
    extractor: str
    worker_enabled: bool
    worker_poll_seconds: float
    max_attempts: int
    backoff_base_seconds: float
    extract_concurrency: int
    demo_enabled: bool
    watch_dir: str
    slack_webhook: str
    twilio_auth_token: str
    anthropic_api_key: str
    anthropic_model: str
    clamav_host: str
    google_client_id: str
    google_allowed_domain: str
    firebase_project_id: str
    firebase_api_key: str
    firebase_auth_domain: str
    firebase_app_id: str
    public_url: str
    smtp_host: str
    smtp_port: int
    smtp_user: str
    smtp_password: str
    smtp_from: str


@lru_cache
def get_settings() -> Settings:
    env = os.environ.get("PAYWATCH_ENV", "dev").lower()
    secret = os.environ.get("PAYWATCH_SECRET_KEY", "")
    if not secret:
        if env == "prod":
            raise RuntimeError("PAYWATCH_SECRET_KEY must be set when PAYWATCH_ENV=prod")
        # Dev only: a random key per process. Tokens stop working on restart,
        # and nothing secret is ever written into the code.
        secret = secrets.token_urlsafe(48)
        log.warning("PAYWATCH_SECRET_KEY not set: using a random dev key for this process")
    if len(secret) < 32:
        raise RuntimeError("PAYWATCH_SECRET_KEY must be at least 32 characters")
    origins = tuple(
        o.strip() for o in os.environ.get("PAYWATCH_CORS_ORIGINS", "http://localhost:3000").split(",") if o.strip()
    )
    return Settings(
        env=env,
        database_url=os.environ.get(
            "DATABASE_URL", "postgresql+psycopg://paywatch:paywatch@localhost:5432/paywatch"
        ),
        secret_key=secret,
        token_ttl_minutes=int(os.environ.get("PAYWATCH_TOKEN_TTL_MINUTES", "480")),
        cookie_secure=_bool("PAYWATCH_COOKIE_SECURE", env == "prod"),
        allow_signup=_bool("PAYWATCH_ALLOW_SIGNUP", False),
        max_failed_logins=int(os.environ.get("PAYWATCH_MAX_FAILED_LOGINS", "5")),
        lockout_minutes=int(os.environ.get("PAYWATCH_LOCKOUT_MINUTES", "10")),
        cors_origins=origins,
        storage_dir=os.environ.get("PAYWATCH_STORAGE_DIR", "./data/files"),
        max_upload_bytes=int(os.environ.get("PAYWATCH_MAX_UPLOAD_MB", "10")) * 1024 * 1024,
        extractor=os.environ.get("PAYWATCH_EXTRACTOR", "local").lower(),  # local | claude | auto
        worker_enabled=_bool("PAYWATCH_WORKER_ENABLED", env != "test"),
        worker_poll_seconds=float(os.environ.get("PAYWATCH_WORKER_POLL_SECONDS", "1")),
        max_attempts=int(os.environ.get("PAYWATCH_MAX_ATTEMPTS", "4")),
        backoff_base_seconds=float(os.environ.get("PAYWATCH_BACKOFF_BASE_SECONDS", "2")),
        extract_concurrency=int(os.environ.get("PAYWATCH_EXTRACT_CONCURRENCY", "4")),
        demo_enabled=_bool("PAYWATCH_DEMO_ENABLED", env != "prod"),
        watch_dir=os.environ.get("PAYWATCH_WATCH_DIR", ""),
        slack_webhook=os.environ.get("PAYWATCH_SLACK_WEBHOOK", ""),
        twilio_auth_token=os.environ.get("TWILIO_AUTH_TOKEN", ""),
        anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY", ""),
        anthropic_model=os.environ.get("PAYWATCH_ANTHROPIC_MODEL", "claude-haiku-5-5"),
        clamav_host=os.environ.get("PAYWATCH_CLAMAV_HOST", ""),
        google_client_id=os.environ.get("GOOGLE_CLIENT_ID", "").strip(),
        google_allowed_domain=os.environ.get("PAYWATCH_GOOGLE_ALLOWED_DOMAIN", "").strip(),
        firebase_project_id=os.environ.get("FIREBASE_PROJECT_ID", "").strip(),
        firebase_api_key=os.environ.get("FIREBASE_API_KEY", "").strip(),
        firebase_auth_domain=os.environ.get("FIREBASE_AUTH_DOMAIN", "").strip(),
        firebase_app_id=os.environ.get("FIREBASE_APP_ID", "").strip(),
        public_url=os.environ.get("PAYWATCH_PUBLIC_URL", "http://localhost:8000").rstrip("/"),  # base of invite links
        smtp_host=os.environ.get("PAYWATCH_SMTP_HOST", "").strip(),  # empty: invites are shown as links to copy, not emailed
        smtp_port=int(os.environ.get("PAYWATCH_SMTP_PORT", "587")),
        smtp_user=os.environ.get("PAYWATCH_SMTP_USER", ""),
        smtp_password=os.environ.get("PAYWATCH_SMTP_PASSWORD", ""),
        smtp_from=os.environ.get("PAYWATCH_SMTP_FROM", "").strip(),
    )
