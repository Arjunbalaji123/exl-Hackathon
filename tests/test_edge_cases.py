"""Harder cases: messy inputs, extreme values, misuse, and rules that must hold for every DRG.

Expected results come from the requirements, not from what the code currently does.
"""
import base64
import csv
import io
import json
import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from pricing import benchmark as bm
from pricing import service
from pricing.ingest import read_mrf
from pricing.normalize import normalize, payer_class, payer_family
from tests.test_provider_api import (  # noqa: F401  (client and fake_db are fixtures)
    _TEST_CLIENT_ID, _VALID_RECORD_BODY, _auth, _get_token, client, fake_db)

# ── Messy hospital files ─────────────────────────────────────────────────────

META = "hospital_name,last_updated_on,version\nTest,2026-01-01,3.0.0\n"
HEAD = "description,code|1,code|1|type,code|2,code|2|type,setting,payer_name,plan_name,standard_charge|negotiated_dollar,standard_charge|methodology\n"


def rows_of(path):
    return list(read_mrf(path)[0])


def write(tmp_path, body, name="f.csv"):
    p = tmp_path / name
    p.write_text(META + HEAD + body, encoding="utf-8")
    return p


def test_drg_found_when_it_is_the_second_code(tmp_path):
    assert rows_of(write(tmp_path, "Hip,99,CDM,470,MS-DRG,inpatient,Aetna,All,30000,case rate\n"))[0]["drg"] == "470"


def test_commas_and_line_breaks_inside_quotes(tmp_path):
    r = rows_of(write(tmp_path, '"Hip, knee\nor ankle",470,MS-DRG,,,inpatient,"Aetna, Inc.",All,"30,000.00",case rate\n'))
    assert len(r) == 1 and r[0]["payer"] == "Aetna, Inc." and r[0]["dollar"] == "30,000.00"


def test_blank_and_short_rows_do_not_crash(tmp_path):
    r = rows_of(write(tmp_path, "\nshort,row\nHip,470,MS-DRG,,,inpatient,Aetna,All,30000,case rate\n\n"))
    assert [x["drg"] for x in r] == ["470"]


def test_file_with_headers_but_no_rows(tmp_path):
    assert rows_of(write(tmp_path, "")) == []


def test_unrelated_csv_is_rejected_not_silently_accepted(tmp_path):
    p = tmp_path / "x.csv"
    p.write_text("a,b\n1,2\nname,price\nHip,30000\n")
    with pytest.raises(ValueError):
        rows_of(p)


def test_json_item_without_payers_or_codes(tmp_path):
    p = tmp_path / "j.json"
    p.write_text(json.dumps({"hospital_name": "T", "standard_charge_information": [
        {"description": "no codes", "standard_charges": [{"gross_charge": 5}]},
        {"description": "Hip", "code_information": [{"code": "470", "type": "MS-DRG"}], "standard_charges": [{"gross_charge": 90000}]}]}))
    assert [(r["drg"], r["gross"]) for r in rows_of(p)] == [("470", "90000")]


# ── Bad and extreme values ───────────────────────────────────────────────────

REF = {"470": {"gmlos": 2.0}, "001": {"gmlos": 25.8}}
BASE = {"drg": "470", "setting": "inpatient", "payer": "Aetna", "plan": "All", "methodology": "case rate"}


@pytest.mark.parametrize("dollar", ["-500", "0.00", "1", "nan", "NaN", "inf", "N/A", "see notes", "99999999", "999999999.99"])
def test_unusable_amounts_never_become_a_price(dollar):
    r = normalize(BASE | {"dollar": dollar}, REF)
    assert r["status"] != "ok" and r["dollars_per_case"] is None


@pytest.mark.parametrize("extra, value", [
    ({"dollar": " $ 30,000.50 "}, 30000.5), ({"dollar": "3.2e4"}, 32000), ({"dollar": "30000", "setting": " Inpatient "}, 30000),
    ({"dollar": "30000", "setting": "both"}, 30000), ({"dollar": "4000", "methodology": "Per Diem"}, 8000),
    ({"dollar": "", "pct": "100", "gross": "50000", "methodology": "Percent of Total Billed Charges"}, 50000),
    ({"dollar": "30000", "drg": " 470 "}, 30000)])
def test_harmless_formatting_differences_still_convert(extra, value):
    assert normalize(BASE | extra, REF)["dollars_per_case"] == value


@pytest.mark.parametrize("payer, plan, family, cls", [
    ("Blue Cross Blue Shield of Massachusetts", "PPO", "Blue Cross MA", "commercial"),
    ("BCBS of MA", "Medicare HMO Blue", "Blue Cross MA", "medicare_advantage"),
    ("UHC", "Choice Plus", "UnitedHealthcare", "commercial"),
    ("BMC HealthNet Plan", "MassHealth", "WellSense", "medicaid"),
    ("Aetna", "Better Health Medicaid", "Aetna", "medicaid"),
    ("Humana", "Gold Plus HMO SNP", "Humana", "medicare_advantage"),
    ("Tricare East", "Prime", "Tricare East", "other"),
    ("Workers Compensation", "All", "Workers Compensation", "other"),
    ("United Steelworkers Fund", "PPO", "United Steelworkers Fund", "commercial"),
])
def test_unfamiliar_payer_names(payer, plan, family, cls):
    assert (payer_family(payer, plan), payer_class(payer, plan)) == (family, cls)


# ── Outlier logic ────────────────────────────────────────────────────────────

NORMAL = {"A": 18000, "B": 19000, "C": 20000, "D": 21000, "E": 22000, "F": 20500}


def detect(prices, scale=1):
    return bm.detect(pd.DataFrame([{"hospital_id": h, "drg": "470", "price": p * scale, "basis": "case_rate", "payers": 3,
                                    "medicare": 17000.0 * scale} for h, p in prices.items()])).set_index("hospital_id")


def test_unusually_low_price_is_flagged_too():
    r = detect(NORMAL | {"X": 6000}).loc["X"]
    assert r.confidence == "high" and r.deviation < 0 and "below" in r.explanation


def test_flags_do_not_depend_on_the_size_of_the_prices():
    a, b = detect(NORMAL | {"X": 60000}), detect(NORMAL | {"X": 60000}, scale=10)
    assert a.confidence.fillna("-").tolist() == b.confidence.fillna("-").tolist()


def test_an_extreme_hospital_does_not_get_normal_ones_flagged():
    assert detect(NORMAL | {"X": 2_000_000}).drop("X").confidence.isna().all()


def test_two_extreme_hospitals_do_not_hide_each_other():
    out = detect(NORMAL | {"X": 90000, "Y": 95000})
    assert out.confidence[["X", "Y"]].notna().all()


@pytest.mark.parametrize("prices", [{"A": 20000}, {"A": 20000, "B": 20000}, dict.fromkeys("ABCDEFG", 20000)])
def test_tiny_or_identical_groups_do_not_crash_or_flag(prices):
    assert detect(prices).confidence.isna().all()


# ── API: rules that must hold everywhere, and misuse ─────────────────────────

@pytest.fixture(scope="module")
def api():
    from pricing.serve import app
    return TestClient(app)


@pytest.mark.parametrize("cls", list(service.CLASSES))
def test_every_drg_has_consistent_numbers(cls):
    drgs = service.market_table().query("payer_class == @cls").drg.unique()
    for d in drgs:
        r = service.drg_detail(d, cls)
        s = r["stats"]
        assert 0 < s["min"] <= s["p25"] <= s["median"] <= s["p75"] <= s["p90"] <= s["max"], d
        assert s["min"] <= s["mean"] <= s["max"] and s["count"] == len(r["hospitals"]), d
        assert "NaN" not in json.dumps(r), d
        assert all(h["confidence"] is None or abs(h["deviation"]) >= 25 for h in r["hospitals"]), d


@pytest.mark.parametrize("path, status", [
    ("drg/999", 404), ("drg/0", 404), ("drg/%27%20OR%201=1", 404), ("drg/470?payer_class=dental", 422), ("anomalies?limit=0", 422),
    ("anomalies?limit=501", 422), ("anomalies?confidence=certain", 422), ("export?drg=4700", 422), ("export?drg=999", 404)])
def test_bad_requests_get_a_clear_error(api, path, status):
    assert api.get(f"/api/benchmark/{path}").status_code == status


@pytest.mark.parametrize("payer", ["Nobody Insurance", "'; DROP TABLE claims;--", "<script>alert(1)</script>", "\u4fdd\u9669"])
def test_unknown_payer_gives_an_empty_result(api, payer):
    r = api.get("/api/benchmark/drg/470", params={"payer": payer})
    assert r.status_code == 200 and r.json()["stats"] is None and r.json()["payers"]


def test_full_export_matches_the_dashboard_total(api):
    total = api.get("/api/benchmark/anomalies").json()["total"]
    rows = list(csv.DictReader(io.StringIO(api.get("/api/benchmark/export").text)))
    assert sum(1 for r in rows if r["Hospital"]) == total


def test_low_filter_returns_only_low_prices(api):
    items = api.get("/api/benchmark/anomalies?direction=low&limit=500").json()["items"]
    assert items and all(i["price"] < i["peer_median"] for i in items)


def test_severity_cases_really_are_inverted(api):
    items, weight = api.get("/api/benchmark/severity?limit=500").json()["items"], service.drg_table().weight
    assert items and all(i["severe_price"] < i["milder_price"] and weight[i["severe_drg"]] > weight[i["milder_drg"]] for i in items)


def test_simultaneous_requests_agree(api):
    with ThreadPoolExecutor(8) as pool:
        bodies = list(pool.map(lambda _: api.get("/api/benchmark/drg/291?state=MA").text, range(24)))
    assert len(set(bodies)) == 1


def test_benchmark_is_read_only(api):
    assert {api.request(m, "/api/benchmark/drg/470").status_code for m in ("POST", "PUT", "DELETE")} == {405}


# ── Existing MediVerify: claims, fraud scoring and provider access ───────────

def push(client, items, total=None):
    body = _VALID_RECORD_BODY | {"bill_items": items, "total_amount": total if total is not None else sum(i["total_price"] for i in items)}
    return client.post("/api/provider/records", json=body, headers=_auth(_get_token(client)))


def item(price, name="MRI Scan", qty=1, total=None):
    return {"bill_category": "Radiology", "bill_item_name": name, "quantity": qty, "unit_price": price,
            "total_price": price * qty if total is None else total}


@pytest.mark.parametrize("price, risk", [(1000, "low"), (1300, "low"), (1301, "low"), (500, "low")])
def test_single_item_scores(client, fake_db, price, risk):
    fake_db._pricing = [{"bill_item_name": "MRI Scan", "standard_price": 1000.0}]
    r = push(client, [item(price)]).json()
    assert r["fraud_risk_level"] == risk and r["fraud_score"] == (0.30 if price > 1300 else 0.05)


def test_many_overpriced_items_cap_at_critical(client, fake_db):
    fake_db._pricing = [{"bill_item_name": "MRI Scan", "standard_price": 1000.0}]
    r = push(client, [item(5000) for _ in range(10)]).json()
    assert r["fraud_score"] == 1.0 and r["fraud_risk_level"] == "critical"


def test_zero_standard_price_does_not_crash_claims(client, fake_db):
    fake_db._pricing = [{"bill_item_name": "MRI Scan", "standard_price": 0.0}]
    assert push(client, [item(1000)]).status_code == 202


def test_bill_total_that_contradicts_its_items_is_not_low_risk(client):
    r = push(client, [item(1000)], total=50000)
    assert r.status_code in (400, 422) or r.json()["fraud_risk_level"] != "low"


@pytest.mark.parametrize("items, total", [([item(1000)], 100), ([item(1000, total=50000)], 50000)])
def test_other_bills_that_do_not_add_up_are_flagged(client, fake_db, items, total):
    r = push(client, items, total).json()
    assert r["fraud_risk_level"] == "medium"
    assert "Billing mismatch" in fake_db._claims[r["claim_id"]]["ai_verification_result"]


def test_rounding_and_quantities_are_not_flagged(client):
    assert push(client, [item(33.33, qty=3), item(250, qty=2)], total=600).json()["fraud_risk_level"] == "low"


def test_a_normal_user_login_still_lasts_24_hours():
    from api.services.users_service import decode_jwt, encode_jwt
    p = decode_jwt(encode_jwt({"user_id": "u"}))
    assert p["exp"] - p["iat"] == 86_400


@pytest.mark.parametrize("bad", [item(-5), item(100, qty=0), item(100, qty=-1)])
def test_negative_or_zero_quantities_are_rejected(client, bad):
    assert push(client, [bad], total=100).status_code == 422


def test_provider_cannot_read_another_hospitals_claim(client, fake_db):
    fake_db._claims["CLAIM-x"] = {"claim_id": "CLAIM-x", "hospital_id": "HOSPITAL-other"}
    assert client.get("/api/provider/records/CLAIM-x", headers=_auth(_get_token(client))).status_code == 403


def test_edited_token_is_rejected(client):
    head, payload, sig = _get_token(client).split(".")
    data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))) | {"client_id": "HOSPITAL-other"}
    forged = base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")
    assert client.get("/api/provider/records/CLAIM-x", headers=_auth(f"{head}.{forged}.{sig}")).status_code == 401


def test_token_expires_when_the_api_says_it_will(client, monkeypatch):
    r = client.post("/api/provider/token", json={"grant_type": "client_credentials", "client_id": _TEST_CLIENT_ID,
                                                 "client_secret": "test_secret_abc"}).json()
    later = time.time() + r["expires_in"] + 60
    monkeypatch.setattr("api.services.users_service.time.time", lambda: later)
    assert client.get("/api/provider/records/CLAIM-x", headers=_auth(r["access_token"])).status_code == 401
