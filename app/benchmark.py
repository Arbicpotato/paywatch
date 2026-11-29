"""Benchmark on synthetic invoices with known ground truth. Needs no database.

    python -m app.benchmark --count 100

Reports: field-level extraction accuracy, duplicate detection precision and recall per level,
and throughput. Writes benchmark_report.json."""
import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor

from . import extraction, validation
from .validation import norm_number
from .dedupe import field_hash, find_duplicate
from .simulate import make_batch

FIELDS = ("vendor_name", "invoice_number", "invoice_date", "total", "gstin")


def _ct(b: bytes) -> str:
    return "application/pdf" if b[:4] == b"%PDF" else "image/png"


def run(count: int, seed: int, workers: int) -> dict:
    batch = make_batch(count, seed)
    t0 = time.time()

    def work(b):
        try:
            return extraction.extract_invoice(b["data"], b["name"], _ct(b["data"]))
        except extraction.ExtractionError:
            return None

    with ThreadPoolExecutor(workers) as ex:
        results = list(ex.map(work, batch))
    secs = time.time() - t0

    ok = {f: 0 for f in FIELDS}
    n_read = 0
    norm_ok = 0
    for b, r in zip(batch, results):
        if r is None:
            continue
        n_read += 1
        for f in FIELDS:
            got, want = r.fields.get(f), b["truth"][f]
            ok[f] += (abs(float(got) - float(want)) < 0.01) if f == "total" else (str(got) == str(want))
        norm_ok += norm_number(str(r.fields.get("invoice_number"))) == norm_number(b["truth"]["invoice_number"])

    # Duplicate detection: process in arrival order, compare with everything earlier (same as the pipeline does).
    seen, tp, fp, fn, per = [], 0, 0, 0, {}
    for i, (b, r) in enumerate(zip(batch, results)):
        if r is None:
            continue
        row = dict(r.fields, id=i, file_sha256=__import__("hashlib").sha256(b["data"]).hexdigest())
        row["field_hash"] = field_hash(row)
        d = find_duplicate(row, seen)
        is_dup_truth = b["dup_of"] is not None
        if d.is_dup and is_dup_truth:
            tp += 1
            per.setdefault(b["kind"], [0, 0])[0] += 1
        elif d.is_dup:
            fp += 1
        elif is_dup_truth:
            fn += 1
        if is_dup_truth:
            per.setdefault(b["kind"], [0, 0])[1] += 1
        seen.append(row)
    checks_flagged = sum(1 for b, r in zip(batch, results) if r and validation.failed_reasons(validation.validate(dict(r.fields, line_items=r.line_items))))
    return {
        "invoices": count, "read": n_read, "seconds": round(secs, 1), "per_minute": round(count / secs * 60, 1),
        "field_accuracy": {f: round(ok[f] / max(n_read, 1), 3) for f in FIELDS},
        "invoice_number_accuracy_ignoring_O_vs_0": round(norm_ok / max(n_read, 1), 3),
        "duplicates": {"truth": sum(1 for b in batch if b["dup_of"]), "precision": round(tp / max(tp + fp, 1), 3),
                       "recall": round(tp / max(tp + fn, 1), 3), "false_positives": fp, "missed": fn,
                       "recall_by_kind": {k: round(v[0] / max(v[1], 1), 3) for k, v in per.items()}},
        "validation_flagged": checks_flagged,
        "manual_baseline_minutes": round(count * 4, 0), "automated_minutes": round(secs / 60, 1),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=100)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    rep = run(a.count, a.seed, a.workers)
    print(json.dumps(rep, indent=2))
    with open("benchmark_report.json", "w") as fh:
        json.dump(rep, fh, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
