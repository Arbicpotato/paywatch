"""Every channel does only three things: save the file, record its source, put a job on the queue."""
import hashlib
import io
import logging
import os
import socket
import struct
import zipfile
from typing import Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .audit import append_audit
from .config import get_settings
from .jobqueue import enqueue
from .models import Invoice

log = logging.getLogger("paywatch.intake")

MAX_ZIP_FILES = 500
MAX_ZIP_TOTAL = 300 * 1024 * 1024


class Rejected(Exception):
    pass


def sniff(data: bytes) -> Optional[tuple[str, str]]:
    """File type from the first bytes, never from the file name. Returns (content_type, extension)."""
    if data[:5] == b"%PDF-":
        return "application/pdf", "pdf"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png", "png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg", "jpg"
    if data[:4] == b"PK\x03\x04":
        return "application/zip", "zip"
    return None


def scan_for_malware(data: bytes) -> None:
    """ClamAV over its INSTREAM socket when PAYWATCH_CLAMAV_HOST (host:port) is set. Off otherwise."""
    host = get_settings().clamav_host
    if not host:
        return
    h, _, p = host.partition(":")
    try:
        with socket.create_connection((h, int(p or 3310)), timeout=10) as s:
            s.sendall(b"zINSTREAM\0")
            for i in range(0, len(data), 8192):
                chunk = data[i:i + 8192]
                s.sendall(struct.pack("!I", len(chunk)) + chunk)
            s.sendall(struct.pack("!I", 0))
            reply = s.recv(4096).decode(errors="replace")
    except OSError as e:
        raise Rejected(f"Malware scanner unreachable: {e}")  # fail closed
    if "FOUND" in reply:
        raise Rejected("File rejected by the malware scanner")


def expand(data: bytes, filename: str) -> list[tuple[str, bytes]]:
    """A ZIP becomes its files (one level, with zip-bomb limits). Anything else is itself."""
    kind = sniff(data)
    if kind is None:
        raise Rejected("Unsupported file type. Use PDF, PNG, JPEG or ZIP")
    if kind[0] != "application/zip":
        return [(filename, data)]
    out, total = [], 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            infos = [i for i in z.infolist() if not i.is_dir() and not os.path.basename(i.filename).startswith(".")]
            if len(infos) > MAX_ZIP_FILES:
                raise Rejected(f"ZIP has more than {MAX_ZIP_FILES} files")
            for i in infos:
                total += i.file_size
                if total > MAX_ZIP_TOTAL or i.file_size > get_settings().max_upload_bytes:
                    raise Rejected("ZIP is too large when unpacked")
                out.append((os.path.basename(i.filename), z.read(i)))
    except zipfile.BadZipFile:
        raise Rejected("ZIP file is damaged")
    return out


def _store(data: bytes, sha: str, ext: str) -> str:
    d = os.path.join(get_settings().storage_dir, sha[:2])
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"{sha}.{ext}")
    if not os.path.exists(path):
        tmp = path + ".part"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)  # atomic: a crash never leaves a half-written file under the real name
    return path


def ingest_one(db: Session, *, data: bytes, filename: str, source: str, sender: str = "",
               uploaded_by: str = "", trace_id: str = "") -> dict:
    """Idempotent. Same bytes twice -> the second call returns exact_repeat and creates nothing."""
    s = get_settings()
    safe_name = os.path.basename(filename or "file")[:200]
    if len(data) > s.max_upload_bytes:
        return {"filename": safe_name, "status": "rejected", "reason": f"File is over {s.max_upload_bytes // (1024 * 1024)} MB"}
    kind = sniff(data)
    if kind is None or kind[0] == "application/zip":
        return {"filename": safe_name, "status": "rejected", "reason": "Unsupported file type. Use PDF, PNG or JPEG"}
    try:
        scan_for_malware(data)
    except Rejected as e:
        append_audit(db, actor=uploaded_by or source, action="invoice.rejected_upload", target="",
                     detail={"filename": safe_name, "reason": str(e)}, trace_id=trace_id)
        db.commit()
        return {"filename": safe_name, "status": "rejected", "reason": str(e)}
    sha = hashlib.sha256(data).hexdigest()
    existing = db.scalar(select(Invoice).where(Invoice.file_sha256 == sha))
    if existing is None:
        path = _store(data, sha, kind[1])
        inv = Invoice(source=source, sender=sender[:254], filename=safe_name, content_type=kind[0], size=len(data),
                      file_path=path, file_sha256=sha, status="queued", uploaded_by=uploaded_by, trace_id=trace_id)
        try:
            with db.begin_nested():  # savepoint: a race on the unique hash rolls back only this insert
                db.add(inv)
                db.flush()
        except IntegrityError:
            existing = db.scalar(select(Invoice).where(Invoice.file_sha256 == sha))
        else:
            enqueue(db, inv.id, trace_id)
            append_audit(db, actor=uploaded_by or source, action="invoice.received", target=f"invoice:{inv.id}",
                         detail={"source": source, "filename": safe_name, "sha256": sha, "size": len(data), "sender": sender},
                         trace_id=trace_id)
            db.commit()
            return {"filename": safe_name, "status": "queued", "invoice_id": inv.id}
    append_audit(db, actor=uploaded_by or source, action="invoice.exact_repeat", target=f"invoice:{existing.id}",
                 detail={"source": source, "filename": safe_name, "matched": existing.id, "amount": existing.total,
                         "vendor": existing.vendor_name}, trace_id=trace_id)
    db.commit()
    return {"filename": safe_name, "status": "exact_repeat", "invoice_id": existing.id}


def ingest_many(db: Session, files: list[tuple[str, bytes]], **kw) -> list[dict]:
    results = []
    for name, data in files:
        try:
            for n, d in expand(data, name):
                results.append(ingest_one(db, data=d, filename=n, **kw))
        except Rejected as e:
            results.append({"filename": name, "status": "rejected", "reason": str(e)})
    return results
