"""Parse and normalize every downloaded hospital file.

Writes data/processed/<hospital>.csv.gz (every MS-DRG row with its status) and
data/processed/quality.json (what was read, kept and set aside, per hospital).

Usage: python -m pricing.build [hospital_id ...]
"""
import csv
import gzip
import json
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

from pricing.download import RAW, ROOT, SOURCES
from pricing.ingest import FIELDS, read_mrf
from pricing.normalize import normalize

OUT = ROOT / "data" / "processed"
COLUMNS = FIELDS + ["payer_family", "payer_class", "status", "basis", "dollars_per_case"]


def load_drgs():
    with open(ROOT / "data" / "reference" / "drg.csv", newline="") as f:
        return {r["drg"]: r | {"weight": float(r["weight"]), "gmlos": float(r["gmlos"]), "us_stays": int(r["us_stays"])} for r in csv.DictReader(f)}


def build_one(hospital):
    drgs, status, basis = load_drgs(), Counter(), Counter()
    rows, stats = read_mrf(RAW / hospital["file"])
    part = OUT / f"{hospital['id']}.csv.gz.part"
    with gzip.open(part, "wt", newline="", compresslevel=3) as f:
        w = csv.DictWriter(f, COLUMNS, extrasaction="ignore")
        w.writeheader()
        for row in rows:
            r = normalize(row, drgs)
            r["hospital_id"] = hospital["id"]
            status[r["status"]] += 1
            if r["basis"]:
                basis[r["basis"]] += 1
            w.writerow(r)
    part.rename(OUT / f"{hospital['id']}.csv.gz")
    meta = stats.pop("meta", {})
    return hospital["id"], {"last_updated_on": meta.get("last_updated_on"), "version": meta.get("version"),
                            **stats, "drg_rows": sum(status.values()), "status": dict(status), "basis": dict(basis)}


def main(ids):
    OUT.mkdir(parents=True, exist_ok=True)
    todo = [h for h in SOURCES["hospitals"] if (not ids or h["id"] in ids) and (RAW / h["file"]).exists()]
    path = OUT / "quality.json"
    quality = json.loads(path.read_text()) if path.exists() else {}
    with ProcessPoolExecutor(4) as pool:
        for hid, q in pool.map(build_one, todo):
            quality[hid] = q
            print(hid, json.dumps(q), flush=True)
    path.write_text(json.dumps(quality, indent=1, sort_keys=True))


if __name__ == "__main__":
    main(set(sys.argv[1:]))
