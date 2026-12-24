"""
tests/test_policy_qa_audit.py — Comprehensive Senior QA / AI-ML Audit Suite.

Executes real tests against the actual Policy Intelligence services, FastAPI
endpoints, PDF extractor, deterministic clause extractor, comparison engine,
and claim validation engine. Does NOT hardcode passing results — tests real
expected behavior and records exact actual outputs for the QA report.
"""
from __future__ import annotations

import concurrent.futures
import io
import secrets
import time
import tracemalloc
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from pypdf import PdfWriter
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet

from api.dependencies import (
    get_clause_extraction_service,
    get_current_user,
    get_policy_comparison_service,
    get_policy_review_service,
    get_policy_service,
    get_policy_validation_service,
)
from api.main import create_app
from api.services.clause_extraction_service import ClauseExtractionService
from api.services.deterministic_extractor import (
    extract_clauses_deterministic,
    extract_metadata_deterministic,
)
from api.services.pdf_extractor import extract_pdf_text
from api.services.policy_comparison_service import PolicyComparisonService
from api.services.policy_review_service import PolicyReviewService
from api.services.policy_service import PolicyService, sanitize_filename
from api.services.policy_validation_service import PolicyValidationService
from ledger.audit import AuditLogger
from ledger.settings import Settings
from tests.test_policy_phases4_6 import InMemoryFullStore


# ---------------------------------------------------------------------------
# Synthetic PDF Builders
# ---------------------------------------------------------------------------

def _simple_pdf(pages_lines: list[list[tuple[int, str]]]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    _, h = letter
    for p_idx, lines in enumerate(pages_lines, start=1):
        c.setFont("Helvetica", 8)
        c.drawString(45, h - 25, "SYNTHETIC QA POLICY DOCUMENT")
        y = h - 60
        for sz, text in lines:
            c.setFont("Helvetica-Bold" if sz >= 13 else "Helvetica", sz)
            c.drawString(45, y, text)
            y -= sz + 11
            if y < 60:
                break
        c.setFont("Helvetica", 8)
        c.drawString(45, 30, f"Page {p_idx} of {len(pages_lines)}")
        c.showPage()
    c.save()
    return buf.getvalue()


def _table_pdf() -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter)
    styles = getSampleStyleSheet()
    elems = [
        Paragraph("Payer: TableQA Synthetic Health", styles["Heading2"]),
        Paragraph("Policy Number: TQA-2026-001", styles["Normal"]),
        Paragraph("Effective Date: 2026-01-01", styles["Normal"]),
        Spacer(1, 12),
        Paragraph("DRG Reimbursement Schedule", styles["Heading3"]),
    ]
    data = [
        ["DRG Code", "Procedure", "Prior Auth", "Max Reimbursement"],
        ["DRG-470", "Joint Replacement", "Required", "USD 12,000"],
        ["DRG-291", "Heart Failure", "Not Required", "USD 8,500"],
    ]
    t = Table(data)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
    ]))
    elems.append(t)
    doc.build(elems)
    return buf.getvalue()


def _blank_page_pdf() -> bytes:
    buf = io.BytesIO()
    w = PdfWriter()
    w.add_blank_page(width=612, height=792)
    w.write(buf)
    return buf.getvalue()


def _scanned_pdf() -> bytes:
    img = Image.new("RGB", (600, 300), "white")
    ImageDraw.Draw(img).rectangle([10, 10, 590, 290], outline="black", width=3)
    ib = io.BytesIO()
    img.save(ib, format="PNG")
    ib.seek(0)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.drawImage(ImageReader(ib), 50, 350, width=500, height=250)
    c.showPage()
    c.save()
    return buf.getvalue()


def _build_env(tmp_path: Path, max_mb: int = 2, use_real_auth: bool = False):
    storage_dir = tmp_path / "qa_storage"
    settings = Settings(
        jwt_secret_key=secrets.token_hex(32),
        policy_storage_dir=str(storage_dir),
        policy_max_file_size_mb=max_mb,
        policy_ocr_enabled=False,
        policy_llm_provider="",
        policy_llm_api_key="",
        policy_llm_allow_external_docs=False,
    )
    store = InMemoryFullStore()
    audit_logger = AuditLogger(store)
    p_svc = PolicyService(db=store, audit_logger=audit_logger, settings=settings)
    p_svc._repo = store  # type: ignore[assignment]
    c_svc = ClauseExtractionService(db=store, audit_logger=audit_logger, settings=settings)
    c_svc._repo = store  # type: ignore[assignment]
    r_svc = PolicyReviewService(db=store, audit_logger=audit_logger)
    r_svc._repo = store  # type: ignore[assignment]
    m_svc = PolicyComparisonService(db=store, audit_logger=audit_logger)
    m_svc._repo = store  # type: ignore[assignment]
    v_svc = PolicyValidationService(db=store, audit_logger=audit_logger)
    v_svc._repo = store  # type: ignore[assignment]

    user_holder = {
        "user": {
            "user_id": "INSURER-QA",
            "email": "insurer@qa.local",
            "user_type": "insurer",
            "full_name": "QA Insurer",
            "is_verified": True,
        }
    }

    from ledger.blockchain import BlockchainLedger
    from ledger.db import Database

    app = create_app()
    app.dependency_overrides[get_policy_service] = lambda: p_svc
    app.dependency_overrides[get_clause_extraction_service] = lambda: c_svc
    app.dependency_overrides[get_policy_review_service] = lambda: r_svc
    app.dependency_overrides[get_policy_comparison_service] = lambda: m_svc
    app.dependency_overrides[get_policy_validation_service] = lambda: v_svc
    if not use_real_auth:
        app.dependency_overrides[get_current_user] = lambda: user_holder["user"]

    ctx = (
        patch.object(Database, "connect", lambda self: None),
        patch.object(Database, "close", lambda self: None),
        patch.object(BlockchainLedger, "chain_length", lambda self: 0),
    )
    return app, store, storage_dir, user_holder, ctx


@pytest.fixture
def qa_env(tmp_path: Path):
    app, store, storage_dir, user_holder, ctx = _build_env(tmp_path, max_mb=1)
    with ctx[0], ctx[1], ctx[2]:
        with TestClient(app) as client:
            yield client, store, storage_dir, user_holder


@pytest.fixture
def qa_env_real_auth(tmp_path: Path):
    app, store, storage_dir, user_holder, ctx = _build_env(tmp_path, max_mb=1, use_real_auth=True)
    with ctx[0], ctx[1], ctx[2]:
        with TestClient(app) as client:
            yield client, store, storage_dir


# ---------------------------------------------------------------------------
# PHASE 2: DOCUMENT UPLOAD QA (TC01–TC10)
# ---------------------------------------------------------------------------

class TestPhase2DocumentUploadQA:
    def test_tc01_valid_pdf_upload(self, qa_env):
        client, _, storage_dir, _ = qa_env
        pdf = _simple_pdf([[(11, "Payer: Alpha QA"), (11, "Joint Replacement is covered up to USD 10,000.")]])
        r = client.post(
            "/api/policies/upload",
            files={"file": ("alpha.pdf", pdf, "application/pdf")},
            data={"payer_name": "Alpha QA", "policy_name": "Valid Policy"},
        )
        assert r.status_code == 201
        assert r.json()["document"]["processing_status"] == "extracted"
        assert len(list(storage_dir.glob("*.pdf"))) == 1

    def test_tc02_empty_zero_byte_and_blank_pdf(self, qa_env):
        client, _, _, _ = qa_env
        r0 = client.post(
            "/api/policies/upload",
            files={"file": ("zero.pdf", b"", "application/pdf")},
            data={"payer_name": "QA", "policy_name": "Zero Byte"},
        )
        assert r0.status_code == 400
        rb = client.post(
            "/api/policies/upload",
            files={"file": ("blank.pdf", _blank_page_pdf(), "application/pdf")},
            data={"payer_name": "QA", "policy_name": "Blank Page"},
        )
        assert rb.status_code == 201
        assert rb.json()["document"]["page_count"] == 1
        assert rb.json()["extraction_job"]["empty_pages"] == 1

    def test_tc03_corrupted_pdf(self, qa_env):
        client, _, _, _ = qa_env
        r = client.post(
            "/api/policies/upload",
            files={"file": ("bad.pdf", b"%PDF-1.4 BROKEN_XREF_%%%garbage", "application/pdf")},
            data={"payer_name": "QA", "policy_name": "Corrupt"},
        )
        assert r.status_code == 201
        assert r.json()["document"]["processing_status"] == "failed"
        assert "corrupted" in r.json()["document"]["error_message"].lower()

    @pytest.mark.parametrize("fname,ctype", [
        ("policy.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        ("notes.txt", "text/plain"),
        ("scan.jpg", "image/jpeg"),
    ])
    def test_tc04_unsupported_formats(self, qa_env, fname, ctype):
        client, _, _, _ = qa_env
        r = client.post(
            "/api/policies/upload",
            files={"file": (fname, b"dummy content", ctype)},
            data={"payer_name": "QA", "policy_name": "Unsupported"},
        )
        assert r.status_code == 400

    def test_tc05_multipage_pdf(self, qa_env):
        client, _, _, _ = qa_env
        pages = [[(12, f"SECTION {i}: RULES"), (11, f"Coverage detail for page {i}.")] for i in range(1, 6)]
        r = client.post(
            "/api/policies/upload",
            files={"file": ("multi5.pdf", _simple_pdf(pages), "application/pdf")},
            data={"payer_name": "QA", "policy_name": "5 Page Policy"},
        )
        assert r.status_code == 201
        assert r.json()["document"]["page_count"] == 5

    def test_tc06_duplicate_document(self, qa_env):
        client, _, _, _ = qa_env
        pdf = _simple_pdf([[(11, "Unique policy text 12345.")]])
        r1 = client.post("/api/policies/upload", files={"file": ("a.pdf", pdf, "application/pdf")}, data={"payer_name": "QA", "policy_name": "A"})
        r2 = client.post("/api/policies/upload", files={"file": ("b.pdf", pdf, "application/pdf")}, data={"payer_name": "QA", "policy_name": "B"})
        assert r1.status_code == 201
        assert r2.status_code == 409

    def test_tc07_long_filename(self, qa_env):
        client, _, _, _ = qa_env
        long_name = ("a" * 280) + ".pdf"
        r = client.post(
            "/api/policies/upload",
            files={"file": (long_name, _simple_pdf([[(11, "Long filename test.")]]), "application/pdf")},
            data={"payer_name": "QA", "policy_name": "Long Name"},
        )
        assert r.status_code == 201
        stored = r.json()["document"]["original_filename"]
        assert len(stored) <= 180
        assert stored.endswith(".pdf")

    def test_tc08_oversized_pdf(self, qa_env):
        client, _, _, _ = qa_env
        huge = b"%PDF-1.4\n" + (b"x" * (1024 * 1024 + 5000))
        r = client.post(
            "/api/policies/upload",
            files={"file": ("big.pdf", huge, "application/pdf")},
            data={"payer_name": "QA", "policy_name": "Oversized"},
        )
        assert r.status_code == 413

    def test_tc09_missing_file(self, qa_env):
        client, _, _, _ = qa_env
        r = client.post("/api/policies/upload", data={"payer_name": "QA", "policy_name": "No File"})
        assert r.status_code == 422

    def test_tc10_missing_required_metadata_fields(self, qa_env):
        client, _, _, _ = qa_env
        r = client.post(
            "/api/policies/upload",
            files={"file": ("x.pdf", _simple_pdf([[(11, "Test.")]]), "application/pdf")},
            data={"payer_name": "   ", "policy_name": "Valid"},
        )
        assert r.status_code == 422


# ---------------------------------------------------------------------------
# PHASE 3 & 4: TEXT + CLAUSE EXTRACTION QA (TC11–TC20 + Age/Frequency)
# ---------------------------------------------------------------------------

class TestPhase3And4ExtractionQA:
    def test_tc11_single_page_full_metadata(self, qa_env):
        client, _, _, _ = qa_env
        pdf = _simple_pdf([[
            (13, "Payer: Beta Health"),
            (11, "Policy Name: Standard Inpatient"),
            (11, "Policy Number: BH-2026-09"),
            (11, "Effective Date: 2026-01-01"),
            (11, "Expiration Date: 2026-12-31"),
            (11, "Joint Replacement under DRG 470 is covered up to a maximum reimbursement of USD 12,000 per claim."),
            (11, "Prior authorization is required for Joint Replacement."),
            (11, "Cosmetic procedures are explicitly excluded and not covered."),
        ]])
        up = client.post("/api/policies/upload", files={"file": ("tc11.pdf", pdf, "application/pdf")}, data={"payer_name": "Beta Health", "policy_name": "Standard Inpatient"})
        pid = up.json()["document"]["document_id"]
        ext = client.post(f"/api/policies/{pid}/extract-clauses", json={}).json()
        assert ext["metadata"]["detected_payer_name"] == "Beta Health"
        assert ext["metadata"]["detected_policy_number"] == "BH-2026-09"
        assert ext["metadata"]["detected_effective_date"] == "2026-01-01"
        assert ext["metadata"]["detected_expiration_date"] == "2026-12-31"
        clauses = client.get(f"/api/policies/{pid}/clauses").json()["clauses"]
        assert any("DRG-470" in c["drg_codes"] and c["reimbursement_limit"] == 12000.0 for c in clauses)

    def test_tc12_multipage_source_page_numbers(self, qa_env):
        client, _, _, _ = qa_env
        pdf = _simple_pdf([
            [(13, "SECTION 1: COVERAGE"), (11, "Joint Replacement is covered up to USD 18,000 per claim.")],
            [(13, "SECTION 2: AUTHORIZATION"), (11, "Prior authorization is required for all scheduled surgical procedures.")],
            [(13, "SECTION 3: EXCLUSIONS"), (11, "Experimental treatments are explicitly excluded and not covered.")],
        ])
        up = client.post("/api/policies/upload", files={"file": ("tc12.pdf", pdf, "application/pdf")}, data={"payer_name": "Gamma", "policy_name": "MP"})
        pid = up.json()["document"]["document_id"]
        client.post(f"/api/policies/{pid}/extract-clauses", json={})
        clauses = client.get(f"/api/policies/{pid}/clauses").json()["clauses"]
        by_cat = {c["category"]: c["source_page"] for c in clauses}
        assert by_cat.get("exclusion") == 3

    def test_tc13_table_pdf_extraction(self, qa_env, tmp_path: Path):
        pdf_bytes = _table_pdf()
        p = tmp_path / "table.pdf"
        p.write_bytes(pdf_bytes)
        res = extract_pdf_text(p)
        full_text = "\n".join(s.text_content for s in res.segments)
        assert "DRG-470" in full_text
        assert "12,000" in full_text
        segs = [{"page_number": s.page_number, "text_content": s.text_content, "section_heading": s.section_heading, "extraction_method": s.extraction_method} for s in res.segments]
        clauses = extract_clauses_deterministic(segs)
        print("TC13_TABLE_CLAUSES:", [(c.drg_codes, c.procedure_name, c.reimbursement_limit, c.prior_authorization) for c in clauses])
        assert len(clauses) >= 1

    def test_tc14_headings_and_bullets(self, qa_env):
        client, _, _, _ = qa_env
        pdf = _simple_pdf([[
            (13, "COVERED SERVICES"),
            (11, "- Inpatient hospitalization is covered up to USD 30,000 per admission."),
            (11, "- Cataract Surgery is covered subject to medical necessity."),
            (11, "- Preventive Care is covered once per policy year."),
        ]])
        up = client.post("/api/policies/upload", files={"file": ("tc14.pdf", pdf, "application/pdf")}, data={"payer_name": "BulletQA", "policy_name": "Bullets"})
        pid = up.json()["document"]["document_id"]
        client.post(f"/api/policies/{pid}/extract-clauses", json={})
        clauses = client.get(f"/api/policies/{pid}/clauses").json()["clauses"]
        print("TC14_BULLET_CLAUSES:", [(c["procedure_name"], c["coverage_status"], c["frequency_limit"]) for c in clauses])
        assert len(clauses) >= 2

    def test_tc15_multiple_conditions_single_clause(self, qa_env):
        segs = [{
            "page_number": 1,
            "extraction_method": "pdfplumber",
            "text_content": (
                "Joint Replacement under DRG 470 is covered provided that prior authorization is obtained, "
                "medical necessity criteria are met, and claims are submitted within 90 days, "
                "except in a medical emergency."
            ),
        }]
        clauses = extract_clauses_deterministic(segs)
        c = clauses[0]
        print("TC15_MULTI_COND:", c.coverage_status, c.prior_authorization, c.medical_necessity_required, c.submission_deadline_days, c.emergency_exception, c.drg_codes)
        assert c.prior_authorization is True
        assert c.medical_necessity_required is True
        assert c.submission_deadline_days == 90
        assert c.emergency_exception is True

    def test_tc16_missing_metadata_returns_null(self, qa_env):
        segs = [{"page_number": 1, "extraction_method": "pdfplumber", "text_content": "Hospitalization is covered."}]
        meta = extract_metadata_deterministic(segs)
        assert meta.detected_payer_name is None
        assert meta.detected_policy_number is None
        assert meta.detected_effective_date is None
        assert meta.detected_expiration_date is None

    def test_tc17_no_drg_codes_returns_empty_list(self, qa_env):
        segs = [{"page_number": 1, "extraction_method": "pdfplumber", "text_content": "Joint Replacement is covered up to USD 20,000 per claim."}]
        clauses = extract_clauses_deterministic(segs)
        assert clauses[0].drg_codes == []

    def test_tc18_scanned_pdf_detection(self, qa_env):
        client, _, _, _ = qa_env
        r = client.post(
            "/api/policies/upload",
            files={"file": ("scan.pdf", _scanned_pdf(), "application/pdf")},
            data={"payer_name": "ScanQA", "policy_name": "Scanned"},
        )
        assert r.status_code == 201
        assert r.json()["document"]["is_scanned"] is True

    def test_tc19_conflicting_conditions(self, qa_env):
        client, _, _, _ = qa_env
        pdf = _simple_pdf([[
            (11, "Cataract Surgery is covered under inpatient surgical benefits."),
            (11, "Cataract Surgery is excluded and not covered under outpatient benefits."),
        ]])
        up = client.post("/api/policies/upload", files={"file": ("tc19.pdf", pdf, "application/pdf")}, data={"payer_name": "ConflictQA", "policy_name": "Conflict"})
        pid = up.json()["document"]["document_id"]
        ext = client.post(f"/api/policies/{pid}/extract-clauses", json={}).json()
        assert len(ext["validation_summary"]["contradictions"]) == 1

    def test_tc20_special_characters_currency(self, qa_env):
        segs = [{
            "page_number": 1,
            "extraction_method": "pdfplumber",
            "text_content": "Hospitalization — maximum reimbursement limit is Rs. 5,00,000 per admission (20% coinsurance) & copay Rs. 1,500.",
        }]
        clauses = extract_clauses_deterministic(segs)
        print("TC20_SPECIAL:", [(c.currency, c.reimbursement_limit, c.copayment, c.coinsurance_pct) for c in clauses])
        assert len(clauses) >= 1
        assert clauses[0].currency == "INR"

    def test_phase4_age_and_frequency_restrictions_probe(self):
        segs = [{
            "page_number": 1,
            "extraction_method": "pdfplumber",
            "text_content": (
                "Bariatric Surgery is covered for patients aged 18 to 65 years only, "
                "limited to once per lifetime, subject to medical necessity."
            ),
        }]
        clauses = extract_clauses_deterministic(segs)
        print("AGE_FREQ_PROBE:", clauses[0].model_dump(include={"procedure_name", "coverage_status", "frequency_limit", "age_restriction", "medical_necessity_required"}))
        assert clauses[0].frequency_limit is not None
        assert clauses[0].age_restriction is not None


# ---------------------------------------------------------------------------
# PHASE 5: REAL AUTHENTICATION & INVALID API INPUTS
# ---------------------------------------------------------------------------

class TestPhase5APIAndAuthQA:
    def test_unauthenticated_requests_rejected(self, qa_env_real_auth):
        client, _, _ = qa_env_real_auth
        assert client.get("/api/policies").status_code in (401, 403)
        assert client.get("/api/policies/summary").status_code in (401, 403)
        assert client.post("/api/policies/compare", json={"policy_ids": ["A", "B"]}).status_code in (401, 403)
        assert client.post("/api/policies/validate-claim", json={"claim_id": "X"}).status_code in (401, 403)

    def test_invalid_ids_and_sql_injection_probe(self, qa_env):
        client, _, _, _ = qa_env
        assert client.get("/api/policies/POL-DOESNOTEXIST").status_code == 404
        assert client.get("/api/policies/clauses/CL-MISSING").status_code == 404
        assert client.get("/api/policies/POL-MISSING/segments").status_code == 404
        assert client.get("/api/policies/POL-MISSING/document").status_code == 404
        assert client.delete("/api/policies/POL-MISSING").status_code == 404
        # Invalid query status filter
        assert client.get("/api/policies?status=invalid_state").status_code == 422
        # SQLi probe handled safely as plain literal search string
        sqli = client.get("/api/policies", params={"search": "' OR 1=1 --"})
        assert sqli.status_code == 200
        assert sqli.json()["total"] == 0
        # Path traversal attempt in document id
        trav = client.get("/api/policies/..%2F..%2F.env/document")
        assert trav.status_code in (400, 403, 404)


# ---------------------------------------------------------------------------
# PHASE 8: EXACT USER SPEC CROSS-PAYER BENCHMARKING EXAMPLE
# ---------------------------------------------------------------------------

class TestPhase8CrossPayerSpecExample:
    def test_exact_spec_payer_a_vs_payer_b_drg_470(self, qa_env):
        client, _, _, _ = qa_env
        pdf_a = _simple_pdf([[
            (13, "Payer: Payer A"),
            (11, "DRG 470 Joint Replacement is covered up to a maximum reimbursement of USD 12,000 per claim."),
            (11, "Prior authorization is required for DRG 470."),
        ]])
        pdf_b = _simple_pdf([[
            (13, "Payer: Payer B"),
            (11, "DRG 470 Joint Replacement is covered up to a maximum reimbursement of USD 15,000 per claim."),
            (11, "Prior authorization is not required for DRG 470."),
        ]])
        up_a = client.post("/api/policies/upload", files={"file": ("pa.pdf", pdf_a, "application/pdf")}, data={"payer_name": "Payer A", "policy_name": "Plan A"})
        up_b = client.post("/api/policies/upload", files={"file": ("pb.pdf", pdf_b, "application/pdf")}, data={"payer_name": "Payer B", "policy_name": "Plan B"})
        pid_a = up_a.json()["document"]["document_id"]
        pid_b = up_b.json()["document"]["document_id"]
        client.post(f"/api/policies/{pid_a}/extract-clauses", json={})
        client.post(f"/api/policies/{pid_b}/extract-clauses", json={})

        ca = client.get(f"/api/policies/{pid_a}/clauses").json()["clauses"]
        cb = client.get(f"/api/policies/{pid_b}/clauses").json()["clauses"]
        print("PAYER_A_CLAUSES:", [(c["drg_codes"], c["prior_authorization"], c["reimbursement_limit"]) for c in ca])
        print("PAYER_B_CLAUSES:", [(c["drg_codes"], c["prior_authorization"], c["reimbursement_limit"]) for c in cb])

        comp = client.post("/api/policies/compare", json={"policy_ids": [pid_a, pid_b], "drg_code": "DRG-470"}).json()
        by_key = {r["requirement_key"]: r for r in comp["matrix"]}
        print("CMP_AUTH:", by_key["prior_authorization"]["status"], {k: v["display_value"] for k, v in by_key["prior_authorization"]["values"].items()})
        print("CMP_LIMIT:", by_key["reimbursement_limit"]["status"], {k: v["display_value"] for k, v in by_key["reimbursement_limit"]["values"].items()})

        assert by_key["reimbursement_limit"]["status"] == "different"
        # REAL QA ASSERTION: Payer B says "Prior authorization is not required" -> MUST be "Not Required"!
        b_auth_val = by_key["prior_authorization"]["values"][pid_b]["display_value"]
        assert b_auth_val == "Not Required", f"BUG FOUND: Payer B prior auth parsed as '{b_auth_val}' instead of 'Not Required'!"


# ---------------------------------------------------------------------------
# PHASE 9: CLAIM VALIDATION — UNMATCHED DRG & RISK SCORE PROBE
# ---------------------------------------------------------------------------

class TestPhase9ClaimValidationQA:
    def test_unmatched_drg_should_not_silently_apply_other_drg_limit(self, qa_env):
        client, _, _, _ = qa_env
        pdf = _simple_pdf([[
            (11, "Joint Replacement under DRG 470 is covered up to a maximum reimbursement of USD 12,000 per claim."),
        ]])
        up = client.post("/api/policies/upload", files={"file": ("drg.pdf", pdf, "application/pdf")}, data={"payer_name": "DRG Payer", "policy_name": "DRG Plan"})
        pid = up.json()["document"]["document_id"]
        client.post(f"/api/policies/{pid}/extract-clauses", json={})
        for c in client.get(f"/api/policies/{pid}/clauses").json()["clauses"]:
            client.post(f"/api/policies/clauses/{c['clause_id']}/approve", json={})

        # Claim has UNMATCHED DRG-999 and different procedure!
        val = client.post(
            "/api/policies/validate-claim",
            json={
                "claim_id": "CLM-UNMATCHED",
                "policy_id": pid,
                "procedure_name": "Brain MRI",
                "drg_code": "DRG-999",
                "claimed_amount": 15000,
                "currency": "USD",
            },
        ).json()
        print("UNMATCHED_DRG_RESULT:", val)
        by_rule = {r["rule_id"]: r for r in val["results"]}
        # Check honestly if POL-R02 incorrectly fell back to DRG-470's $12k limit!
        assert by_rule.get("POL-R02-REIMB-LIMIT", {}).get("rule_result") != "flag_for_review", (
            f"BUG FOUND: Unmatched DRG-999 claim was flagged using DRG-470 cap: {by_rule.get('POL-R02-REIMB-LIMIT')}"
        )


# ---------------------------------------------------------------------------
# PHASE 10: PERFORMANCE, CONCURRENCY & SECURITY
# ---------------------------------------------------------------------------

class TestPhase10PerformanceAndSecurity:
    def test_large_25_page_pdf_latency_and_memory(self, tmp_path: Path):
        pages = [
            [
                (13, f"SECTION {i}: POLICY SECTION {i}"),
                (11, f"Inpatient coverage for Joint Replacement under DRG 470 up to USD 20,000 per claim on page {i}."),
                (11, f"Claims must be submitted within 90 days with discharge summary (section {i})."),
            ]
            for i in range(1, 26)
        ]
        pdf_path = tmp_path / "large25.pdf"
        pdf_path.write_bytes(_simple_pdf(pages))

        tracemalloc.start()
        t0 = time.perf_counter()
        pdf_res = extract_pdf_text(pdf_path)
        t_extract = (time.perf_counter() - t0) * 1000.0

        segs = [{"page_number": s.page_number, "text_content": s.text_content, "section_heading": s.section_heading, "extraction_method": s.extraction_method} for s in pdf_res.segments]
        t1 = time.perf_counter()
        clauses = extract_clauses_deterministic(segs)
        t_clauses = (time.perf_counter() - t1) * 1000.0
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        print(f"PERF_25P: pages={pdf_res.page_count} extract_ms={t_extract:.1f} clause_ms={t_clauses:.1f} peak_mb={peak_bytes/1024/1024:.2f} clauses={len(clauses)}")
        assert pdf_res.page_count == 25

    def test_concurrent_reads_stability(self, qa_env):
        client, _, _, _ = qa_env
        pdf = _simple_pdf([[(11, "Joint Replacement under DRG 470 is covered up to USD 20,000 per claim.")]])
        up = client.post("/api/policies/upload", files={"file": ("c.pdf", pdf, "application/pdf")}, data={"payer_name": "Conc", "policy_name": "Conc"})
        pid = up.json()["document"]["document_id"]
        client.post(f"/api/policies/{pid}/extract-clauses", json={})

        def _hit(_):
            return client.get(f"/api/policies/{pid}/clauses").status_code

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            statuses = list(ex.map(_hit, range(12)))
        assert all(s == 200 for s in statuses)

    def test_audit_log_no_sensitive_clause_leak_and_filename_sanitization(self, qa_env):
        client, store, _, _ = qa_env
        pdf = _simple_pdf([[(11, "SECRET_CLINICAL_NOTE_XYZ Joint Replacement covered up to USD 20,000.")]])
        client.post("/api/policies/upload", files={"file": ("../../evil\x00<img src=x>.pdf", pdf, "application/pdf")}, data={"payer_name": "Sec", "policy_name": "Sec"})
        for ev in store.audit_events:
            assert "SECRET_CLINICAL_NOTE_XYZ" not in (ev.get("detail") or "")
        assert sanitize_filename("../../../etc/passwd.pdf") == "passwd.pdf"
