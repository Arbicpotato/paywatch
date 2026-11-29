"""The one shared pipeline: receive -> fingerprint -> extract -> validate -> duplicate and fraud check -> route -> log.
Rule-based code makes every final decision. AI (when used) only reads fields."""
import json
import logging
import re
import time
from datetime import timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import settings_store
from .anomaly import anomaly_flags, trust_score
from .audit import append_audit, lock_chain
from .dedupe import field_hash, find_duplicate
from .extraction import extract_invoice
from .models import BankChange, Invoice, Vendor, as_utc
from .validation import failed_reasons, norm_name, norm_number, validate

log = logging.getLogger("paywatch.pipeline")
IST = timezone(timedelta(hours=5, minutes=30))  # India has no daylight saving; the "odd hour" flag is judged in local time
HISTORY_LIMIT = 200  # fraud rules look at a vendor's most recent approved invoices, not all of them

EDITABLE = ("vendor_name", "gstin", "invoice_number", "invoice_date", "due_date", "po_number", "bank_account",
            "currency", "subtotal", "cgst", "sgst", "igst", "total")


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s or "")


def _bank_key(s: str) -> str:
    d = _digits(s)
    return d[-4:] if d else ""


def fields_of(inv: Invoice) -> dict:
    d = {k: getattr(inv, k) for k in EDITABLE}
    d["line_items"] = json.loads(inv.line_items or "[]")
    return d


def _vendor_for(db: Session, name: str, gstin: str) -> tuple[Vendor | None, bool]:
    if not name:
        return None, False
    key = norm_name(name)
    v = db.scalar(select(Vendor).where(Vendor.norm_name == key))
    if v is None and gstin:
        v = db.scalar(select(Vendor).where(Vendor.gstin == gstin))
    if v:
        return v, False
    v = Vendor(name=name, norm_name=key, gstin=gstin)
    db.add(v)
    db.flush()
    return v, True


def _row(i: Invoice) -> dict:
    return {"id": i.id, "vendor_name": i.vendor_name, "gstin": i.gstin, "invoice_number": i.invoice_number,
            "invoice_date": i.invoice_date, "total": i.total, "field_hash": i.field_hash, "file_sha256": i.file_sha256}


def refresh_trust(db: Session, v: Vendor) -> None:
    mine = Invoice.vendor_id == v.id
    by_status = dict(db.execute(select(Invoice.status, func.count()).where(mine).group_by(Invoice.status)).all())
    count = lambda *w: db.scalar(select(func.count()).select_from(Invoice).where(mine, *w)) or 0  # noqa: E731
    v.trust_score = trust_score(
        invoices=by_status.get("approved", 0),
        repeats=count(Invoice.dup_of_id.is_not(None)),
        bank_changes=db.scalar(select(func.count()).select_from(BankChange).where(BankChange.vendor_id == v.id)) or 0,
        high_amount=count(Invoice.flags.contains('"amount_high"', autoescape=True)),
        rejected=by_status.get("rejected", 0),
    )


def evaluate(db: Session, inv: Invoice, trace_id: str = "", actor: str = "pipeline") -> None:
    """Validate, check duplicates and fraud flags, then route. Used after extraction AND after a human edit."""
    lock_chain(db)
    cfg = settings_store.get_all(db)
    f = fields_of(inv)
    inv.norm_number = norm_number(inv.invoice_number)
    inv.field_hash = field_hash(f)
    vendor, is_new = _vendor_for(db, inv.vendor_name, inv.gstin)
    inv.vendor_id = vendor.id if vendor else None

    checks = validate(f)
    inv.checks = json.dumps(checks)
    append_audit(db, actor=actor, action="invoice.validated", target=f"invoice:{inv.id}",
                 detail={"failed": failed_reasons(checks)}, trace_id=trace_id)

    # Any finished copy counts as the original. Unfinished ones are skipped, and the chain lock makes workers take turns.
    cond = [Invoice.field_hash == inv.field_hash]
    if inv.vendor_id:
        cond.append(Invoice.vendor_id == inv.vendor_id)
    if inv.norm_number:
        cond.append(Invoice.norm_number == inv.norm_number)
    cands = db.scalars(select(Invoice).where(Invoice.id != inv.id, Invoice.status.notin_(("queued", "processing")),
                                             Invoice.invoice_number != "", or_(*cond))).all()
    dup = find_duplicate(dict(_row(inv)), [_row(c) for c in cands], cfg["repeat_threshold"])
    inv.dup_of_id, inv.dup_level, inv.dup_score = (dup.match_id, dup.level, dup.score) if dup.is_dup else (None, "", 0)
    append_audit(db, actor=actor, action="invoice.duplicate_check", target=f"invoice:{inv.id}",
                 detail={"level": dup.level, "score": dup.score, "match": dup.match_id, "reasons": dup.reasons}, trace_id=trace_id)

    # fraud and anomaly flags
    history = []
    bank_changed = False
    if vendor:
        approved = db.execute(select(Invoice.invoice_number, Invoice.total)
                              .where(Invoice.vendor_id == vendor.id, Invoice.status == "approved", Invoice.id != inv.id)
                              .order_by(Invoice.id.desc()).limit(HISTORY_LIMIT)).all()
        history = [{"invoice_number": n, "total": t} for n, t in approved]
        new_key = _bank_key(inv.bank_account)
        if vendor.bank_account and new_key and _bank_key(vendor.bank_account) != new_key:
            bank_changed = True
            exists = db.scalar(select(BankChange.id).where(BankChange.invoice_id == inv.id, BankChange.new_account == inv.bank_account))
            if not exists:
                db.add(BankChange(vendor_id=vendor.id, invoice_id=inv.id, old_account=vendor.bank_account, new_account=inv.bank_account))
        elif not vendor.bank_account and inv.bank_account:
            vendor.bank_account = inv.bank_account
    other = None
    if inv.norm_number:
        other = db.scalar(select(Invoice).where(Invoice.norm_number == inv.norm_number, Invoice.vendor_id != inv.vendor_id,
                                                Invoice.id < inv.id).limit(1))
    flags = anomaly_flags(f, history, bank_changed=bank_changed, new_vendor=is_new,
                          other_vendor_same_number=_row(other) if other else None,
                          received_at=as_utc(inv.created_at).astimezone(IST) if inv.created_at else None)
    inv.flags = json.dumps(flags)

    # route
    reasons: list[str] = []
    if dup.is_dup:
        status = "flagged"
        reasons.append(f"{dup.level.capitalize()} repeat of invoice #{dup.match_id} (score {dup.score}). " + " ".join(dup.reasons))
    else:
        status = "approved"
    if any(fl["severity"] == "high" for fl in flags):
        status = "flagged"
        reasons += [fl["message"] for fl in flags if fl["severity"] == "high"]
    bad = failed_reasons(checks)
    if bad and status == "approved":
        status = "review"
    reasons += bad
    if inv.confidence < cfg["confidence_floor"]:
        low = [k for k, v in json.loads(inv.field_conf or "{}").items() if v < 0.6 and k in ("vendor_name", "invoice_number", "invoice_date", "total")]
        reasons.append("Low confidence" + (": " + ", ".join(low) if low else f" ({inv.confidence:.0%})"))
        if status == "approved":
            status = "review"
    if status == "approved" and inv.total > cfg["approval_limit"]:
        status = "review"
        reasons.append(f"Amount is above the approval limit of {cfg['approval_limit']:,.0f}")
    if status == "approved":
        med = [fl["message"] for fl in flags if fl["severity"] == "medium"]
        if med:
            status = "review"
            reasons += med
    inv.status, inv.why = status, " ".join(reasons)
    if vendor:
        refresh_trust(db, vendor)
    append_audit(db, actor=actor, action="invoice.routed", target=f"invoice:{inv.id}",
                 detail={"status": status, "why": inv.why[:400]}, trace_id=trace_id)


def process_invoice(db: Session, invoice_id: int, trace_id: str = "") -> None:
    inv = db.get(Invoice, invoice_id)
    if inv is None:
        return  # invoice vanished: nothing to do, not an error worth retrying
    if inv.status in ("approved", "flagged", "review", "rejected") and inv.invoice_number:
        return  # idempotent: already processed, reprocessing creates nothing
    t0 = time.time()
    inv.status = "processing"
    db.commit()
    with open(inv.file_path, "rb") as fh:
        data = fh.read()
    res = extract_invoice(data, inv.filename, inv.content_type)  # raises ExtractionError -> retried by the queue
    for k, val in res.fields.items():
        if k in EDITABLE:
            setattr(inv, k, val if val is not None else "")
    inv.line_items = json.dumps(res.line_items)
    inv.field_conf = json.dumps(res.conf)
    inv.confidence = res.overall
    inv.extractor = res.provider
    if not inv.vendor_name and not inv.invoice_number and not inv.total:
        raise ValueError("Extractor returned no usable fields")
    append_audit(db, actor="pipeline", action="invoice.extracted", target=f"invoice:{inv.id}",
                 detail={"provider": res.provider, "confidence": res.overall}, trace_id=trace_id)
    evaluate(db, inv, trace_id)
    inv.processing_ms = int((time.time() - t0) * 1000)
    append_audit(db, actor="pipeline", action="invoice.processed", target=f"invoice:{inv.id}",
                 detail={"status": inv.status, "ms": inv.processing_ms, "confidence": res.overall,
                         "vendor": inv.vendor_name, "dup": bool(inv.dup_of_id)}, trace_id=trace_id)
    db.commit()
