import pytest

from app import db as dbm
from app.models import AuditEvent
from tests.conftest import ADMIN, REVIEWER, UPLOADER, login


def test_actions_leave_audit_records(client, make_client):
    admin = make_client(); login(admin, ADMIN)
    login(make_client(), UPLOADER, "bad-password!")
    items = admin.get("/audit").json()["items"]
    actions = [i["action"] for i in items]
    assert "auth.login" in actions and "auth.login_failed" in actions
    failed = next(i for i in items if i["action"] == "auth.login_failed")
    assert failed["detail"]["reason"] == "bad_password" and failed["trace_id"]


def test_passwords_never_appear_in_the_audit_trail(client, make_client):
    admin = make_client(); login(admin, ADMIN)
    login(make_client(), UPLOADER, "very-secret-attempt")
    assert "very-secret-attempt" not in admin.get("/audit").text


def test_audit_access_by_role(client, make_client):
    for email, code in [(UPLOADER, 403), (REVIEWER, 200), (ADMIN, 200)]:
        c = make_client(); login(c, email)
        assert c.get("/audit").status_code == code
    up = make_client(); login(up, UPLOADER)
    rev = make_client(); login(rev, REVIEWER)
    assert up.get("/audit/verify").status_code == 403
    assert rev.get("/audit/verify").status_code == 403  # verifying is admin-only


def test_search_and_paging(client, make_client):
    admin = make_client(); login(admin, ADMIN)
    r = admin.get("/audit", params={"q": "login", "limit": 1}).json()
    assert len(r["items"]) == 1 and r["total"] >= 1
    assert admin.get("/audit", params={"q": "no-such-thing-xyz"}).json()["total"] == 0
    assert admin.get("/audit", params={"limit": 0}).status_code == 422


def test_chain_verifies_when_untouched(client, make_client):
    admin = make_client(); login(admin, ADMIN)
    v = admin.get("/audit/verify").json()
    assert v["ok"] is True and v["checked"] >= 4  # 3 seed events + this login


def test_tampering_with_raw_sql_is_detected(client, make_client):
    admin = make_client(); login(admin, ADMIN)
    with dbm.engine.begin() as conn:  # bypasses the ORM guard on purpose; Postgres would also block this with a trigger
        conn.exec_driver_sql("UPDATE audit_events SET actor = 'someone-else' WHERE id = 2")
    v = admin.get("/audit/verify").json()
    assert v["ok"] is False and v["first_bad_id"] == 2


def test_orm_refuses_to_edit_or_delete_audit_rows(client):
    with dbm.SessionLocal() as db:
        ev = db.get(AuditEvent, 1)
        ev.actor = "changed"
        with pytest.raises(RuntimeError):
            db.commit()
    with dbm.SessionLocal() as db:
        db.delete(db.get(AuditEvent, 1))
        with pytest.raises(RuntimeError):
            db.commit()
