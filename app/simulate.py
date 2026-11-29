"""Simulator: drops synthetic invoices (clean, blurry, repeats, typos, tax errors, format changes) into the pipeline.

    python -m app.simulate --count 200            # straight into the database, then waits for workers
    python -m app.simulate --count 300 --folder ./data/inbox   # writes files for the folder watcher instead

Writes truth.json next to the output so benchmarks can compare against ground truth.
"""
import argparse
import json
import os
import random
import sys
import time

from . import synth


def make_batch(n: int, seed: int = 1, dup_rate: float = 0.12, bad_rate: float = 0.08, blur_rate: float = 0.1) -> list[dict]:
    """Return [{name, data, kind, truth}]. kind: clean | blurry | exact | resent | sneaky | tax_error."""
    rng = random.Random(seed)
    out: list[dict] = []
    originals: list[dict] = []
    for i in range(n):
        roll = rng.random()
        if originals and roll < dup_rate:
            base = rng.choice(originals)
            level = rng.choice(["exact", "resent", "sneaky"])
            inv = dict(base["truth"])
            if level == "exact":
                data, name, ext = base["data"], f"copy_{i}.png", "png"
            elif level == "resent":
                inv_blur = rng.choice([0.4, 0.6, 0.8])
                data, name = synth.render_pdf(inv) if rng.random() < 0.5 else synth.render_png(inv, blur=inv_blur), f"forward_{i}.pdf"
                name = name if data[:4] == b"%PDF" else f"photo_{i}.png"
            else:
                inv["invoice_number"] = synth.typo_number(inv["invoice_number"])
                inv["total"] = round(inv["total"] * rng.choice([1.0, 1.004]), 2)
                data, name = synth.render_png(inv), f"typo_{i}.png"
            out.append({"name": name, "data": data, "kind": level, "truth": inv, "dup_of": base["name"]})
            continue
        inv = synth.make_invoice(rng)
        kind = "clean"
        if roll < dup_rate + bad_rate:
            inv["cgst"] = round(inv["cgst"] + 180, 2)  # tax that does not add up (the invoice shows what it shows)
            kind = "tax_error"
        data = synth.render_png(inv)
        if rng.random() < blur_rate:
            data, kind = synth.render_png(inv, blur=rng.choice([0.7, 1.0, 1.3])), "blurry" if kind == "clean" else kind
        item = {"name": f"inv_{i}.png", "data": data, "kind": kind, "truth": inv, "dup_of": None}
        out.append(item)
        originals.append(item)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=200)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--folder", help="write files here (for the folder watcher) instead of ingesting directly")
    a = ap.parse_args()
    batch = make_batch(a.count, a.seed)
    truth = {b["name"]: {"kind": b["kind"], "dup_of": b["dup_of"], "truth": b["truth"]} for b in batch}
    if a.folder:
        os.makedirs(a.folder, exist_ok=True)
        for b in batch:
            with open(os.path.join(a.folder, b["name"]), "wb") as fh:
                fh.write(b["data"])
        with open(os.path.join(a.folder, "truth.json"), "w") as fh:
            json.dump(truth, fh)
        print(f"Wrote {len(batch)} files to {a.folder}")
        return 0
    from . import db as dbm
    from .intake import ingest_one
    dbm.init_engine()
    dbm.init_db()
    t0 = time.time()
    counts: dict = {}
    with dbm.SessionLocal() as db:
        for b in batch:
            r = ingest_one(db, data=b["data"], filename=b["name"], source="simulator", uploaded_by="simulator")
            counts[r["status"]] = counts.get(r["status"], 0) + 1
    print(f"Dropped {len(batch)} invoices in {time.time() - t0:.1f}s: {counts}. Workers will process them; watch the dashboard.")
    from .config import get_settings
    out = os.path.join(os.path.dirname(os.path.abspath(get_settings().storage_dir)), "truth.json")  # a folder the app can write to
    try:
        with open(out, "w") as fh:
            json.dump(truth, fh)
        print(f"Ground truth saved to {out}")
    except OSError as e:  # never fail the run over a side file
        print(f"Could not save truth.json ({e}); the invoices were still queued.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
