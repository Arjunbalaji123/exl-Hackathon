"""800 generated benchmark cases on filters, exports, number formats, charts, file layouts and rate limits."""
import csv
import gzip
import io
import math
import random
import statistics as st
from collections import defaultdict

import pytest
from fastapi.testclient import TestClient

from pricing import benchmark as bm
from pricing import service
from pricing.ingest import read_mrf
from pricing.market import MARKET
from pricing.normalize import normalize
from tests.test_thousand_cases import DRGS, cases, pct

with gzip.open(MARKET, "rt") as f:
    ROWS = list(csv.DictReader(f))
with open("data/reference/hospitals.csv") as f:
    HOSPITALS = {r["hospital_id"]: r for r in csv.DictReader(f)}


@pytest.fixture(scope="module")
def api():
    from pricing.serve import app
    return TestClient(app)


# ── 200: DRG views narrowed by payer, hospital size and teaching status ──────

def fits(row, f):
    h = HOSPITALS[row["hospital_id"]]
    beds, ratio = float(h["beds"]), float(h["resident_ratio"])
    size = "small" if beds < 200 else "medium" if beds < 400 else "large"
    teaching = "major" if ratio >= .25 else "minor" if ratio > 0 else "none"
    return all({"payer_class": row["payer_class"], "payer": row["payer"], "size": size, "teaching": teaching, "state": h["state"]}[k] == v for k, v in f.items())


FILTERS = [{"payer": "Aetna"}, {"payer": "Cigna"}, {"payer": "UnitedHealthcare"}, {"payer": "Blue Cross MA", "state": "MA"}, {"size": "small"}, {"size": "medium"},
           {"size": "large"}, {"teaching": "major"}, {"teaching": "minor"}, {"teaching": "none"}, {"payer": "Aetna", "size": "medium"}, {"teaching": "major", "size": "large"}]
MATCHES = {}
for n, f in enumerate(FILTERS):
    groups = defaultdict(lambda: defaultdict(list))
    for row in ROWS:
        if fits(row, {"payer_class": "commercial"} | f):
            groups[row["drg"]][row["hospital_id"]].append(float(row["price"]))
    MATCHES[n] = groups


@pytest.mark.parametrize("n, drg", random.Random(41).sample([(n, d) for n in range(len(FILTERS)) for d in sorted(DRGS)], 200))
def test_filtered_view(api, n, drg):
    r = api.get(f"/api/benchmark/drg/{drg}", params=FILTERS[n])
    assert r.status_code == 200
    H = [st.median(v) for v in MATCHES[n][drg].values()] if drg in MATCHES[n] else []
    body = r.json()
    if not H:
        assert body["stats"] is None and body["hospitals"] == []
        return
    want = {"count": len(H), "median": st.median(H), "mean": st.fmean(H), "p25": pct(H, .25), "p75": pct(H, .75), "p90": pct(H, .9)}
    assert {k: body["stats"][k] for k in want} == pytest.approx(want, abs=.011)
    assert all(h["confidence"] is None for h in body["hospitals"]) or len(H) >= 6


# ── 100: a DRG's CSV report equals the page ──────────────────────────────────

@pytest.mark.parametrize("cls, drg, state", random.Random(42).sample(sorted({(r["payer_class"], r["drg"], s) for r in ROWS for s in ("", "MA")}), 100))
def test_drg_export(api, cls, drg, state):
    q = {"payer_class": cls} | ({"state": state} if state else {})
    page = api.get(f"/api/benchmark/drg/{drg}", params=q).json()
    text = api.get("/api/benchmark/export", params=q | {"drg": drg}).text
    rows = [r for r in csv.DictReader(io.StringIO(text)) if r["Hospital"]]
    assert [(r["Hospital"], float(r["Price per case"]), r["Flag confidence"]) for r in rows] == [(h["label"], h["price"], h["confidence"] or "") for h in page["hospitals"]]
    assert "does not prove" in text and not any(h["name"] in text or h["cms_name"] in text for h in HOSPITALS.values())


# ── 150: amounts as people type them ─────────────────────────────────────────

def amount_case(r):
    x = round(r.uniform(2000, 90000), 2)
    y = round(x * 1.3, 2)
    good = [f"{x}", f"{x:,.2f}", f"${x:,.2f}", f"$ {x:,.2f}", f"  {x}  ", f"{x:.4f}", f"{x:e}", f"+{x}"]
    bad = [f"{x} {y}", f"{x:,.0f} {y:,.0f}", f"${x} - ${y}", f"{r.randint(20, 90)}%", f"{r.randint(20, 90)} %", f"-{x}", f"({x:,.2f})", f"{x} per day", f"~{x}", f"{x}/{y}",
           "TBD", "N/A", "varies", "-", "$", "#REF!", "1,2,3"]
    if r.random() < .5:
        return r.choice(good), x
    return r.choice(bad), None


@pytest.mark.parametrize("case", cases(150, 43, amount_case))
def test_amount_formats(case):
    text, value = case
    out = normalize({"drg": "470", "setting": "inpatient", "payer": "Aetna", "plan": "PPO", "methodology": "case rate", "dollar": text}, DRGS)
    if value is None:
        assert out["status"] != "ok" and out["dollars_per_case"] is None
    else:
        assert out["dollars_per_case"] == pytest.approx(value, abs=.011)


# ── 150: statistics and chart bars ───────────────────────────────────────────

@pytest.mark.parametrize("v", cases(150, 44, lambda r: [round(math.exp(r.gauss(10, r.choice([0, .01, .4, 1.5]))), 2) for _ in range(r.choice([1, 2, 3, 7, 19, 20, 21, 60, 300]))]))
def test_statistics_and_histogram(v):
    d = bm.describe(v)
    assert (d["count"], d["min"], d["max"]) == (len(v), min(v), max(v))
    assert [d[k] for k in ("mean", "median", "p25", "p75", "p90", "std")] == pytest.approx(
        [st.fmean(v), st.median(v), pct(v, .25), pct(v, .75), pct(v, .9), st.stdev(v) if len(v) > 1 else 0], abs=1e-6)
    bars = service.histogram(v)
    assert sum(b["count"] for b in bars) == len(v) and 1 <= len(bars) <= 20
    assert bars[0]["from"] <= min(v) and bars[-1]["to"] >= max(v) and all(a["to"] == b["from"] for a, b in zip(bars, bars[1:]))
    for i, b in enumerate(bars):
        assert b["count"] == sum(b["from"] <= x < b["to"] or (i == len(bars) - 1 and x == b["to"]) for x in v)


# ── 100: columns in any order, with extra columns and old Windows text ───────

def layout_case(r):
    columns = ["description", "code|1", "code|1|type", "code|2", "code|2|type", "setting", "payer_name", "plan_name", "standard_charge|negotiated_dollar",
               "standard_charge|methodology", "standard_charge|gross", "billing_class", "internal id", "notes to self"]
    r.shuffle(columns)
    rows = [{"description": r.choice(["Hip", "Café, élan"]), "code|1": "77", "code|1|type": "CDM", "code|2": r.choice(["470", "1", "291"]), "code|2|type": "MS-DRG", "setting": "inpatient",
             "payer_name": r.choice(["Aetna", "Cigna"]), "plan_name": "PPO", "standard_charge|negotiated_dollar": str(r.randint(5000, 90000)), "standard_charge|methodology": "case rate",
             "standard_charge|gross": "99000", "billing_class": "facility", "internal id": str(i), "notes to self": "470"} for i in range(r.randint(1, 8))]
    return columns, rows, r.choice(["utf-8", "utf-8-sig", "cp1252"]), r.choice(["\n", "\r\n"]), r.random() < .4


@pytest.mark.parametrize("case", cases(100, 45, layout_case))
def test_column_layouts(case, tmp_path):
    columns, rows, encoding, newline, capitals = case
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator=newline)
    w.writerows([["hospital_name", "version"], ["T", "3.0.0"], [c.upper().replace("|", " | ") if capitals else c for c in columns]])
    w.writerows([r[c] for c in columns] for r in rows)
    p = tmp_path / "f.csv"
    p.write_bytes(buf.getvalue().encode(encoding))
    got = [normalize(r, DRGS) for r in read_mrf(p)[0]]
    assert [(g["description"], g["drg"], g["payer"], g["dollars_per_case"], g["gross"], g["status"]) for g in got] == \
           [(r["description"], r["code|2"].zfill(3), r["payer_name"], float(r["standard_charge|negotiated_dollar"]), 99000, "ok") for r in rows]


# ── 100: rate limiting ───────────────────────────────────────────────────────

@pytest.mark.parametrize("case", cases(100, 46, lambda r: (r.choice([15, 30, 60]), [(r.choice("AB"), r.choice([0, 0, 0, .5, 2, 10, 70])) for _ in range(r.randint(20, 150))])))
def test_rate_limit(monkeypatch, case):
    """Limits divide 60 evenly, so the expected refill has no rounding ties."""
    from api.middleware import RateLimitMiddleware
    limit, calls = case
    clock, buckets = [1000.0], {}
    monkeypatch.setattr("api.middleware.time.monotonic", lambda: clock[0])
    m, left, seen = RateLimitMiddleware(None, limit, limit), {}, {}
    for ip, wait in calls:
        clock[0] += wait
        left[ip] = min(limit, left.get(ip, limit) + (clock[0] - seen.get(ip, clock[0])) * limit / 60)
        seen[ip] = clock[0]
        allowed = left[ip] >= 1
        left[ip] -= allowed
        assert m._consume(buckets, ip, limit) == allowed
