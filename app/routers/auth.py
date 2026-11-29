import logging
from datetime import timedelta, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..audit import append_audit, lock_chain
from ..config import get_settings
from ..deps import COOKIE, current_user, get_db, trace_id, user_from_request
from ..invites import find_invite, find_invite_for_email, use_invite
from ..models import User
from .. import firebase_auth, google_auth
from ..schemas import ChangePasswordIn, FirebaseIn, GoogleIn, InviteTokenIn, LoginIn, SignupIn, UserOut
from ..security import create_token, dummy_hash, hash_password, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])

# One message for every failure (wrong password, unknown email, locked, disabled)
# so the API never reveals which emails have accounts.
GENERIC_FAIL = "Invalid email or password, or the account is temporarily locked"
EXTERNAL_ONLY = "!external-sign-in-only"  # "!" can never match the scrypt format, so no password works on this account
log = logging.getLogger("paywatch.auth")
MAX_TRACKED_LOGINS = 10_000


def _login_fails(request: Request) -> dict:
    """Failed-login counters per (email, client IP), in memory. shortcut: one container only, and a restart resets them;
    move to the database or Redis when there is more than one API process."""
    st = request.app.state
    if not hasattr(st, "login_fails"):
        st.login_fails = {}
    return st.login_fails


def _start_session(response: Response, user: User) -> None:
    s = get_settings()
    token = create_token(user.id, s.secret_key, s.token_ttl_minutes)
    response.set_cookie(
        COOKIE, token, max_age=s.token_ttl_minutes * 60, httponly=True,
        secure=s.cookie_secure, samesite="lax", path="/",
    )


@router.post("/login", response_model=UserOut)
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    s = get_settings()
    tid = trace_id(request)
    now = datetime.now(timezone.utc)
    user = db.scalar(select(User).where(User.email == body.email))

    # Failures count per email AND IP, so a stranger's bad guesses never lock the real owner out from elsewhere.
    fails = _login_fails(request)
    key = (body.email, request.client.host if request.client else "")
    count, until = fails.get(key, (0, None))
    if until and until <= now:
        count, until = 0, None
    locked = bool(until)
    # Always do the expensive hash check, even for unknown emails, so timing reveals nothing.
    password_ok = verify_password(body.password, user.password_hash if user else dummy_hash())

    if user is None:
        reason = "unknown_user"
    elif locked:
        reason = "locked"
    elif not user.is_active:
        reason = "disabled"
    elif not password_ok:
        reason = "bad_password"
    else:
        reason = None

    if reason:
        detail = {"reason": reason}
        if reason in ("unknown_user", "bad_password"):
            count += 1
            if count >= s.max_failed_logins:
                until, count = now + timedelta(minutes=s.lockout_minutes), 0
                detail["locked_for_minutes"] = s.lockout_minutes
            if len(fails) >= MAX_TRACKED_LOGINS:
                fails.clear()  # shortcut: forgets every lock at once, but keeps memory bounded
            fails[key] = (count, until)
        if reason in ("unknown_user", "locked"):
            # Anyone can send these for free, and each audit row takes the global chain lock: log them, don't chain them.
            log.warning("login refused (%s) for %s from %s", reason, body.email, key[1])
        else:
            append_audit(db, actor=body.email, action="auth.login_failed", target=f"user:{user.id}", detail=detail, trace_id=tid)
            db.commit()
        raise HTTPException(status_code=401, detail=GENERIC_FAIL)

    fails.pop(key, None)
    append_audit(db, actor=user.email, action="auth.login", target=f"user:{user.id}", trace_id=tid)
    db.commit()
    _start_session(response, user)
    return user


@router.get("/config")
def auth_config(db: Session = Depends(get_db)):
    """Public. Tells the sign-in page which options to show. The Google client ID is public by design."""
    s = get_settings()
    fb = ({"apiKey": s.firebase_api_key, "authDomain": s.firebase_auth_domain or f"{s.firebase_project_id}.firebaseapp.com",
           "projectId": s.firebase_project_id, "appId": s.firebase_app_id}
          if s.firebase_project_id and s.firebase_api_key else None)  # web config is public by design
    return {"google_client_id": s.google_client_id or None, "firebase": fb, "allow_signup": s.allow_signup,
            "needs_setup": db.scalar(select(User.id).limit(1)) is None,  # empty system: the first visitor creates the admin
            "demo_accounts": s.env != "prod"}  # shows the one-click demo logins; never in prod


def _external_login(db: Session, request: Request, response: Response, info: dict, via: str, fail_msg: str) -> User:
    """Find or create the user for a verified Google or Firebase identity, then start a session. Roles stay ours."""
    s = get_settings()
    tid = trace_id(request)
    extra = {"via": info["provider"]} if "provider" in info else {}
    user = db.scalar(select(User).where(User.email == info["email"]))
    if user is None:
        inv = find_invite_for_email(db, info["email"])  # the email is verified by Google/Firebase, so an invite for it is safe to honour
        if inv is None and not s.allow_signup:
            raise HTTPException(status_code=403, detail="Sign-up is by invitation only. Ask an admin to invite you")
        user = User(name=info["name"], email=info["email"], password_hash=EXTERNAL_ONLY, role=inv.role if inv else "uploader")
        db.add(user)
        try:
            db.flush()
        except IntegrityError:  # two first sign-ins at the same moment
            db.rollback()
            user = db.scalar(select(User).where(User.email == info["email"]))
        else:
            if inv:
                use_invite(db, inv)
            append_audit(db, actor=user.email, action=f"auth.{via}_signup", target=f"user:{user.id}",
                         detail={**extra, "role": user.role}, trace_id=tid)
    if user is None or not user.is_active:
        append_audit(db, actor=info["email"], action="auth.login_failed", target="", detail={"reason": "disabled", "via": via}, trace_id=tid)
        db.commit()
        raise HTTPException(status_code=401, detail=fail_msg)
    if user.password_hash.startswith("scrypt$"):
        # Password sign-up never verifies the email, so a stranger may have pre-registered it. The proven owner takes over.
        user.password_hash = EXTERNAL_ONLY
        user.tokens_valid_after = datetime.now(timezone.utc)  # ends any session the stranger already has
        append_audit(db, actor=user.email, action="auth.password_disabled", target=f"user:{user.id}", detail={"via": via}, trace_id=tid)
    append_audit(db, actor=user.email, action=f"auth.{via}_login", target=f"user:{user.id}", detail=extra, trace_id=tid)
    db.commit()
    _start_session(response, user)
    return user


@router.post("/google", response_model=UserOut)
def google_login(body: GoogleIn, request: Request, response: Response, db: Session = Depends(get_db)):
    """Sign in (or sign up, as an uploader) with a Google ID token. Roles are never taken from Google."""
    s = get_settings()
    try:
        info = google_auth.verify_id_token(body.credential, s.google_client_id, s.google_allowed_domain)
    except google_auth.GoogleAuthError as e:
        append_audit(db, actor="google", action="auth.google_failed", target="", detail={"reason": str(e)[:120]}, trace_id=trace_id(request))
        db.commit()
        raise HTTPException(status_code=401, detail="Google sign-in failed")
    return _external_login(db, request, response, info, "google", "Google sign-in failed")


@router.post("/firebase", response_model=UserOut)
def firebase_login(body: FirebaseIn, request: Request, response: Response, db: Session = Depends(get_db)):
    """Sign in (or sign up, as an uploader) with a Firebase ID token from phone OTP or an email link. Roles stay ours."""
    s = get_settings()
    try:
        info = firebase_auth.verify_id_token(body.id_token, s.firebase_project_id)
    except firebase_auth.FirebaseAuthError as e:
        append_audit(db, actor="firebase", action="auth.firebase_failed", target="", detail={"reason": str(e)[:120]}, trace_id=trace_id(request))
        db.commit()
        firebase_auth.log.warning("firebase sign-in rejected: %s", e)
        raise HTTPException(status_code=401, detail="Sign-in failed" if s.env == "prod" else f"Sign-in failed ({e})")
    return _external_login(db, request, response, info, "firebase", "Sign-in failed")


BAD_INVITE = "This invite link is invalid, used or expired"


@router.post("/setup", response_model=UserOut, status_code=201)
def setup(body: SignupIn, request: Request, response: Response, db: Session = Depends(get_db)):
    """First run only: while the system has no users at all, the first person creates the admin account."""
    lock_chain(db)  # two first-run requests at once must not both win
    if db.scalar(select(User.id).limit(1)):
        raise HTTPException(status_code=403, detail="PayWatch is already set up. Ask an admin for an invite")
    user = User(name=body.name, email=body.email, password_hash=hash_password(body.password), role="admin")
    db.add(user)
    db.flush()
    append_audit(db, actor=user.email, action="auth.setup", target=f"user:{user.id}", trace_id=trace_id(request))
    db.commit()
    _start_session(response, user)
    return user


@router.post("/invite-info")
def invite_info(body: InviteTokenIn, db: Session = Depends(get_db)):
    """Public. Lets the sign-up page show which email and role an invite link is for."""
    inv = find_invite(db, body.token)
    if inv is None:
        raise HTTPException(status_code=400, detail=BAD_INVITE)
    return {"email": inv.email, "role": inv.role}


@router.post("/signup", response_model=UserOut, status_code=201)
def signup(body: SignupIn, request: Request, response: Response, db: Session = Depends(get_db)):
    inv = find_invite(db, body.invite) if body.invite else None
    if body.invite and (inv is None or inv.email != body.email):
        raise HTTPException(status_code=400, detail=BAD_INVITE)
    if inv is None and not get_settings().allow_signup:
        raise HTTPException(status_code=403, detail="Sign-up is disabled")
    if db.scalar(select(User.id).where(User.email == body.email)):
        raise HTTPException(status_code=409, detail="That email is already registered")
    user = User(name=body.name, email=body.email, password_hash=hash_password(body.password), role=inv.role if inv else "uploader")
    db.add(user)
    try:
        db.flush()
    except IntegrityError:  # two sign-ups with the same email at the same moment
        db.rollback()
        raise HTTPException(status_code=409, detail="That email is already registered")
    if inv and not use_invite(db, inv):  # one use only
        db.rollback()
        raise HTTPException(status_code=400, detail=BAD_INVITE)
    append_audit(db, actor=user.email, action="auth.signup", target=f"user:{user.id}",
                 detail={"invite": inv.id, "role": inv.role} if inv else {}, trace_id=trace_id(request))
    db.commit()
    _start_session(response, user)
    return user


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    user = user_from_request(request, db)
    if user:
        user.tokens_valid_after = datetime.now(timezone.utc)  # a stolen copy of the cookie dies too
        append_audit(db, actor=user.email, action="auth.logout", target=f"user:{user.id}", trace_id=trace_id(request))
        db.commit()
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return user


@router.post("/change-password")
def change_password(
    body: ChangePasswordIn, request: Request, response: Response, user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if not verify_password(body.current_password, user.password_hash):
        append_audit(db, actor=user.email, action="auth.password_change_failed", target=f"user:{user.id}",
                     trace_id=trace_id(request))
        db.commit()
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    user.password_hash = hash_password(body.new_password)
    user.tokens_valid_after = datetime.now(timezone.utc)  # every other session ends; this one gets a fresh cookie below
    append_audit(db, actor=user.email, action="auth.password_changed", target=f"user:{user.id}",
                 trace_id=trace_id(request))
    db.commit()
    _start_session(response, user)
    return {"ok": True}
