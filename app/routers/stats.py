import json
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import db as dbm, jobqueue
from ..deps import get_db, require_role
from ..models import AuditEvent, Invoice, User

router = APIRouter(prefix="/stats", tags=["stats"])
_exact_cache: dict = {"key": None, "amount": 0.0}


def _exact_repeats(db: Session) -> tuple[int, float]:
    """(count, money) of re-uploaded files. The amount lives in each event's JSON, so it is re-read only when a new event appeared."""
    n, last = db.execute(select(func.count(), func.max(AuditEvent.id)).where(AuditEvent.action == "invoice.exact_repeat")).one()
    key = (dbm.engine, n, last)
    if _exact_cache["key"] != key:
        details = db.scalars(select(AuditEvent.detail).where(AuditEvent.action == "invoice.exact_repeat")).all()
        _exact_cache.update(key=key, amount=sum(json.loads(d or "{}").get("amount", 0) for d in details))
    return n, _exact_cache["amount"]


@router.get("/dashboard")
def dashboard(user: User = Depends(require_role("uploader")), db: Session = Depends(get_db)):
    count = lambda *w: db.scalar(select(func.count()).select_from(Invoice).where(*w)) or 0  # noqa: E731
    total = count()
    done = count(Invoice.status.in_(("approved", "flagged", "review", "rejected")))
    dup_invoices = count(Invoice.dup_of_id.is_not(None))
    exact_count, exact_amount = _exact_repeats(db)
    held = db.scalar(select(func.coalesce(func.sum(Invoice.total), 0)).where(Invoice.dup_of_id.is_not(None),
                                                                            Invoice.status.in_(("flagged", "rejected")))) or 0
    decided = count(Invoice.decided_by != "")
    overrides = count(Invoice.human_override.is_(True))
    needs_human = count(Invoice.status.in_(("flagged", "review")))
    auto_cleared = count(Invoice.status == "approved", Invoice.decided_by == "", Invoice.human_override.is_(False))
    avg_ms = db.scalar(select(func.avg(Invoice.processing_ms)).where(Invoice.processing_ms > 0)) or 0
    now = datetime.now(timezone.utc)
    recent = count(Invoice.created_at >= now - timedelta(minutes=5))
    week = []
    for d in range(6, -1, -1):
        start = (now - timedelta(days=d)).replace(hour=0, minute=0, second=0, microsecond=0)
        week.append({"day": start.date().isoformat(), "count": count(Invoice.created_at >= start, Invoice.created_at < start + timedelta(days=1))})
    return {
        "invoices_received": total + exact_count, "invoices_stored": total, "processed": done,
        "repeats_caught": dup_invoices + exact_count, "exact_repeats_blocked_at_upload": exact_count,
        "money_kept_from_double_payment": round(float(held) + exact_amount, 2),
        "avg_processing_seconds": round(avg_ms / 1000, 2),
        "human_override_rate": round(overrides / decided, 3) if decided else 0.0,
        "queue_depth": needs_human, "jobs_in_flight": jobqueue.depth(db),
        "cleared_without_human_pct": round(100 * auto_cleared / done) if done else 0,
        "throughput_per_minute": round(recent / 5, 1), "weekly": week,
        "manual_baseline_minutes_per_invoice": 4,  # assumption shown in the benchmark: a person takes ~4 min per invoice
        "minutes_saved": round(auto_cleared * 4 - needs_human * 0.5, 1),
    }
