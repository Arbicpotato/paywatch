"""Tamper-evident audit trail.

Every event stores the hash of the one before it, so editing or removing an
old event breaks every hash after it. Pure functions: no database imports.
"""
import hashlib
import json
from datetime import datetime, timezone
from typing import Iterable, Mapping

GENESIS = "0" * 64


def now_iso() -> str:
    """Fixed-width UTC timestamp, so it sorts as text and survives any database."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def canonical_detail(detail: Mapping | None) -> str:
    return json.dumps(detail or {}, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def compute_hash(prev_hash: str, ts: str, actor: str, action: str, target: str, detail: str, trace_id: str) -> str:
    # JSON list encoding keeps field boundaries unambiguous.
    blob = json.dumps([prev_hash, ts, actor, action, target, detail, trace_id], ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def verify_chain(events: Iterable[Mapping]) -> tuple[bool, int, object]:
    """Walk events in order. Returns (ok, how_many_checked, id_of_first_bad_event_or_None)."""
    prev = GENESIS
    checked = 0
    for ev in events:
        expected = compute_hash(
            ev["prev_hash"], ev["ts"], ev["actor"], ev["action"], ev["target"], ev["detail"], ev["trace_id"]
        )
        if ev["prev_hash"] != prev or ev["hash"] != expected:
            return False, checked, ev.get("id")
        prev = ev["hash"]
        checked += 1
    return True, checked, None
