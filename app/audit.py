"""Writing and reading the audit trail. The write happens in the same database
transaction as the action it records, so an action can never succeed without its record."""
import json
from typing import Iterator, Mapping, Optional

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from .audit_chain import GENESIS, canonical_detail, compute_hash, now_iso
from .models import AuditEvent

_ADVISORY_KEY = 727001  # arbitrary constant that names the audit-chain lock


def lock_chain(db: Session) -> None:
    """Take the audit-chain lock early. Anything that will write several rows plus audit events calls this first,
    so all writers acquire locks in the same order and two workers cannot deadlock each other."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _ADVISORY_KEY})


def append_audit(
    db: Session,
    *,
    actor: str,
    action: str,
    target: str = "",
    detail: Optional[Mapping] = None,
    trace_id: str = "",
) -> AuditEvent:
    lock_chain(db)  # one writer at a time extends the chain; released automatically at commit or rollback
    last = db.scalar(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(1))
    prev = last.hash if last else GENESIS
    ts = now_iso()
    detail_json = canonical_detail(detail)
    h = compute_hash(prev, ts, actor, action, target, detail_json, trace_id)
    ev = AuditEvent(
        ts=ts, actor=actor, action=action, target=target, detail=detail_json,
        trace_id=trace_id, prev_hash=prev, hash=h,
    )
    db.add(ev)
    db.flush()
    return ev


def event_to_dict(ev: AuditEvent) -> dict:
    return {
        "id": ev.id, "ts": ev.ts, "actor": ev.actor, "action": ev.action, "target": ev.target,
        "detail": json.loads(ev.detail or "{}"), "trace_id": ev.trace_id,
        "prev_hash": ev.prev_hash, "hash": ev.hash,
    }


def search_events(db: Session, *, q: Optional[str], limit: int, offset: int) -> tuple[int, list[AuditEvent]]:
    stmt = select(AuditEvent)
    count = select(func.count()).select_from(AuditEvent)
    if q:
        needle = q.strip().lower()
        cond = None
        for col in (AuditEvent.actor, AuditEvent.action, AuditEvent.target, AuditEvent.trace_id):
            c = func.lower(col).contains(needle, autoescape=True)
            cond = c if cond is None else (cond | c)
        stmt, count = stmt.where(cond), count.where(cond)
    total = db.scalar(count) or 0
    rows = db.scalars(stmt.order_by(AuditEvent.id.desc()).limit(limit).offset(offset)).all()
    return total, list(rows)


def iter_events_for_verify(db: Session) -> Iterator[dict]:
    q = select(AuditEvent).order_by(AuditEvent.id).execution_options(yield_per=1000)
    for ev in db.scalars(q):
        yield {
            "id": ev.id, "ts": ev.ts, "actor": ev.actor, "action": ev.action, "target": ev.target,
            "detail": ev.detail, "trace_id": ev.trace_id, "prev_hash": ev.prev_hash, "hash": ev.hash,
        }
