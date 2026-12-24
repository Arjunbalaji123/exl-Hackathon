"""1,000 different generated cases. Every expected answer is worked out here, separately from the app's code.

Seeds are fixed, so a failure can be reproduced by running the same test id again.
"""
import csv
import dataclasses
import io
import json
import math
import random
import statistics as st
import zipfile
from collections import defaultdict
from decimal import Decimal as D
from itertools import product

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from ledger.blockchain import BlockchainLedger
from ledger.hashing import compute_block_hash
from pricing import benchmark as bm
from pricing.build import load_drgs
from pricing.ingest import read_mrf
from pricing.market import MARKET
from pricing.normalize import normalize
from tests.test_provider_api import FakeDB, _auth, _get_token, client  # noqa: F401
from tests.test_workflows import PEOPLE, WorkflowDB, as_, claim_body, fake_db  # noqa: F401


def cases(n, seed, make):
    """n different cases from one fixed seed."""
    rng, out = random.Random(seed), {}
    while len(out) < n:
        c = make(rng)
        out.setdefault(repr(c), c)
    return [pytest.param(c, id=f"{i:03d}") for i, c in enumerate(out.values())]


def pct(values, p):
    v = sorted(values)
    k = (len(v) - 1) * p
    f = int(k)
    return v[f] + (v[min(f + 1, len(v) - 1)] - v[f]) * (k - f)


# ── 200: turning published rates into dollars per stay ───────────────────────

DRGS = load_drgs()


def rate_case(r):
    kind = r.choice(["case", "per diem", "percent", "formula", "formula with paid median", "placeholder", "outpatient",
                     "professional", "old drg", "no gross", "bad percent"])
    drg, amount, days = r.choice(sorted(DRGS)), round(r.uniform(2000, 250000), 2), None
    row = {"drg": drg.lstrip("0") if r.random() < .3 else drg, "payer": r.choice(["Aetna", "Cigna", "Humana"]), "plan": "PPO",
           "setting": r.choice(["inpatient", "both", "INPATIENT"]), "methodology": "case rate",
           "dollar": r.choice([f"{amount}", f"${amount:,.2f}", f" {amount} "])}
    want = ("ok", amount)
    if kind == "per diem":
        daily = round(r.uniform(500, 9000), 2)
        row |= {"methodology": r.choice(["per diem", "Per Diem"]), "dollar": f"{daily}"}
        want = ("ok", daily * float(DRGS[drg]["gmlos"]))
    elif kind in ("percent", "no gross", "bad percent"):
        p = r.randint(2, 100) if kind != "bad percent" else r.choice([0, 0.4, 101, 250, 900])
        row |= {"dollar": "", "pct": f"{p}", "gross": f"{amount}", "methodology": "percent of total billed charges"}
        want = ("ok", amount * p / 100) if kind == "percent" else ("invalid_percentage", None)
        if kind == "no gross":
            row["gross"], want = "", ("percent_without_gross_charge", None)
    elif kind.startswith("formula"):
        row |= {"dollar": "", "algorithm": f"{r.randint(90, 200)}% of Medicare", "methodology": "other"}
        want = ("algorithm_only", None)
        if "median" in kind:
            row["median"], want = f"{amount}", ("ok", amount)
    elif kind == "placeholder":
        row["dollar"], want = r.choice(["0", "0.01", "1", "99999", "999999.99", "9999999", "99999999.99"]), ("placeholder_rate", None)
    elif kind == "outpatient":
        row["setting"], want = "Outpatient", ("outpatient", None)
    elif kind == "professional":
        row["billing_class"], want = "professional", ("professional_fee", None)
    elif kind == "old drg":
        row["drg"], want = r.choice(["999X", "0", "1500", "2000"]), ("drg_not_in_fy2026", None)
    return row, want


@pytest.mark.parametrize("case", cases(200, 1, rate_case))
def test_rate_conversion(case):
    row, (status, dollars) = case
    out = normalize(row, DRGS)
    assert out["status"] == status
    assert out["dollars_per_case"] == (None if dollars is None else pytest.approx(dollars, abs=.011))


# ── 200: outlier detection ───────────────────────────────────────────────────

def outlier_case(r):
    base = r.uniform(4000, 90000)
    prices = [round(base * math.exp(r.gauss(0, r.choice([.02, .1, .25, .5]))), 2) for _ in range(r.randint(2, 13))]
    prices.append(round(base * r.choice([.1, .3, .5, .7, .9, 1, 1.1, 1.3, 1.6, 2, 3, 8]), 2))
    return prices, r.choice(["case_rate", "stated_dollar", "allowed_median", "percent_x_gross"]), r.choice([1, 2, 5])


def expected_flag(x, peers, basis, payers):
    med = st.median(peers)
    gap = (x - med) / med * 100
    if len(peers) < 5:
        return gap, None
    p, v = [math.log(q) for q in peers], math.log(x)
    q1, q3 = pct(p, .25), pct(p, .75)
    spread, m = max(q3 - q1, .05), st.median(p)
    iqr = v < q1 - 1.5 * spread or v > q3 + 1.5 * spread
    z = abs(v - st.fmean(p)) / max(st.stdev(p), .05) > 3
    mad = .6745 * abs(v - m) / max(st.median([abs(q - m) for q in p]), .05 * .6745) > 3.5
    votes = iqr + z + mad
    if not votes or abs(gap) < 25:
        return gap, None
    cap = 1 if payers < 2 else 2 if basis in ("allowed_median", "percent_x_gross") else 3
    return gap, {1: "low", 2: "medium", 3: "high"}[min(votes, cap)]


@pytest.mark.parametrize("case", cases(200, 2, outlier_case))
def test_outlier_detection(case):
    prices, basis, payers = case
    out = bm.detect(pd.DataFrame([{"hospital_id": f"h{i}", "drg": "470", "price": p, "basis": basis, "payers": payers, "medicare": 15000.0}
                                  for i, p in enumerate(prices)]))
    for i, r in enumerate(out.to_dict("records")):
        gap, level = expected_flag(prices[i], prices[:i] + prices[i + 1:], basis, payers)
        assert r["deviation"] == pytest.approx(gap) and (None if pd.isna(r["confidence"]) else r["confidence"]) == level, (i, prices)


# ── 150: real dashboard views, recomputed from the data file ─────────────────

with __import__("gzip").open(MARKET, "rt") as f:
    ROWS = list(csv.DictReader(f))
with open("data/reference/hospitals.csv") as f:
    STATE = {r["hospital_id"]: r["state"] for r in csv.DictReader(f)}
VIEWS = defaultdict(list)
for row in ROWS:
    for state in ("", "MA"):
        if not state or STATE[row["hospital_id"]] == state:
            VIEWS[(row["payer_class"], row["drg"], state)].append((row["hospital_id"], row["payer"], float(row["price"])))


@pytest.fixture(scope="module")
def api():
    from pricing.serve import app
    return TestClient(app)


@pytest.mark.parametrize("view", random.Random(3).sample(sorted(VIEWS), 150), ids="-".join)
def test_dashboard_view(api, view):
    cls, drg, state = view
    body = api.get(f"/api/benchmark/drg/{drg}", params={"payer_class": cls} | ({"state": state} if state else {})).json()
    by_hospital, by_payer = defaultdict(list), defaultdict(list)
    for h, payer, price in VIEWS[view]:
        by_hospital[h].append(price)
        by_payer[payer].append(price)
    H = sorted(st.median(v) for v in by_hospital.values())
    want = {"count": len(H), "median": st.median(H), "mean": st.fmean(H), "p25": pct(H, .25), "p75": pct(H, .75),
            "p90": pct(H, .9), "min": H[0], "max": H[-1]}
    assert {k: body["stats"][k] for k in want} == pytest.approx(want, abs=.011)
    assert sorted(h["price"] for h in body["hospitals"]) == pytest.approx(H, abs=.011)
    assert {p["payer"]: p["median"] for p in body["payers"]} == pytest.approx({k: st.median(v) for k, v in by_payer.items()}, abs=.011)
    assert sum(b["count"] for b in body["histogram"]) == len(VIEWS[view])


# ── 200: claim fraud scoring through the API ─────────────────────────────────

def claim_case(r):
    items = []
    for i in range(r.randint(1, 5)):
        standard = r.choice([8, 30, 45, 70, 100, 150, 250, 800, 1200, 8000])
        factor = r.choice(["0.5", "1", "1.1", "1.29", "1.3", "1.31", "1.6", "4"])  # 1.3 is exactly on the limit
        items.append((standard, str(D(standard) * D(factor)), r.randint(1, 4), r.choice(["1"] * 8 + ["1.004", "1.5"])))
    return items, r.choice(["1", "1", "1", "1.005", "1.2", "0.5", "10"])


@pytest.mark.parametrize("case", cases(200, 4, claim_case))
def test_claim_scoring(client, fake_db, case):
    items, total_factor = case
    off = lambda stated, real: abs(stated - real) > max(D(1), real / 100)
    fake_db._pricing = [{"bill_item_name": f"item{i}", "standard_price": float(s)} for i, (s, *_) in enumerate(items)]
    lines = [(D(u) * q * D(f)).quantize(D("0.01")) for _, u, q, f in items]
    total = (sum(lines) * D(total_factor)).quantize(D("0.01"))
    flags = [D(u) > D(s) * D("1.3") for s, u, *_ in items]
    mismatch = off(total, sum(lines)) or any(off(t, D(u) * q) for t, (_, u, q, _) in zip(lines, items))
    score = min(D("0.05") + D("0.25") * sum(flags) + (D("0.30") if mismatch else 0), D(1))
    level = "low" if score < D("0.35") else "medium" if score < D("0.7") else "high" if score < D("0.9") else "critical"
    r = client.post("/api/provider/records", headers=_auth(_get_token(client)), json={
        "patient_id": "PATIENT-1", "hospital_id": "HOSPITAL-test01", "total_amount": float(total), "bill_items": [
            {"bill_category": "X", "bill_item_name": f"item{i}", "quantity": q, "unit_price": float(u), "total_price": float(t)}
            for i, ((_, u, q, _), t) in enumerate(zip(items, lines))]})
    assert r.status_code == 202, r.text
    body = r.json()
    assert (body["fraud_score"], body["fraud_risk_level"]) == (float(score), level)
    saved = fake_db._claims[body["claim_id"]]
    assert [not i["is_validated"] for i in saved["items"]] == flags
    assert ("Billing mismatch" in saved["ai_verification_result"]) == mismatch


# ── 100: blockchain tampering ────────────────────────────────────────────────

def chain_case(r):
    size = r.randint(3, 15)
    how = r.choice(["none", "bill_hash", "previous_hash", "current_hash", "index", "delete", "swap", "rehash"])
    return size, how, r.randrange(size - 1), r.randrange(10**6)  # never the last block: see test_ledger


@pytest.mark.parametrize("case", cases(100, 5, chain_case))
def test_ledger(case):
    """A block rewritten with a freshly computed hash ("rehash") is caught by the block after it."""
    size, how, at, salt = case
    db = FakeDB()
    ledger = BlockchainLedger(db)
    for n in range(size):
        ledger.add_record({"claim": f"{salt}-{n}", "amount": n * 1.5})
    blocks, b = db._blocks, db._blocks[at]
    if how in ("bill_hash", "previous_hash", "current_hash"):
        blocks[at] = dataclasses.replace(b, **{how: f"{salt:064x}"})
    elif how == "index":
        blocks[at] = dataclasses.replace(b, index=b.index + size)
    elif how == "delete":
        del blocks[at]
    elif how == "swap":
        blocks[at], blocks[at + 1] = blocks[at + 1], blocks[at]
    elif how == "rehash":
        fake = f"{salt:064x}"
        blocks[at] = dataclasses.replace(b, bill_hash=fake, current_hash=compute_block_hash(b.index, b.timestamp, fake, b.previous_hash))
    assert ledger.detect_tampering().tampered == (how != "none")


# ── 50: who can do what to whose claim ───────────────────────────────────────

ACCESS = list(product(PEOPLE, ("read", "evidence", "submit"), ("PATIENT-1", "PATIENT-2"), ("HOSPITAL-test01", "HOSPITAL-2")))


@pytest.mark.parametrize("uid, action, patient, hospital", random.Random(6).sample(ACCESS, 50))
def test_claim_access(client, fake_db, uid, action, patient, hospital):
    role, involved = PEOPLE[uid], uid in (patient, hospital)
    body = claim_body(patient=patient, hospital=hospital)
    if action == "submit":
        code = client.post("/api/claims/submit", json=body, headers=as_(uid)).status_code
        assert code == (201 if involved else 403)
        return
    cid = client.post("/api/claims/submit", json=body, headers=as_(patient)).json()["claim_id"]
    if action == "read":
        code, ok = client.get(f"/api/claims/{cid}", headers=as_(uid)).status_code, involved or role in ("insurer", "admin")
    else:
        code = client.post(f"/api/claims/{cid}/evidence", json={"item_id": 1, "evidence": "receipt"}, headers=as_(uid)).status_code
        ok = uid == patient or role == "admin"
    assert code == (200 if ok else 403)


# ── 100: the same prices written in different file formats ───────────────────

def file_case(r):
    payers = r.sample([("Aetna", "PPO"), ("Aetna", "HMO"), ("Cigna, Inc.", "All \"Open\""), ("Blue Cross", "Élan"), ("UHC", "Choice")], r.randint(1, 5))
    rows = [(f"Item {i}, part\n{i}" if r.random() < .2 else f"Item {i}", r.choice(["470", "291", "001", "871"]),
             r.choice(["MS-DRG"] * 4 + ["CPT", "APR-DRG"]), [r.choice(["", str(round(r.uniform(500, 90000), 2))]) for _ in payers])
            for i in range(r.randint(1, 12))]
    return r.choice(["tall", "wide", "json"]), r.random() < .3, r.random() < .3, payers, rows


@pytest.mark.parametrize("case", cases(100, 7, file_case))
def test_file_reading(case, tmp_path):
    layout, bom, zipped, payers, rows = case
    want = sorted((code, *payer, price) for _, code, kind, prices in rows if kind == "MS-DRG" for payer, price in zip(payers, prices) if price)
    buf = io.StringIO()
    w = csv.writer(buf)
    if layout == "json":
        json.dump({"hospital_name": "T", "standard_charge_information": [
            {"description": d, "code_information": [{"code": "9", "type": "CDM"}, {"code": c, "type": k}], "standard_charges": [
                {"setting": "inpatient", "payers_information": [{"payer_name": a, "plan_name": b, "standard_charge_dollar": float(p)}
                                                                for (a, b), p in zip(payers, ps) if p]}]} for d, c, k, ps in rows]}, buf)
    else:
        w.writerows([["hospital_name", "version"], ["T", "3.0.0"]])
        head = ["description", "code|1", "code|1|type", "setting"]
        if layout == "tall":
            w.writerow(head + ["payer_name", "plan_name", "standard_charge|negotiated_dollar"])
            w.writerows([d, c, k, "inpatient", *payer, p] for d, c, k, ps in rows for payer, p in zip(payers, ps) if p)
        else:
            w.writerow(head + [f"standard_charge|{a}|{b}|negotiated_dollar" for a, b in payers])
            w.writerows([d, c, k, "inpatient", *ps] for d, c, k, ps in rows)
    data, name = buf.getvalue().encode("utf-8-sig" if bom else "utf-8"), "f.json" if layout == "json" else "f.csv"
    path = tmp_path / ("f.zip" if zipped else name)
    if zipped:
        with zipfile.ZipFile(path, "w") as z:
            z.writestr(name, data)
    else:
        path.write_bytes(data)
    got = sorted((r["drg"], r["payer"], r["plan"], str(float(r["dollar"]))) for r in read_mrf(path)[0] if r.get("dollar"))
    assert got == [(c, a, b, str(float(p))) for c, a, b, p in want]
