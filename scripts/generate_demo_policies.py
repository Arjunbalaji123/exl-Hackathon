"""
scripts/generate_demo_policies.py — Generates 3 synthetic payer policy PDFs
and sample claims for the MediVerify Policy Intelligence hackathon demo.

Contains NO real patient or insurer data.
"""
from __future__ import annotations

import json
from pathlib import Path

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

OUT_DIR = Path(__file__).resolve().parent.parent / "demo_data"

DEMO_POLICIES = [
    {
        "filename": "apex_health_gold_2026.pdf",
        "title": "Apex Synthetic Health — Gold Hospitalization Policy",
        "pages": [
            [
                (15, "Payer: Apex Synthetic Health"),
                (11, "Policy Name: Gold Hospitalization Policy"),
                (11, "Policy Number: APX-2026-101"),
                (11, "Policy Version: 1.0"),
                (11, "Effective Date: 2026-01-01"),
                (11, "Expiration Date: 2026-12-31"),
                (11, "Policy Category: Inpatient Hospitalization"),
                (11, "Applicable Plan: Gold PPO"),
                (11, "Geographic Applicability: National"),
                (13, "SECTION 1: COVERAGE & AUTHORIZATION"),
                (11, "Joint Replacement under MS-DRG 470 is covered up to a maximum reimbursement of USD 20,000 per claim."),
                (11, "Prior authorization is required for Joint Replacement."),
                (11, "Hospital stay must be medically necessary with a maximum length of stay of 7 days."),
            ],
            [
                (13, "SECTION 2: FINANCIAL CONDITIONS, EXCLUSIONS & FILING"),
                (11, "Annual deductible is USD 1,500 and specialist copayment is USD 75 with coinsurance of 20%."),
                (11, "Cosmetic procedures and experimental treatments are explicitly excluded and not covered."),
                (11, "Claims must be submitted within 90 days of discharge with discharge summary and itemized bill."),
            ],
        ],
    },
    {
        "filename": "horizon_care_premier_2026.pdf",
        "title": "Horizon Synthetic Care — Premier Inpatient Plan",
        "pages": [
            [
                (15, "Payer: Horizon Synthetic Care"),
                (11, "Policy Name: Premier Inpatient Plan"),
                (11, "Policy Number: HSC-2026-202"),
                (11, "Policy Version: 2.0"),
                (11, "Effective Date: 2026-01-01"),
                (11, "Expiration Date: 2026-12-31"),
                (13, "SECTION 1: COVERAGE & AUTHORIZATION"),
                (11, "Joint Replacement under DRG 470 is covered up to a maximum reimbursement of USD 25,000 per claim."),
                (11, "Prior authorization is required for Joint Replacement; emergency cases are exempt in an emergency."),
                (11, "Hospital stay must be medically necessary with a maximum length of stay of 10 days."),
            ],
            [
                (13, "SECTION 2: FINANCIAL CONDITIONS, EXCLUSIONS & FILING"),
                (11, "Annual deductible is USD 1,000 and specialist copayment is USD 50 with coinsurance of 15%."),
                (11, "Cosmetic procedures are explicitly excluded and not covered."),
                (11, "Claims must be submitted within 120 days of discharge with discharge summary, itemized bill, and operative report."),
            ],
        ],
    },
    {
        "filename": "vanguard_shield_standard_2026.pdf",
        "title": "Vanguard Synthetic Shield — Standard Coverage Policy",
        "pages": [
            [
                (15, "Payer: Vanguard Synthetic Shield"),
                (11, "Policy Name: Standard Coverage Policy"),
                (11, "Policy Number: VSS-2026-303"),
                (11, "Policy Version: 1.2"),
                (11, "Effective Date: 2026-01-01"),
                (11, "Expiration Date: 2026-12-31"),
                (13, "SECTION 1: COVERAGE & AUTHORIZATION"),
                (11, "Joint Replacement under DRG 470 is covered provided that prior authorization is obtained, up to USD 18,000 per claim."),
                (11, "Cataract Surgery is covered up to a maximum reimbursement of USD 4,500 per claim."),
            ],
            [
                (13, "SECTION 2: FINANCIAL CONDITIONS, EXCLUSIONS & FILING"),
                (11, "Annual deductible is USD 2,000 and specialist copayment is USD 100 with coinsurance of 25%."),
                (11, "Cosmetic surgery and experimental treatments are excluded and not covered."),
                (11, "Claims must be submitted within 60 days of discharge with discharge summary and itemized bill."),
            ],
        ],
    },
]

SAMPLE_CLAIMS = [
    {
        "claim_id": "CLM-DEMO-001",
        "description": "Exceeds Apex USD 20,000 limit and missing prior auth",
        "payer_name": "Apex Synthetic Health",
        "procedure_name": "Joint Replacement",
        "drg_code": "DRG-470",
        "claimed_amount": 24500.0,
        "currency": "USD",
        "service_date": "2026-02-10",
        "submission_date": "2026-03-05",
        "prior_authorization_provided": False,
        "submitted_documents": ["Discharge Summary", "Itemized Bill"],
    },
    {
        "claim_id": "CLM-DEMO-002",
        "description": "Compliant claim under Horizon USD 25,000 limit",
        "payer_name": "Horizon Synthetic Care",
        "procedure_name": "Joint Replacement",
        "drg_code": "DRG-470",
        "claimed_amount": 22000.0,
        "currency": "USD",
        "service_date": "2026-02-10",
        "submission_date": "2026-03-15",
        "prior_authorization_provided": True,
        "submitted_documents": ["Discharge Summary", "Itemized Bill", "Operative Report"],
    },
    {
        "claim_id": "CLM-DEMO-003",
        "description": "Explicitly excluded cosmetic procedure",
        "payer_name": "Apex Synthetic Health",
        "procedure_name": "Cosmetic Procedures",
        "claimed_amount": 6000.0,
        "currency": "USD",
        "service_date": "2026-03-01",
        "submission_date": "2026-03-10",
        "prior_authorization_provided": False,
        "submitted_documents": ["Itemized Bill"],
    },
]


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for spec in DEMO_POLICIES:
        out_path = OUT_DIR / spec["filename"]
        c = canvas.Canvas(str(out_path), pagesize=letter)
        _, height = letter
        for page_idx, lines in enumerate(spec["pages"], start=1):
            c.setFont("Helvetica", 8)
            c.drawString(45, height - 30, f"{spec['title']} — SYNTHETIC DEMO DOCUMENT")
            y = height - 65
            for sz, text in lines:
                c.setFont("Helvetica-Bold" if sz >= 13 else "Helvetica", sz)
                c.drawString(45, y, text)
                y -= sz + 11
            c.setFont("Helvetica", 8)
            c.drawString(45, 30, f"Page {page_idx} of {len(spec['pages'])}")
            c.showPage()
        c.save()
        print(f"Created {out_path}")

    claims_path = OUT_DIR / "sample_claims.json"
    claims_path.write_text(json.dumps(SAMPLE_CLAIMS, indent=2), encoding="utf-8")
    print(f"Created {claims_path}")


if __name__ == "__main__":
    main()
