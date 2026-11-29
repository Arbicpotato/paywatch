from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import append_audit
from ..deps import get_db, require_role, trace_id
from ..invites import create_invite, send_invite_email
from ..models import User
from ..schemas import ActiveIn, InviteIn, RoleIn, UserOut

router = APIRouter(prefix="/users", tags=["users"])


def _get_or_404(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return user


def _guard_last_admin(db: Session, target: User, *, new_role=None, new_active=None) -> None:
    """The system must always keep at least one active admin.
    The admin rows are locked (FOR UPDATE on Postgres) so two admins cannot
    demote each other at the same instant and leave nobody in charge."""
    admins = db.scalars(select(User).where(User.role == "admin", User.is_active.is_(True)).with_for_update()).all()
    loses_admin = target.role == "admin" and target.is_active and (
        (new_role is not None and new_role != "admin") or new_active is False
    )
    if loses_admin and not [a for a in admins if a.id != target.id]:
        raise HTTPException(status_code=409, detail="The last admin cannot be demoted or disabled")


@router.get("", response_model=list[UserOut])
def list_users(admin: User = Depends(require_role("admin")), db: Session = Depends(get_db)):
    return db.scalars(select(User).order_by(User.id)).all()


@router.patch("/{user_id}/role", response_model=UserOut)
def set_role(user_id: int, body: RoleIn, request: Request, admin: User = Depends(require_role("admin")),
             db: Session = Depends(get_db)):
    target = _get_or_404(db, user_id)
    if target.role == body.role:
        return target
    _guard_last_admin(db, target, new_role=body.role)
    old = target.role
    target.role = body.role
    append_audit(db, actor=admin.email, action="user.role_changed", target=f"user:{target.id}",
                 detail={"from": old, "to": body.role, "email": target.email}, trace_id=trace_id(request))
    db.commit()
    return target


@router.patch("/{user_id}/active", response_model=UserOut)
def set_active(user_id: int, body: ActiveIn, request: Request, admin: User = Depends(require_role("admin")),
               db: Session = Depends(get_db)):
    target = _get_or_404(db, user_id)
    if target.is_active == body.is_active:
        return target
    _guard_last_admin(db, target, new_active=body.is_active)
    target.is_active = body.is_active
    append_audit(db, actor=admin.email, action="user.enabled" if body.is_active else "user.disabled",
                 target=f"user:{target.id}", detail={"email": target.email}, trace_id=trace_id(request))
    db.commit()
    return target


@router.post("/invites", status_code=201)
def invite(body: InviteIn, request: Request, admin: User = Depends(require_role("admin")), db: Session = Depends(get_db)):
    """One-time registration link for one email and one role. Emailed when SMTP is set up; always returned so it can be copied."""
    if db.scalar(select(User.id).where(User.email == body.email)):
        raise HTTPException(status_code=409, detail="That email already has an account")
    link, expires = create_invite(db, body.email, body.role, admin.email)
    append_audit(db, actor=admin.email, action="user.invited", target="", detail={"email": body.email, "role": body.role},
                 trace_id=trace_id(request))
    db.commit()
    return {"link": link, "expires_at": expires, "emailed": send_invite_email(body.email, link, body.role, admin.name)}
