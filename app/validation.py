"""Rule-based validation (no AI). Every failed check carries the exact reason shown in the review queue."""
import re
from datetime import date, datetime, timedelta
from typing import Optional

_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
REQUIRED = ("vendor_name", "invoice_number", "invoice_date", "total")


def gstin_check_char(first14: str) -> str:
    total = 0
    for i, c in enumerate(first14):
        v = _CHARS.index(c) * (1 if i % 2 == 0 else 2)
        total += v // 36 + v % 36
    return _CHARS[(36 - total % 36) % 36]


def gstin_valid(g: str) -> bool:
    g = (g or "").strip().upper()
    return bool(_GSTIN_RE.match(g)) and gstin_check_char(g[:14]) == g[14]


_CONFUSABLE = {"O": "0", "0": "O", "I": "1", "1": "I", "S": "5", "5": "S", "B": "8", "8": "B", "Z": "2", "2": "Z",
               "G": "6", "6": "G", "J": "I", "I": "J"}


def repair_gstin(g: str) -> tuple[str, bool]:
    """Fix ONE look-alike character an OCR engine may have misread, but only if the result then passes the
    format and checksum test. Returns (gstin, repaired). A genuinely wrong GSTIN stays wrong and is flagged."""
    g = (g or "").strip().upper()
    if len(g) != 15 or gstin_valid(g):
        return g, False
    for i, c in enumerate(g):
        alts = {_CONFUSABLE[c]} if c in _CONFUSABLE else set()
        if c == "I":
            alts.add("J")
        for a in alts:
            cand = g[:i] + a + g[i + 1:]
            if gstin_valid(cand):
                return cand, True
    return g, False


def make_gstin(state: str, pan: str, entity: str = "1") -> str:
    """Build a checksum-valid GSTIN (used by the synthetic data generator)."""
    base = f"{state}{pan}{entity}Z"
    return base + gstin_check_char(base)


def norm_number(n: str) -> str:
    """Upper-case, drop punctuation, fold look-alike characters (O/0, I/l/1) so INV-1O42 == INV-1042."""
    n = re.sub(r"[^A-Z0-9]", "", (n or "").upper())
    return n.translate(str.maketrans({"O": "0", "I": "1", "L": "1"}))


def norm_name(n: str) -> str:
    n = re.sub(r"[^a-z0-9 ]", " ", (n or "").lower())
    n = re.sub(r"\b(pvt|private|ltd|limited|llp|co|company|inc)\b", " ", n)
    return re.sub(r"\s+", " ", n).strip()


def parse_date(s: str) -> Optional[date]:
    s = (s or "").strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y", "%d/%m/%y", "%b %d, %Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _chk(name: str, ok: bool, message: str) -> dict:
    return {"name": name, "ok": bool(ok), "message": message}


def validate(f: dict, today: Optional[date] = None) -> list[dict]:
    today = today or date.today()
    out: list[dict] = []
    missing = [k for k in REQUIRED if not f.get(k)]
    out.append(_chk("Required fields present", not missing,
                    "All required fields were found" if not missing else "Missing: " + ", ".join(missing)))

    g = (f.get("gstin") or "").strip().upper()
    if g:
        ok = gstin_valid(g)
        out.append(_chk("GSTIN format and checksum", ok,
                        f"GSTIN {g} is valid" if ok else f"GSTIN {g} is not a valid GSTIN (format or checksum)"))
    else:
        out.append(_chk("GSTIN format and checksum", False, "No GSTIN found on the invoice"))

    sub, total = float(f.get("subtotal") or 0), float(f.get("total") or 0)
    cg, sg, ig = (float(f.get(k) or 0) for k in ("cgst", "sgst", "igst"))
    tax = cg + sg + ig
    if cg or sg:
        ok = abs(cg - sg) <= 0.02 and ig == 0
        out.append(_chk("CGST equals SGST", ok,
                        "CGST and SGST match" if ok else f"CGST is {cg:.2f} but SGST is {sg:.2f}, or IGST is also charged"))
    items = f.get("line_items") or []
    if items:
        s = sum(float(i.get("amount") or 0) for i in items)
        ok = abs(s - sub) <= 1.0 if sub else True
        out.append(_chk("Line items sum to subtotal", ok,
                        "Line items add up" if ok else f"Line items sum to {s:.2f} but subtotal is {sub:.2f}"))
    if sub and total:
        ok = abs(sub + tax - total) <= 1.0
        out.append(_chk("Subtotal plus tax equals total", ok,
                        "Totals add up" if ok else f"Subtotal {sub:.2f} + tax {tax:.2f} = {sub + tax:.2f}, but total is {total:.2f}"))

    d = parse_date(f.get("invoice_date") or "")
    if d:
        ok = today - timedelta(days=730) <= d <= today + timedelta(days=7)
        out.append(_chk("Date sanity", ok,
                        "Invoice date is plausible" if ok else f"Invoice date {d.isoformat()} is far in the future or more than 2 years old"))
    elif f.get("invoice_date"):
        out.append(_chk("Date sanity", False, f"Could not read the date '{f['invoice_date']}'"))
    due = parse_date(f.get("due_date") or "")
    if d and due:
        out.append(_chk("Due date after invoice date", due >= d, "Due date is fine" if due >= d else "Due date is before the invoice date"))

    cur = (f.get("currency") or "INR").upper()
    ok = bool(re.fullmatch(r"[A-Z]{3}", cur)) and total >= 0
    out.append(_chk("Currency and amount format", ok, "Currency and amount look right" if ok else "Bad currency code or negative amount"))
    return out


def failed_reasons(checks: list[dict]) -> list[str]:
    return [c["message"] for c in checks if not c["ok"]]


def number_format_matches_history(number: str, history: list[str]) -> bool:
    """Same 'shape' (letters and digit-groups) as the vendor's earlier invoice numbers."""
    def shape(n: str) -> str:
        return re.sub(r"\d+", "9", re.sub(r"[A-Za-z]+", "A", n or ""))
    if len(history) < 2:
        return True
    return shape(number) in {shape(h) for h in history}
