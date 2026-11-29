import json
import os
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..audit import append_audit
from ..config import get_settings
from ..deps import get_db, require_role, trace_id
from ..intake import ingest_many
from ..models import Invoice, User
from ..pipeline import EDITABLE, evaluate
from ..schemas import FieldsPatch
from ..serialize import invoice_detail, invoice_out

router = APIRouter(prefix="/invoices", tags=["invoices"])
SORTS = {"date": Invoice.invoice_date, "amount": Invoice.total, "vendor": Invoice.vendor_name, "number": Invoice.invoice_number,
         "status": Invoice.status, "received": Invoice.created_at, "id": Invoice.id}
MAX_FILES_PER_REQUEST = 200
MAX_REQUEST_BYTES = 100 * 1024 * 1024  # all files in one request together; only ZIPs may be bigger than the per-file cap


@router.post("/upload")
async def upload(request: Request, files: list[UploadFile] = File(...), user: User = Depends(require_role("uploader")),
                 db: Session = Depends(get_db)):
    if len(files) > MAX_FILES_PER_REQUEST:
        raise HTTPException(status_code=413, detail=f"At most {MAX_FILES_PER_REQUEST} files per request")
    cap = get_settings().max_upload_bytes
    blobs, left = [], MAX_REQUEST_BYTES
    for f in files:
        data = await f.read(min(cap, left) + 1)  # one byte over the cap is enough for ingest_one to reject it
        if len(data) > cap and data[:4] == b"PK\x03\x04":  # a ZIP may be larger than one invoice; its contents are re-checked individually
            data += await f.read(left - len(data) + 1)
        left -= len(data)
        if left < 0:
            raise HTTPException(status_code=413, detail=f"Upload is over {MAX_REQUEST_BYTES // (1024 * 1024)} MB in total")
        blobs.append((f.filename or "file", data))
    results = await run_in_threadpool(ingest_many, db, blobs, source="upload", sender=user.email, uploaded_by=user.email,
                                      trace_id=trace_id(request))
    return {"results": results, "queued": sum(r["status"] == "queued" for r in results),
            "exact_repeats": sum(r["status"] == "exact_repeat" for r in results),
            "rejected": sum(r["status"] == "rejected" for r in results)}


@router.get("")
def list_invoices(q: Optional[str] = Query(None, max_length=100), status: Optional[str] = None, vendor: Optional[str] = Query(None, max_length=200),
                  sort: str = "received:desc", page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=200),
                  user: User = Depends(require_role("uploader")), db: Session = Depends(get_db)):
    stmt = select(Invoice)
    if q:
        n = q.strip().lower()
        stmt = stmt.where(or_(func.lower(Invoice.vendor_name).contains(n, autoescape=True),
                              func.lower(Invoice.invoice_number).contains(n, autoescape=True)))
    if status and status != "all":
        stmt = stmt.where(Invoice.status == status)
    if vendor:
        stmt = stmt.where(func.lower(Invoice.vendor_name) == vendor.lower())
    key, _, direction = sort.partition(":")
    col = SORTS.get(key)
    if col is None:
        raise HTTPException(status_code=422, detail="Unknown sort field")
    stmt = stmt.order_by(col.desc() if direction != "asc" else col.asc(), Invoice.id.desc())
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = db.scalars(stmt.limit(page_size).offset((page - 1) * page_size)).all()
    return {"total": total, "page": page, "page_size": page_size, "items": [invoice_out(r) for r in rows]}


def _get(db: Session, invoice_id: int) -> Invoice:
    inv = db.get(Invoice, invoice_id)
    if inv is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return inv


@router.get("/{invoice_id}")
def detail(invoice_id: int, user: User = Depends(require_role("uploader")), db: Session = Depends(get_db)):
    return invoice_detail(db, _get(db, invoice_id))


@router.get("/{invoice_id}/file")
def original_file(invoice_id: int, user: User = Depends(require_role("uploader")), db: Session = Depends(get_db)):
    inv = _get(db, invoice_id)
    root = os.path.realpath(get_settings().storage_dir)
    path = os.path.realpath(inv.file_path)
    if not path.startswith(root + os.sep) or not os.path.exists(path):  # never serve anything outside the storage folder
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(path, media_type=inv.content_type or "application/octet-stream",
                        headers={"Content-Disposition": f'inline; filename="invoice-{inv.id}"'})


@router.patch("/{invoice_id}/fields")
def edit_fields(invoice_id: int, body: FieldsPatch, request: Request, user: User = Depends(require_role("reviewer")),
                db: Session = Depends(get_db)):
    inv = _get(db, invoice_id)
    if inv.status in ("approved", "rejected"):
        raise HTTPException(status_code=409, detail=f"Invoice is already {inv.status} and can no longer be edited")
    changes = {k: v for k, v in body.model_dump(exclude_none=True).items() if k in EDITABLE}
    if not changes:
        raise HTTPException(status_code=422, detail="No editable fields given")
    tid = trace_id(request)
    diff = {}
    conf = json.loads(inv.field_conf or "{}")
    for k, new in changes.items():
        old = getattr(inv, k)
        if old == new:
            continue
        setattr(inv, k, new)
        conf[k] = 1.0  # a person has confirmed this value
        diff[k] = {"from": old, "to": new}
    if diff:
        inv.field_conf = json.dumps(conf)
        inv.human_override = True
        vals = [conf.get(k, 0) for k in ("vendor_name", "invoice_number", "invoice_date", "total")]
        inv.confidence = round(sum(vals) / len(vals), 2)
        append_audit(db, actor=user.email, action="invoice.fields_edited", target=f"invoice:{inv.id}", detail=diff, trace_id=tid)
        inv.status = "processing"
        evaluate(db, inv, tid, actor=user.email)  # same checks as a fresh invoice
    db.commit()
    return invoice_detail(db, inv)
