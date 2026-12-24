"""Stream hospital MRFs (tall CSV, wide CSV, JSON; plain or zipped) into MS-DRG rows.

Files are read row by row, so memory use does not grow with file size. Values
are kept as published: cleaning and conversion happen in normalize.py. Rows
priced on another DRG system (APR-DRG etc.) are counted, never relabelled.
"""
import codecs
import csv
import io
import re
import zipfile
from collections import Counter
from contextlib import contextmanager

import ijson

csv.field_size_limit(10**8)

FIELDS = ["hospital_id", "source_row", "drg", "description", "setting", "billing_class", "modifiers",
          "gross", "cash", "payer", "plan", "dollar", "pct", "algorithm", "methodology",
          "median", "p10", "p90", "count", "notes"]

# normalized MRF column -> our field; the same names serve tall, wide and generic columns
ITEM = {"description": "description", "setting": "setting", "billing_class": "billing_class",
        "modifiers": "modifiers", "standard_charge|gross": "gross", "standard_charge|discounted_cash": "cash"}
PAYER = {"standard_charge|negotiated_dollar": "dollar", "standard_charge|negotiated_percentage": "pct",
         "standard_charge|negotiated_algorithm": "algorithm", "standard_charge|methodology": "methodology",
         "median_amount": "median", "10th_percentile": "p10", "90th_percentile": "p90", "count": "count",
         "additional_payer_notes": "notes"}
JSON_PAYER = {"payer_name": "payer", "plan_name": "plan", "standard_charge_dollar": "dollar",
              "standard_charge_percentage": "pct", "standard_charge_algorithm": "algorithm",
              "methodology": "methodology", "median_amount": "median", "10th_percentile": "p10",
              "90th_percentile": "p90", "count": "count", "additional_payer_notes": "notes"}
RATE_FIELDS = ("dollar", "pct", "algorithm", "median")


@contextmanager
def open_mrf(path):
    """Yield a binary stream positioned after any BOM, reading inside a zip without extracting."""
    archive = zipfile.ZipFile(path) if zipfile.is_zipfile(path) else None
    if archive:
        members = [i for i in archive.infolist() if re.search(r"\.(csv|json)$", i.filename, re.I)
                   and not i.filename.startswith("__MACOSX")]
        if len(members) != 1:
            raise ValueError(f"{path}: expected one CSV/JSON in the zip, found {len(members)}")
        raw = archive.open(members[0])
    else:
        raw = open(path, "rb")
    stream = io.BufferedReader(raw, 1 << 20)
    try:
        if stream.peek(3)[:3] == b"\xef\xbb\xbf":
            stream.read(3)
        yield stream
    finally:
        stream.close()
        if archive:
            archive.close()


def detect_encoding(path):
    """UTF-8 unless the file contains bytes that are not valid UTF-8 (then Windows-1252)."""
    decoder = codecs.getincrementaldecoder("utf-8")()
    with open_mrf(path) as f:
        try:
            while chunk := f.read(1 << 22):
                decoder.decode(chunk)
            decoder.decode(b"", final=True)
        except UnicodeDecodeError:
            return "cp1252"
    return "utf-8"


def clean_header(h):
    return "|".join(" ".join(p.split()) for p in h.split("|"))


def pick_drg(codes, stats):
    """Return the MS-DRG code among (code, type) pairs; count other DRG systems."""
    types = {t.strip().upper(): c.strip() for c, t in codes if t}
    if "MS-DRG" in types:
        return types["MS-DRG"]
    for t in types:
        if "DRG" in t:
            stats[f"skipped_type:{t}"] += 1
    return None


def plan_columns(header):
    """Work out where each field lives. Returns (codes, item, tall payer cols, wide groups)."""
    names = [clean_header(h) for h in header]
    low = [n.lower() for n in names]
    index = {n: i for i, n in reversed(list(enumerate(low)))}
    codes = [(i, index[f"{n}|type"]) for i, n in enumerate(low)
             if re.fullmatch(r"code\|\d+", n) and f"{n}|type" in index]
    item = {f: index[n] for n, f in ITEM.items() if n in index}
    if "payer_name" in index:
        tall = {f: index[n] for n, f in PAYER.items() if n in index}
        tall |= {"payer": index["payer_name"], "plan": index["plan_name"]}
        if "notes" not in tall and "additional_generic_notes" in index:
            tall["notes"] = index["additional_generic_notes"]
        return codes, item, tall, None
    groups = {}
    for i, n in enumerate(names):
        parts = n.split("|")
        if len(parts) == 4 and parts[0].lower() == "standard_charge":
            key, payer, plan = f"standard_charge|{parts[3].lower()}", parts[1], parts[2]
        elif len(parts) == 3:
            key, payer, plan = parts[0].lower(), parts[1], parts[2]
        else:
            continue
        if key in PAYER:
            groups.setdefault((payer, plan), {})[PAYER[key]] = i
    return codes, item, None, groups


def read_csv(path, stats):
    with open_mrf(path) as f:
        reader = csv.reader(io.TextIOWrapper(f, detect_encoding(path), errors="replace", newline=""))
        header, values = next(reader), next(reader)
        stats["meta"] = {clean_header(k).lower()[:40]: v.strip() for k, v in zip(header, values)}
        codes, item, tall, groups = plan_columns(next(reader))
        stats["layout"] = "csv-tall" if tall else "csv-wide"
        if not codes or not (tall or groups):
            raise ValueError(f"{path}: unrecognised CSV layout")
        width = max([j for p in codes for j in p] + list(item.values())
                    + (list(tall.values()) if tall else [j for g in groups.values() for j in g.values()])) + 1
        for n, row in enumerate(reader, start=4):
            stats["rows_read"] += 1
            if len(row) < width:
                row += [""] * (width - len(row))
            drg = pick_drg([(row[a], row[b]) for a, b in codes], stats)
            if drg is None:
                continue
            base = {"source_row": n, "drg": drg, **{f: row[i].strip() for f, i in item.items()}}
            if tall:
                yield base | {f: row[i].strip() for f, i in tall.items()}
                continue
            emitted = False
            for (payer, plan), cols in groups.items():
                rec = {f: row[i].strip() for f, i in cols.items()}
                if any(rec.get(k) for k in RATE_FIELDS):
                    emitted = True
                    yield base | rec | {"payer": payer, "plan": plan}
            if not emitted:
                yield base


def read_json(path, stats):
    stats["layout"] = "json"
    with open_mrf(path) as f:
        meta = {}
        for prefix, event, value in ijson.parse(f):
            if prefix in ("hospital_name", "last_updated_on", "version") and event == "string":
                meta[prefix] = value
            if len(meta) == 3 or prefix == "standard_charge_information":
                break
        stats["meta"] = meta
    text = lambda v: "" if v is None else str(v).strip()
    with open_mrf(path) as f:
        for n, it in enumerate(ijson.items(f, "standard_charge_information.item"), start=1):
            stats["rows_read"] += 1
            drg = pick_drg([(text(c.get("code")), text(c.get("type"))) for c in it.get("code_information") or []], stats)
            if drg is None:
                continue
            for sc in it.get("standard_charges") or []:
                base = {"source_row": n, "drg": drg, "description": text(it.get("description")),
                        "setting": text(sc.get("setting")), "billing_class": text(sc.get("billing_class")),
                        "modifiers": ",".join(map(text, sc.get("modifier_code") or [])),
                        "gross": text(sc.get("gross_charge")), "cash": text(sc.get("discounted_cash"))}
                payers = sc.get("payers_information") or []
                for p in payers:
                    yield base | {f: text(p.get(k)) for k, f in JSON_PAYER.items()}
                if not payers:
                    yield base


def read_mrf(path):
    """Return (row iterator, stats). Stats are complete once the iterator is exhausted."""
    with open_mrf(path) as f:
        is_json = f.peek(64).lstrip()[:1] == b"{"
    stats = Counter()
    return (read_json if is_json else read_csv)(path, stats), stats
