from __future__ import annotations

import gzip
import json

from api.services.mrf_service import (
    classify_and_extract,
    parse_and_normalize,
)


def test_json_cms_negotiated_rate_is_normalized():
    payload = {
        "hospital_name": "ABC General Hospital",
        "version": "2.0.0",
        "standard_charge_information": [
            {
                "description": "Major joint replacement",
                "billing_code": "470",
                "billing_code_type": "MS-DRG",
                "negotiated_rates": [
                    {
                        "payer_name": "United Health",
                        "plan_name": "PPO",
                        "negotiated_prices": [
                            {
                                "setting": "inpatient",
                                "negotiated_dollar": 18500,
                            }
                        ],
                    }
                ],
            }
        ],
    }
    file_record = {"id": "MRF-TEST", "hospital_name": "ABC General Hospital"}
    records, quality = parse_and_normalize(payload, file_record, "JSON")

    assert records
    assert records[0]["billing_code"] == "470"
    assert records[0]["drg_code"] == "470"
    assert records[0]["payer_name"] == "UnitedHealthcare"
    assert records[0]["price_representation"] == "dollar"
    assert records[0]["price_amount"] == 18500.0
    assert records[0]["is_benchmark_eligible"] is True
    assert quality["total_records"] == 1


def test_csv_tall_and_gzip_detection():
    csv_text = (
        "hospital_name,payer_name,plan_name,billing_code,billing_code_type,"
        "description,setting,price_type,price,-1\n"
        "Test Hospital,Cigna,Choice,470,MS-DRG,Joint Replacement,inpatient,"
        "payer_negotiated,19000,-1\n"
    ).replace(",-1\n", "\n")
    gzip_bytes = gzip.compress(csv_text.encode("utf-8"))
    file_type, payload = classify_and_extract("hospital.csv.gz", gzip_bytes)

    assert file_type == "CSV"
    assert isinstance(payload, list)
    assert payload[0]["billing_code"] == "470"


def test_placeholder_price_is_preserved_as_a_warning():
    payload = [
        {
            "hospital_name": "Test Hospital",
            "payer_name": "Aetna",
            "plan_name": "PPO",
            "billing_code": "470",
            "billing_code_type": "MS-DRG",
            "price_type": "payer_negotiated",
            "price": "-1",
            "setting": "inpatient",
        }
    ]
    file_record = {"id": "MRF-NEG", "hospital_name": "Test Hospital"}
    records, quality = parse_and_normalize(payload, file_record, "JSON")

    assert records
    assert records[0]["validation_status"] == "WARNING"
    assert records[0]["price_amount"] is None
    assert quality["total_records"] == 1
