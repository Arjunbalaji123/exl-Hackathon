"""1,200 generated cases that run the whole app against a real PostgreSQL server.

Skipped unless TEST_DATABASE_URL points at a server on this computer, for example:

    TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:54329/postgres pytest tests/test_real_database.py

A new database is created for the run and dropped afterwards. Its time zone is not UTC on purpose.
"""
import json
import os
import random
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal as D
from itertools import product
from urllib.parse import urlsplit

import psycopg2
import pytest
from fastapi.testclient import TestClient

from api.services.audit_service import AuditReportCache
from ledger.blockchain import BlockchainLedger
from ledger.verifier import BillVerifier
from tests.test_thousand_cases import cases
from tests.test_workflows import PEOPLE, as_

ADMIN_URL = os.environ.get("TEST_DATABASE_URL", "")
LOCAL = urlsplit(ADMIN_URL).hostname in ("127.0.0.1", "localhost", "::1")
pytestmark = pytest.mark.skipif(not LOCAL, reason="TEST_DATABASE_URL is not set to a PostgreSQL server on this computer")
STANDARD = {"MRI Scan": 1200.0, "X-Ray": 150.0, "Insulin": 8.0, "Knee Surgery": 8000.0}


def admin_sql(statement):
    conn = psycopg2.connect(ADMIN_URL)
    conn.autocommit = True
    conn.cursor().execute(statement)
    conn.close()


@pytest.fixture(scope="module")
def server():
    from api.main import create_app
    from ledger.settings import get_settings
    name = f"mediverify_test_{os.getpid()}"
    admin_sql(f"CREATE DATABASE {name}")
    admin_sql(f"ALTER DATABASE {name} SET timezone TO 'Asia/Kolkata'")
    url = urlsplit(ADMIN_URL)._replace(path=f"/{name}").geturl()
    env = {"LEDGER_DATABASE_URL": url, "RATE_LIMIT_PER_MINUTE": "100000000", "AUTH_RATE_LIMIT_PER_MINUTE": "100000000", "LEDGER_LOG_LEVEL": "CRITICAL"}
    before = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    get_settings.cache_clear()
    try:
        assert get_settings().get_dsn() == url  # never the project's own database
        with TestClient(create_app(), raise_server_exceptions=False) as c:
            yield c
    finally:
        for k, v in before.items():
            os.environ.pop(k) if v is None else os.environ.update({k: v})
        get_settings.cache_clear()
        admin_sql(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


@pytest.fixture
def app(server):
    """The running app with empty tables, the standard people and a standard price list."""
    db = server.app.state.db
    with db._cursor() as cur:
        cur.execute("TRUNCATE ledger_blocks, audit_log, bill_items, claims, users, standard_pricing RESTART IDENTITY CASCADE")
        for uid, role in PEOPLE.items():
            cur.execute("INSERT INTO users VALUES (%s, %s, 'x', %s, %s, TRUE)", (uid, f"{uid.lower()}@test.com", role, uid))
        for n, p in STANDARD.items():
            cur.execute("INSERT INTO standard_pricing (bill_category, bill_item_name, standard_price) VALUES ('X', %s, %s)", (n, p))
    server.app.state.ledger = BlockchainLedger(db)
    server.app.state.verifier = BillVerifier(db, server.app.state.ledger)
    server.app.state.audit_report_cache = AuditReportCache()
    return server


def sql(app, query, params=()):
    with app.app.state.db._cursor() as cur:
        cur.execute(query, params)
        return [dict(r) for r in cur.fetchall()] if cur.description else None


def post(app, path, body, uid="PATIENT-1"):
    # json.dumps is used directly so values such as Infinity reach the server as a careless client would send them
    return app.post(path, content=json.dumps(body), headers=as_(uid) | {"Content-Type": "application/json"})


# ── Claims: scored, stored and read back ─────────────────────────────────────

def bill(r):
    items = []
    for _ in range(r.randint(1, 6)):
        name = r.choice([*STANDARD, "Unlisted item", "Pansement stérile", "手术 100%", "O'Brien \"kit\"; --"])
        unit = (D(str(STANDARD.get(name, 75))) * D(r.choice(["0.6", "1", "1.25", "1.3", "1.35", "2", "7"]))).quantize(D("0.01"))
        qty = r.randint(1, 9)
        line = (unit * qty * D(r.choice(["1"] * 9 + ["1.4"]))).quantize(D("0.01"))
        items.append((name, qty, str(unit), str(line)))
    return items, r.choice(["1"] * 5 + ["1.005", "3", "0.4"])


def scored(items, total, cleared=()):
    off = lambda stated, real: abs(stated - real) > max(D(1), real / 100)
    flagged = [n in STANDARD and D(u) > D(str(STANDARD[n])) * D("1.3") for n, _, u, _ in items]
    mismatch = off(total, sum(D(x[3]) for x in items)) or any(off(D(t), D(u) * q) for _, q, u, t in items)
    score = min(D("0.05") + D("0.25") * sum(f and i not in cleared for i, f in enumerate(flagged)) + (D("0.30") if mismatch else 0), D(1))
    return float(score), "low" if score < D("0.35") else "medium" if score < D("0.7") else "high" if score < D("0.9") else "critical", mismatch, flagged


def send(app, items, factor):
    total = (sum(D(x[3]) for x in items) * D(factor)).quantize(D("0.01"))
    r = post(app, "/api/claims/submit", {"patient_id": "PATIENT-1", "hospital_id": "HOSPITAL-test01", "total_amount": float(total), "bill_items": [
        {"bill_category": "X", "bill_item_name": n, "quantity": q, "unit_price": float(u), "total_price": float(t)} for n, q, u, t in items]})
    assert r.status_code == 201, r.text
    return r.json(), total


def read(app, claim_id, uid="PATIENT-1"):
    r = app.get(f"/api/claims/{claim_id}", headers=as_(uid))
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("case", cases(300, 31, bill))
def test_claim_is_scored_and_stored(app, case):
    items, factor = case
    answer, total = send(app, items, factor)
    score, level, mismatch, flagged = scored(items, total)
    saved = read(app, answer["claim_id"], "INSURER-1")
    for got in (answer, saved):
        assert (got["fraud_score"], got["fraud_risk_level"]) == (score, level)
    assert saved["total_amount"] == float(total) and ("Billing mismatch" in saved["ai_verification_result"]) == mismatch
    rows = sorted(saved["items"], key=lambda i: i["id"])
    assert [(i["bill_item_name"], i["quantity"], i["unit_price"], i["total_price"], not i["is_validated"]) for i in rows] == \
           [(n, q, float(u), float(t), f) for (n, q, u, t), f in zip(items, flagged)]
    assert [c["claim_id"] for c in app.get("/api/claims/user", headers=as_("HOSPITAL-test01")).json()] == [answer["claim_id"]]
    assert app.get("/api/claims/user", headers=as_("PATIENT-2")).json() == []


@pytest.mark.parametrize("case", cases(200, 32, lambda r: (*bill(r), [r.randrange(6) for _ in range(r.randint(1, 5))])))
def test_evidence_recalculates_the_score(app, case):
    items, factor, disputes = case
    answer, total = send(app, items, factor)
    ids, cleared = sorted(i["id"] for i in read(app, answer["claim_id"])["items"]), set()
    for n in disputes:
        r = post(app, f"/api/claims/{answer['claim_id']}/evidence", {"item_id": ids[n] if n < len(ids) else 10**6, "evidence": f"100% agreed, see 'receipt' {n}"})
        assert r.status_code == (200 if n < len(ids) else 400), r.text
        cleared |= {n} if n < len(ids) else set()
    saved = read(app, answer["claim_id"])
    score, level, mismatch, flagged = scored(items, total, cleared)
    assert (saved["fraud_score"], saved["fraud_risk_level"]) == (score, level)
    assert ("Billing mismatch" in saved["ai_verification_result"]) == mismatch
    assert {n for n, i in enumerate(sorted(saved["items"], key=lambda i: i["id"])) if i["is_overturned"]} == cleared


STEPS = ["approve", "reject", "fraud", "evidence", "approve as admin", "approve missing"]


@pytest.mark.parametrize("steps", cases(150, 33, lambda r: [(r.choice(STEPS), r.randrange(3)) for _ in range(r.randint(3, 10))]))
def test_claim_decisions(app, steps):
    ids = [send(app, [("MRI Scan", 1, "2000.00", "2000.00")], "1")[0]["claim_id"] for _ in range(3)]
    state = ["pending"] * 3
    for step, n in steps:
        want = 200 if state[n] == "pending" else 400
        if step == "evidence":
            item = sql(app, "SELECT id FROM bill_items WHERE claim_id = %s", (ids[n],))[0]["id"]
            r = post(app, f"/api/claims/{ids[n]}/evidence", {"item_id": item, "evidence": "receipt"})
        elif step.startswith("approve"):
            want = 403 if "admin" in step else 404 if "missing" in step else want
            r = post(app, "/api/claims/approve", {"claim_id": "nope" if "missing" in step else ids[n]}, "ADMIN-1" if "admin" in step else "INSURER-1")
            state[n] = "approved" if want == 200 else state[n]
        else:
            r = post(app, "/api/claims/reject", {"claim_id": ids[n], "rejection_reason": "Fraud" if step == "fraud" else "Not covered"}, "INSURER-1")
            state[n] = {"fraud": "fraud_detected", "reject": "rejected"}[step] if want == 200 else state[n]
        assert r.status_code == want, (step, r.text)
    saved = [read(app, i) for i in ids]
    assert [c["claim_status"] for c in saved] == state
    assert [bool(c["blockchain_tx_hash"]) for c in saved] == [s == "approved" for s in state]
    audit = app.get("/ledger/audit").json()
    assert audit["is_valid"] is True and audit["total_blocks"] == state.count("approved")


# ── Ledger rows edited directly in the database ──────────────────────────────

def edit_case(r):
    size = r.randint(3, 10)
    return size, r.randrange(size - 1), r.choice(["nothing", "nothing", "bill_hash", "previous_hash", "current_hash", "timestamp", "delete"]), r.randrange(10**6)


@pytest.mark.parametrize("case", cases(100, 34, edit_case))
def test_ledger_edits_in_the_database(app, case):
    size, at, what, salt = case
    hashes = [app.post("/ledger/add", json={"bill": {"n": n, "salt": salt, "amount": n + .5}}).json()["hash"] for n in range(size)]
    if what == "timestamp":
        sql(app, "UPDATE ledger_blocks SET timestamp = timestamp + interval '1 microsecond' WHERE index = %s", (at,))
    elif what == "delete":
        sql(app, "DELETE FROM ledger_blocks WHERE index = %s", (at,))
    elif what != "nothing":
        sql(app, f"UPDATE ledger_blocks SET {what} = %s WHERE index = %s", (f"{salt:064x}", at))
    fine = what == "nothing"
    assert app.get("/ledger/audit").json()["is_valid"] is fine
    assert (app.get("/audit/report").json()["integrity"] == "SAFE") is fine
    if fine:
        assert all(app.get(f"/ledger/verify/{h}").json()["verified"] for h in hashes)


# ── Awkward values in every field: a clear refusal or an exact copy, never a crash ──

TEXT = {"nul": "a\x00b", "half emoji": "\ud83d", "emoji": "🩺 ok", "very long": "x" * 5000, "sql": "'); DROP TABLE claims;--", "percent": "100%s %(x)s", "html": "<b>&amp;", "newline": "a\nb"}
NUMBER = {"2^31": 2**31, "2^63": 2**63, "huge": 10**40, "1e308": 1e308, "infinity": float("inf"), "not a number": float("nan"), "negative": -1, "text": "ten", "true": True, "null": None}
TEXT_FIELDS = ["bill_category", "bill_item_name", "patient_id", "hospital_id", "evidence", "rejection_reason", "full_name", "claim_id", "role user", "login email", "ledger bill", "path"]
NUMBER_FIELDS = ["quantity", "unit_price", "total_price", "total_amount", "item_id", "standard_price", "price id"]
AWKWARD = [(f, k) for f, k in product(TEXT_FIELDS, TEXT)] + [(f, k) for f, k in product(NUMBER_FIELDS, NUMBER)]


@pytest.mark.parametrize("field, kind", random.Random(35).sample(AWKWARD, 150))
def test_awkward_values(app, field, kind):
    value = (TEXT | NUMBER)[kind]
    item = {"bill_category": "X", "bill_item_name": "MRI Scan", "quantity": 1, "unit_price": 10.0, "total_price": 10.0}
    claim = {"patient_id": "PATIENT-1", "hospital_id": "HOSPITAL-test01", "total_amount": 10.0, "bill_items": [item]}
    stored = lambda: None
    if field in item:
        item[field] = value
        r = post(app, "/api/claims/submit", claim)
        stored = lambda: read(app, r.json()["claim_id"])["items"][0][field]
    elif field in claim:
        claim[field] = value
        r = post(app, "/api/claims/submit", claim, "HOSPITAL-test01" if field == "patient_id" else "PATIENT-1")
        stored = lambda: read(app, r.json()["claim_id"])[field]
    elif field in ("evidence", "item_id"):
        cid = post(app, "/api/claims/submit", claim).json()["claim_id"]
        body = {"item_id": sql(app, "SELECT id FROM bill_items")[0]["id"], "evidence": "receipt"} | {field: value}
        r = post(app, f"/api/claims/{cid}/evidence", body)
        stored = lambda: read(app, cid)["items"][0]["patient_evidence"] if field == "evidence" else body["item_id"]
    elif field in ("rejection_reason", "claim_id"):
        cid = post(app, "/api/claims/submit", claim).json()["claim_id"]
        r = post(app, "/api/claims/reject", {"claim_id": cid, "rejection_reason": "No"} | {field: value}, "INSURER-1")
        assert field != "rejection_reason" or r.status_code != 200 or value in sql(app, "SELECT detail FROM audit_log ORDER BY id DESC LIMIT 1")[0]["detail"]
        assert (read(app, cid)["claim_status"] != "pending") == (r.status_code == 200)
        stored = lambda: value
    elif field in ("standard_price", "price id"):
        r = post(app, "/api/claims/pricing/update", {"id": 1, "standard_price": 5.0} | {"id" if field == "price id" else field: value}, "ADMIN-1")
        stored = lambda: {p["id"]: p["standard_price"] for p in app.get("/api/claims/pricing/list", headers=as_("ADMIN-1")).json()}[1] if field == "standard_price" else value
    elif field == "full_name":
        r = post(app, "/api/auth/register", {"email": "n@test.com", "password": "Passw0rd", "user_type": "patient", "full_name": value})
        stored = lambda: sql(app, "SELECT full_name FROM users WHERE email = 'n@test.com'")[0]["full_name"]
    elif field == "role user":
        r = post(app, "/api/users/role", {"user_id": value, "user_type": "patient"}, "ADMIN-1")
        assert r.status_code in (404, 422), r.text
    elif field == "login email":
        r = post(app, "/api/auth/login", {"email": value, "password": value})
        assert r.status_code in (401, 422), r.text
    elif field == "ledger bill":
        r = post(app, "/ledger/add", {"bill": {"note": value}})
        stored = lambda: value if app.get(f"/ledger/verify/{r.json()['hash']}").json()["verified"] else None
    else:
        from urllib.parse import quote
        r = app.get(f"/api/claims/{quote(value.encode('utf-8', 'surrogatepass'))}", headers=as_("ADMIN-1"))
        assert r.status_code in (400, 404, 422), r.text
    assert r.status_code < 500, (r.status_code, r.text)
    if r.status_code in (200, 201):
        assert stored() == (float(value) if field in ("unit_price", "total_price", "total_amount", "standard_price") else value)


# ── Accounts and roles ───────────────────────────────────────────────────────

def admin_steps(r):
    return [(r.choice(["register", "register", "verify", "unverify", "role", "verify stranger"]), r.randrange(3), r.choice(["patient", "hospital", "insurer", "admin"]))
            for _ in range(r.randint(3, 8))]


@pytest.mark.parametrize("steps", cases(100, 36, admin_steps))
def test_account_administration(app, steps):
    people = {}
    for step, n, role in steps:
        if step == "register":
            kind = "hospital" if n else "patient"
            r = post(app, "/api/auth/register", {"email": f"Person{n}@Test.com", "password": "Passw0rd", "user_type": kind, "full_name": f"Person {n}"})
            assert r.status_code == (409 if n in people else 201), r.text
            people.setdefault(n, {"id": r.json().get("user_id"), "role": kind, "ok": kind == "patient"})
        elif step == "verify stranger" or n not in people:
            assert post(app, "/api/hospitals/verify", {"hospital_id": "nobody", "is_verified": True}, "ADMIN-1").status_code == 404
        elif step == "role":
            assert post(app, "/api/users/role", {"user_id": people[n]["id"], "user_type": role}, "ADMIN-1").status_code == 200
            people[n]["role"] = role
        else:
            assert post(app, "/api/hospitals/verify", {"hospital_id": people[n]["id"], "is_verified": step == "verify"}, "ADMIN-1").status_code == 200
            people[n]["ok"] = step == "verify"
    listed = {u["user_id"]: (u["user_type"], u["is_verified"]) for u in app.get("/api/users", headers=as_("ADMIN-1")).json()["users"]}
    assert len(listed) == len(PEOPLE) + len(people) and all(listed[p["id"]] == (p["role"], p["ok"]) for p in people.values())
    for n, p in people.items():
        r = post(app, "/api/auth/login", {"email": f"person{n}@test.com", "password": "Passw0rd"})
        assert r.status_code == 200 and r.json()["user_type"] == p["role"]
        allowed = app.get("/api/users", headers={"Authorization": f"Bearer {r.json()['token']}"}).status_code == 200
        assert allowed == (p["role"] == "admin")


# ── Audit trail and reports ──────────────────────────────────────────────────

ACTIONS = ["upload", "validation", "verification"]


@pytest.mark.parametrize("case", cases(90, 37, lambda r: ([r.choice(ACTIONS) for _ in range(r.randint(0, 25))], r.choice(["", *ACTIONS]), r.choice([1, 3, 10, 500]), r.choice([0, 0, 1, 5, 30]))))
def test_audit_log_paging(app, case):
    events, action, limit, offset = case
    for n, a in enumerate(events):
        app.app.state.db.insert_audit_event(a, "success", detail=str(n))
    r = app.get("/audit/log", params={"limit": limit, "offset": offset} | ({"action": action} if action else {}), headers=as_("ADMIN-1")).json()
    want = [str(n) for n, a in reversed(list(enumerate(events))) if action in ("", a)]
    assert r["total"] == len(want) and [e["detail"] for e in r["events"]] == want[offset:offset + limit]


@pytest.mark.parametrize("blocks", range(10))
def test_background_scan_result_can_be_collected(app, blocks):
    for n in range(blocks):
        app.post("/ledger/add", json={"bill": {"n": n}})
    assert app.post("/audit/report/trigger?ttl_seconds=10", headers=as_("ADMIN-1")).status_code == 202
    cached = app.get("/audit/report/cached", headers=as_("ADMIN-1")).json()
    assert cached["available"] is True and cached["report"]["integrity"] == "SAFE" and cached["report"]["total_blocks"] == blocks


@pytest.mark.parametrize("claims", cases(50, 38, lambda r: [(r.choice(["HOSPITAL-test01", "HOSPITAL-2", "HOSPITAL-3"]), r.choice(["pending", "approved", "rejected", "fraud_detected"]),
                                                            r.choice(["0.05", "0.30", "0.55", "1.00"])) for _ in range(r.randint(0, 15))]))
def test_hospital_performance(app, claims):
    sql(app, "INSERT INTO users VALUES ('HOSPITAL-3', 'h3@test.com', 'x', 'hospital', 'Three', TRUE)")
    for n, (h, status, score) in enumerate(claims):
        sql(app, "INSERT INTO claims (claim_id, claim_number, patient_id, hospital_id, total_amount, claim_status, fraud_score) VALUES (%s, %s, 'PATIENT-1', %s, 5, %s, %s)", (f"C{n}", f"N{n}", h, status, score))
    rows = app.get("/api/claims/hospitals/performance", headers=as_("INSURER-1")).json()
    assert {r["hospital_id"] for r in rows} == {"HOSPITAL-test01", "HOSPITAL-2", "HOSPITAL-3"}
    for r in rows:
        mine = [(s, float(x)) for h, s, x in claims if h == r["hospital_id"]]
        count = lambda s: sum(a == s for a, _ in mine)
        assert (r["total_claims"], r["approved_claims"], r["rejected_claims"], r["fraud_claims"]) == (len(mine), count("approved"), count("rejected"), count("fraud_detected"))
        assert r["avg_fraud_score"] == pytest.approx(sum(x for _, x in mine) / len(mine) if mine else 0, abs=.00051)
    assert [r["avg_fraud_score"] for r in rows] == sorted((r["avg_fraud_score"] for r in rows), reverse=True)  # riskiest first


# ── Many people at once ──────────────────────────────────────────────────────

CROWDS = list(product(["same bill", "different bills", "read claims", "approve one claim", "same sign-up", "submit claims"], [2, 3, 5, 8, 12, 16, 20, 25, 30]))


@pytest.mark.parametrize("what, people", random.Random(39).sample(CROWDS, 50))
def test_simultaneous_requests(app, what, people):
    one = [("MRI Scan", 1, "2000.00", "2000.00")]
    cid = send(app, one, "1")[0]["claim_id"]
    call = {"same bill": lambda n: app.post("/ledger/add", json={"bill": {"x": 1}}),
            "different bills": lambda n: app.post("/ledger/add", json={"bill": {"x": n}}),
            "read claims": lambda n: app.get("/api/claims/user", headers=as_("INSURER-1")),
            "approve one claim": lambda n: post(app, "/api/claims/approve", {"claim_id": cid}, "INSURER-1"),
            "same sign-up": lambda n: post(app, "/api/auth/register", {"email": "s@test.com", "password": "Passw0rd", "user_type": "patient", "full_name": "Sam"}),
            "submit claims": lambda n: post(app, "/api/claims/submit", {"patient_id": "PATIENT-1", "hospital_id": "HOSPITAL-2", "total_amount": 5, "bill_items": [
                {"bill_category": "X", "bill_item_name": "Pill", "quantity": 1, "unit_price": 5, "total_price": 5}]})}[what]
    with ThreadPoolExecutor(people) as pool:
        codes = sorted(r.status_code for r in pool.map(call, range(people)))
    rest = people - 1
    assert codes == {"same bill": [201] + [409] * rest, "different bills": [201] * people, "read claims": [200] * people, "approve one claim": [200] + [400] * rest,
                     "same sign-up": [201] + [409] * rest, "submit claims": [201] * people}[what]
    assert app.get("/ledger/audit").json()["is_valid"] is True
