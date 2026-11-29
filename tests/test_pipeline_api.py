"""End-to-end tests of the invoice pipeline through the HTTP API (in-memory SQLite, no Postgres, no workers:
jobs are drained inline). Run:  pytest tests/test_pipeline_api.py
NOTE: written without being able to execute FastAPI/SQLAlchemy where the code was built. Run these first."""
import io
import random
import zipfile

import pytest

from app import extraction, jobqueue, synth
from tests.conftest import ADMIN, REVIEWER, UPLOADER, login


def signed_in(client, who):
    assert login(client, who).status_code == 200
    return client


def upload(client, files):
    return client.post("/invoices/upload", files=[("files", (n, d, "application/octet-stream")) for n, d in files])


def small_invoice(seed, vendor_idx):
    """An invoice under the default approval limit, so tests do not depend on a lucky random amount."""
    for k in range(200):
        inv = synth.make_invoice(random.Random(seed + 1000 * k), vendor_idx=vendor_idx)
        if inv["total"] < 60000:
            return inv
    raise AssertionError("could not build a small invoice")


@pytest.fixture()
def inv_a():
    return small_invoice(21, 0)


def test_upload_process_and_list(client, inv_a):
    signed_in(client, UPLOADER)
    r = upload(client, [("a.png", synth.render_png(inv_a))])
    assert r.status_code == 200 and r.json()["queued"] == 1
    assert jobqueue.drain() == 1
    items = client.get("/invoices").json()["items"]
    assert len(items) == 1 and items[0]["status"] == "approved"
    assert items[0]["number"] == inv_a["invoice_number"] or items[0]["number"].replace("0", "O") == inv_a["invoice_number"].replace("0", "O")
    d = client.get(f"/invoices/{items[0]['id']}").json()
    assert d["fields"]["total"]["value"] == inv_a["total"]
    assert any(e["action"] == "invoice.received" for e in d["timeline"])
    assert client.get(f"/invoices/{items[0]['id']}/file").status_code == 200


def test_same_file_twice_is_idempotent(client, inv_a):
    signed_in(client, UPLOADER)
    png = synth.render_png(inv_a)
    upload(client, [("a.png", png)])
    r = upload(client, [("again.png", png)]).json()
    assert r["exact_repeats"] == 1 and r["queued"] == 0
    jobqueue.drain()
    assert client.get("/invoices").json()["total"] == 1
    assert client.get("/stats/dashboard").json()["repeats_caught"] == 1


def test_resent_pdf_is_flagged_and_reviewer_can_reject(client, inv_a):
    signed_in(client, UPLOADER)
    upload(client, [("a.png", synth.render_png(inv_a))])
    jobqueue.drain()
    upload(client, [("fwd.pdf", synth.render_pdf(inv_a))])
    jobqueue.drain()
    rows = client.get("/invoices?status=flagged").json()["items"]
    assert len(rows) == 1 and rows[0]["duplicate"] and rows[0]["dup_score"] >= 90
    assert client.get("/review").status_code == 403  # uploader cannot review
    signed_in(client, REVIEWER)
    q = client.get("/review").json()
    assert q["total"] == 1 and q["items"][0]["original"] is not None
    iid = q["items"][0]["id"]
    assert client.post(f"/review/{iid}/reject-repeat").json()["status"] == "rejected"
    assert client.post(f"/review/{iid}/reject-repeat").status_code == 200  # double click is harmless
    assert client.post(f"/review/{iid}/approve").status_code == 409        # cannot flip a finished decision
    assert client.get("/stats/dashboard").json()["money_kept_from_double_payment"] > 0


def test_sneaky_typo_flagged_and_mark_different_counts_as_override(client, inv_a):
    signed_in(client, UPLOADER)
    upload(client, [("a.png", synth.render_png(inv_a))])
    jobqueue.drain()
    typo = dict(inv_a, invoice_number=synth.typo_number(inv_a["invoice_number"]))
    upload(client, [("typo.png", synth.render_png(typo))])
    jobqueue.drain()
    flagged = client.get("/invoices?status=flagged").json()["items"]
    assert len(flagged) == 1
    signed_in(client, REVIEWER)
    assert client.post(f"/review/{flagged[0]['id']}/mark-different").json()["status"] == "approved"
    assert client.get("/stats/dashboard").json()["human_override_rate"] > 0


def test_tax_error_goes_to_review_with_exact_reason(client):
    inv = small_invoice(5, 1)
    inv["cgst"] += 180
    signed_in(client, UPLOADER)
    upload(client, [("bad.png", synth.render_png(inv))])
    jobqueue.drain()
    row = client.get("/invoices?status=review").json()["items"][0]
    assert "CGST" in row["why"] or "tax" in row["why"]


def test_inline_edit_requires_reviewer_and_reruns_checks(client):
    inv = small_invoice(5, 1)
    inv["cgst"] += 180
    signed_in(client, UPLOADER)
    upload(client, [("bad.png", synth.render_png(inv))])
    jobqueue.drain()
    iid = client.get("/invoices?status=review").json()["items"][0]["id"]
    assert client.patch(f"/invoices/{iid}/fields", json={"cgst": inv["sgst"]}).status_code == 403
    signed_in(client, REVIEWER)
    assert client.patch(f"/invoices/{iid}/fields", json={"nonsense": 1}).status_code == 422
    out = client.patch(f"/invoices/{iid}/fields", json={"cgst": inv["sgst"], "total": inv["total"]}).json()
    assert out["human_override"] is True and out["status"] == "approved"


def test_zip_bad_type_and_roles(client, inv_a):
    signed_in(client, UPLOADER)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("one.png", synth.render_png(inv_a))
        z.writestr("two.png", synth.render_png(small_invoice(8, 2)))
    r = upload(client, [("batch.zip", buf.getvalue()), ("evil.exe", b"MZ" + b"0" * 50)]).json()
    assert r["queued"] == 2 and r["rejected"] == 1
    assert client.get("/jobs/failed").status_code == 403
    assert client.get("/vendors").status_code == 403


def test_extractor_failure_retries_then_dead_letter_then_retry(client, inv_a):
    signed_in(client, UPLOADER)
    extraction.set_broken(True)
    try:
        upload(client, [("a.png", synth.render_png(inv_a))])
        jobqueue.drain()  # attempt 1 and 2 (max attempts is 2 in tests, backoff 0)
        jobqueue.drain()
    finally:
        pass
    signed_in(client, REVIEWER)
    failed = client.get("/jobs/failed").json()
    assert failed["total"] == 1 and failed["items"][0]["status"] == "dead"
    assert client.get("/invoices?status=review").json()["total"] == 1  # a human takes over, nothing lost
    extraction.set_broken(False)
    assert client.post(f"/jobs/{failed['items'][0]['id']}/retry").status_code == 200
    jobqueue.drain()
    assert client.get("/invoices?status=approved").json()["total"] == 1
    assert client.get("/invoices").json()["total"] == 1  # still exactly one record


def test_chaos_break_extractor_opens_incident_and_recover_clears_it(client):
    signed_in(client, ADMIN)
    r = client.post("/demo/break-extractor")
    assert r.status_code == 200
    h = client.get("/health/pipeline").json()
    assert h["incidents"] and h["incidents"][0]["status"] == "open"
    inc = h["incidents"][0]
    assert inc["hypotheses"] and inc["evidence"] and inc["owner"]
    rec = client.post(f"/incidents/{inc['id']}/recover").json()
    assert rec["status"] == "recovered"
    jobqueue.drain()
    assert client.get("/jobs/failed").json()["total"] == 0
    assert client.get("/stats/dashboard").json()["invoices_stored"] == 8  # nothing lost, nothing doubled


def test_demo_is_admin_only_and_unknown_scenario(client):
    signed_in(client, REVIEWER)
    assert client.post("/demo/duplicate-burst").status_code == 403
    signed_in(client, ADMIN)
    assert client.post("/demo/nope").status_code == 404


def test_settings_read_all_write_admin_and_audited(client):
    signed_in(client, UPLOADER)
    body = client.get("/settings").json()
    assert body["can_edit"] is False and "mailbox" in body["connections"]
    assert client.put("/settings", json={"email_intake": True}).status_code == 403
    signed_in(client, ADMIN)
    assert client.put("/settings", json={"email_intake": True, "repeat_threshold": 90}).json()["settings"]["email_intake"] is True
    assert client.put("/settings", json={"extractor": "gpt"}).status_code == 422
    assert any(e["action"] == "settings.changed" for e in client.get("/audit").json()["items"])
    assert client.get("/audit/verify").json()["ok"] is True  # the whole hash chain is still intact


def test_integrations_admin_only_encrypted_validated_and_applied(client):
    from app import db as dbm
    from app.config import get_settings
    from app.models import AppSetting
    signed_in(client, UPLOADER)
    assert client.get("/settings/integrations").status_code == 403
    assert client.put("/settings/integrations", json={"smtp_host": "x.example.com"}).status_code == 403
    signed_in(client, ADMIN)
    hook = "https://hooks.slack.com/services/T0/B0/secret123"
    v = client.put("/settings/integrations", json={"slack_webhook": hook, "smtp_host": "smtp.example.com"}).json()
    assert v["slack_webhook"] == {"source": "app", "value": ""}  # a secret is never sent back
    assert v["smtp_host"] == {"source": "app", "value": "smtp.example.com"}
    assert get_settings().slack_webhook == hook and get_settings().smtp_host == "smtp.example.com"  # live without restart
    with dbm.SessionLocal() as db:
        assert "secret123" not in db.get(AppSetting, "integrations").value  # encrypted at rest
    assert "integrations" not in client.get("/settings").json()["settings"]
    assert "secret123" not in client.get("/audit").text  # the audit trail records field names only
    assert client.put("/settings/integrations", json={"slack_webhook": "https://evil.example/x"}).status_code == 422
    assert client.put("/settings/integrations", json={"smtp_port": "99999"}).status_code == 422
    assert client.put("/settings/integrations", json={"smtp_from": "a@b.com\nBcc: x@y.com"}).status_code == 422
    v = client.put("/settings/integrations", json={"slack_webhook": ""}).json()  # '' = back to .env
    assert v["slack_webhook"]["source"] == "" and get_settings().slack_webhook == ""
    assert client.post("/settings/integrations/test", json={"kind": "slack"}).json()["ok"] is False  # nothing set


def test_ask_and_vendors(client, inv_a):
    signed_in(client, UPLOADER)
    upload(client, [("a.png", synth.render_png(inv_a)), ("b.pdf", synth.render_pdf(inv_a))])
    jobqueue.drain()
    signed_in(client, REVIEWER)
    assert "repeat" in client.post("/ask", json={"question": "Which vendors did we pay twice this quarter?"}).json()["answer"].lower()
    vs = client.get("/vendors").json()["items"]
    assert vs and client.get(f"/vendors/{vs[0]['id']}").status_code == 200


def test_whatsapp_requires_signature_when_token_set(client, monkeypatch):
    from app.config import get_settings
    from app.routers.whatsapp import valid_signature
    assert valid_signature("tok", "https://x/y", {"A": "1", "B": "2"}, "wrong") is False
    import base64, hashlib, hmac
    sig = base64.b64encode(hmac.new(b"tok", b"https://x/yA1B2", hashlib.sha1).digest()).decode()
    assert valid_signature("tok", "https://x/y", {"A": "1", "B": "2"}, sig) is True


def test_copy_finished_before_the_original_is_still_caught(client, inv_a):
    from app import db as dbm
    from app.pipeline import process_invoice
    signed_in(client, UPLOADER)
    upload(client, [("a.png", synth.render_png(inv_a))])
    upload(client, [("b.pdf", synth.render_pdf(inv_a))])
    ids = sorted(i["id"] for i in client.get("/invoices").json()["items"])
    with dbm.SessionLocal() as db:  # the later copy finishes first, as when the first one is waiting for a retry
        process_invoice(db, ids[1])
        process_invoice(db, ids[0])
    statuses = sorted(i["status"] for i in client.get("/invoices").json()["items"])
    assert statuses == ["approved", "flagged"]


def test_approved_invoice_cannot_be_edited(client, inv_a):
    signed_in(client, UPLOADER)
    upload(client, [("a.png", synth.render_png(inv_a))])
    jobqueue.drain()
    iid = client.get("/invoices?status=approved").json()["items"][0]["id"]
    signed_in(client, REVIEWER)
    assert client.patch(f"/invoices/{iid}/fields", json={"total": 999999}).status_code == 409


def test_cannot_approve_an_invoice_with_no_fields(client, inv_a):
    signed_in(client, UPLOADER)
    extraction.set_broken(True)
    upload(client, [("a.png", synth.render_png(inv_a))])
    jobqueue.drain()
    jobqueue.drain()  # dead-lettered: waiting for a person, with nothing read
    signed_in(client, REVIEWER)
    iid = client.get("/invoices?status=review").json()["items"][0]["id"]
    r = client.post(f"/review/{iid}/approve")
    assert r.status_code == 422 and "total" in r.json()["detail"]


def test_bank_change_cannot_be_confirmed_by_the_person_who_edited_it(client):
    from app import db as dbm
    from app.models import Vendor
    a, b = small_invoice(5, 1), small_invoice(9, 1)
    b["cgst"] += 180  # goes to review, so a person edits it
    signed_in(client, UPLOADER)
    upload(client, [("a.png", synth.render_png(a)), ("b.png", synth.render_png(b))])
    jobqueue.drain()
    with dbm.SessionLocal() as db:
        for v in db.query(Vendor):
            v.bank_account = "000011112222"
        db.commit()
    signed_in(client, REVIEWER)
    iid = client.get("/invoices?status=review").json()["items"][0]["id"]
    out = client.patch(f"/invoices/{iid}/fields", json={"bank_account": "999988887777", "cgst": b["sgst"], "total": b["total"]}).json()
    assert out["status"] == "flagged"
    assert client.post(f"/review/{iid}/approve").status_code == 403
    signed_in(client, ADMIN)  # a different person confirms
    assert client.post(f"/review/{iid}/approve").status_code == 200


def test_upload_total_cap(client, inv_a, monkeypatch):
    from app.routers import invoices as inv_router
    monkeypatch.setattr(inv_router, "MAX_REQUEST_BYTES", 1000)
    signed_in(client, UPLOADER)
    assert upload(client, [("a.png", synth.render_png(inv_a))]).status_code == 413


def test_whatsapp_refuses_when_no_token_is_set(client):
    assert client.post("/intake/whatsapp", data={"NumMedia": "0"}).status_code == 403


def test_stale_job_with_no_attempts_left_is_dead_lettered(client, inv_a):
    from datetime import datetime, timedelta, timezone
    from app import db as dbm
    from app.models import Job
    signed_in(client, UPLOADER)
    upload(client, [("a.png", synth.render_png(inv_a))])
    with dbm.SessionLocal() as db:
        job = db.query(Job).one()
        job.status, job.attempts, job.locked_at = "running", job.max_attempts, datetime.now(timezone.utc) - timedelta(hours=1)
        db.commit()
        assert jobqueue.reclaim_stale(db) == 1
        db.refresh(job)
        assert job.status == "dead"
