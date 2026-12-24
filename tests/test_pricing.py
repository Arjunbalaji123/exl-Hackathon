"""Offline tests for DRG benchmarking: parsing, conversion, statistics, detection and API."""
import json
import math
import zipfile

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from pricing import benchmark as bm
from pricing import service
from pricing.ingest import read_mrf
from pricing.market import summarise
from pricing.normalize import is_placeholder, normalize, payer_class, payer_family
from pricing.reference import base_rates

# ── Parsing ──────────────────────────────────────────────────────────────────

META = "hospital_name,last_updated_on,version\nTest,2026-01-01,3.0.0\n"


def load(path):
    rows, stats = read_mrf(path)
    return list(rows), stats


def test_tall_csv_mixed_case_headers_and_apr_drg_skipped(tmp_path):
    p = tmp_path / "t.csv"
    p.write_text("\ufeff" + META +
                 "description,code|1,code|1|type,setting,Standard_Charge|Gross,payer_name,plan_name,"
                 "standard_charge | negotiated_dollar,standard_charge|methodology\n"
                 "Hip,470,MS-DRG,inpatient,90000,Aetna,All,30000,case rate\n"
                 "Hip,3011,APR-DRG,inpatient,90000,Aetna,All,30000,case rate\n"
                 "Lab,80053,CPT,outpatient,10,Aetna,All,5,fee schedule\n", encoding="utf-8")
    rows, stats = load(p)
    assert [(r["drg"], r["dollar"], r["gross"], r["source_row"]) for r in rows] == [("470", "30000", "90000", 4)]
    assert stats["skipped_type:APR-DRG"] == 1 and stats["rows_read"] == 3 and stats["layout"] == "csv-tall"


def test_wide_csv_in_zip_one_row_per_payer_with_a_rate(tmp_path):
    p = tmp_path / "w.zip"
    head = "description,code|1,code|1|type,setting"
    for payer in ("Aetna|HMO\t", "Cigna|PPO", "Empty|None"):
        head += f",standard_charge|{payer}|negotiated_dollar,standard_charge|{payer}|methodology,count|{payer}"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("w.csv", META + head + "\nHeart,1,MS-DRG,inpatient,100000,case rate,0,5000,per diem,12,,,0\n")
    rows, stats = load(p)
    assert [(r["payer"], r["plan"], r["dollar"], r["count"]) for r in rows] == [
        ("Aetna", "HMO", "100000", "0"), ("Cigna", "PPO", "5000", "12")]
    assert stats["layout"] == "csv-wide"


def test_json_with_bom(tmp_path):
    p = tmp_path / "j.json"
    doc = {"hospital_name": "T", "last_updated_on": "2026-01-01", "version": "3.0.0", "standard_charge_information": [
        {"description": "Hip", "code_information": [{"code": "470", "type": "MS-DRG"}], "standard_charges": [
            {"setting": "inpatient", "gross_charge": 90000.5, "payers_information": [
                {"payer_name": "Aetna", "plan_name": "All", "standard_charge_percentage": 40,
                 "methodology": "percent of total billed charges"}]}]}]}
    p.write_bytes(b"\xef\xbb\xbf" + json.dumps(doc).encode())
    rows, stats = load(p)
    assert (rows[0]["pct"], rows[0]["gross"], stats["meta"]["version"]) == ("40", "90000.5", "3.0.0")


def test_non_utf8_csv_falls_back_to_windows_encoding(tmp_path):
    p = tmp_path / "c.csv"
    p.write_bytes((META + "description,code|1,code|1|type,payer_name,plan_name,standard_charge|negotiated_dollar\n"
                          "Caf\u00e9,470,MS-DRG,Aetna,All,30000\n").encode("cp1252"))
    assert load(p)[0][0]["description"] == "Caf\u00e9"


# ── Conversion to dollars per case ───────────────────────────────────────────

REF = {"470": {"gmlos": 2.0}, "001": {"gmlos": 25.8}}
BASE = {"drg": "470", "setting": "inpatient", "payer": "Aetna", "plan": "All"}
PCT = "percent of total billed charges"


@pytest.mark.parametrize("extra, status, value", [
    ({"dollar": "$30,000.00", "methodology": "case rate"}, "ok", 30000),
    ({"dollar": "4000", "methodology": "per diem"}, "ok", 8000),
    ({"pct": "40", "gross": "90000", "methodology": PCT}, "ok", 36000),
    ({"algorithm": "see contract", "median": "28000"}, "ok", 28000),
    ({"pct": "40", "median": "28000", "methodology": PCT}, "ok", 28000),
    ({"dollar": "30000", "median": "28000"}, "ok", 30000),
    ({"pct": "40", "methodology": PCT}, "percent_without_gross_charge", None),
    ({"pct": "0.4", "gross": "90000", "methodology": PCT}, "invalid_percentage", None),
    ({"pct": "120", "methodology": "other"}, "percent_of_unknown_base", None),
    ({"dollar": "0"}, "placeholder_rate", None),
    ({"dollar": "9999999"}, "placeholder_rate", None),
    ({"algorithm": "see contract"}, "algorithm_only", None),
    ({"dollar": "30000", "setting": "outpatient"}, "outpatient", None),
    ({"dollar": "30000", "drg": "3011"}, "drg_not_in_fy2026", None),
])
def test_conversion(extra, status, value):
    r = normalize(BASE | extra, REF)
    assert (r["status"], r["dollars_per_case"]) == (status, value)


def test_short_drg_codes_are_zero_padded():
    assert normalize(BASE | {"drg": "1", "dollar": "5000"}, REF)["drg"] == "001"


def test_ordinary_rates_are_not_placeholders():
    assert not is_placeholder(99999.12) and is_placeholder(999999) and is_placeholder(0.01)


@pytest.mark.parametrize("payer, plan, family, cls", [
    ("Aetna Medicare Advantage", "x", "Aetna", "medicare_advantage"),
    ("BCBS Anthem HMO/PPO", "", "Anthem", "commercial"),
    ("Blue Cross", "Comm Blue Cross MA HMO", "Blue Cross MA", "commercial"),
    ("United Healthcare", "MCRManaged United", "UnitedHealthcare", "medicare_advantage"),
    ("United Healthcare", "MCRManaged United VACCN", "UnitedHealthcare", "other"),
    ("MBHP", "MCDManaged MBHP", "Mbhp", "other"),
    ("AUTOMOBILE [10401]", "All", "Automobile", "other"),
    ("Tufts", "MassHealth ACO", "Tufts", "medicaid"),
    ("Tufts Senior Care Options", "Medicare", "Tufts", "medicare_advantage"),
])
def test_payer_mapping(payer, plan, family, cls):
    assert (payer_family(payer, plan), payer_class(payer, plan)) == (family, cls)


def test_base_rate_formula():
    std, own = base_rates(1.2, 1.1, 0.10, 0.05, 0.02, 0.03)
    operating, capital = 4456.72 * 1.2 + 2295.89, 524.15 * 1.1
    assert std == pytest.approx(operating + capital)
    assert own == pytest.approx(operating * 1.15 + capital * 1.05)


def test_market_prefers_published_rates_and_sets_aside_unit_errors():
    rows = pd.DataFrame([("h", "470", "commercial", "Aetna", b, v) for b, v in [
        ("case_rate", 30000.0), ("case_rate", 32000.0), ("allowed_median", 90000.0), ("case_rate", 500.0)]],
        columns=["hospital_id", "drg", "payer_class", "payer_family", "basis", "dollars_per_case"])
    out, implausible = summarise(rows, pd.Series({"470": 17000.0}))
    assert out[["price", "plans", "basis"]].values.tolist() == [[31000.0, 2, "case_rate"]] and implausible == 1


# ── Statistics and detection ─────────────────────────────────────────────────

def frame(prices, drg="470", basis="case_rate", payers=3):
    return pd.DataFrame([{"hospital_id": h, "drg": drg, "price": float(p), "basis": basis, "payers": payers,
                          "medicare": 17000.0} for h, p in prices.items()])


def test_spec_example_deviation_uses_the_other_hospitals():
    out = bm.detect(frame({"A": 18000, "B": 21000, "C": 32000, "D": 16500})).set_index("hospital_id")
    assert out.peer_median["C"] == 18000
    assert out.deviation["C"] == pytest.approx(77.8, abs=0.05)
    assert out.confidence.isna().all()  # three peers are too few to test


def test_describe():
    s = bm.describe([10, 20, 30, 40, 50])
    assert (s["mean"], s["median"], s["p25"], s["p75"], s["p90"], s["iqr"]) == (30, 30, 20, 40, 46, 20)


NORMAL = {"A": 18000, "B": 19000, "C": 20000, "D": 21000, "E": 22000, "F": 20500}


def test_clear_outlier_is_high_confidence_with_an_explanation():
    r = bm.detect(frame(NORMAL | {"X": 60000})).set_index("hospital_id").loc["X"]
    assert r.confidence == "high" and r.scope == "drg_specific"
    assert all(r.tests[t] for t in ("iqr", "zscore", "mad", "percentile"))
    assert "$60,000 is 3.0 times the $20,250 median of 6 other hospitals" in r.explanation and r.check_first


def test_ordinary_prices_are_not_flagged():
    assert bm.detect(frame(NORMAL)).confidence.isna().all()


def test_small_gap_among_identical_peers_is_not_flagged():
    assert bm.detect(frame(dict.fromkeys("ABCDEF", 20000) | {"X": 23000})).confidence.isna().all()


@pytest.mark.parametrize("change, expected", [({"payers": 1}, "low"), ({"basis": "allowed_median"}, "medium"),
                                              ({"basis": "percent_x_gross"}, "medium")])
def test_thin_evidence_caps_confidence(change, expected):
    out = bm.detect(frame(NORMAL | {"X": 60000}, **change)).set_index("hospital_id")
    assert out.confidence["X"] == expected


def test_one_payer_view_is_not_penalised_for_having_one_payer():
    out = bm.detect(frame(NORMAL | {"X": 60000}, payers=1), single_payer=True).set_index("hospital_id")
    assert out.confidence["X"] == "high"


def test_hospital_wide_gap_is_one_pattern_but_a_specific_spike_still_shows():
    many = pd.concat([frame(NORMAL | {"X": 60000}, drg=f"{d:03d}") for d in range(30)]
                     + [frame(NORMAL | {"X": 200000}, drg="900")])
    x = bm.detect(many).query("hospital_id == 'X'").set_index("drg")
    assert (x.scope[x.index != "900"] == "hospital_wide").all() and x.confidence[x.index != "900"].isna().all()
    assert x.confidence["900"] == "high"


def test_isolation_forest_alone_never_flags():
    assert bm.confidence({"iqr": False, "zscore": False, "mad": False, "percentile": True, "isolation_forest": True}) is None


def test_severity_inversion_uses_published_rates_only():
    drgs = pd.DataFrame({"title": ["HEART FAILURE WITH MCC", "HEART FAILURE WITHOUT CC/MCC"], "weight": [1.3, 0.6]}, index=["291", "293"])
    rows = [("h", "Aetna", "291", 9000.0, "case_rate"), ("h", "Aetna", "293", 15000.0, "case_rate"),
            ("h", "Cigna", "291", 9000.0, "allowed_median"), ("h", "Cigna", "293", 15000.0, "allowed_median"),
            ("h", "Tufts", "291", 9000.0, "percent_x_gross"), ("h", "Tufts", "293", 15000.0, "percent_x_gross")]
    found = bm.severity_inversions(pd.DataFrame(rows, columns=["hospital_id", "payer", "drg", "price", "basis"]), drgs)
    assert [(f["payer"], f["severe_drg"], f["gap"]) for f in found] == [("Aetna", "291", 6000.0)]


# ── API, against the committed dataset ───────────────────────────────────────

@pytest.fixture(scope="module")
def client():
    from pricing.serve import app
    return TestClient(app)


def test_api_drg_is_consistent_and_anonymous(client):
    r = client.get("/api/benchmark/drg/470")
    d = r.json()
    assert r.status_code == 200 and d["stats"]["count"] == len(d["hospitals"]) >= 6
    assert sum(b["count"] for b in d["histogram"]) == len(d["prices"])
    top = d["hospitals"][0]
    assert top["price"] == d["stats"]["max"]
    assert math.isclose(top["deviation"], (top["price"] / top["peer_median"] - 1) * 100, abs_tol=0.02)


def test_api_never_returns_hospital_names(client):
    table = service.hospital_table()
    secrets = [s.lower() for s in [*table.name, *table.cms_name]] + [f'"{i}"' for i in table.index] + [str(c) for c in table.ccn]
    for path in ("options", "drg/470", "anomalies?limit=500", "severity", "quality", "evaluation", "export", "export?drg=470"):
        body = client.get(f"/api/benchmark/{path}").text.lower()
        assert not [s for s in secrets if s in body], path


def test_api_filters(client):
    d = client.get("/api/benchmark/drg/470", params={"state": "MA", "payer": "Unicare"}).json()
    assert {h["state"] for h in d["hospitals"]} == {"MA"} and {p["payer"] for p in d["prices"]} == {"Unicare"}
    assert len(d["payers"]) > 1  # the payer chart still shows the others


def test_api_anomalies_filter_and_order(client):
    d = client.get("/api/benchmark/anomalies", params={"direction": "high", "confidence": "medium"}).json()
    assert d["items"] and all(i["confidence"] == "medium" and i["deviation"] >= 25 and i["explanation"] for i in d["items"])


def test_api_export_and_errors(client):
    r = client.get("/api/benchmark/export", params={"drg": "470"})
    assert r.headers["content-type"].startswith("text/csv") and r.text.startswith("DRG,Description,Hospital")
    assert "does not prove" in r.text
    assert client.get("/api/benchmark/drg/abc").status_code == 404
    assert client.get("/api/benchmark/drg/470", params={"size": "huge"}).status_code == 422
    empty = client.get("/api/benchmark/drg/470", params={"state": "ZZ"})
    assert empty.status_code == 200 and empty.json()["stats"] is None


# ── Yearly gap and the planted-mistake test ──

def test_yearly_gap_uses_the_hospitals_medicare_stays_and_the_national_mix(client):
    import csv
    drg = {r["drg"]: int(r["us_stays"]) for r in csv.DictReader(open("data/reference/drg.csv"))}
    stays = {r["hospital_id"]: int(r["medicare_stays"]) for r in csv.DictReader(open("data/reference/hospitals.csv"))}
    by_label = {label: stays[h] for h, label in service.hospital_table().label.items()}
    d = client.get("/api/benchmark/anomalies", params={"sort": "impact", "limit": 500}).json()
    assert len(d["items"]) == d["total"]
    for i in d["items"]:
        want = by_label[i["label"]] * drg[i["drg"]] / sum(drg.values())
        assert i["est_stays"] == pytest.approx(want, abs=0.006)
        assert i["yearly_gap"] == pytest.approx(abs(i["price"] - i["peer_median"]) * want, rel=1e-3, abs=1)
    gaps = [i["yearly_gap"] for i in d["items"]]
    assert gaps == sorted(gaps, reverse=True)
    assert d["yearly_high"] == pytest.approx(sum(i["yearly_gap"] for i in d["items"] if i["deviation"] > 0), abs=1)
    other = client.get("/api/benchmark/anomalies", params={"sort": "confidence", "limit": 500}).json()
    assert {(i["label"], i["drg"]) for i in other["items"]} == {(i["label"], i["drg"]) for i in d["items"]}


def test_planted_mistake_results_are_complete_and_repeatable(client):
    from pricing import evaluate
    d = client.get("/api/benchmark/evaluation").json()
    assert [len(v["rows"]) for v in d["views"]] == [len(evaluate.MISTAKES)] * 2
    for r in [r for v in d["views"] for r in v["rows"]]:
        assert r["planted"] >= 200 and r["range"][0] <= r["caught_pct"] <= r["range"][1]
        assert r["caught_pct"] == round(100 * r["caught"] / r["planted"], 1)
    job = ("whole hospital", "x3", 3, 0)
    assert evaluate.run(job) == evaluate.run(job)


def test_wilson_range_matches_published_values():
    from pricing.evaluate import wilson
    assert wilson(10, 10) == [72.2, 100.0] and wilson(0, 10) == [0.0, 27.8] and wilson(50, 100) == [40.4, 59.6]
