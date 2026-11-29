"""Synthetic invoices with known ground truth (clean, blurry, duplicates, typos). Synthetic data only."""
import io
import random
from datetime import date, timedelta

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .validation import make_gstin

VENDORS = [
    ("Sharma Traders", "27", "AABCS1429B", "INV-{n}"),
    ("Gupta Steel Works", "24", "AAACG5521K", "GS/{n}"),
    ("Mehta Logistics", "27", "AAFCM8812D", "ML-{n}"),
    ("Kaveri Packaging", "29", "AABCK3304P", "KP-{n}"),
    ("Iyer Office Supplies", "33", "AAECI7719R", "IOS/{n}"),
    ("Banerjee Chemicals", "19", "AABCB6150M", "BC{n}"),
]
BANKS = ["HDFC ••4471", "ICICI ••9028", "SBI ••1160", "AXIS ••7305"]


def _font(size: int):
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", "/usr/share/fonts/dejavu/DejaVuSansMono.ttf"):
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    return ImageFont.load_default()


def make_invoice(rng: random.Random, vendor_idx=None, today: date = None, rate=0.18) -> dict:
    today = today or date.today()
    name, st, pan, fmt = VENDORS[vendor_idx if vendor_idx is not None else rng.randrange(len(VENDORS))]
    items = []
    for i in range(rng.randint(1, 3)):
        q, r = rng.randint(1, 20), rng.choice([250, 480, 1200, 1999, 3150, 7800])
        items.append({"description": rng.choice(["Packaging rolls", "Steel bars", "Freight charge", "Printer paper", "Solvent drums"]) + f" {i+1}",
                      "qty": q, "rate": float(r), "amount": float(q * r)})
    sub = float(sum(i["amount"] for i in items))
    tax = round(sub * rate / 2, 2)
    d = today - timedelta(days=rng.randint(0, 20))
    return {
        "vendor_name": name, "gstin": make_gstin(st, pan), "invoice_number": fmt.format(n=rng.randint(1000, 9999)),
        "invoice_date": d.isoformat(), "due_date": (d + timedelta(days=30)).isoformat(), "currency": "INR",
        "subtotal": sub, "cgst": tax, "sgst": tax, "igst": 0.0, "total": round(sub + 2 * tax, 2),
        "bank_account": BANKS[VENDORS.index((name, st, pan, fmt)) % len(BANKS)], "po_number": f"PO-{rng.randint(100, 999)}",
        "line_items": items,
    }


def to_text(inv: dict, alt: bool = False) -> str:
    if alt:  # a vendor that changed its layout: new labels the parser has never seen
        L = [inv["vendor_name"].upper(), "~ Statement of supply ~", f"Ref {inv['invoice_number']}", f"Dt. {inv['invoice_date']}", ""]
        for i in inv["line_items"]:
            L.append(f"{i['description']} / qty {i['qty']} / {i['amount']:.2f}")
        L += ["", f"Net {inv['subtotal']:.2f}", f"Taxes {inv['cgst'] + inv['sgst']:.2f}", f"Amt payable {inv['total']:.2f}"]
        return "\n".join(L)
    L = [f"Vendor: {inv['vendor_name']}", "TAX INVOICE", f"GSTIN: {inv['gstin']}", f"Invoice No: {inv['invoice_number']}",
         f"Date: {inv['invoice_date']}", f"Due Date: {inv['due_date']}", f"PO No: {inv['po_number']}", ""]
    for i in inv["line_items"]:
        L.append(f"{i['description']} {i['qty']} x {i['rate']:.2f} = {i['amount']:.2f}")
    L += ["", f"Subtotal: {inv['subtotal']:.2f}", f"CGST: {inv['cgst']:.2f}", f"SGST: {inv['sgst']:.2f}"]
    if inv["igst"]:
        L.append(f"IGST: {inv['igst']:.2f}")
    L += [f"Total: {inv['total']:.2f}", f"Currency: {inv['currency']}", f"Bank A/C: {inv['bank_account'].replace('••', 'XXXX')}"]
    return "\n".join(L)


def render_png(inv: dict, blur: float = 0.0, seed: int = 0, alt: bool = False) -> bytes:
    text = to_text(inv, alt)
    f = _font(22)
    lines = text.split("\n")
    img = Image.new("RGB", (1100, 40 + 34 * len(lines)), "white")
    dr = ImageDraw.Draw(img)
    for i, l in enumerate(lines):
        dr.text((30, 20 + 34 * i), l, fill="black", font=f)
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def render_pdf(inv: dict, alt: bool = False) -> bytes:
    img = Image.open(io.BytesIO(render_png(inv, alt=alt))).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "PDF", resolution=100)
    return buf.getvalue()


def typo_number(n: str) -> str:
    """INV-1042 -> INV-1O42 (the 'sneaky' typo)."""
    for i, c in enumerate(n):
        if c == "0":
            return n[:i] + "O" + n[i + 1:]
    return n[:-1] + ("l" if n[-1] == "1" else n[-1])
