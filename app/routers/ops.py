"""Health, incidents, failed jobs, vendors and 'Ask PayWatch'."""
import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from .. import jobqueue, observability
from ..audit import append_audit
from ..deps import get_db, require_role, trace_id
from ..models import BankChange, Incident, Invoice, Job, User, Vendor
from ..schemas import QuestionIn

router = APIRouter(tags=["ops"])


@router.get("/health/pipeline")
def pipeline_health(user: User = Depends(require_role("reviewer")), db: Session = Depends(get_db)):
    observability.detect(db)  # evaluate now, so the page never shows stale state
    incidents = db.scalars(select(Incident).order_by(Incident.id.desc()).limit(20)).all()
    cards = observability.health_cards(db)
    overall = "red" if any(c["status"] == "red" for c in cards) else "amber" if any(c["status"] == "amber" for c in cards) else "green"
    done = [i for i in incidents if i.status == "recovered" and i.seconds_to_diagnose]
    return {"overall": overall, "cards": cards, "metrics": observability.pipeline_metrics(db),
            "incidents": [observability.incident_to_dict(i) for i in incidents],
            "time_to_diagnosis": {"average_seconds": int(sum(i.seconds_to_diagnose for i in done) / len(done)) if done else None,
                                  "manual_baseline_seconds": observability.MANUAL_DIAGNOSIS_BASELINE_SECONDS}}


@router.post("/incidents/{incident_id}/recover")
def recover(incident_id: int, request: Request, user: User = Depends(require_role("reviewer")), db: Session = Depends(get_db)):
    inc = db.get(Incident, incident_id)
    if inc is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    if inc.status == "recovered":
        return observability.incident_to_dict(inc)  # idempotent
    res = observability.recover_incident(db, inc, user.email, trace_id(request))
    return {**observability.incident_to_dict(inc), **res}


def _job_out(j: Job, inv: Invoice | None) -> dict:
    return {"id": j.id, "invoice_id": j.invoice_id, "invoice": inv.invoice_number if inv else "", "vendor": inv.vendor_name if inv else "",
            "filename": inv.filename if inv else "", "status": j.status, "attempts": j.attempts, "max_attempts": j.max_attempts,
            "error": j.last_error, "next_try": j.run_after.isoformat() if j.run_after else None}


@router.get("/jobs/failed")
def failed_jobs(user: User = Depends(require_role("reviewer")), db: Session = Depends(get_db)):
    rows = db.execute(select(Job, Invoice).outerjoin(Invoice, Invoice.id == Job.invoice_id)
                      .where(Job.status.in_(("dead", "retrying"))).order_by(Job.id)).all()
    return {"total": len(rows), "items": [_job_out(j, inv) for j, inv in rows]}


@router.post("/jobs/retry-all")
def retry_all(request: Request, user: User = Depends(require_role("reviewer")), db: Session = Depends(get_db)):
    rows = db.scalars(select(Job).where(Job.status == "dead")).all()
    for j in rows:
        jobqueue.retry(db, j, user.email, trace_id(request))
    db.commit()
    return {"retried": len(rows)}


@router.post("/jobs/{job_id}/retry")
def retry_one(job_id: int, request: Request, user: User = Depends(require_role("reviewer")), db: Session = Depends(get_db)):
    j = db.get(Job, job_id)
    if j is None:
        raise HTTPException(status_code=404, detail="Job not found")
    jobqueue.retry(db, j, user.email, trace_id(request))
    db.commit()
    return _job_out(j, db.get(Invoice, j.invoice_id))


def _mask(acct: str) -> str:
    d = "".join(ch for ch in (acct or "") if ch.isdigit())
    return f"••{d[-4:]}" if d else ""


@router.get("/vendors")
def vendors(user: User = Depends(require_role("reviewer")), db: Session = Depends(get_db)):
    counts = {vid: (n, rep) for vid, n, rep in db.execute(
        select(Invoice.vendor_id, func.count(), func.sum(case((Invoice.dup_of_id.is_not(None), 1), else_=0))).group_by(Invoice.vendor_id))}
    out = []
    for v in db.scalars(select(Vendor).order_by(Vendor.name)):
        n, rep = counts.get(v.id, (0, 0))
        out.append({"id": v.id, "name": v.name, "gstin": v.gstin, "invoices": n, "repeats": int(rep or 0), "trust_score": v.trust_score})
    return {"total": len(out), "items": out}


@router.get("/vendors/{vendor_id}")
def vendor(vendor_id: int, user: User = Depends(require_role("reviewer")), db: Session = Depends(get_db)):
    v = db.get(Vendor, vendor_id)
    if v is None:
        raise HTTPException(status_code=404, detail="Vendor not found")
    invs = db.scalars(select(Invoice).where(Invoice.vendor_id == v.id).order_by(Invoice.id.desc())).all()
    changes = db.scalars(select(BankChange).where(BankChange.vendor_id == v.id).order_by(BankChange.id.desc())).all()
    return {"id": v.id, "name": v.name, "gstin": v.gstin, "bank": _mask(v.bank_account), "trust_score": v.trust_score,
            "since": v.created_at.date().isoformat() if v.created_at else None,
            "invoices": [{"id": i.id, "number": i.invoice_number, "date": i.invoice_date, "amount": i.total, "status": i.status,
                          "dup_level": i.dup_level} for i in invs],
            "bank_changes": [{"invoice_id": c.invoice_id, "from": _mask(c.old_account), "to": _mask(c.new_account),
                              "at": c.created_at.isoformat()} for c in changes]}


def _quarter_start() -> datetime:
    n = datetime.now(timezone.utc)
    return n.replace(month=3 * ((n.month - 1) // 3) + 1, day=1, hour=0, minute=0, second=0, microsecond=0)


@router.post("/ask")
def ask(body: QuestionIn, user: User = Depends(require_role("reviewer")), db: Session = Depends(get_db)):
    """'Ask PayWatch': answers come only from the data, through fixed queries. The question text is never executed."""
    q = body.question.lower()
    since = _quarter_start()
    if any(w in q for w in ("twice", "duplicate", "repeat", "double")):
        rows = db.execute(select(Invoice.vendor_name, func.count(), func.coalesce(func.sum(Invoice.total), 0))
                          .where(Invoice.dup_of_id.is_not(None), Invoice.created_at >= since).group_by(Invoice.vendor_name)).all()
        paid_twice = db.execute(select(Invoice.vendor_name, func.count()).where(Invoice.dup_of_id.is_not(None), Invoice.status == "approved",
                                                                              Invoice.created_at >= since, Invoice.human_override.is_(False))
                                .group_by(Invoice.vendor_name)).all()
        if paid_twice:
            ans = "Possibly paid twice (repeat approved without review): " + ", ".join(f"{v} ({c})" for v, c in paid_twice) + "."
        elif rows:
            ans = (f"No vendor was paid twice this quarter. {sum(r[1] for r in rows)} repeats were caught before payment: "
                   + ", ".join(f"{v} ({c})" for v, c, _ in rows) + ".")
        else:
            ans = "No repeats were caught this quarter, and none were paid twice."
        return {"answer": ans, "data": [{"vendor": v, "repeats": c, "amount": float(a)} for v, c, a in rows]}
    if "waiting" in q or "queue" in q or "review" in q:
        n = db.scalar(select(func.count()).select_from(Invoice).where(Invoice.status.in_(("flagged", "review")))) or 0
        return {"answer": f"{n} invoice(s) are waiting for a person.", "data": {"waiting": n}}
    if "how many" in q or "total" in q or "received" in q:
        n = db.scalar(select(func.count()).select_from(Invoice).where(Invoice.created_at >= since)) or 0
        amt = db.scalar(select(func.coalesce(func.sum(Invoice.total), 0)).where(Invoice.created_at >= since)) or 0
        return {"answer": f"{n} invoices this quarter, worth {float(amt):,.0f} in total.", "data": {"count": n, "amount": float(amt)}}
    for v in db.scalars(select(Vendor)):
        if v.name.lower() in q:
            n = db.scalar(select(func.count()).select_from(Invoice).where(Invoice.vendor_id == v.id)) or 0
            return {"answer": f"{v.name}: {n} invoices, trust score {v.trust_score}/100.", "data": {"vendor": v.name, "invoices": n}}
    return {"answer": "I can answer questions about repeats, the review queue, invoice totals and individual vendors. Try: "
                      "'Which vendors did we pay twice this quarter?'", "data": None}
