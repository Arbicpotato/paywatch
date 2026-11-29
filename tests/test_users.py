from tests.conftest import ADMIN, REVIEWER, UPLOADER, login


def _ids(admin):
    return {u["email"]: u["id"] for u in admin.get("/users").json()}


def test_only_admin_can_list_users(client, make_client):
    for email, code in [(UPLOADER, 403), (REVIEWER, 403), (ADMIN, 200)]:
        c = make_client(); login(c, email)
        assert c.get("/users").status_code == code
    assert make_client().get("/users").status_code == 401


def test_only_admin_can_change_roles(client, make_client):
    admin = make_client(); login(admin, ADMIN); ids = _ids(admin)
    rev = make_client(); login(rev, REVIEWER)
    assert rev.patch(f"/users/{ids[UPLOADER]}/role", json={"role": "admin"}).status_code == 403


def test_role_change_takes_effect_immediately(client, make_client):
    admin = make_client(); login(admin, ADMIN); ids = _ids(admin)
    up = make_client(); login(up, UPLOADER)
    assert up.get("/audit").status_code == 403
    assert admin.patch(f"/users/{ids[UPLOADER]}/role", json={"role": "reviewer"}).status_code == 200
    assert up.get("/audit").status_code == 200  # same session, no re-login needed


def test_invalid_role_rejected(client, make_client):
    admin = make_client(); login(admin, ADMIN); ids = _ids(admin)
    assert admin.patch(f"/users/{ids[UPLOADER]}/role", json={"role": "superuser"}).status_code == 422


def test_unknown_user_is_404(client, make_client):
    admin = make_client(); login(admin, ADMIN)
    assert admin.patch("/users/99999/role", json={"role": "reviewer"}).status_code == 404


def test_last_admin_cannot_be_demoted_or_disabled(client, make_client):
    admin = make_client(); login(admin, ADMIN); me = admin.get("/auth/me").json()["id"]
    assert admin.patch(f"/users/{me}/role", json={"role": "reviewer"}).status_code == 409
    assert admin.patch(f"/users/{me}/active", json={"is_active": False}).status_code == 409
    assert admin.get("/auth/me").json()["role"] == "admin"


def test_admin_can_be_demoted_when_another_admin_exists(client, make_client):
    admin = make_client(); login(admin, ADMIN); ids = _ids(admin)
    assert admin.patch(f"/users/{ids[REVIEWER]}/role", json={"role": "admin"}).status_code == 200
    assert admin.patch(f"/users/{ids[ADMIN]}/role", json={"role": "reviewer"}).status_code == 200
