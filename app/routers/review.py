import json
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import append_audit
from ..deps import get_db, require_role, trace_id
from ..models import AuditEvent, BankChange, Invoice, User, Vendor
from ..pipeline import EDITABLE, refresh_trust
from ..serialize import invoice_detail, invoice_out

router = APIRouter(prefix="/review", tags=["review"])
OPEN = ("flagged", "review")


def _diff_rows(inv: Invoice, other: Invoice | None) -> list[dict]:
    if other is None:
        return []
    rows = []
    for k in ("vendor_name", "invoice_number", "invoice_date", "total", "bank_account"):
        a, b = getattr(inv, k), getattr(other, k)
        rows.append({"field": k, "this": a, "earlier": b, "different": a != b})
    return rows


@router.get("")
def queue(user: User = Depends(require_role("reviewer")), db: Session = Depends(get_db)):
    rows = db.scalars(select(Invoice).where(Invoice.status.in_(OPEN)).order_by(Invoice.id)).all()
    items = []
    for inv in rows:
        orig = db.get(Invoice, inv.dup_of_id) if inv.dup_of_id else None
        d = invoice_out(inv)
        d["original"] = invoice_out(orig) if orig else None
        d["diff"] = _diff_rows(inv, orig)
        d["checks_failed"] = [c for c in json.loads(inv.checks or "[]") if not c["ok"]]
        items.append(d)
    return {"total": len(items), "items": items}


def _decide(db: Session, invoice_id: int, user: User, request: Request, *, new_status: str, action: str, override: bool):
    inv = db.get(Invoice, invoice_id)
    if inv is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    if inv.status == new_status and inv.decided_by:
        return invoice_detail(db, inv)  # idempotent: a double click does nothing
    if inv.status not in OPEN:
        raise HTTPException(status_code=409, detail=f"Invoice is already {inv.status}")
    bc = None
    if new_status == "approved":
        missing = [k for k in ("vendor_name", "invoice_number", "invoice_date") if not getattr(inv, k)] + (["total"] if not inv.total else [])
        if missing:  # e.g. an invoice the reader could not read: a person must fill the fields in first
            raise HTTPException(status_code=422, detail="Fill in before approving: " + ", ".join(missing))
        bc = db.scalar(select(BankChange).where(BankChange.invoice_id == inv.id))
        if bc and db.scalar(select(AuditEvent.id).where(AuditEvent.action == "invoice.fields_edited", AuditEvent.actor == user.email,
                                                         AuditEvent.target == f"invoice:{inv.id}").limit(1)):
            # Whoever edited this invoice cannot also confirm a bank change on it.
            raise HTTPException(status_code=403, detail="A bank account change must be confirmed by someone who did not edit this invoice")
    inv.status, inv.decided_by = new_status, user.email
    inv.human_override = inv.human_override or override
    if bc and inv.vendor_id:  # a person confirmed the new bank details
        v = db.get(Vendor, inv.vendor_id)
        if v:
            v.bank_account = inv.bank_account
    append_audit(db, actor=user.email, action=action, target=f"invoice:{inv.id}",
                 detail={"override": override, "previous_why": inv.why[:300]}, trace_id=trace_id(request))
    if inv.vendor_id:
        refresh_trust(db, db.get(Vendor, inv.vendor_id))
    db.commit()
    return invoice_detail(db, inv)


@router.post("/{invoice_id}/approve")
def approve(invoice_id: int, request: Request, user: User = Depends(require_role("reviewer")), db: Session = Depends(get_db)):
    inv = db.get(Invoice, invoice_id)
    override = bool(inv and (inv.dup_of_id or inv.status == "flagged"))  # approving something the system flagged
    return _decide(db, invoice_id, user, request, new_status="approved", action="review.approved", override=override)


@router.post("/{invoice_id}/reject-repeat")
def reject_repeat(invoice_id: int, request: Request, user: User = Depends(require_role("reviewer")), db: Session = Depends(get_db)):
    return _decide(db, invoice_id, user, request, new_status="rejected", action="review.rejected_repeat", override=False)


@router.post("/{invoice_id}/mark-different")
def mark_different(invoice_id: int, request: Request, user: User = Depends(require_role("reviewer")), db: Session = Depends(get_db)):
    """The system thought it was a repeat; a person says it is a genuinely different invoice. Counts as an override."""
    inv = db.get(Invoice, invoice_id)
    if inv is not None and inv.status in OPEN:
        inv.dup_of_id, inv.dup_level, inv.dup_score = None, "", 0
    return _decide(db, invoice_id, user, request, new_status="approved", action="review.marked_different", override=True)
