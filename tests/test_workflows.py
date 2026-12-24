"""Accounts, access rights, the claim lifecycle, ledger tampering, file formats and benchmark rules.

Expected results come from what the product promises, not from what the code currently does.
"""
import csv
import dataclasses
import io
import itertools
import json
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from psycopg2.errors import ForeignKeyViolation

from api.services.users_service import encode_jwt
from ledger.blockchain import BlockchainLedger
from pricing import benchmark as bm
from pricing import market
from pricing.ingest import read_mrf
from tests.test_provider_api import FakeDB, _auth, _get_token, client  # noqa: F401

PEOPLE = {"PATIENT-1": "patient", "PATIENT-2": "patient", "HOSPITAL-test01": "hospital", "HOSPITAL-2": "hospital",
          "INSURER-1": "insurer", "ADMIN-1": "admin"}


class WorkflowDB(FakeDB):
    """The shared stub plus the real database's unique-email rule, joined names and evidence update."""

    def insert_user(self, record):
        if any(u["email"] == record["email"] for u in self._users.values()):
            return False
        return super().insert_user(record)

    def insert_claim(self, claim, items):
        if claim["patient_id"] not in self._users:  # the real database's foreign key
            raise ForeignKeyViolation()
        rows = [{**i, "id": n, "claim_id": claim["claim_id"]} for n, i in enumerate(items, 1)]
        return super().insert_claim({**claim, "patient_name": "P", "hospital_name": "H", "created_at": "2026-01-01"}, rows)

    def submit_evidence(self, claim_id, item_id, evidence):
        item = next((i for i in self._claims[claim_id]["items"] if i["id"] == item_id), None)
        if item:
            item |= {"patient_evidence": evidence, "is_overturned": True}
        return item is not None


@pytest.fixture
def fake_db():
    db = WorkflowDB()
    for uid, role in PEOPLE.items():
        db.insert_user({"user_id": uid, "email": f"{uid.lower()}@test.com", "password_hash": "sha256:x", "user_type": role,
                        "full_name": uid, "is_verified": True})
    db._pricing = [{"id": 1, "bill_category": "Diagnostics", "bill_item_name": "MRI Scan", "standard_price": 1000.0}]
    return db


def as_(uid):
    return _auth(encode_jwt({"user_id": uid, "user_type": PEOPLE.get(uid, "patient")}))


def claim_body(patient="PATIENT-1", hospital="HOSPITAL-test01", price=2000.0, **extra):
    return {"patient_id": patient, "hospital_id": hospital, "total_amount": price, "bill_items": [
        {"bill_category": "Diagnostics", "bill_item_name": "MRI Scan", "quantity": 1, "unit_price": price, "total_price": price}]} | extra


def submit(client, uid="PATIENT-1", **kw):
    return client.post("/api/claims/submit", json=claim_body(**kw), headers=as_(uid))


@pytest.fixture
def claim_id(client):
    r = submit(client)
    assert r.status_code == 201, r.text
    return r.json()["claim_id"]


# ── Accounts ─────────────────────────────────────────────────────────────────

SIGNUP = {"email": "new@test.com", "password": "Passw0rdX", "user_type": "patient", "full_name": "New User"}


def register(client, **kw):
    return client.post("/api/auth/register", json=SIGNUP | kw)


def test_register_then_login(client):
    assert register(client).status_code == 201
    r = client.post("/api/auth/login", json={"email": SIGNUP["email"], "password": SIGNUP["password"]})
    assert r.status_code == 200 and r.json()["token"] and "password" not in r.text.lower().replace("passw0rdx", "")


def test_new_hospital_starts_unverified(client):
    assert register(client, user_type="hospital").json()["is_verified"] is False


def test_email_capitals_do_not_create_a_second_account(client):
    register(client)
    assert register(client, email="NEW@test.com").status_code == 409


def test_login_ignores_email_capitals(client):
    register(client)
    assert client.post("/api/auth/login", json={"email": "New@Test.com", "password": SIGNUP["password"]}).status_code == 200


def test_login_error_does_not_reveal_which_emails_exist(client):
    register(client)
    a, b = (client.post("/api/auth/login", json={"email": e, "password": "Wrong0000"}) for e in (SIGNUP["email"], "none@test.com"))
    assert (a.status_code, a.json()) == (b.status_code, b.json()) and a.status_code == 401


@pytest.mark.parametrize("bad", [{"password": "short1A"}, {"password": "nocapital1"}, {"password": "NoDigitsHere"}, {"email": "not-an-email"},
                                 {"email": "a@b"}, {"user_type": "superuser"}, {"full_name": "   "}])
def test_bad_signups_are_rejected(client, bad):
    assert register(client, **bad).status_code == 422


@pytest.mark.parametrize("role", ["admin", "insurer"])
def test_public_signup_cannot_create_privileged_accounts(client, role):
    assert register(client, user_type=role).status_code in (403, 422)


def test_role_change_applies_to_existing_logins(client):
    token = as_("INSURER-1")
    client.post("/api/users/role", json={"user_id": "INSURER-1", "user_type": "patient"}, headers=as_("ADMIN-1"))
    assert client.get("/api/claims/hospitals/performance", headers=token).status_code == 403


def test_deleted_user_is_locked_out(client):
    assert client.get("/api/claims/user", headers=as_("GHOST-1")).status_code == 401


def test_provider_and_user_tokens_are_not_interchangeable(client):
    assert client.get("/api/claims/user", headers=_auth(_get_token(client))).status_code == 401
    assert client.get("/api/provider/records/x", headers=as_("HOSPITAL-test01")).status_code == 401


# ── Who may do what ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("method, path, body, allowed", [
    ("GET", "/api/users", None, {"admin"}),
    ("POST", "/api/users/role", {"user_id": "PATIENT-2", "user_type": "patient"}, {"admin"}),
    ("POST", "/api/hospitals/verify", {"hospital_id": "HOSPITAL-2", "is_verified": True}, {"admin"}),
    ("POST", "/api/claims/pricing/update", {"id": 1, "standard_price": 5}, {"admin"}),
    ("GET", "/api/claims/hospitals/performance", None, {"admin", "insurer"}),
    ("POST", "/api/claims/approve", {"claim_id": "none"}, {"insurer"}),
    ("POST", "/api/claims/reject", {"claim_id": "none", "rejection_reason": "x"}, {"insurer"})])
def test_role_permissions(client, method, path, body, allowed):
    for uid, role in PEOPLE.items():
        code = client.request(method, path, json=body, headers=as_(uid)).status_code
        assert (code != 403) == (role in allowed), (uid, code)
    assert client.request(method, path, json=body).status_code in (401, 403)


@pytest.mark.parametrize("uid, status", [("PATIENT-1", 200), ("HOSPITAL-test01", 200), ("INSURER-1", 200), ("ADMIN-1", 200),
                                         ("PATIENT-2", 403), ("HOSPITAL-2", 403)])
def test_only_people_involved_can_read_a_claim(client, claim_id, uid, status):
    assert client.get(f"/api/claims/{claim_id}", headers=as_(uid)).status_code == status


def test_patient_cannot_overturn_someone_elses_flag(client, claim_id):
    r = client.post(f"/api/claims/{claim_id}/evidence", json={"item_id": 1, "evidence": "receipt"}, headers=as_("PATIENT-2"))
    assert r.status_code == 403


@pytest.mark.parametrize("uid", ["PATIENT-2", "HOSPITAL-2"])
def test_cannot_submit_a_claim_in_someone_elses_name(client, uid):
    assert submit(client, uid).status_code == 403


# ── Claim lifecycle ──────────────────────────────────────────────────────────

def decide(client, claim_id, action="approve", **kw):
    return client.post(f"/api/claims/{action}", json={"claim_id": claim_id} | kw, headers=as_("INSURER-1"))


def test_approval_writes_one_block_and_cannot_be_repeated(client, claim_id, fake_db):
    assert decide(client, claim_id).status_code == 200
    assert decide(client, claim_id).status_code == 400
    assert decide(client, claim_id, "reject", rejection_reason="late").status_code == 400
    claim = fake_db._claims[claim_id]
    assert claim["claim_status"] == "approved" and [b.bill_hash for b in fake_db._blocks] == [claim["blockchain_tx_hash"]]


def test_two_approvals_at_the_same_moment_write_one_block(client, claim_id, fake_db):
    real = fake_db.fetch_claim_by_id

    def slow(cid):
        row = dict(real(cid))
        time.sleep(0.1)
        return row
    fake_db.fetch_claim_by_id = slow
    with ThreadPoolExecutor(2) as pool:
        codes = sorted(r.status_code for r in pool.map(lambda _: decide(client, claim_id), range(2)))
    assert codes == [200, 400] and len(fake_db._blocks) == 1


@pytest.mark.parametrize("change", [{"bill_items": []}, {"total_amount": -5.0}, {"patient_id": ""}])
def test_nonsense_claims_are_rejected(client, change):
    # sent by the hospital named on the claim, so only the content is wrong
    r = client.post("/api/claims/submit", json=claim_body() | change, headers=as_("HOSPITAL-test01"))
    assert r.status_code in (400, 422)


def test_claim_for_an_unknown_patient_is_rejected(client):
    assert submit(client, "HOSPITAL-test01", patient="PATIENT-missing").status_code in (400, 404, 422)


def test_evidence_is_refused_after_a_decision(client, claim_id):
    decide(client, claim_id)
    r = client.post(f"/api/claims/{claim_id}/evidence", json={"item_id": 1, "evidence": "receipt"}, headers=as_("PATIENT-1"))
    assert r.status_code == 400


def test_blank_evidence_does_not_overturn_a_flag(client, claim_id):
    r = client.post(f"/api/claims/{claim_id}/evidence", json={"item_id": 1, "evidence": "   "}, headers=as_("PATIENT-1"))
    assert r.status_code == 422


# ── Ledger ───────────────────────────────────────────────────────────────────

@pytest.fixture
def chain():
    db = FakeDB()
    ledger = BlockchainLedger(db)
    for n in range(6):
        ledger.add_record({"claim": n, "amount": 100.0 + n})
    assert ledger.verify_chain_integrity().is_valid
    return db, ledger


@pytest.mark.parametrize("position", [0, 2, 5])
@pytest.mark.parametrize("change", ["bill_hash", "previous_hash", "current_hash", "timestamp"])
def test_changing_any_field_of_any_block_is_detected(chain, position, change):
    db, ledger = chain
    b = db._blocks[position]
    db._blocks[position] = dataclasses.replace(b, **{change: b.timestamp + timedelta(seconds=1) if change == "timestamp" else "f" * 64})
    assert ledger.detect_tampering().tampered


def test_removing_or_swapping_blocks_is_detected(chain):
    db, ledger = chain
    original = list(db._blocks)
    db._blocks = original[:2] + original[3:]
    assert ledger.detect_tampering().tampered
    db._blocks = original[:2] + [original[3], original[2]] + original[4:]
    assert ledger.detect_tampering().tampered


def test_many_simultaneous_records_keep_the_chain_valid():
    db = FakeDB()
    ledger = BlockchainLedger(db)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda n: ledger.add_record({"n": n}), range(60)))
    assert len(db._blocks) == 60 and ledger.verify_chain_integrity().is_valid


# ── Hospital file formats ────────────────────────────────────────────────────

WIDE = ("hospital_name,last_updated_on\nT,2026-01-01\n"
        "Description,Code | 1,Code | 1 | Type,Setting,Standard_Charge | Gross,Standard_Charge | Aetna | PPO | Negotiated_Dollar,"
        "Standard_Charge | Aetna | PPO | Methodology,Standard_Charge | Cigna | HMO | Negotiated_Dollar,Standard_Charge | Cigna | HMO | Methodology\n"
        "Hip,470,MS-DRG,inpatient,90000,30000,case rate,,\nHeart,291,ms-drg,inpatient,50000,,,12000,case rate\nPill,1234,NDC,both,5,1,fee schedule,,\n")


def test_wide_file_with_odd_spacing_and_capitals(tmp_path):
    p = tmp_path / "w.csv"
    p.write_text(WIDE)
    assert [(r["drg"], r["payer"], r["dollar"]) for r in read_mrf(p)[0]] == [("470", "Aetna", "30000"), ("291", "Cigna", "12000")]


def test_zip_reading(tmp_path):
    good, bad = tmp_path / "g.zip", tmp_path / "b.zip"
    with zipfile.ZipFile(good, "w") as z:
        z.writestr("data/w.csv", WIDE)
        z.writestr("readme.txt", "hello")
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("a.csv", WIDE)
        z.writestr("b.csv", WIDE)
    assert len(list(read_mrf(good)[0])) == 2
    with pytest.raises(ValueError):
        read_mrf(bad)


def test_json_starting_with_blank_lines_and_a_null_code_list(tmp_path):
    p = tmp_path / "j.json"
    p.write_text("\n\n  " + json.dumps({"hospital_name": "T", "standard_charge_information": [
        {"description": "x", "code_information": None, "standard_charges": None},
        {"description": "Hip", "code_information": [{"code": 470, "type": "MS-DRG"}], "standard_charges": [
            {"setting": "inpatient", "payers_information": [{"payer_name": "Aetna", "plan_name": "All", "standard_charge_dollar": 30000}]}]}]}))
    assert [(r["drg"], r["dollar"]) for r in read_mrf(p)[0]] == [("470", "30000")]


# ── Benchmark rules ──────────────────────────────────────────────────────────

def detect(prices):
    return bm.detect(pd.DataFrame([{"hospital_id": h, "drg": "470", "price": float(p), "basis": "case_rate", "payers": 3, "medicare": 17000.0}
                                   for h, p in prices])).set_index("hospital_id").sort_index()


def test_result_does_not_depend_on_row_order():
    rows = list(zip("ABCDEFG", [18000, 19000, 20000, 21000, 22000, 20500, 60000]))
    a, b = detect(rows), detect(rows[::-1])
    assert a.confidence.fillna("-").tolist() == b.confidence.fillna("-").tolist() and a.deviation.tolist() == b.deviation.tolist()


def test_a_more_extreme_price_never_gets_lower_confidence():
    rank, last = {"low": 1, "medium": 2, "high": 3}, 0
    for price in (20000, 25000, 30000, 40000, 60000, 120000, 400000):
        c = detect(list(zip("ABCDEFG", [18000, 19000, 20000, 21000, 22000, 20500, price]))).confidence["G"]
        now = rank.get(c, 0)
        assert now >= last, price
        last = now
    assert last == 3


def test_plans_of_one_payer_become_one_median_price():
    rows = pd.DataFrame({"hospital_id": "h", "drg": "470", "payer_class": "commercial", "payer_family": "Aetna", "basis": "case_rate",
                         "dollars_per_case": [20000.0, 30000.0, 70000.0]})
    out, dropped = market.summarise(rows, pd.Series({"470": 17000.0}))
    assert out.price.tolist() == [30000.0] and dropped == 0


@pytest.fixture(scope="module")
def api():
    from pricing.serve import app
    return TestClient(app)


@pytest.mark.parametrize("state", ["MA", "CT"])
def test_every_filter_combination_works_and_only_narrows(api, state):
    for size, teaching, payer in itertools.product((None, "small", "medium", "large"), (None, "major", "minor", "none"), (None, "Aetna")):
        q = {k: v for k, v in dict(state=state, size=size, teaching=teaching, payer=payer).items() if v}
        r = api.get("/api/benchmark/drg/470", params=q)
        assert r.status_code == 200, (q, r.text[:200])
        wide = api.get("/api/benchmark/drg/470", params={"state": state} | ({"payer": payer} if payer else {})).json()
        assert {h["label"] for h in r.json()["hospitals"]} <= {h["label"] for h in wide["hospitals"]}, q


def test_filtered_export_matches_the_filtered_list(api):
    q = {"payer_class": "medicare_advantage", "state": "MA"}
    listed = api.get("/api/benchmark/anomalies", params=q).json()["total"]
    r = api.get("/api/benchmark/export", params=q)
    assert "attachment" in r.headers["content-disposition"]
    assert sum(1 for x in csv.DictReader(io.StringIO(r.text)) if x["Hospital"]) == listed
