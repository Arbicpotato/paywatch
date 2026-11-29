"""Twilio WhatsApp webhook. Signature-checked, replies with a received message."""
import base64
import hashlib
import hmac
import logging
import urllib.request
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..config import get_settings
from ..deps import get_db, trace_id
from ..intake import ingest_one

router = APIRouter(prefix="/intake", tags=["intake"])
log = logging.getLogger("paywatch.whatsapp")


def valid_signature(token: str, url: str, params: dict, signature: str) -> bool:
    """Twilio: base64(HMAC-SHA1(token, url + each POST param name and value, sorted by name))."""
    data = url + "".join(k + params[k] for k in sorted(params))
    mac = base64.b64encode(hmac.new(token.encode(), data.encode(), hashlib.sha1).digest()).decode()
    return hmac.compare_digest(mac, signature or "")


def _twiml(msg: str) -> Response:
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><Response><Message>{escape(msg)}</Message></Response>', media_type="application/xml")


@router.post("/whatsapp")
async def whatsapp(request: Request, db: Session = Depends(get_db)):
    s = get_settings()
    form = {k: str(v) for k, v in (await request.form()).items()}
    if s.twilio_auth_token:
        if not valid_signature(s.twilio_auth_token, str(request.url), form, request.headers.get("x-twilio-signature", "")):
            raise HTTPException(status_code=403, detail="Bad signature")
    else:
        raise HTTPException(status_code=403, detail="WhatsApp intake is not configured")
    sender = form.get("From", "")[:60]
    if int(form.get("NumMedia", "0") or 0) < 1:
        return _twiml("Please send a photo or PDF of the invoice.")
    url = form.get("MediaUrl0", "")
    if not url.startswith("https://"):
        raise HTTPException(status_code=422, detail="Bad media URL")
    def _download() -> bytes:
        with urllib.request.urlopen(url, timeout=15) as r:
            return r.read(s.max_upload_bytes + 1)
    try:
        data = await run_in_threadpool(_download)
    except Exception as e:
        log.warning("whatsapp media download failed: %s", e)
        return _twiml("Sorry, we could not download that file. Please send it again.")
    res = await run_in_threadpool(ingest_one, db, data=data, filename="whatsapp-upload", source="whatsapp", sender=sender,
                                  trace_id=trace_id(request))
    if res["status"] == "queued":
        return _twiml(f"Received invoice WA-{res['invoice_id']}, status: under review.")
    if res["status"] == "exact_repeat":
        return _twiml(f"We already have this invoice (WA-{res['invoice_id']}). No action needed.")
    return _twiml("Sorry, we could not accept that file: " + res.get("reason", "unsupported"))
