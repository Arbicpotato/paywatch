"""Job queue stored in the database (Postgres in production, SQLite in tests).

Reliability features from the feature list (P0):
  retries with exponential backoff, dead-letter state with one-click retry, idempotent enqueue,
  bounded concurrency (N worker threads), and recovery of jobs held by a killed worker (stale lock reclaim).
"""
import logging
import random
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import db as dbm
from .audit import append_audit
from .config import get_settings
from .models import Invoice, Job

log = logging.getLogger("paywatch.queue")
STALE_LOCK_SECONDS = 300  # longer than the OCR timeout, so a slow scan is not mistaken for a dead worker


def _now() -> datetime:
    return datetime.now(timezone.utc)


def enqueue(db: Session, invoice_id: int, trace_id: str = "", kind: str = "process_invoice") -> Job:
    """Idempotent: one job per (kind, invoice). Asking twice returns the existing job."""
    job = db.scalar(select(Job).where(Job.kind == kind, Job.invoice_id == invoice_id))
    if job:
        return job
    job = Job(kind=kind, invoice_id=invoice_id, status="queued", max_attempts=get_settings().max_attempts, trace_id=trace_id)
    db.add(job)
    db.flush()
    return job


def reclaim_stale(db: Session) -> int:
    """A worker that died mid-job leaves it 'running'. After a timeout it goes back on the queue,
    unless it already used all its attempts (a file that crashes the process): then it is dead-lettered."""
    cutoff = _now() - timedelta(seconds=STALE_LOCK_SECONDS)
    stale = db.scalars(select(Job).where(Job.status == "running", Job.locked_at < cutoff)).all()
    for job in stale:
        if job.attempts >= job.max_attempts:
            fail(db, job, "Worker timed out or crashed on every attempt")
        else:
            job.status, job.locked_by, job.run_after = "retrying", "", _now()
    if stale:
        log.warning("reclaimed %s stale job(s)", len(stale))
    return len(stale)


def claim(db: Session, worker_id: str) -> Optional[Job]:
    stmt = (select(Job).where(Job.status.in_(("queued", "retrying")), Job.run_after <= _now())
            .order_by(Job.id).limit(1).with_for_update(skip_locked=True))  # ignored by SQLite
    job = db.scalar(stmt)
    if job is None:
        return None
    job.status, job.attempts, job.locked_by, job.locked_at = "running", job.attempts + 1, worker_id, _now()
    db.commit()
    return job


def complete(db: Session, job: Job) -> None:
    job.status, job.finished_at, job.last_error, job.locked_by = "done", _now(), "", ""
    db.commit()


def fail(db: Session, job: Job, error: str) -> str:
    """Record a failed attempt. Returns 'retrying' or 'dead'."""
    s = get_settings()
    job.last_error = error[:1000]
    job.locked_by = ""
    append_audit(db, actor="worker", action="job.failed_attempt", target=f"invoice:{job.invoice_id}",
                 detail={"job": job.id, "attempt": job.attempts, "error": error[:300]}, trace_id=job.trace_id)
    if job.attempts >= job.max_attempts:
        job.status, job.finished_at = "dead", _now()
        inv = db.get(Invoice, job.invoice_id)
        if inv and inv.status in ("queued", "processing"):
            # Graceful degradation: extractor failed every time, so a human takes over.
            inv.status = "review"
            inv.why = "Automatic reading failed after %d tries (%s). Enter the fields by hand." % (job.attempts, error[:120])
        append_audit(db, actor="worker", action="job.dead_letter", target=f"invoice:{job.invoice_id}",
                     detail={"job": job.id, "attempts": job.attempts, "error": error[:300]}, trace_id=job.trace_id)
        db.commit()
        return "dead"
    delay = s.backoff_base_seconds * (2 ** (job.attempts - 1)) * (0.8 + 0.4 * random.random())
    job.status, job.run_after = "retrying", _now() + timedelta(seconds=delay)
    inv = db.get(Invoice, job.invoice_id)
    if inv and inv.status == "processing":
        inv.status = "queued"
    db.commit()
    return "retrying"


def retry(db: Session, job: Job, actor: str, trace_id: str = "") -> None:
    """One-click retry from the dead-letter view. Safe to call twice."""
    if job.status not in ("dead", "retrying"):
        return
    job.status, job.attempts, job.run_after, job.last_error, job.finished_at = "queued", 0, _now(), "", None
    inv = db.get(Invoice, job.invoice_id)
    if inv and inv.status == "review" and inv.vendor_name == "" and not inv.invoice_number:
        inv.status = "queued"
    append_audit(db, actor=actor, action="job.retried", target=f"invoice:{job.invoice_id}", detail={"job": job.id}, trace_id=trace_id)


def depth(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(Job).where(Job.status.in_(("queued", "retrying", "running")))) or 0


# ---------------------------------------------------------------- workers
_threads: list[threading.Thread] = []
_stop = threading.Event()
_alive: dict[str, float] = {}  # worker id -> last heartbeat


def run_one(worker_id: str) -> bool:
    """Claim and process one job in its own session. Returns True if a job was handled."""
    from .pipeline import process_invoice  # late import: pipeline imports this module
    with dbm.SessionLocal() as db:
        reclaim_stale(db)
        db.commit()
        job = claim(db, worker_id)
        if job is None:
            return False
        try:
            process_invoice(db, job.invoice_id, job.trace_id)
            complete(db, job)
        except Exception as e:  # any failure is a failed attempt, never a lost invoice
            db.rollback()
            job = db.get(Job, job.id)
            fail(db, job, f"{type(e).__name__}: {e}")
        return True


def drain(max_jobs: int = 1000, worker_id: str = "inline") -> int:
    """Process everything that is due, in this thread. Used by tests, the simulator and benchmarks."""
    n = 0
    while n < max_jobs and run_one(worker_id):
        n += 1
    return n


def _loop(worker_id: str) -> None:
    poll = get_settings().worker_poll_seconds
    while not _stop.is_set():
        _alive[worker_id] = time.time()
        try:
            if not run_one(worker_id):
                _stop.wait(poll)
        except Exception:
            log.exception("worker loop error")
            _stop.wait(poll)
    _alive.pop(worker_id, None)


def start_workers(n: Optional[int] = None) -> int:
    global _threads
    stop_workers(wait=False)
    _stop.clear()
    n = n or get_settings().extract_concurrency  # the cap on concurrent extractions
    _threads = [threading.Thread(target=_loop, args=(f"w-{uuid.uuid4().hex[:6]}",), daemon=True, name="pw-worker") for _ in range(n)]
    for t in _threads:
        t.start()
    return n


def stop_workers(wait: bool = True) -> None:
    _stop.set()
    if wait:
        for t in _threads:
            t.join(timeout=5)
    _threads.clear()


def workers_alive() -> int:
    return sum(1 for ts in _alive.values() if time.time() - ts < 15)
