"""Chaos panel (demo only). Disabled when PAYWATCH_ENV=prod or PAYWATCH_DEMO_ENABLED=false."""
import random
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import extraction, jobqueue, observability, synth
from ..audit import append_audit
from ..config import get_settings
from ..deps import get_db, require_role, trace_id
from ..intake import ingest_one
from ..models import Invoice, User
from ..simulate import make_batch

router = APIRouter(prefix="/demo", tags=["demo"])
SCENARIOS = ("run-simulator", "duplicate-burst", "break-extractor", "format-change", "kill-worker")


def _inline_if_no_workers(db: Session) -> None:
    if not get_settings().worker_enabled:
        jobqueue.drain()


@router.post("/{scenario}")
def run(scenario: str, request: Request, count: int = 5, admin: User = Depends(require_role("admin")), db: Session = Depends(get_db)):
    if not get_settings().demo_enabled:
        raise HTTPException(status_code=404, detail="Not found")
    if scenario not in SCENARIOS:
        raise HTTPException(status_code=404, detail=f"Unknown scenario. Use one of: {', '.join(SCENARIOS)}")
    count = max(1, min(count, 300))
    tid = trace_id(request)
    kw = dict(source="simulator", uploaded_by=admin.email, trace_id=tid)
    rng = random.Random(time.time_ns())
    out: dict = {"scenario": scenario}

    if scenario == "run-simulator":
        batch = make_batch(count, seed=rng.randrange(1, 10**9), dup_rate=0.2)
        out["results"] = [ingest_one(db, data=b["data"], filename=b["name"], **kw)["status"] for b in batch]
    elif scenario == "duplicate-burst":
        base = db.scalar(select(Invoice).where(Invoice.status == "approved", Invoice.invoice_number != "").order_by(Invoice.id.desc()))
        if base is None:  # nothing to repeat yet: create and process one original first
            inv = synth.make_invoice(rng, vendor_idx=0)
            ingest_one(db, data=synth.render_png(inv), filename="original.png", **kw)
            jobqueue.drain()
            base = db.scalar(select(Invoice).where(Invoice.invoice_number != "").order_by(Invoice.id.desc()))
        truth = {"vendor_name": base.vendor_name, "gstin": base.gstin, "invoice_number": base.invoice_number,
                 "invoice_date": base.invoice_date, "due_date": base.due_date, "currency": base.currency,
                 "subtotal": base.subtotal, "cgst": base.cgst, "sgst": base.sgst, "igst": base.igst, "total": base.total,
                 "bank_account": base.bank_account or "HDFC ••4471", "po_number": base.po_number, "line_items": []}
        results = []
        for i in range(8):
            blur = 0.3 + 0.1 * i
            data = synth.render_pdf(truth) if i % 3 == 0 else synth.render_png(truth, blur=blur)
            results.append(ingest_one(db, data=data, filename=f"resend_{i}", **kw)["status"])
        out["results"] = results
    elif scenario == "break-extractor":
        extraction.set_broken(True)
        for b in make_batch(8, seed=rng.randrange(1, 10**9), dup_rate=0, bad_rate=0, blur_rate=0):
            ingest_one(db, data=b["data"], filename=b["name"], **kw)
        out["note"] = "Extractor switched off. Jobs will fail, retry with backoff, then go to the failed-jobs list."
    elif scenario == "format-change":
        for i in range(10):
            inv = synth.make_invoice(rng, vendor_idx=3)  # Kaveri Packaging changes its layout
            ingest_one(db, data=synth.render_png(inv, alt=True), filename=f"kaveri_new_layout_{i}.png", **kw)
        out["note"] = "Kaveri Packaging now sends a new layout the reader has not seen."
    elif scenario == "kill-worker":
        jobqueue.stop_workers()
        for b in make_batch(6, seed=rng.randrange(1, 10**9), dup_rate=0):
            ingest_one(db, data=b["data"], filename=b["name"], **kw)
        out["note"] = "Workers stopped. Invoices are safe on the queue and will resume on recovery."
    append_audit(db, actor=admin.email, action="demo.run", target="", detail={"scenario": scenario}, trace_id=tid)
    db.commit()
    _inline_if_no_workers(db)
    out["incidents_opened"] = [i.id for i in observability.detect(db)]
    return out
