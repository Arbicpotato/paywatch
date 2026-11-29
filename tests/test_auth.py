from datetime import datetime, timedelta, timezone

from app import db as dbm
from app.models import AuditEvent, User
from tests.conftest import ADMIN, PW, REVIEWER, UPLOADER, login


def test_login_sets_cookie_and_me_works(client):
    r = login(client, ADMIN)
    assert r.status_code == 200
    assert r.json()["role"] == "admin"
    assert "password" not in r.text
    assert "httponly" in r.headers["set-cookie"].lower()
    assert client.get("/auth/me").json()["email"] == ADMIN


def test_login_email_is_case_and_space_insensitive(client):
    assert login(client, "  ADMIN@PayWatch.demo ").status_code == 200


def test_wrong_password_and_unknown_user_look_identical(client):
    a = login(client, ADMIN, "wrong-password")
    b = login(client, "nobody@paywatch.demo", "wrong-password")
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json()


def test_lockout_after_repeated_failures_even_with_right_password(client):
    for _ in range(3):
        assert login(client, UPLOADER, "bad-password!").status_code == 401
    assert login(client, UPLOADER, PW).status_code == 401  # locked: correct password refused
    for k, (n, _until) in list(client.app.state.login_fails.items()):  # simulate the lock running out
        client.app.state.login_fails[k] = (n, datetime.now(timezone.utc) - timedelta(minutes=1))
    assert login(client, UPLOADER, PW).status_code == 200


def test_lockout_is_per_ip_so_a_stranger_cannot_lock_the_owner_out(client):
    from fastapi.testclient import TestClient
    stranger = TestClient(client.app, client=("203.0.113.9", 5000))
    for _ in range(3):
        assert login(stranger, UPLOADER, "bad-password!").status_code == 401
    assert login(stranger, UPLOADER, PW).status_code == 401  # the stranger's own address is locked
    assert login(client, UPLOADER, PW).status_code == 200    # the owner, from another address, is not


def test_unknown_user_failures_do_not_write_audit_rows(client):
    with dbm.SessionLocal() as db:
        before = db.query(AuditEvent).count()
    login(client, "nobody@paywatch.demo", "wrong-password")
    with dbm.SessionLocal() as db:
        assert db.query(AuditEvent).count() == before


def test_successful_login_resets_failure_counter(client):
    login(client, UPLOADER, "bad-password!")
    login(client, UPLOADER, "bad-password!")
    assert login(client, UPLOADER, PW).status_code == 200
    login(client, UPLOADER, "bad-password!")
    login(client, UPLOADER, "bad-password!")
    assert login(client, UPLOADER, PW).status_code == 200  # would be locked if the counter had not reset


def test_no_token_and_garbage_token_are_rejected(client):
    assert client.get("/auth/me").status_code == 401
    assert client.get("/auth/me", headers={"Authorization": "Bearer not.a.token"}).status_code == 401


def test_bearer_header_works_like_the_cookie(client, make_client):
    login(client, ADMIN)
    token = client.cookies.get("pw_session")
    other = make_client()
    assert other.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_logout_ends_the_session(client):
    login(client, ADMIN)
    assert client.post("/auth/logout").status_code == 200
    assert client.get("/auth/me").status_code == 401


def test_disabled_account_cannot_log_in_or_use_old_session(client, make_client):
    admin = make_client(); login(admin, ADMIN)
    victim = make_client(); login(victim, UPLOADER)
    uid = victim.get("/auth/me").json()["id"]
    assert admin.patch(f"/users/{uid}/active", json={"is_active": False}).status_code == 200
    assert victim.get("/auth/me").status_code == 401  # existing token stops working at once
    assert login(make_client(), UPLOADER).status_code == 401


def test_signup_creates_an_uploader_and_signs_in(client):
    r = client.post("/auth/signup", json={"name": "New Person", "email": "new@x.com", "password": "long-enough-1"})
    assert r.status_code == 201 and r.json()["role"] == "uploader"
    assert client.get("/auth/me").json()["email"] == "new@x.com"


def test_signup_cannot_choose_a_role(client):
    r = client.post("/auth/signup", json={"name": "Sneaky", "email": "s@x.com", "password": "long-enough-1", "role": "admin"})
    assert r.status_code == 201 and r.json()["role"] == "uploader"


def test_signup_rejects_duplicates_bad_email_and_short_password(client):
    ok = {"name": "A", "email": "a@x.com", "password": "long-enough-1"}
    assert client.post("/auth/signup", json=ok).status_code == 201
    assert client.post("/auth/signup", json=ok).status_code == 409
    assert client.post("/auth/signup", json={**ok, "email": "not-an-email"}).status_code == 422
    assert client.post("/auth/signup", json={**ok, "email": "b@x.com", "password": "short"}).status_code == 422


def test_change_password(client, make_client):
    login(client, UPLOADER)
    assert client.post("/auth/change-password", json={"current_password": "wrong-one!", "new_password": "brand-new-pass"}).status_code == 400
    assert client.post("/auth/change-password", json={"current_password": PW, "new_password": "brand-new-pass"}).status_code == 200
    assert login(make_client(), UPLOADER, PW).status_code == 401
    assert login(make_client(), UPLOADER, "brand-new-pass").status_code == 200


def test_passwords_are_stored_hashed(client):
    with dbm.SessionLocal() as db:
        u = db.query(User).filter_by(email=ADMIN).one()
        assert PW not in u.password_hash and u.password_hash.startswith("scrypt$")


def test_trace_id_is_returned_and_bad_ones_replaced(client):
    assert client.get("/health", headers={"X-Trace-Id": "abc-123"}).headers["x-trace-id"] == "abc-123"
    assert client.get("/health", headers={"X-Trace-Id": "bad id!!"}).headers["x-trace-id"] != "bad id!!"


def test_health(client):
    assert client.get("/health").json() == {"status": "ok", "db": True}


# ---- Google sign-in (the token check itself is tested in test_google_logic.py) ----
def _fake_google(monkeypatch, email="new.person@example.com", name="New Person", fail=False):
    from app import google_auth
    from app.config import get_settings

    object.__setattr__(get_settings(), "google_client_id", "cid.apps.googleusercontent.com")

    def fake(token, client_id, allowed_domain="", key_resolver=None):
        if fail:
            raise google_auth.GoogleAuthError("bad")
        return {"email": email, "name": name, "sub": "9", "picture": ""}

    monkeypatch.setattr(google_auth, "verify_id_token", fake)


def test_auth_config_is_public(client):
    r = client.get("/auth/config")
    assert r.status_code == 200 and "google_client_id" in r.json()


def test_google_signup_creates_uploader_then_logs_in_same_user(client, monkeypatch):
    _fake_google(monkeypatch)
    cred = {"credential": "x" * 40}
    r = client.post("/auth/google", json=cred)
    assert r.status_code == 200 and r.json()["role"] == "uploader" and r.json()["email"] == "new.person@example.com"
    assert client.get("/auth/me").json()["email"] == "new.person@example.com"
    uid = r.json()["id"]
    assert client.post("/auth/google", json=cred).json()["id"] == uid  # second time: same account
    assert login(client, "new.person@example.com", "anything-at-all").status_code == 401  # no password exists


def test_google_cannot_choose_role_and_matches_existing_account(client, monkeypatch):
    _fake_google(monkeypatch, email=ADMIN)  # a verified Google email that matches the existing admin
    r = client.post("/auth/google", json={"credential": "x" * 40})
    assert r.status_code == 200 and r.json()["role"] == "admin"  # the stored role is kept, never taken from Google


def test_google_failure_and_disabled_account(client, monkeypatch):
    _fake_google(monkeypatch, fail=True)
    assert client.post("/auth/google", json={"credential": "x" * 40}).status_code == 401
    _fake_google(monkeypatch, email=UPLOADER)
    assert login(client, ADMIN).status_code == 200
    uid = next(u["id"] for u in client.get("/users").json() if u["email"] == UPLOADER)
    client.patch(f"/users/{uid}/active", json={"is_active": False})
    other = client.__class__(client.app)
    assert other.post("/auth/google", json={"credential": "x" * 40}).status_code == 401


# ---- sessions end on logout and password change ----
def test_logout_kills_a_copied_token(client, make_client):
    login(client, ADMIN)
    token = client.cookies.get("pw_session")
    client.post("/auth/logout")
    assert make_client().get("/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert login(client, ADMIN).status_code == 200  # signing in again works


def test_password_change_ends_other_sessions_but_not_this_one(client, make_client):
    other = make_client(); login(other, UPLOADER)
    login(client, UPLOADER)
    assert client.post("/auth/change-password", json={"current_password": PW, "new_password": "brand-new-pass"}).status_code == 200
    assert other.get("/auth/me").status_code == 401
    assert client.get("/auth/me").status_code == 200


# ---- a stranger who pre-registered someone's email loses the password when the real owner signs in with Google ----
def test_google_sign_in_removes_a_pre_registered_password(client, make_client, monkeypatch):
    mail = "cfo@company.com"
    attacker = make_client()
    assert attacker.post("/auth/signup", json={"name": "Eve", "email": mail, "password": "attacker-pass-1"}).status_code == 201
    _fake_google(monkeypatch, email=mail)
    assert client.post("/auth/google", json={"credential": "x" * 40}).status_code == 200
    assert attacker.get("/auth/me").status_code == 401  # her open session ended
    assert login(make_client(), mail, "attacker-pass-1").status_code == 401  # and her password no longer works


# ---- invite links ----
def test_invite_link_creates_the_invited_role_once(client, make_client):
    login(client, ADMIN)
    r = client.post("/users/invites", json={"email": "New.Admin@company.com", "role": "admin"})
    assert r.status_code == 201 and r.json()["emailed"] is False  # no SMTP in tests: the link is shown instead
    token = r.json()["link"].split("#invite=")[1]
    assert make_client().post("/auth/invite-info", json={"token": token}).json() == {"email": "new.admin@company.com", "role": "admin"}
    body = {"name": "New Admin", "email": "new.admin@company.com", "password": "long-enough-1", "invite": token}
    assert make_client().post("/auth/signup", json={**body, "email": "someone.else@company.com"}).status_code == 400
    assert make_client().post("/auth/signup", json=body).json()["role"] == "admin"
    assert make_client().post("/auth/signup", json={**body, "email": "third@company.com"}).status_code == 400  # one use only
    assert make_client().post("/auth/invite-info", json={"token": token}).status_code == 400


def test_only_admins_can_invite_and_existing_emails_are_refused(client):
    login(client, REVIEWER)
    assert client.post("/users/invites", json={"email": "a@x.com", "role": "admin"}).status_code == 403
    login(client, ADMIN)
    assert client.post("/users/invites", json={"email": UPLOADER, "role": "reviewer"}).status_code == 409
    assert client.post("/users/invites", json={"email": "a@x.com", "role": "owner"}).status_code == 422


def test_invite_works_when_open_signup_is_off(client, make_client):
    from app.config import get_settings
    login(client, ADMIN)
    token = client.post("/users/invites", json={"email": "p@x.com", "role": "reviewer"}).json()["link"].split("#invite=")[1]
    object.__setattr__(get_settings(), "allow_signup", False)
    try:
        assert make_client().post("/auth/signup", json={"name": "P", "email": "q@x.com", "password": "long-enough-1"}).status_code == 403
        r = make_client().post("/auth/signup", json={"name": "P", "email": "p@x.com", "password": "long-enough-1", "invite": token})
        assert r.status_code == 201 and r.json()["role"] == "reviewer"
    finally:
        object.__setattr__(get_settings(), "allow_signup", True)


# ---- first-run setup and invite-only default ----
def test_first_run_setup_creates_the_admin_once(client, make_client):
    with dbm.SessionLocal() as db:  # an empty system, as on a fresh install
        db.query(User).delete()
        db.commit()
    assert client.get("/auth/config").json()["needs_setup"] is True
    body = {"name": "Owner", "email": "owner@co.com", "password": "long-enough-1"}
    r = client.post("/auth/setup", json=body)
    assert r.status_code == 201 and r.json()["role"] == "admin"
    assert client.get("/auth/me").json()["email"] == "owner@co.com"
    assert client.get("/auth/config").json()["needs_setup"] is False
    assert make_client().post("/auth/setup", json={**body, "email": "other@co.com"}).status_code == 403


def test_setup_is_closed_when_users_exist(client):
    assert client.get("/auth/config").json()["needs_setup"] is False
    assert client.post("/auth/setup", json={"name": "X", "email": "x@co.com", "password": "long-enough-1"}).status_code == 403


def test_invited_person_can_join_with_google_when_signup_is_off(client, make_client, monkeypatch):
    from app.config import get_settings
    login(client, ADMIN)
    client.post("/users/invites", json={"email": "invited@example.com", "role": "reviewer"})
    _fake_google(monkeypatch, email="invited@example.com")
    object.__setattr__(get_settings(), "allow_signup", False)
    try:
        r = make_client().post("/auth/google", json={"credential": "x" * 40})
        assert r.status_code == 200 and r.json()["role"] == "reviewer"
        _fake_google(monkeypatch, email="stranger@example.com")
        assert make_client().post("/auth/google", json={"credential": "x" * 40}).status_code == 403  # no invite
    finally:
        object.__setattr__(get_settings(), "allow_signup", True)
