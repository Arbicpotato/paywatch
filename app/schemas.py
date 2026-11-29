import re
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .security import ROLES, validate_password

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _clean_email(v: str) -> str:
    return v.strip().lower()


def _valid_email(v: str) -> str:
    v = _clean_email(v)
    if len(v) > 254 or not _EMAIL.match(v):
        raise ValueError("Enter a valid email address")
    return v


def _valid_password(v: str) -> str:
    err = validate_password(v)
    if err:
        raise ValueError(err)
    return v


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=256)

    _norm = field_validator("email")(_clean_email)


class InviteIn(BaseModel):
    email: str
    role: str

    _email = field_validator("email")(_valid_email)

    @field_validator("role")
    @classmethod
    def _role(cls, v: str) -> str:
        if v not in ROLES:
            raise ValueError("Role must be one of: " + ", ".join(ROLES))
        return v


class InviteTokenIn(BaseModel):
    token: str = Field(max_length=200)


class SignupIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: str
    password: str
    invite: str = Field(default="", max_length=200)  # one-time token from an invite link; sets the role

    _email = field_validator("email")(_valid_email)
    _pw = field_validator("password")(_valid_password)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Enter your name")
        return v


class ChangePasswordIn(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str

    _pw = field_validator("new_password")(_valid_password)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    email: str
    role: str
    is_active: bool


class RoleIn(BaseModel):
    role: Literal["uploader", "reviewer", "admin"]


class ActiveIn(BaseModel):
    is_active: bool


class FieldsPatch(BaseModel):
    """Inline edit of extracted fields. Only these fields can be changed; everything is length-limited."""
    model_config = ConfigDict(extra="forbid")
    vendor_name: Optional[str] = Field(None, max_length=200)
    gstin: Optional[str] = Field(None, max_length=15)
    invoice_number: Optional[str] = Field(None, max_length=80)
    invoice_date: Optional[str] = Field(None, max_length=10)
    due_date: Optional[str] = Field(None, max_length=10)
    po_number: Optional[str] = Field(None, max_length=60)
    bank_account: Optional[str] = Field(None, max_length=40)
    currency: Optional[str] = Field(None, min_length=3, max_length=3)
    subtotal: Optional[float] = Field(None, ge=0, le=1e11)
    cgst: Optional[float] = Field(None, ge=0, le=1e11)
    sgst: Optional[float] = Field(None, ge=0, le=1e11)
    igst: Optional[float] = Field(None, ge=0, le=1e11)
    total: Optional[float] = Field(None, ge=0, le=1e11)

    @field_validator("gstin", "currency")
    @classmethod
    def _upper(cls, v):
        return v.strip().upper() if v else v


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email_intake: Optional[bool] = None
    poll_seconds: Optional[int] = Field(None, ge=10, le=300)
    repeat_threshold: Optional[int] = Field(None, ge=50, le=100)
    approval_limit: Optional[float] = Field(None, ge=0, le=1e11)
    confidence_floor: Optional[float] = Field(None, ge=0, le=1)
    extractor: Optional[Literal["local", "claude", "auto"]] = None
    alert_routes: Optional[dict[str, str]] = None

    @field_validator("alert_routes")
    @classmethod
    def _routes(cls, v):
        if v is None:
            return v
        allowed = {"extraction_failures", "duplicate_spike", "stuck_queue"}
        if set(v) - allowed or any(len(x) > 200 for x in v.values()):
            raise ValueError("Unknown failure type or owner too long")
        return v


class IntegrationsIn(BaseModel):
    """Omitted = leave alone. Empty string = remove the app value and fall back to .env."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    slack_webhook: Optional[str] = Field(None, max_length=300)
    smtp_host: Optional[str] = Field(None, max_length=200)
    smtp_port: Optional[str] = Field(None, max_length=5)
    smtp_user: Optional[str] = Field(None, max_length=200)
    smtp_password: Optional[str] = Field(None, max_length=300)
    smtp_from: Optional[str] = Field(None, max_length=200)
    public_url: Optional[str] = Field(None, max_length=200)
    imap_host: Optional[str] = Field(None, max_length=200)
    imap_user: Optional[str] = Field(None, max_length=200)
    imap_password: Optional[str] = Field(None, max_length=300)
    imap_folder: Optional[str] = Field(None, max_length=100)
    anthropic_api_key: Optional[str] = Field(None, max_length=300)
    twilio_auth_token: Optional[str] = Field(None, max_length=300)
    clamav_host: Optional[str] = Field(None, max_length=200)

    @field_validator("*")
    @classmethod
    def _check(cls, v, info):
        if not v:
            return v
        n = info.field_name
        if any(c in v for c in "\r\n\0"):
            raise ValueError(f"{n}: no line breaks allowed")
        if n == "slack_webhook" and not v.startswith("https://hooks.slack.com/"):  # also stops the server posting elsewhere
            raise ValueError("Slack webhook must start with https://hooks.slack.com/")
        if n == "smtp_port" and not (v.isdigit() and 1 <= int(v) <= 65535):
            raise ValueError("SMTP port must be a number from 1 to 65535")
        if n == "public_url" and not re.match(r"^https?://[^\s/]+$", v.rstrip("/")):
            raise ValueError("Public URL must look like https://paywatch.yourcompany.com")
        if n in ("smtp_host", "imap_host", "clamav_host") and not re.match(r"^[A-Za-z0-9.-]+(:\d{1,5})?$", v):
            raise ValueError(f"{n} must be a host name (clamav_host may add :port)")
        if n == "smtp_from" and "@" not in v:
            raise ValueError("From address must be an email address")
        return v


class TestIn(BaseModel):
    kind: Literal["slack", "smtp"]


class QuestionIn(BaseModel):
    question: str = Field(min_length=2, max_length=300)


class GoogleIn(BaseModel):
    credential: str = Field(min_length=20, max_length=4096)  # the ID token from Google Identity Services


class FirebaseIn(BaseModel):
    id_token: str = Field(min_length=20, max_length=4096)  # Firebase ID token from the browser (phone OTP, email link or Google)
