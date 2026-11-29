"""Environment is set BEFORE the app is imported. Tests use an in-memory SQLite database,
so they need no Postgres. Run:  pip install -r requirements-dev.txt && pytest"""
import os
import tempfile

os.environ.update(
    PAYWATCH_ENV="test",
    PAYWATCH_ALLOW_SIGNUP="true",
    DATABASE_URL="sqlite://",
    PAYWATCH_SECRET_KEY="t" * 48,
    PAYWATCH_SCRYPT_N="1024",
    PAYWATCH_SCRYPT_P="1",
    PAYWATCH_MAX_FAILED_LOGINS="3",
    PAYWATCH_LOCKOUT_MINUTES="10",
    PAYWATCH_STORAGE_DIR=tempfile.mkdtemp(prefix="paywatch-test-"),
    PAYWATCH_BACKOFF_BASE_SECONDS="0",
    PAYWATCH_MAX_ATTEMPTS="2",
)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db as dbm  # noqa: E402
from app import extraction  # noqa: E402
from app.main import create_app  # noqa: E402
from app.seed import seed  # noqa: E402

PW = "demo-pass-1234"
ADMIN, REVIEWER, UPLOADER = "admin@paywatch.demo", "reviewer@paywatch.demo", "uploader@paywatch.demo"


@pytest.fixture()
def client():
    """A fresh app and a fresh empty database for every test, with the three demo users."""
    extraction.set_broken(False)
    with TestClient(create_app()) as c:  # entering the context runs startup, which builds a new in-memory DB
        with dbm.SessionLocal() as db:
            seed(db, PW)
        yield c


def login(client, email, password=PW):
    return client.post("/auth/login", json={"email": email, "password": password})


@pytest.fixture()
def make_client(client):
    """Extra clients against the same app, for testing several people at once."""
    created = []

    def factory():
        c = TestClient(client.app)
        created.append(c)
        return c

    return factory
