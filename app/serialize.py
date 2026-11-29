import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from .audit import event_to_dict
from .models import AuditEvent, Invoice
from .pipeline import EDITABLE


def invoice_out(inv: Invoice) -> dict:
    return {
        "id": inv.id, "vendor": inv.vendor_name, "vendor_id": inv.vendor_id, "number": inv.invoice_number, "date": inv.invoice_date,
        "amount": inv.total, "status": inv.status, "confidence": inv.confidence, "source": inv.source,
        "duplicate": bool(inv.dup_of_id), "dup_of": inv.dup_of_id, "dup_level": inv.dup_level, "dup_score": inv.dup_score,
        "why": inv.why, "human_override": inv.human_override, "created_at": inv.created_at.isoformat() if inv.created_at else None,
    }


def invoice_detail(db: Session, inv: Invoice) -> dict:
    conf = json.loads(inv.field_conf or "{}")
    fields = {k: {"value": getattr(inv, k), "confidence": conf.get(k, 0.0), "low": conf.get(k, 0.0) < 0.6} for k in EDITABLE}
    original = db.get(Invoice, inv.dup_of_id) if inv.dup_of_id else None
    timeline = db.scalars(select(AuditEvent).where(AuditEvent.target == f"invoice:{inv.id}").order_by(AuditEvent.id)).all()
    out = invoice_out(inv)
    out.update({
        "filename": inv.filename, "content_type": inv.content_type, "extractor": inv.extractor, "sender": inv.sender,
        "fields": fields, "line_items": json.loads(inv.line_items or "[]"), "checks": json.loads(inv.checks or "[]"),
        "flags": json.loads(inv.flags or "[]"), "decided_by": inv.decided_by, "trace_id": inv.trace_id,
        "processing_ms": inv.processing_ms, "file_url": f"/invoices/{inv.id}/file",
        "original": invoice_out(original) if original else None,
        "timeline": [{"ts": e["ts"], "actor": e["actor"], "action": e["action"], "detail": e["detail"], "trace_id": e["trace_id"]}
                     for e in map(event_to_dict, timeline)],
    })
    return out
