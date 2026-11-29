from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Boolean, CheckConstraint, DateTime, Index, Integer, String, Text, event
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(dt: datetime) -> datetime:
    """SQLite hands back naive datetimes; treat them as UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role in ('uploader','reviewer','admin')", name="ck_users_role"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(300))
    role: Mapped[str] = mapped_column(String(16), default="uploader")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    tokens_valid_after: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)  # set on logout and password change
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditEvent(Base):
    """Append-only. Each row carries the hash of the row before it (see audit_chain.py)."""

    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_action_ts", "action", "ts"),)  # the incident detector filters on both

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[str] = mapped_column(String(32))
    actor: Mapped[str] = mapped_column(String(254))
    action: Mapped[str] = mapped_column(String(64), index=True)
    target: Mapped[str] = mapped_column(String(254), default="")
    detail: Mapped[str] = mapped_column(Text, default="{}")
    trace_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    # unique: two writers can never both extend the same parent, so the chain cannot fork
    prev_hash: Mapped[str] = mapped_column(String(64), unique=True)
    hash: Mapped[str] = mapped_column(String(64))


@event.listens_for(AuditEvent, "before_update")
def _audit_no_update(mapper, connection, target):
    raise RuntimeError("audit_events is append-only")


@event.listens_for(AuditEvent, "before_delete")
def _audit_no_delete(mapper, connection, target):
    raise RuntimeError("audit_events is append-only")


# ---------------------------------------------------------------------------
# Invoice pipeline tables. Unique constraints give idempotency: the same file
# or the same (vendor, invoice number) can never create a second record.
# ---------------------------------------------------------------------------
from sqlalchemy import Float, ForeignKey, UniqueConstraint  # noqa: E402


class Vendor(Base):
    __tablename__ = "vendors"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    norm_name: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    gstin: Mapped[str] = mapped_column(String(15), default="")
    bank_account: Mapped[str] = mapped_column(String(40), default="")  # last known (masked on output)
    trust_score: Mapped[int] = mapped_column(Integer, default=70)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BankChange(Base):
    __tablename__ = "bank_changes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    vendor_id: Mapped[int] = mapped_column(ForeignKey("vendors.id"), index=True)
    invoice_id: Mapped[int] = mapped_column(Integer)
    old_account: Mapped[str] = mapped_column(String(40))
    new_account: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Invoice(Base):
    __tablename__ = "invoices"
    __table_args__ = (
        # same bytes can only be stored once (exact duplicate, idempotent re-upload)
        UniqueConstraint("file_sha256", name="uq_invoice_file_sha"),
        CheckConstraint(
            "status in ('queued','processing','approved','flagged','review','rejected','failed')",
            name="ck_invoice_status",
        ),
        Index("ix_invoice_vendor_number", "vendor_id", "norm_number"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(20), default="upload")  # upload/email/whatsapp/folder/simulator
    sender: Mapped[str] = mapped_column(String(254), default="")
    filename: Mapped[str] = mapped_column(String(255), default="")
    content_type: Mapped[str] = mapped_column(String(80), default="")
    size: Mapped[int] = mapped_column(Integer, default=0)
    file_path: Mapped[str] = mapped_column(String(500), default="")
    file_sha256: Mapped[str] = mapped_column(String(64))
    field_hash: Mapped[str] = mapped_column(String(64), default="", index=True)  # hash of normalised fields
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    vendor_id: Mapped[Optional[int]] = mapped_column(ForeignKey("vendors.id"), nullable=True, index=True)
    vendor_name: Mapped[str] = mapped_column(String(200), default="")
    invoice_number: Mapped[str] = mapped_column(String(80), default="")
    norm_number: Mapped[str] = mapped_column(String(80), default="", index=True)
    invoice_date: Mapped[str] = mapped_column(String(10), default="")  # ISO date text
    due_date: Mapped[str] = mapped_column(String(10), default="")
    gstin: Mapped[str] = mapped_column(String(15), default="")
    po_number: Mapped[str] = mapped_column(String(60), default="")
    bank_account: Mapped[str] = mapped_column(String(40), default="")
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    subtotal: Mapped[float] = mapped_column(Float, default=0.0)
    cgst: Mapped[float] = mapped_column(Float, default=0.0)
    sgst: Mapped[float] = mapped_column(Float, default=0.0)
    igst: Mapped[float] = mapped_column(Float, default=0.0)
    total: Mapped[float] = mapped_column(Float, default=0.0)
    line_items: Mapped[str] = mapped_column(Text, default="[]")
    field_conf: Mapped[str] = mapped_column(Text, default="{}")  # JSON: field -> 0..1
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    extractor: Mapped[str] = mapped_column(String(40), default="")
    checks: Mapped[str] = mapped_column(Text, default="[]")  # JSON list of {name, ok, message}
    flags: Mapped[str] = mapped_column(Text, default="[]")  # JSON list of fraud/anomaly flags
    why: Mapped[str] = mapped_column(Text, default="")
    dup_of_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    dup_level: Mapped[str] = mapped_column(String(16), default="")  # exact/re-sent/sneaky
    dup_score: Mapped[int] = mapped_column(Integer, default=0)
    human_override: Mapped[bool] = mapped_column(Boolean, default=False)
    decided_by: Mapped[str] = mapped_column(String(254), default="")
    uploaded_by: Mapped[str] = mapped_column(String(254), default="")
    trace_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    processing_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Job(Base):
    """Postgres-backed queue (works on SQLite too). One job per invoice per kind (idempotent)."""

    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("kind", "invoice_id", name="uq_job_kind_invoice"),
        CheckConstraint("status in ('queued','running','done','retrying','dead')", name="ck_job_status"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(30), default="process_invoice")
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), index=True)
    status: Mapped[str] = mapped_column(String(10), default="queued", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=4)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    locked_by: Mapped[str] = mapped_column(String(60), default="")
    locked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str] = mapped_column(Text, default="")
    trace_id: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class Incident(Base):
    __tablename__ = "incidents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)  # extraction_failures / duplicate_spike / stuck_queue
    status: Mapped[str] = mapped_column(String(12), default="open")  # open / recovered
    title: Mapped[str] = mapped_column(String(250))
    hypotheses: Mapped[str] = mapped_column(Text, default="[]")  # ranked [{cause, confidence, evidence[]}]
    evidence: Mapped[str] = mapped_column(Text, default="[]")
    owner: Mapped[str] = mapped_column(String(120), default="")
    alerted_via: Mapped[str] = mapped_column(String(60), default="")
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    recovered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    seconds_to_diagnose: Mapped[int] = mapped_column(Integer, default=0)


class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")


class Invite(Base):
    """A one-time registration link for one email and one role. Only the hash of the token is stored."""

    __tablename__ = "invites"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    email: Mapped[str] = mapped_column(String(254), index=True)
    role: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[str] = mapped_column(String(254), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
