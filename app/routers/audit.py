from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..audit import event_to_dict, iter_events_for_verify, search_events
from ..audit_chain import verify_chain
from ..deps import get_db, require_role
from ..models import User

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("")
def list_audit(
    q: Optional[str] = Query(None, max_length=100),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(require_role("reviewer")),
    db: Session = Depends(get_db),
):
    total, rows = search_events(db, q=q, limit=limit, offset=offset)
    return {"total": total, "items": [event_to_dict(r) for r in rows]}


@router.get("/verify")
def verify_audit(user: User = Depends(require_role("admin")), db: Session = Depends(get_db)):
    """Re-computes the whole hash chain. ok=false means a record was changed or removed."""
    ok, checked, first_bad = verify_chain(iter_events_for_verify(db))
    return {"ok": ok, "checked": checked, "first_bad_id": first_bad}
