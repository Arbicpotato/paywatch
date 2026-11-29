"""Background intake and monitoring threads: watched folder, email inbox (with on/off toggle), incident detector.
Each does only what every channel does: save the file, record its source, queue a job."""
import email
import imaplib
import logging
import os
import shutil
import threading
from email import policy

from . import db as dbm
from . import observability, settings_store
from .config import get_settings
from .intake import ingest_many

log = logging.getLogger("paywatch.watchers")
_stop = threading.Event()
_threads: list[threading.Thread] = []
_status = {"email": "off", "last_email_poll": None, "folder": "off"}


def status() -> dict:
    return dict(_status)


def watch_folder_once(folder: str) -> int:
    """Ingest every file in the folder, then move it to processed/. Safe to repeat: ingestion is idempotent."""
    done = os.path.join(folder, "processed")
    os.makedirs(done, exist_ok=True)
    n = 0
    for name in sorted(os.listdir(folder)):
        path = os.path.join(folder, name)
        if not os.path.isfile(path) or name.startswith("."):
            continue
        try:
            with open(path, "rb") as fh:
                data = fh.read()
            with dbm.SessionLocal() as db:
                ingest_many(db, [(name, data)], source="folder", sender="watched-folder", uploaded_by="folder-watcher")
            shutil.move(path, os.path.join(done, f"{os.getpid()}_{name}"))
            n += 1
        except Exception:
            log.exception("folder ingest failed for %s", name)
    return n


def _attachments(msg) -> list[tuple[str, bytes]]:
    out = []
    for part in msg.walk():
        fn = part.get_filename()
        if fn and part.get_content_maintype() != "multipart":
            payload = part.get_payload(decode=True)
            if payload:
                out.append((fn, payload))
    return out


def poll_mailbox_once() -> int:
    """Local test mailbox (folder of .eml files) or IMAP with an app password. Returns attachments queued."""
    n = 0
    mail_dir = os.environ.get("PAYWATCH_MAIL_DIR")
    if mail_dir and os.path.isdir(mail_dir):
        done = os.path.join(mail_dir, "processed")
        os.makedirs(done, exist_ok=True)
        for name in sorted(os.listdir(mail_dir)):
            p = os.path.join(mail_dir, name)
            if not (os.path.isfile(p) and name.endswith(".eml")):
                continue
            with open(p, "rb") as fh:
                msg = email.message_from_binary_file(fh, policy=policy.default)
            with dbm.SessionLocal() as db:
                res = ingest_many(db, _attachments(msg), source="email", sender=str(msg.get("From", ""))[:254])
            n += len(res)
            shutil.move(p, os.path.join(done, name))
        return n
    host, user, pw = os.environ.get("PAYWATCH_IMAP_HOST"), os.environ.get("PAYWATCH_IMAP_USER"), os.environ.get("PAYWATCH_IMAP_PASSWORD")
    if not (host and user and pw):
        return 0
    box = imaplib.IMAP4_SSL(host)
    try:
        box.login(user, pw)
        box.select(os.environ.get("PAYWATCH_IMAP_FOLDER", "INBOX"))
        _, ids = box.search(None, "UNSEEN")
        for mid in ids[0].split():
            _, data = box.fetch(mid, "(BODY.PEEK[])")
            msg = email.message_from_bytes(data[0][1], policy=policy.default)
            with dbm.SessionLocal() as db:
                res = ingest_many(db, _attachments(msg), source="email", sender=str(msg.get("From", ""))[:254])
            n += len(res)
            box.store(mid, "+FLAGS", "\\Seen")  # marked processed only after the files are safely queued
    finally:
        try:
            box.logout()
        except Exception:
            pass
    return n


def _email_loop() -> None:
    while not _stop.is_set():
        wait = 15
        try:
            with dbm.SessionLocal() as db:
                cfg = settings_store.get_all(db)
            wait = max(10, min(int(cfg["poll_seconds"]), 300))
            if cfg["email_intake"]:
                _status["email"] = "on"
                poll_mailbox_once()
                from datetime import datetime, timezone
                _status["last_email_poll"] = datetime.now(timezone.utc).isoformat()
            else:
                _status["email"] = "off"
        except Exception:
            log.exception("email poll failed")
            _status["email"] = "error"
        _stop.wait(wait)


def _folder_loop(folder: str) -> None:
    os.makedirs(folder, exist_ok=True)
    _status["folder"] = folder
    while not _stop.is_set():
        try:
            watch_folder_once(folder)
        except Exception:
            log.exception("folder watch failed")
        _stop.wait(2)


def _detector_loop() -> None:
    while not _stop.is_set():
        try:
            with dbm.SessionLocal() as db:
                observability.detect(db)
        except Exception:
            log.exception("incident detection failed")
        _stop.wait(15)


def start() -> None:
    _stop.clear()
    s = get_settings()
    targets = [_email_loop, _detector_loop]
    if s.watch_dir:
        targets.append(lambda: _folder_loop(s.watch_dir))
    for t in targets:
        th = threading.Thread(target=t, daemon=True, name="pw-watch")
        th.start()
        _threads.append(th)


def stop() -> None:
    _stop.set()
    for t in _threads:
        t.join(timeout=3)
    _threads.clear()
