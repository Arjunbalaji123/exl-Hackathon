"""
tests/eval_extraction_metrics.py — Real measured Phase 2 + Phase 3 evaluation script.

Generates 3 labeled synthetic payer policy PDFs (no real patient data), runs the
actual PDF text extractor + deterministic clause extractor + Stage 3 validator,
and prints MEASURED precision, recall, F1-score, metadata accuracy, numeric
accuracy, source citation accuracy, unsupported extraction rate, and latency.
"""
from __future__ import annotations

import io
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from api.services.clause_validator import validate_clauses
from api.services.deterministic_extractor import (
    extract_clauses_deterministic,
    extract_metadata_deterministic,
)
from api.services.pdf_extractor import extract_pdf_text

# Manually labeled ground-truth synthetic dataset
EVAL_DOCS: List[Dict] = [
    {
        "payer": "Apex Synthetic Health",
        "policy_number": "APX-2026-101",
        "effective_date": "2026-01-01",
        "lines": [
            (11, "Payer: Apex Synthetic Health"),
            (11, "Policy Number: APX-2026-101"),
            (11, "Effective Date: 2026-01-01"),
            (14, "SECTION 1: COVERAGE"),
            (11, "Joint Replacement under DRG 470 is covered up to a maximum reimbursement of USD 20,000 per claim."),
            (11, "Prior authorization is required for Joint Replacement."),
            (11, "Cosmetic procedures are explicitly excluded and not covered."),
            (11, "Claims must be submitted within 90 days of discharge."),
        ],
        "expected": [
            {"key": "joint_cov", "procedure": "Joint Replacement", "status": "covered", "amount": 20000.0, "drg": "DRG-470"},
            {"key": "joint_auth", "procedure": "Joint Replacement", "prior_auth": True},
            {"key": "cosmetic_excl", "procedure": "Cosmetic Procedures", "status": "excluded"},
            {"key": "deadline", "deadline_days": 90},
        ],
    },
    {
        "payer": "Horizon Synthetic Care",
        "policy_number": "HSC-2026-202",
        "effective_date": "2026-02-01",
        "lines": [
            (11, "Payer: Horizon Synthetic Care"),
            (11, "Policy Number: HSC-2026-202"),
            (11, "Effective Date: 2026-02-01"),
            (14, "SECTION 1: COVERAGE & LIMITS"),
            (11, "Joint Replacement under DRG 470 is covered up to a maximum reimbursement of USD 25,000 per claim."),
            (11, "Prior authorization is required; emergency cases are exempt in an emergency."),
            (11, "Experimental treatments are explicitly excluded."),
            (11, "Claims must be submitted within 120 days of discharge."),
        ],
        "expected": [
            {"key": "joint_cov", "procedure": "Joint Replacement", "status": "covered", "amount": 25000.0, "drg": "DRG-470"},
            {"key": "joint_auth", "prior_auth": True, "emergency_exception": True},
            {"key": "exp_excl", "procedure": "Experimental Treatments", "status": "excluded"},
            {"key": "deadline", "deadline_days": 120},
        ],
    },
    {
        "payer": "Vanguard Synthetic Shield",
        "policy_number": "VSS-2026-303",
        "effective_date": "2026-03-01",
        "lines": [
            (11, "Payer: Vanguard Synthetic Shield"),
            (11, "Policy Number: VSS-2026-303"),
            (11, "Effective Date: 2026-03-01"),
            (14, "SECTION 1: BENEFITS & EXCLUSIONS"),
            (11, "Cataract Surgery is covered up to a maximum reimbursement of USD 4,500 per claim."),
            (11, "Annual deductible is USD 1,000 and specialist copayment is USD 50."),
            (11, "Cosmetic surgery is excluded and not covered."),
            (11, "Claims must be submitted within 60 days with discharge summary and itemized bill."),
        ],
        "expected": [
            {"key": "cataract_cov", "procedure": "Cataract Surgery", "status": "covered", "amount": 4500.0},
            {"key": "financial", "deductible": 1000.0, "copayment": 50.0},
            {"key": "cosmetic_excl", "procedure": "Cosmetic Surgery", "status": "excluded"},
            {"key": "deadline", "deadline_days": 60},
        ],
    },
]


def _render_pdf(lines) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    _, height = letter
    y = height - 60
    for sz, text in lines:
        c.setFont("Helvetica-Bold" if sz >= 14 else "Helvetica", sz)
        c.drawString(45, y, text)
        y -= sz + 12
    c.showPage()
    c.save()
    return buf.getvalue()


def _matches(clause, exp: Dict) -> bool:
    if "procedure" in exp and (clause.procedure_name or "").lower() != exp["procedure"].lower():
        return False
    if "status" in exp and clause.coverage_status.value != exp["status"]:
        return False
    if "prior_auth" in exp and clause.prior_authorization is not exp["prior_auth"]:
        return False
    if "emergency_exception" in exp and clause.emergency_exception is not exp["emergency_exception"]:
        return False
    if "deadline_days" in exp and clause.submission_deadline_days != exp["deadline_days"]:
        return False
    if "deductible" in exp and clause.deductible != exp["deductible"]:
        return False
    return True


def main() -> None:
    tp = 0
    fn = 0
    total_clauses = 0
    grounded_citations = 0
    unsupported = 0
    meta_correct = 0
    meta_total = 0
    num_correct = 0
    num_total = 0
    latencies: List[float] = []

    with tempfile.TemporaryDirectory() as td:
        for idx, doc_spec in enumerate(EVAL_DOCS, start=1):
            pdf_path = Path(td) / f"eval_{idx}.pdf"
            pdf_path.write_bytes(_render_pdf(doc_spec["lines"]))

            t0 = time.perf_counter()
            pdf_res = extract_pdf_text(pdf_path)
            seg_dicts = [
                {
                    "page_number": s.page_number,
                    "segment_index": s.segment_index,
                    "section_heading": s.section_heading,
                    "text_content": s.text_content,
                    "raw_text": s.raw_text,
                    "bbox": s.bbox,
                    "extraction_method": s.extraction_method,
                    "is_scanned_page": s.is_scanned_page,
                }
                for s in pdf_res.segments
            ]
            meta = extract_metadata_deterministic(seg_dicts)
            clauses = extract_clauses_deterministic(seg_dicts)
            clauses, summary = validate_clauses(
                clauses, seg_dicts, page_count=pdf_res.page_count, extracted_metadata=meta
            )
            latencies.append((time.perf_counter() - t0) * 1000.0)

            # Metadata accuracy
            for field_name, expected_val in (
                ("detected_payer_name", doc_spec["payer"]),
                ("detected_policy_number", doc_spec["policy_number"]),
                ("detected_effective_date", doc_spec["effective_date"]),
            ):
                meta_total += 1
                if getattr(meta, field_name) == expected_val:
                    meta_correct += 1

            total_clauses += len(clauses)
            grounded_citations += summary.grounded_count
            unsupported += summary.unverified_count

            for exp in doc_spec["expected"]:
                matched = next((c for c in clauses if _matches(c, exp)), None)
                if matched:
                    tp += 1
                    if "amount" in exp:
                        num_total += 1
                        if matched.reimbursement_limit == exp["amount"]:
                            num_correct += 1
                    if "copayment" in exp:
                        num_total += 1
                        if matched.copayment == exp["copayment"]:
                            num_correct += 1
                    if "deductible" in exp:
                        num_total += 1
                        if matched.deductible == exp["deductible"]:
                            num_correct += 1
                    if "deadline_days" in exp:
                        num_total += 1
                        if matched.submission_deadline_days == exp["deadline_days"]:
                            num_correct += 1
                else:
                    fn += 1

    fp = max(0, total_clauses - tp)
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0

    print("=== MEASURED SYNTHETIC EVALUATION (Phase 2 + Phase 3 Deterministic Pipeline) ===")
    print(f"Documents evaluated         : {len(EVAL_DOCS)}")
    print(f"Expected labeled clauses    : {tp + fn}")
    print(f"Extracted clauses           : {total_clauses}")
    print(f"TP / FP / FN                : {tp} / {fp} / {fn}")
    print(f"Clause precision            : {precision:.3f}")
    print(f"Clause recall               : {recall:.3f}")
    print(f"Clause F1-score             : {f1:.3f}")
    print(f"Metadata accuracy           : {meta_correct}/{meta_total} ({meta_correct/meta_total:.3f})")
    print(f"Numeric value accuracy      : {num_correct}/{num_total} ({num_correct/num_total:.3f})")
    print(f"Source citation grounded    : {grounded_citations}/{total_clauses} ({grounded_citations/total_clauses:.3f})")
    print(f"Unsupported extraction rate : {unsupported}/{total_clauses} ({unsupported/total_clauses:.3f})")
    print(f"Avg latency / document      : {sum(latencies)/len(latencies):.1f} ms")


if __name__ == "__main__":
    main()
