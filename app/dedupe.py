"""Three-level duplicate detection. Rules make the final call; the score and reasons are shown in 'Why was this flagged?'."""
import hashlib
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Iterable, Optional

from .validation import norm_name, norm_number, parse_date

from rapidfuzz import fuzz


def similarity(a: str, b: str) -> float:
    return float(fuzz.ratio(a, b))


SNEAKY_NUMBER_MIN = 85.0   # invoice-number similarity
SNEAKY_AMOUNT_PCT = 0.02   # within 2 percent
SNEAKY_DAYS = 5


def field_hash(f: dict) -> str:
    """Hash of the normalised fields: identical for a PDF, a phone photo and a forward of the same invoice."""
    parts = [norm_name(f.get("vendor_name", "")), norm_number(f.get("invoice_number", "")),
             parse_date(f.get("invoice_date", "")) and parse_date(f["invoice_date"]).isoformat() or "",
             f"{float(f.get('total') or 0):.2f}"]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


@dataclass
class DupResult:
    level: str = ""          # exact | re-sent | sneaky | ""
    score: int = 0
    match_id: Optional[int] = None
    reasons: list = field(default_factory=list)

    @property
    def is_dup(self) -> bool:
        return bool(self.level)


def find_duplicate(new: dict, candidates: Iterable[dict], settings_threshold: int = 80) -> DupResult:
    """`new` and each candidate: dict with id, vendor_name, gstin, invoice_number, invoice_date, total, field_hash, file_sha256."""
    best = DupResult()
    nn, nv = norm_number(new.get("invoice_number", "")), norm_name(new.get("vendor_name", ""))
    for c in candidates:
        if c["id"] == new.get("id"):
            continue
        same_vendor = (norm_name(c["vendor_name"]) == nv) or (new.get("gstin") and new["gstin"] == c.get("gstin"))
        if new.get("file_sha256") and new["file_sha256"] == c.get("file_sha256"):
            return DupResult("exact", 100, c["id"], [f"Identical file to invoice #{c['id']} (same SHA-256)"])
        if same_vendor and nn and nn == norm_number(c["invoice_number"]):
            return DupResult("exact", 100, c["id"], [f"Same vendor and invoice number {c['invoice_number']} as invoice #{c['id']}"])
        if new.get("field_hash") and new["field_hash"] == c.get("field_hash"):
            r = DupResult("re-sent", 98, c["id"], [f"Normalised fields match invoice #{c['id']}: same vendor, number, date and amount"])
            if r.score > best.score:
                best = r
            continue
        if not same_vendor and norm_name(c["vendor_name"]) and similarity(norm_name(c["vendor_name"]), nv) >= 92:
            same_vendor = True
        if not same_vendor:
            continue
        ns = similarity(nn, norm_number(c["invoice_number"])) if nn else 0.0
        t1, t2 = float(new.get("total") or 0), float(c.get("total") or 0)
        close_amt = t2 > 0 and abs(t1 - t2) / t2 <= SNEAKY_AMOUNT_PCT
        d1, d2 = parse_date(new.get("invoice_date", "")), parse_date(c.get("invoice_date", ""))
        close_date = bool(d1 and d2 and abs(d1 - d2) <= timedelta(days=SNEAKY_DAYS))
        reasons = []
        score = 0
        if ns >= SNEAKY_NUMBER_MIN and ns < 100:
            score += 40; reasons.append(f"Invoice number {new.get('invoice_number')} is {ns:.0f}% similar to {c['invoice_number']}")
        elif ns == 100:
            score += 40; reasons.append("Invoice numbers are the same once look-alike characters are folded")
        if close_amt:
            score += 35; reasons.append(f"Amount {t1:,.2f} is within 2% of {t2:,.2f}")
        if close_date:
            score += 15; reasons.append(f"Dates are within {SNEAKY_DAYS} days of each other")
        if reasons:
            score += 10; reasons.insert(0, f"Same vendor as invoice #{c['id']}")
        # Sneaky needs a similar number AND a similar amount, or an amount+date match with the same vendor.
        qualifies = (ns >= SNEAKY_NUMBER_MIN and close_amt) or (close_amt and close_date and ns >= 70)
        if qualifies and score >= settings_threshold and score > best.score:
            best = DupResult("sneaky", min(score, 97), c["id"], reasons)
    return best
