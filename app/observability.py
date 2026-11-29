"""The on-call layer: pipeline metrics, anomaly detection, incidents with ranked hypotheses, alert routing.
Detection and diagnosis are rules over metrics and log lines. The wording is generated from the evidence, so
every claim can be traced back to specific audit events."""
import json
import logging
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import extraction, jobqueue, settings_store
from .audit import append_audit
from .audit_chain import now_iso
from .config import get_settings
from .models import AuditEvent, Incident, Invoice, Job, utcnow

log = logging.getLogger("paywatch.observability")
MANUAL_DIAGNOSIS_BASELINE_SECONDS = 20 * 60  # typical time for a person to find the cause by hand


def _iso(minutes_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _events(db: Session, action: str, since_min: float, until_min: float = 0) -> list[AuditEvent]:
    q = select(AuditEvent).where(AuditEvent.action == action, AuditEvent.ts >= _iso(since_min))
    if until_min:
        q = q.where(AuditEvent.ts < _iso(until_min))
    return list(db.scalars(q.order_by(AuditEvent.id)))


def _detail(ev: AuditEvent) -> dict:
    try:
        return json.loads(ev.detail or "{}")
    except ValueError:
        return {}


def _floor(db: Session) -> str:
    """Timestamp of the latest recovery. Events before it belong to a closed incident and no longer count."""
    ts = db.scalar(select(func.max(Incident.recovered_at)))
    return ts.strftime("%Y-%m-%dT%H:%M:%S.%fZ") if ts else ""


def window_stats(db: Session, since_min: float, until_min: float = 0) -> dict:
    floor = _floor(db) if until_min == 0 else ""
    processed = [e for e in _events(db, "invoice.processed", since_min, until_min) if e.ts >= floor]
    failed = [e for e in _events(db, "job.failed_attempt", since_min, until_min) if e.ts >= floor]
    unreadable = [e for e in processed if _detail(e).get("confidence", 1) < 0.6]
    bad = len(failed) + len(unreadable)
    total = len(processed) + len(failed)
    ms = sorted(_detail(e).get("ms", 0) for e in processed)
    dups = [e for e in processed if _detail(e).get("dup")]
    return {
        "processed": len(processed), "failed_attempts": len(failed), "unreadable": len(unreadable),
        "extraction_failure_rate": round(bad / total, 3) if total else 0.0,
        "success_rate": round(1 - bad / total, 3) if total else 1.0,
        "p95_ms": ms[int(0.95 * (len(ms) - 1))] if ms else 0, "avg_ms": int(sum(ms) / len(ms)) if ms else 0,
        "duplicate_flags": len(dups), "duplicate_rate": round(len(dups) / len(processed), 3) if processed else 0.0,
        "failed_events": failed, "unreadable_events": unreadable, "dup_events": dups, "total": total,
    }


def pipeline_metrics(db: Session) -> dict:
    now, base = window_stats(db, 10), window_stats(db, 70, 10)
    return {"now": {k: v for k, v in now.items() if not k.endswith("_events")},
            "baseline": {k: v for k, v in base.items() if not k.endswith("_events")},
            "queue_depth": jobqueue.depth(db), "workers_alive": jobqueue.workers_alive(),
            "dead_jobs": db.scalar(select(func.count()).select_from(Job).where(Job.status == "dead")) or 0}


def _recent_changes(db: Session, minutes: int = 30) -> list[str]:
    out = []
    for ev in db.scalars(select(AuditEvent).where(AuditEvent.ts >= _iso(minutes),
                                                  AuditEvent.action.in_(("settings.changed", "demo.run", "user.role_changed")))
                         .order_by(AuditEvent.id.desc()).limit(5)):
        out.append(f"{ev.ts} {ev.action} by {ev.actor} {ev.detail[:120]}")
    return out


def _diagnose_extraction(db: Session, now: dict) -> tuple[list, list]:
    errors = Counter(_detail(e).get("error", "")[:90] for e in now["failed_events"])
    evidence = [f"{e.ts} job.failed_attempt {e.target}: {_detail(e).get('error', '')[:100]}" for e in now["failed_events"][-3:]]
    vendors = Counter(_detail(e).get("vendor") or "unknown" for e in now["unreadable_events"])
    evidence += [f"{e.ts} invoice.processed {e.target}: confidence {_detail(e).get('confidence')}, vendor {_detail(e).get('vendor')}"
                 for e in now["unreadable_events"][-3:]]
    evidence.append(f"Extraction failure rate {now['extraction_failure_rate']:.0%} over the last 10 minutes "
                    f"({now['failed_attempts']} failed attempts, {now['unreadable']} unreadable results)")
    hyps = []
    n_bad = now["failed_attempts"] + now["unreadable"]
    if now["failed_attempts"] and errors:
        msg, cnt = errors.most_common(1)[0]
        share = cnt / max(now["failed_attempts"], 1)
        if share >= 0.7:
            hyps.append({"cause": f"The extractor itself is failing ('{msg}')", "confidence": round(0.5 + 0.35 * share, 2)})
    if now["unreadable"]:
        v, cnt = vendors.most_common(1)[0]
        share = cnt / now["unreadable"]
        if share >= 0.6 and now["unreadable"] >= 3:
            hyps.append({"cause": f"{v} changed its invoice format (unreadable results are concentrated on one vendor)",
                         "confidence": round(0.45 + 0.4 * share, 2)})
        hyps.append({"cause": "A batch of poor-quality scans or photos", "confidence": round(0.12 if hyps else 0.35, 2)})
    if not hyps:
        hyps.append({"cause": "Cause unclear from the available logs", "confidence": 0.3})
    hyps.sort(key=lambda h: -h["confidence"])
    for c in _recent_changes(db):
        evidence.append("Recent change: " + c)
    return hyps, evidence


def _diagnose_duplicates(db: Session, now: dict, base: dict) -> tuple[list, list]:
    vendors = Counter(_detail(e).get("vendor") or "unknown" for e in now["dup_events"])
    v, cnt = vendors.most_common(1)[0]
    share = cnt / len(now["dup_events"])
    ev = [f"{len(now['dup_events'])} duplicate flags in 10 minutes, {cnt} from {v}",
          f"Usual rate is {base['duplicate_rate']:.0%} of invoices"]
    ev += [f"{e.ts} invoice.processed {e.target} flagged as repeat" for e in now["dup_events"][-3:]]
    hyps = [{"cause": f"{v}'s system is re-sending invoices", "confidence": round(0.4 + 0.5 * share, 2)}]
    if share < 0.8:
        hyps.append({"cause": "A mail rule or intake channel is delivering copies", "confidence": round(0.5 * (1 - share) + 0.1, 2)})
    return sorted(hyps, key=lambda h: -h["confidence"]), ev


def send_alert(db: Session, kind: str, title: str, explanation: str) -> tuple[str, str]:
    """Route by failure type to its owner. Slack webhook when configured; otherwise it is logged and shown in the app."""
    owner = settings_store.get(db, "alert_routes").get(kind, "")
    hook = get_settings().slack_webhook
    via = "app only"
    if hook:
        try:
            body = json.dumps({"text": f":rotating_light: *{title}*\n{explanation}\nOwner: {owner}"}).encode()
            urllib.request.urlopen(urllib.request.Request(hook, data=body, headers={"Content-Type": "application/json"}), timeout=5)
            via = "Slack"
        except Exception as e:
            log.warning("slack alert failed: %s", e)
            via = "Slack failed, shown in app"
    log.warning("ALERT [%s] -> %s: %s", kind, owner, title)
    return owner, via


def _open(db: Session, kind: str) -> Optional[Incident]:
    return db.scalar(select(Incident).where(Incident.kind == kind, Incident.status == "open"))


def explanation_text(inc: Incident) -> str:
    h = json.loads(inc.hypotheses or "[]")
    if not h:
        return inc.title
    top = h[0]
    if top["confidence"] < 0.6:
        return (f"{inc.title}. I'm not sure of the cause. Ranked guesses: "
                + "; ".join(f"{x['cause']} ({x['confidence']:.0%})" for x in h))
    return f"{inc.title}. Most likely cause ({top['confidence']:.0%} confident): {top['cause']}."


def _open_incident(db: Session, kind: str, title: str, hyps: list, evidence: list, first_event_ts: str) -> Incident:
    inc = Incident(kind=kind, title=title, hypotheses=json.dumps(hyps), evidence=json.dumps(evidence))
    db.add(inc)
    db.flush()
    inc.owner, inc.alerted_via = send_alert(db, kind, title, explanation_text(inc))
    try:
        t0 = datetime.strptime(first_event_ts, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
        inc.seconds_to_diagnose = max(1, int((datetime.now(timezone.utc) - t0).total_seconds()))
    except ValueError:
        inc.seconds_to_diagnose = 1
    append_audit(db, actor="oncall", action="incident.opened", target=f"incident:{inc.id}",
                 detail={"kind": kind, "title": title, "owner": inc.owner, "via": inc.alerted_via})
    return inc


def detect(db: Session) -> list[Incident]:
    """Run on a timer (and after demo actions). Opens incidents on anomalies, closes them when metrics recover."""
    opened = []
    now, base = window_stats(db, 10), window_stats(db, 70, 10)

    # 1. extraction failures: rate far above the rolling baseline (z-score style threshold)
    rate, brate = now["extraction_failure_rate"], base["extraction_failure_rate"]
    if now["total"] >= 5 and rate >= 0.25 and rate >= brate + 0.2 and not _open(db, "extraction_failures"):
        hyps, ev = _diagnose_extraction(db, now)
        first = (now["failed_events"] + now["unreadable_events"])[0].ts
        title = f"Extraction failures jumped from {brate:.0%} to {rate:.0%} in the last 10 minutes"
        opened.append(_open_incident(db, "extraction_failures", title, hyps, ev, first))
    elif rate < 0.1 and now["total"] >= 3:
        _auto_recover(db, "extraction_failures")

    # 2. duplicate-flag spike, usually from one vendor
    if len(now["dup_events"]) >= 5 and now["duplicate_rate"] >= max(0.3, 3 * base["duplicate_rate"]) and not _open(db, "duplicate_spike"):
        hyps, ev = _diagnose_duplicates(db, now, base)
        title = f"Duplicate flags spiked to {now['duplicate_rate']:.0%} of invoices (usually {base['duplicate_rate']:.0%})"
        opened.append(_open_incident(db, "duplicate_spike", title, hyps, ev, now["dup_events"][0].ts))
    elif now["duplicate_rate"] < 0.15:
        _auto_recover(db, "duplicate_spike")

    # 3. stuck queue: work waiting but nothing running
    waiting = db.scalar(select(func.count()).select_from(Job).where(Job.status.in_(("queued", "retrying")),
                                                                    Job.run_after < utcnow() - timedelta(seconds=30))) or 0
    if waiting >= 3 and jobqueue.workers_alive() == 0 and get_settings().worker_enabled and not _open(db, "stuck_queue"):
        hyps = [{"cause": "No worker is running, so jobs are not being picked up", "confidence": 0.85},
                {"cause": "The database is slow or locked", "confidence": 0.1}]
        ev = [f"{waiting} jobs have been waiting more than 30 seconds", "Worker heartbeats: 0 alive"] + ["Recent change: " + c for c in _recent_changes(db)]
        opened.append(_open_incident(db, "stuck_queue", f"{waiting} jobs are stuck: no worker is running", hyps, ev, now_iso()))
    elif jobqueue.workers_alive() > 0 and waiting == 0:
        _auto_recover(db, "stuck_queue")
    db.commit()
    return opened


def _auto_recover(db: Session, kind: str) -> None:
    inc = _open(db, kind)
    if inc:
        recover_incident(db, inc, actor="oncall-auto")


def recover_incident(db: Session, inc: Incident, actor: str, trace_id: str = "") -> dict:
    """Recovery actions are idempotent: re-enabling the extractor, restarting workers, requeueing dead-letter jobs."""
    actions = []
    if inc.kind in ("extraction_failures", "stuck_queue"):
        if extraction.is_broken():
            extraction.set_broken(False)
            actions.append("extractor re-enabled")
        if get_settings().worker_enabled and jobqueue.workers_alive() == 0:
            jobqueue.start_workers()
            actions.append("workers restarted")
        dead = list(db.scalars(select(Job).where(Job.status == "dead")))
        for j in dead:
            jobqueue.retry(db, j, actor, trace_id)
        if dead:
            actions.append(f"{len(dead)} failed job(s) put back on the queue")
    inc.status, inc.recovered_at = "recovered", utcnow()
    append_audit(db, actor=actor, action="incident.recovered", target=f"incident:{inc.id}", detail={"actions": actions}, trace_id=trace_id)
    db.commit()
    return {"actions": actions}


def incident_to_dict(inc: Incident) -> dict:
    return {"id": inc.id, "kind": inc.kind, "status": inc.status, "title": inc.title,
            "explanation": explanation_text(inc), "hypotheses": json.loads(inc.hypotheses or "[]"),
            "evidence": json.loads(inc.evidence or "[]"), "owner": inc.owner, "alerted_via": inc.alerted_via,
            "opened_at": inc.opened_at.isoformat() if inc.opened_at else None,
            "recovered_at": inc.recovered_at.isoformat() if inc.recovered_at else None,
            "seconds_to_diagnose": inc.seconds_to_diagnose, "manual_baseline_seconds": MANUAL_DIAGNOSIS_BASELINE_SECONDS}


def health_cards(db: Session) -> list[dict]:
    m = pipeline_metrics(db)
    now = m["now"]

    def level(ok, warn):
        return "green" if ok else ("amber" if warn else "red")
    sr = now["success_rate"]
    cards = [
        {"key": "extraction_success", "label": "Extraction success", "value": f"{sr:.0%}", "status": level(sr >= 0.9, sr >= 0.75)},
        {"key": "queue_depth", "label": "Jobs waiting", "value": m["queue_depth"], "status": level(m["queue_depth"] < 20, m["queue_depth"] < 60)},
        {"key": "latency_p95", "label": "Slowest 5% of invoices", "value": f"{now['p95_ms'] / 1000:.1f} s", "status": level(now["p95_ms"] < 8000, now["p95_ms"] < 20000)},
        {"key": "duplicate_rate", "label": "Repeat flag rate", "value": f"{now['duplicate_rate']:.0%}", "status": level(now["duplicate_rate"] < 0.3, now["duplicate_rate"] < 0.5)},
        {"key": "error_rate", "label": "Failed attempts (10 min)", "value": now["failed_attempts"], "status": level(now["failed_attempts"] < 3, now["failed_attempts"] < 10)},
        {"key": "workers", "label": "Workers running", "value": m["workers_alive"],
         "status": "green" if (m["workers_alive"] > 0 or not get_settings().worker_enabled) else "red"},
        {"key": "dead_letter", "label": "Failed jobs", "value": m["dead_jobs"], "status": level(m["dead_jobs"] == 0, m["dead_jobs"] < 5)},
    ]
    return cards
