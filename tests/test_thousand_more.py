"""A second 1,000 generated cases, on areas test_thousand_cases.py does not cover.

Every expected answer is worked out here from the product's rules. Seeds are fixed so failures can be reproduced.
"""
import base64
import copy
import hashlib
import hmac
import json
import math
import random
import statistics as st
import string
from collections import defaultdict
from itertools import product

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from ledger.bill_hasher import BillHasher
from pricing import benchmark as bm
from pricing import market
from pricing.build import load_drgs
from pricing.normalize import payer_class, payer_family
from tests.test_provider_api import _auth, client  # noqa: F401
from tests.test_thousand_cases import cases, expected_flag
from tests.test_workflows import PEOPLE, as_, claim_body, fake_db  # noqa: F401

DRGS = load_drgs()
WEIGHT = {d: float(r["weight"]) for d, r in DRGS.items()}

# ── 150: payer names as hospitals really type them ───────────────────────────

NAMES = {
    "Aetna": ["Aetna", "Aetna Inc", "Aetna Health"], "Cigna": ["Cigna", "Cigna Healthcare"], "Humana": ["Humana", "Humana Inc."],
    "UnitedHealthcare": ["UnitedHealthcare", "United Healthcare", "United Health Care", "UHC"], "Anthem": ["Anthem", "Anthem Blue Cross"],
    "Blue Cross MA": ["BCBS of MA", "BCBSMA", "Blue Cross Blue Shield of Massachusetts", "Blue Cross & Blue Shield of MA"],
    "Blue Cross (other)": ["Blue Cross Blue Shield of Rhode Island", "BCBS Vermont"], "Tufts": ["Tufts Health Plan"],
    "Harvard Pilgrim": ["Harvard Pilgrim Health Care", "HPHC"], "Health New England": ["Health New England", "HNE"],
    "WellSense": ["WellSense", "Well Sense Health Plan"], "Wellcare": ["WellCare", "Well Care"], "ConnectiCare": ["ConnectiCare"],
    "Fallon": ["Fallon Health"], "Mass General Brigham HP": ["Mass General Brigham Health Plan", "AllWays Health Partners"],
    "MultiPlan": ["MultiPlan", "PHCS"], "Teamsters United Local 25": ["Teamsters United Local 25"], "Carpenters Benefit Fund": ["Carpenters Benefit Fund"]}
PLANS = {"commercial": ["PPO", "HMO", "Open Access", "Choice Plus", "All Commercial Plans"], "medicaid": ["Medicaid", "MassHealth ACO", "Community Plan"],
         "medicare_advantage": ["Medicare Advantage HMO", "Medicare PPO", "MAPD", "Senior Plan"], "other": ["Workers Comp", "Workers' Compensation", "Behavioral Health", "Auto Liability"]}


def payer_case(r):
    family = r.choice(sorted(NAMES))
    cls = r.choice(sorted(PLANS))
    name, plan = r.choice(NAMES[family]), r.choice(PLANS[cls])
    known = family not in ("Teamsters United Local 25", "Carpenters Benefit Fund")
    style = r.choice(["as is", "upper", "lower", "spaces", "code", "hyphen"] if known else ["as is", "upper", "lower", "spaces", "code"])
    name = {"upper": name.upper(), "lower": name.lower(), "spaces": f"  {name.replace(' ', '  ')} ", "code": f"{name} [{r.randint(100, 99999)}]",
            "hyphen": name.replace(" ", "-")}.get(style, name)
    return name, r.choice([plan, plan.upper(), plan.lower()]), family, cls


@pytest.mark.parametrize("case", cases(150, 11, payer_case))
def test_payer_names(case):
    name, plan, family, cls = case
    assert (payer_family(name, plan), payer_class(name, plan)) == (family, cls)


# ── 150: many plans become one price per payer ───────────────────────────────

def plan_case(r):
    rows = []
    for _ in range(r.randint(1, 25)):
        drg = r.choice(["470", "291", "001"])
        rows.append((drg, r.choice(["commercial", "medicaid"]), r.choice(["Aetna", "Cigna"]), r.choice(["case_rate", "stated_dollar", "allowed_median"]),
                     round(10000 * WEIGHT[drg] * r.choice([.01, .1, .5, 1, 2, 5, 20, 40, 500]) * r.uniform(.9, 1.1), 2)))
    return rows


@pytest.mark.parametrize("rows", cases(150, 12, plan_case))
def test_plans_to_payer_price(rows):
    medicare = {d: 10000 * w for d, w in WEIGHT.items()}
    groups, dropped = defaultdict(list), 0
    for drg, cls, payer, basis, dollars in rows:
        if .2 <= dollars / medicare[drg] <= 25:
            groups[(drg, cls, payer)].append((basis != "allowed_median", dollars))
        else:
            dropped += 1
    want = {}
    for k, v in groups.items():
        published = any(p for p, _ in v)
        used = [x for p, x in v if p == published]
        want[k] = (st.median(used), len(used))
    frame = pd.DataFrame(rows, columns=["drg", "payer_class", "payer_family", "basis", "dollars_per_case"]).assign(hospital_id="h")
    out, implausible = market.summarise(frame, pd.Series(medicare))
    got = {(r.drg, r.payer_class, r.payer): (r.price, r.plans) for r in out.itertuples()}
    assert implausible == dropped and got.keys() == want.keys()
    assert all(got[k] == pytest.approx(want[k]) for k in want)


# ── 100: a hospital that is dear on everything versus a one-off spike ────────

def market_case(r):
    factors = [r.choice([1, 1, 1, 1.15, .9, 1.6, 2.5, .4]) for _ in range(r.randint(6, 8))]
    noise = r.choice([.03, .08, .15])
    drgs = r.sample(sorted(DRGS), r.randint(20, 26))
    prices = {(h, d): round(12000 * WEIGHT[d] * f * math.exp(r.gauss(0, noise)), 2) for h, f in enumerate(factors) for d in drgs}
    for key in r.sample(sorted(prices), 4):
        prices[key] = round(prices[key] * r.choice([.2, .4, 2.5, 5]), 2)
    return prices


@pytest.mark.parametrize("prices", cases(100, 13, market_case))
def test_hospital_wide_patterns(prices):
    out = bm.detect(pd.DataFrame([{"hospital_id": h, "drg": d, "price": p, "basis": "case_rate", "payers": 3, "medicare": 12000 * WEIGHT[d]}
                                  for (h, d), p in prices.items()]))
    peers = {(h, d): [p for (h2, d2), p in prices.items() if d2 == d and h2 != h] for h, d in prices}
    typical = {h: st.median([math.log(prices[k] / st.median(peers[k])) for k in prices if k[0] == h]) for h in {k[0] for k in prices}}
    for r in out.to_dict("records"):
        key = (r["hospital_id"], r["drg"])
        gap, level = expected_flag(prices[key], peers[key], "case_rate", 3)
        if level == "medium" and r["tests"]["mad"] and r["tests"]["isolation_forest"]:
            level = "high"  # the documented tie-breaker
        left = (prices[key] / math.exp(typical[key[0]]) / st.median(peers[key]) - 1) * 100
        wide = level is not None and (abs(left) < 25 or left * gap < 0)
        assert (r["scope"] == "hospital_wide") == wide, key
        assert (None if pd.isna(r["confidence"]) else r["confidence"]) == (None if wide else level), key


# ── 100: severe version priced below the milder one ──────────────────────────

CHAINS = [("193", "194", "195"), ("190", "191", "192"), ("329", "330", "331"), ("682", "683", "684"), ("689", "690"), ("025", "026", "027"),
          ("020", "021", "022"), ("011", "012", "013")]


def severity_case(r):
    return [(h, payer, d, round(WEIGHT[d] * 12000 * r.choice([.3, .8, 1, 1, 1.2, 3]), 2), r.choice(["case_rate"] * 4 + ["allowed_median", "percent_x_gross"]))
            for chain in r.sample(CHAINS, 3) for h in ("A", "B") for payer in ("Aetna", "Cigna") for d in chain if r.random() < .85]


@pytest.mark.parametrize("rows", cases(100, 14, severity_case))
def test_severity_check(rows):
    price = {(h, p, d): x for h, p, d, x, basis in rows if basis == "case_rate"}
    want = {(h, p, hi, lo) for chain in CHAINS for hi, lo in zip(chain, chain[1:]) for h in "AB" for p in ("Aetna", "Cigna")
            if (h, p, hi) in price and (h, p, lo) in price and price[h, p, hi] < .95 * price[h, p, lo] and WEIGHT[hi] > WEIGHT[lo]}
    table = pd.DataFrame(DRGS.values()).set_index("drg")
    found = bm.severity_inversions(pd.DataFrame(rows, columns=["hospital_id", "payer", "drg", "price", "basis"]), table)
    assert {(r["hospital_id"], r["payer"], r["severe_drg"], r["milder_drg"]) for r in found} == want and len(found) == len(want)
    assert [r["gap"] for r in found] == sorted((r["gap"] for r in found), reverse=True)


# ── 50: filters on the unusual-prices list ───────────────────────────────────

@pytest.fixture(scope="module")
def api():
    from pricing.serve import app
    return TestClient(app)


QUERIES = list(product(["commercial", "medicare_advantage", "medicaid"], ["", "MA"], ["", "high", "medium", "low"], ["", "high", "low"], [1, 7, 50, 500]))


@pytest.mark.parametrize("cls, state, confidence, direction, limit", random.Random(15).sample(QUERIES, 50))
def test_unusual_price_filters(api, cls, state, confidence, direction, limit):
    base = {"payer_class": cls} | ({"state": state} if state else {})
    everything = api.get("/api/benchmark/anomalies", params=base | {"limit": 500}).json()
    want = [i for i in everything["items"] if confidence in ("", i["confidence"]) and
            (not direction or (i["price"] > i["peer_median"]) == (direction == "high"))]
    q = base | {"limit": limit} | ({"confidence": confidence} if confidence else {}) | ({"direction": direction} if direction else {})
    got = api.get("/api/benchmark/anomalies", params=q).json()
    ids = lambda items: [(i["label"], i["drg"]) for i in items]
    assert got["total"] == len(want) and sorted(ids(got["items"])) == sorted(ids(want[:limit]))
    rank = [("high", "medium", "low").index(i["confidence"]) for i in got["items"]]
    assert rank == sorted(rank) and all(abs(i["deviation"]) >= 25 for i in got["items"])


# ── 100: bill fingerprints and duplicates, through the ledger API ────────────

def bill_case(r, depth=0):
    value = lambda: r.choice([r.randint(-5, 10**6), round(r.uniform(0, 1e5), 2), r.choice(["MRI", "Żółć", "", "a\"b", "药"]), True, None] +
                             ([bill_case(r, depth + 1), [bill_case(r, depth + 1), r.randint(0, 9)]] if depth < 2 else []))
    return {f"{r.choice(string.ascii_letters)}{i}": value() for i in range(r.randint(1, 6))}


def shuffled(x, r):
    if isinstance(x, dict):
        return {k: shuffled(x[k], r) for k in r.sample(list(x), len(x))}
    return [shuffled(v, r) for v in x] if isinstance(x, list) else x


@pytest.mark.parametrize("bill", cases(100, 16, bill_case))
def test_bill_fingerprints(client, bill):
    r = random.Random(repr(bill))
    first = client.post("/ledger/add", json={"bill": bill})
    assert first.status_code == 201, first.text
    digest = first.json()["hash"]
    assert digest == BillHasher.quick_hash(shuffled(bill, r))
    assert client.post("/ledger/add", json={"bill": shuffled(bill, r)}).status_code == 409
    changed = copy.deepcopy(bill)
    key = r.choice(sorted(changed))
    changed[key] = "changed" if changed[key] != "changed" else "x"
    second = client.post("/ledger/add", json={"bill": changed})
    assert second.status_code == 201 and second.json()["hash"] != digest
    v = client.get(f"/ledger/verify/{digest}").json()
    assert v["verified"] is True and v["tampered"] is False
    assert client.get(f"/ledger/verify/{hashlib.sha256(digest.encode()).hexdigest()}").json()["verified"] is False


# ── 100: sign-up rules ───────────────────────────────────────────────────────

GOOD_EMAIL = ["jo@site.com", "first.last@site.org", "a+b@sub.site.co.uk", "Jo_Lee@Site.COM", "x-1@my-site.io"]
BAD_EMAIL = ["", "nosign.com", "a@@site.com", "a b@site.com", "@site.com", "a@site", "a@.com", "a@site..com", "a@site.com.", "a@site.com\n", "a@site.com,b@site.com"]
GOOD_PASS = ["Passw0rd", "ABCDEFG1", "Long pass 9 phrase", "Ünïcode1X", "A1" * 64]
BAD_PASS = ["", "Pass1", "alllower1", "NoDigitsHere", "A1" * 65]


def signup_case(r):
    ok = r.random() < .5
    email, pw = r.choice(GOOD_EMAIL if ok or r.random() < .4 else BAD_EMAIL), r.choice(GOOD_PASS if ok or r.random() < .4 else BAD_PASS)
    return email, pw, r.choice(["patient", "hospital", "patient", "hospital", "admin", "insurer", "root", ""]), r.choice(["Jo Lee", "Ng", "李 明", "Mary-Ann O'Neil", "J", " J ", ""] if not ok else ["Jo Lee", "Ng", "李 明"])


@pytest.mark.parametrize("case", cases(100, 17, signup_case))
def test_signup_rules(client, case):
    email, password, role, name = case
    r = client.post("/api/auth/register", json={"email": email, "password": password, "user_type": role, "full_name": name})
    valid = email in GOOD_EMAIL and password in GOOD_PASS and len(name.strip()) >= 2 and role in ("patient", "hospital", "admin", "insurer")
    assert r.status_code == (422 if not valid else 403 if role in ("admin", "insurer") else 201), r.text
    login = client.post("/api/auth/login", json={"email": email.swapcase(), "password": password})
    if r.status_code == 201:
        assert r.json()["is_verified"] is (role == "patient") and login.json()["user_id"] == r.json()["user_id"]
        assert client.post("/api/auth/login", json={"email": email, "password": password.swapcase()}).status_code == 401
    else:
        assert login.status_code in (401, 422)


# ── 100: random sequences of claim actions against a simple model ────────────

STEPS = ["approve", "reject", "reject as fraud", "evidence", "blank evidence", "evidence for missing item", "approve missing claim",
         "approve as patient", "reject as hospital", "evidence by stranger"]


@pytest.mark.parametrize("steps", cases(100, 18, lambda r: [(r.choice(STEPS), r.randrange(2)) for _ in range(r.randint(3, 9))]))
def test_claim_sequences(client, fake_db, steps):
    ids = [client.post("/api/claims/submit", json=claim_body(), headers=as_("PATIENT-1")).json()["claim_id"] for _ in range(2)]
    state, disputed = ["pending", "pending"], [False, False]
    for step, n in steps:
        cid, uid, expected, becomes = ids[n], "INSURER-1", 200 if state[n] == "pending" else 400, None
        if "evidence" in step:
            uid = "PATIENT-2" if "stranger" in step else "PATIENT-1"
            path, body = f"/api/claims/{cid}/evidence", {"item_id": 9 if "missing" in step else 1, "evidence": " \n" if "blank" in step else "receipt"}
            expected = 422 if "blank" in step else 403 if "stranger" in step else 400 if "missing" in step else expected
            disputed[n] |= expected == 200
        else:
            verb = step.split()[0]
            path, body = f"/api/claims/{verb}", {"claim_id": "CLAIM-none" if "missing" in step else cid}
            if verb == "reject":
                body["rejection_reason"] = "Suspected FRAUD" if "fraud" in step else "Not covered"
            becomes = "approved" if verb == "approve" else "fraud_detected" if "fraud" in step else "rejected"
            if "as patient" in step or "as hospital" in step:
                uid, expected = "PATIENT-1" if "patient" in step else "HOSPITAL-test01", 403
            elif "missing" in step:
                expected = 404
        assert client.post(path, json=body, headers=as_(uid)).status_code == expected, (step, state)
        if becomes and expected == 200:
            state[n] = becomes
    assert [fake_db._claims[c]["claim_status"] for c in ids] == state
    assert [fake_db._claims[c]["items"][0]["is_overturned"] for c in ids] == disputed
    assert len(fake_db._blocks) == state.count("approved") and client.get("/ledger/audit").json()["is_valid"] is True


# ── 100: forged, damaged and expired logins ──────────────────────────────────

b64 = lambda raw: base64.urlsafe_b64encode(raw).decode().rstrip("=")


def token_case(r):
    return r.choice(["valid", "change a letter", "change a letter", "change a letter", "cut short", "extra part", "no signature", "alg none", "wrong secret", "expired",
                     "missing part", "garbage"]), r.randrange(10**6)


@pytest.mark.parametrize("case", cases(100, 19, token_case))
def test_logins(client, case):
    kind, salt = case
    uid = sorted(PEOPLE)[salt % len(PEOPLE)]
    good = as_(uid)["Authorization"][7:]
    head, body, sig = good.split(".")
    token = good
    if kind == "change a letter":
        at = random.Random(salt).choice([i for i, c in enumerate(good) if c != "."])
        token = good[:at] + ("A" if good[at] != "A" else "B") + good[at + 1:]
    elif kind == "cut short":
        token = good[:-(1 + salt % 40)]
    elif kind == "extra part":
        token = f"{good}.{sig}"
    elif kind == "no signature":
        token = f"{head}.{body}."
    elif kind == "alg none":
        token = f"{b64(json.dumps({'alg': 'none', 'typ': 'JWT'}).encode())}.{body}.{'' if salt % 2 else sig}"
    elif kind == "wrong secret":
        token = f"{head}.{body}.{b64(hmac.new(f'guess{salt}'.encode(), f'{head}.{body}'.encode(), hashlib.sha256).digest())}"
    elif kind == "expired":
        from api.services.users_service import encode_jwt
        token = encode_jwt({"user_id": uid}, expires_in=-1 - salt % 10**5)
    elif kind == "missing part":
        token = f"{head}.{body}" if salt % 2 else sig
    elif kind == "garbage":
        token = "".join(random.Random(salt).choices(string.ascii_letters + ".-_", k=60))
    code = client.get("/api/claims/user", headers=_auth(token)).status_code
    assert code == (200 if kind == "valid" else 401)


# ── 50: paging through users ─────────────────────────────────────────────────

@pytest.mark.parametrize("case", cases(50, 20, lambda r: (r.randint(0, 40), r.choice([-1, 0, 0, 1, 5, 20, 100]), r.choice([0, 1, 3, 10, 50, 1000, 1001]), r.choice(["users", "hospitals"]))))
def test_paging(client, fake_db, case):
    extra, skip, limit, path = case
    for i in range(extra):
        fake_db.insert_user({"user_id": f"U{i}", "email": f"u{i}@test.com", "password_hash": "secret-hash", "is_verified": True,
                             "user_type": "hospital" if i % 3 == 0 else "patient", "full_name": f"User {i}"})
    r = client.get(f"/api/{path}", params={"skip": skip, "limit": limit}, headers=as_("ADMIN-1"))
    if skip < 0 or not 1 <= limit <= 1000:
        assert r.status_code == 422
        return
    all_ids = [u for u, v in fake_db._users.items() if path == "users" or v["user_type"] == "hospital"]
    assert r.json()["total"] == len(all_ids) and [u["user_id"] for u in r.json()["users"]] == all_ids[skip:skip + limit]
    assert "secret-hash" not in r.text
