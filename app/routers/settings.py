import json
import urllib.request

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from .. import extraction, settings_store
from ..audit import append_audit
from ..deps import get_db, require_role, trace_id
from ..models import User
from ..config import get_settings
from ..invites import send_mail
from ..schemas import IntegrationsIn, SettingsIn, TestIn

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get("")
def read(user: User = Depends(require_role("uploader")), db: Session = Depends(get_db)):
    """Everyone can read. Only admins can change (PUT)."""
    return {"settings": settings_store.get_all(db), "connections": settings_store.credentials_status(),
            "can_edit": user.role == "admin"}


@router.put("")
def update(body: SettingsIn, request: Request, user: User = Depends(require_role("admin")), db: Session = Depends(get_db)):
    before = settings_store.get_all(db)
    diff = {}
    for k, v in body.model_dump(exclude_none=True).items():
        if k == "alert_routes":
            v = {**before["alert_routes"], **v}
        if before.get(k) != v:
            settings_store.put(db, k, v)
            diff[k] = {"from": before.get(k), "to": v}
    if diff:
        append_audit(db, actor=user.email, action="settings.changed", target="settings", detail=diff, trace_id=trace_id(request))
    db.commit()
    extraction.set_mode(settings_store.get(db, "extractor"))
    return {"settings": settings_store.get_all(db), "connections": settings_store.credentials_status(), "can_edit": True}


@router.get("/integrations")
def integrations_read(user: User = Depends(require_role("admin")), db: Session = Depends(get_db)):
    return settings_store.integrations_view(db)


@router.put("/integrations")
def integrations_update(body: IntegrationsIn, request: Request, user: User = Depends(require_role("admin")), db: Session = Depends(get_db)):
    changes = body.model_dump(exclude_none=True)
    if changes:
        settings_store.save_integrations(db, changes)
        # Names only: the values (some are secrets) never go into the audit trail.
        append_audit(db, actor=user.email, action="settings.integrations", target="settings", detail={"changed": sorted(changes)}, trace_id=trace_id(request))
        db.commit()
        settings_store.apply_integrations(db)
    return settings_store.integrations_view(db)


@router.post("/integrations/test")
def integrations_test(body: TestIn, user: User = Depends(require_role("admin"))):
    """Try the saved Slack or SMTP setup. Sends one test message (SMTP: to the admin's own address)."""
    if body.kind == "smtp":
        err = send_mail(user.email, "PayWatch test email", "SMTP works. Invite links can now be emailed.")
        return {"ok": not err, "detail": err or f"Test email sent to {user.email}"}
    hook = get_settings().slack_webhook
    if not hook:
        return {"ok": False, "detail": "No Slack webhook is set"}
    try:
        data = json.dumps({"text": "PayWatch test: Slack alerts work."}).encode()
        urllib.request.urlopen(urllib.request.Request(hook, data=data, headers={"Content-Type": "application/json"}), timeout=5)
        return {"ok": True, "detail": "Test message posted to Slack"}
    except Exception as e:
        return {"ok": False, "detail": f"{type(e).__name__}: {e}"[:200]}
