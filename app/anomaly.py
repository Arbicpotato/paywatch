"""Fraud and anomaly flags (rules, not AI) plus the vendor trust score."""
import re
import statistics
from datetime import datetime
from typing import Optional

from .validation import number_format_matches_history, norm_number


def _tail_int(n: str) -> Optional[int]:
    m = re.search(r"(\d+)\D*$", n or "")
    return int(m.group(1)) if m else None


def anomaly_flags(inv: dict, history: list[dict], *, bank_changed: bool, new_vendor: bool,
                  other_vendor_same_number: Optional[dict], received_at: Optional[datetime] = None) -> list[dict]:
    """history: this vendor's earlier APPROVED invoices (dicts with invoice_number, total)."""
    flags: list[dict] = []

    def add(code, severity, msg):
        flags.append({"code": code, "severity": severity, "message": msg})

    if new_vendor:
        add("new_vendor", "low", "First invoice from this vendor")
    if bank_changed:
        add("bank_change", "high", "Vendor bank account differs from the last approved invoice. Blocked until a person confirms.")
    totals = [float(h["total"]) for h in history if h.get("total")]
    total = float(inv.get("total") or 0)
    if len(totals) >= 3:
        med = statistics.median(totals)
        sd = statistics.pstdev(totals)
        if med > 0 and total > max(med * 3, med + 3 * sd):
            add("amount_high", "medium", f"Amount {total:,.0f} is much higher than this vendor's usual {med:,.0f}")
    nums = [_tail_int(h["invoice_number"]) for h in history]
    nums = [n for n in nums if n is not None]
    cur = _tail_int(inv.get("invoice_number", ""))
    if nums and cur is not None and (cur < max(nums) - 50 or cur > max(nums) + 500):
        add("out_of_sequence", "low", f"Invoice number {inv.get('invoice_number')} is out of sequence (last seen up to {max(nums)})")
    if not number_format_matches_history(inv.get("invoice_number", ""), [h["invoice_number"] for h in history]):
        add("number_format", "low", "Invoice number format differs from this vendor's history")
    if total >= 10000 and total % 1000 == 0:
        add("round_amount", "low", f"Round-number amount {total:,.0f}")
    if received_at is not None and (received_at.weekday() >= 5 or received_at.hour < 6 or received_at.hour >= 22):
        add("odd_time", "low", "Submitted on a weekend or at an odd hour")
    if other_vendor_same_number:
        add("number_other_vendor", "medium",
            f"Invoice number {inv.get('invoice_number')} was also used by {other_vendor_same_number['vendor_name']}")
    return flags


def trust_score(*, invoices: int, repeats: int, bank_changes: int, high_amount: int, rejected: int) -> int:
    score = 60 + min(invoices, 20) * 2 - repeats * 10 - bank_changes * 20 - high_amount * 5 - rejected * 5
    return max(0, min(100, score))
