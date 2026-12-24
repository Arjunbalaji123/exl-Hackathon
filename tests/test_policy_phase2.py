"""
tests/test_policy_phase2.py — Automated tests for Policy Intelligence Phase 2:
  - PDF text extraction (headings, repeated headers/footers, empty pages,
    corrupted PDF, password-protected PDF, scanned PDF detection, bboxes)
  - Upload validation (valid, invalid extension, spoofed header, oversized,
    empty file, duplicate SHA-256, invalid dates, filename sanitization)
  - Batch upload
  - RBAC authentication & authorization
  - Segments filtering/pagination, document download headers, history, delete
  - Audit event logging (without leaking document contents)

Uses pure-Python reportlab/pypdf synthetic PDF generation so tests run cleanly
even on Windows systems where PyMuPDF native DLLs are blocked by policy.
Runs fully offline — no PostgreSQL required.
"""
from __future__ import annotations

import io
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from api.dependencies import get_current_user, get_policy_service
from api.main import create_app
from api.services.pdf_extractor import (
    CorruptedPDFError,
    PasswordProtectedPDFError,
    extract_pdf_text,
)
from api.services.policy_service import PolicyService, sanitize_filename
from ledger.audit import AuditLogger
from ledger.settings import Settings


# ---------------------------------------------------------------------------
# Synthetic PDF generators (no real patient data, zero native DLL deps)
# ---------------------------------------------------------------------------

def _make_multipage_policy_pdf(
    payer: str = "Apex Synthetic Health",
    unique_tag: str = "v1",
) -> bytes:
    """Create a 3-page synthetic policy PDF with running headers/footers & headings."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    width, height = letter

    pages_content = [
        (
            "SECTION 1: COVERAGE OVERVIEW",
            [
                f"Inpatient hospitalization for Joint Replacement is covered under {payer} ({unique_tag}).",
                "Prior authorization is required for all scheduled surgical procedures.",
            ],
        ),
        (
            "SECTION 2: REIMBURSEMENT LIMITS",
            [
                f"Maximum reimbursement per claim is USD 20,000 for DRG 470 procedures ({unique_tag}).",
                "Claims must be submitted within 90 days of hospital discharge.",
            ],
        ),
        (
            "SECTION 3: EXCLUSIONS",
            [
                f"Cosmetic procedures and experimental treatments are explicitly excluded ({unique_tag}).",
            ],
        ),
    ]

    for idx, (heading, lines) in enumerate(pages_content, start=1):
        # Repeated running header across all 3 pages
        c.setFont("Helvetica", 9)
        c.drawString(50, height - 35, f"{payer} - CONFIDENTIAL POLICY DOCUMENT")
        # Larger bold section heading
        c.setFont("Helvetica-Bold", 16)
        c.drawString(50, height - 100, heading)
        # Body text
        c.setFont("Helvetica", 11)
        y = height - 140
        for line in lines:
            c.drawString(50, y, line)
            y -= 18
        # Page number footer
        c.setFont("Helvetica", 9)
        c.drawString(50, 35, f"Page {idx} of 3")
        c.showPage()

    c.save()
    return buf.getvalue()


def _make_empty_page_pdf() -> bytes:
    buf = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.write(buf)
    return buf.getvalue()


def _make_scanned_pdf() -> bytes:
    """Create a PDF whose page contains only an embedded raster image (no text)."""
    img = Image.new("RGB", (600, 300), color="white")
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, 580, 280], outline="black", width=3)
    img_buf = io.BytesIO()
    img.save(img_buf, format="PNG")
    img_buf.seek(0)

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.drawImage(ImageReader(img_buf), 50, 350, width=500, height=250)
    c.showPage()
    c.save()
    return buf.getvalue()


def _make_encrypted_pdf(password: str = "secret123") -> bytes:
    raw = _make_multipage_policy_pdf()
    reader = PdfReader(io.BytesIO(raw))
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    writer.encrypt(password)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# In-memory fake DB implementing PolicyRepository + audit_log contract
# ---------------------------------------------------------------------------

class InMemoryPolicyStore:
    def __init__(self) -> None:
        self.documents: Dict[str, dict] = {}
        self.versions: Dict[str, List[dict]] = {}
        self.segments: Dict[str, List[dict]] = {}
        self.jobs: Dict[str, List[dict]] = {}
        self.audit_events: List[dict] = []
        self._seg_seq = 1
        self._audit_seq = 1

    def insert_audit_event(
        self,
        action: str,
        status: str,
        bill_hash: Optional[str] = None,
        block_index: Optional[int] = None,
        actor: Optional[str] = None,
        detail: Optional[str] = None,
    ) -> None:
        self.audit_events.append(
            {
                "id": self._audit_seq,
                "action": action,
                "status": status,
                "bill_hash": bill_hash,
                "block_index": block_index,
                "actor": actor,
                "detail": detail,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        self._audit_seq += 1

    def fetch_policy_by_hash(self, file_hash: str) -> Optional[dict]:
        for d in self.documents.values():
            if d["file_hash"] == file_hash:
                return dict(d)
        return None

    def insert_policy_document(self, doc: dict, version: dict) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        rec = {
            **doc,
            "effective_date": doc["effective_date"].isoformat() if doc.get("effective_date") else None,
            "expiration_date": doc["expiration_date"].isoformat() if doc.get("expiration_date") else None,
            "created_at": now,
            "updated_at": now,
        }
        ver = {
            **version,
            "effective_date": version["effective_date"].isoformat() if version.get("effective_date") else None,
            "expiration_date": version["expiration_date"].isoformat() if version.get("expiration_date") else None,
            "created_at": now,
        }
        self.documents[rec["document_id"]] = rec
        self.versions[rec["document_id"]] = [ver]
        self.segments[rec["document_id"]] = []
        self.jobs[rec["document_id"]] = []
        return dict(rec)

    def fetch_policy_by_id(self, document_id: str) -> Optional[dict]:
        d = self.documents.get(document_id)
        return dict(d) if d else None

    def list_policies(
        self,
        payer_name: Optional[str] = None,
        processing_status: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ):
        rows = list(self.documents.values())
        if payer_name:
            rows = [r for r in rows if r["payer_name"].lower() == payer_name.strip().lower()]
        if processing_status:
            rows = [r for r in rows if r["processing_status"] == processing_status.strip().lower()]
        if search:
            q = search.strip().lower()
            rows = [
                r for r in rows
                if q in r["policy_name"].lower()
                or q in r["payer_name"].lower()
                or q in r["original_filename"].lower()
                or q in (r.get("policy_number") or "").lower()
                or q in r["document_id"].lower()
            ]
        rows.sort(key=lambda r: r.get("created_at") or "", reverse=True)
        total = len(rows)
        return [dict(r) for r in rows[offset : offset + limit]], total

    def update_policy_extraction_state(
        self,
        document_id: str,
        *,
        processing_status: str,
        page_count: Optional[int] = None,
        is_scanned: Optional[bool] = None,
        extraction_method: Optional[str] = None,
        error_message: Optional[str] = None,
    ) -> Optional[dict]:
        d = self.documents.get(document_id)
        if not d:
            return None
        d["processing_status"] = processing_status
        if page_count is not None:
            d["page_count"] = page_count
            for v in self.versions.get(document_id, []):
                if v["version_label"] == d["current_version"]:
                    v["page_count"] = page_count
        if is_scanned is not None:
            d["is_scanned"] = is_scanned
        if extraction_method is not None:
            d["extraction_method"] = extraction_method
        d["error_message"] = error_message
        d["updated_at"] = datetime.now(timezone.utc).isoformat()
        return dict(d)

    def delete_policy(self, document_id: str) -> Optional[dict]:
        d = self.documents.pop(document_id, None)
        if not d:
            return None
        self.versions.pop(document_id, None)
        self.segments.pop(document_id, None)
        self.jobs.pop(document_id, None)
        return dict(d)

    def fetch_policy_versions(self, document_id: str) -> List[dict]:
        return [dict(v) for v in self.versions.get(document_id, [])]

    def replace_text_segments(self, document_id: str, segments: List[dict]) -> int:
        now = datetime.now(timezone.utc).isoformat()
        stored = []
        for s in segments:
            stored.append(
                {
                    "segment_id": self._seg_seq,
                    "document_id": document_id,
                    "page_number": s["page_number"],
                    "segment_index": s["segment_index"],
                    "section_heading": s.get("section_heading"),
                    "text_content": s["text_content"],
                    "raw_text": s["raw_text"],
                    "bbox": s.get("bbox"),
                    "extraction_method": s["extraction_method"],
                    "is_scanned_page": bool(s.get("is_scanned_page", False)),
                    "char_count": int(s.get("char_count", len(s["text_content"]))),
                    "created_at": now,
                }
            )
            self._seg_seq += 1
        self.segments[document_id] = stored
        return len(stored)

    def fetch_text_segments(
        self,
        document_id: str,
        page_number: Optional[int] = None,
        search: Optional[str] = None,
        limit: int = 200,
        offset: int = 0,
    ):
        rows = list(self.segments.get(document_id, []))
        if page_number is not None:
            rows = [r for r in rows if r["page_number"] == page_number]
        if search:
            q = search.strip().lower()
            rows = [
                r for r in rows
                if q in r["text_content"].lower()
                or q in (r.get("section_heading") or "").lower()
            ]
        total = len(rows)
        return [dict(r) for r in rows[offset : offset + limit]], total

    def count_segments_for_document(self, document_id: str) -> int:
        return len(self.segments.get(document_id, []))

    def create_extraction_job(self, job: dict) -> dict:
        rec = dict(job)
        rec["started_at"] = (
            rec["started_at"].isoformat()
            if hasattr(rec.get("started_at"), "isoformat")
            else rec.get("started_at")
        )
        rec["completed_at"] = None
        rec["created_at"] = datetime.now(timezone.utc).isoformat()
        self.jobs.setdefault(rec["document_id"], []).insert(0, rec)
        return dict(rec)

    def update_extraction_job(self, job_id: str, fields: dict) -> Optional[dict]:
        for job_list in self.jobs.values():
            for j in job_list:
                if j["job_id"] == job_id:
                    for k, v in fields.items():
                        j[k] = v.isoformat() if hasattr(v, "isoformat") else v
                    return dict(j)
        return None

    def fetch_extraction_jobs(self, document_id: str) -> List[dict]:
        return [dict(j) for j in self.jobs.get(document_id, [])]

    def fetch_summary(self) -> dict:
        docs = list(self.documents.values())
        return {
            "total_policies": len(docs),
            "total_payers": len({d["payer_name"].lower() for d in docs}),
            "uploaded_count": sum(1 for d in docs if d["processing_status"] == "uploaded"),
            "processing_count": sum(1 for d in docs if d["processing_status"] == "processing"),
            "extracted_count": sum(1 for d in docs if d["processing_status"] == "extracted"),
            "pending_review_count": sum(1 for d in docs if d["processing_status"] == "pending_review"),
            "verified_count": sum(1 for d in docs if d["processing_status"] == "verified"),
            "failed_count": sum(1 for d in docs if d["processing_status"] == "failed"),
            "scanned_count": sum(1 for d in docs if d["is_scanned"]),
            "total_pages": sum(d["page_count"] for d in docs),
            "total_segments": sum(len(s) for s in self.segments.values()),
            "payers": sorted({d["payer_name"] for d in docs}),
        }

    def fetch_policy_audit_events(self, document_id: str, limit: int = 50) -> List[dict]:
        token = f"[{document_id}]"
        return [dict(e) for e in reversed(self.audit_events) if token in (e.get("detail") or "")][:limit]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def env(tmp_path: Path):
    storage_dir = tmp_path / "private_policies"
    settings = Settings(
        jwt_secret_key=secrets.token_hex(32),
        policy_storage_dir=str(storage_dir),
        policy_max_file_size_mb=1,
        policy_ocr_enabled=False,
    )
    store = InMemoryPolicyStore()
    audit_logger = AuditLogger(store)
    service = PolicyService(db=store, audit_logger=audit_logger, settings=settings)
    service._repo = store  # type: ignore[assignment]

    current_user_holder: Dict[str, dict] = {
        "user": {
            "user_id": "INSURER-01",
            "email": "insurer@healthclaim.com",
            "user_type": "insurer",
            "full_name": "Shield Insurance Ltd",
            "is_verified": True,
        }
    }

    from ledger.blockchain import BlockchainLedger
    from ledger.db import Database

    with (
        patch.object(Database, "connect", lambda self: None),
        patch.object(Database, "close", lambda self: None),
        patch.object(BlockchainLedger, "chain_length", lambda self: 0),
    ):
        app = create_app()
        app.dependency_overrides[get_policy_service] = lambda: service
        app.dependency_overrides[get_current_user] = lambda: current_user_holder["user"]
        with TestClient(app) as client:
            yield client, store, storage_dir, current_user_holder, settings


# ---------------------------------------------------------------------------
# Unit tests: PDF extractor & filename sanitization
# ---------------------------------------------------------------------------

class TestFilenameSanitization:
    def test_strips_path_traversal(self):
        assert sanitize_filename("../../etc/passwd.pdf") == "passwd.pdf"
        assert sanitize_filename(r"C:\Windows\System32\evil.pdf") == "evil.pdf"

    def test_strips_null_and_special_chars(self):
        result = sanitize_filename("policy\x00<script>.pdf")
        assert "\x00" not in result
        assert "<" not in result and ">" not in result
        assert result.endswith(".pdf")

    def test_adds_pdf_extension_when_missing(self):
        assert sanitize_filename("health_policy") == "health_policy.pdf"


class TestPDFExtractor:
    def test_extracts_multipage_headings_and_strips_headers(self, tmp_path: Path):
        pdf_path = tmp_path / "policy.pdf"
        pdf_path.write_bytes(_make_multipage_policy_pdf())

        result = extract_pdf_text(pdf_path)

        assert result.page_count == 3
        assert result.is_scanned is False
        assert result.empty_pages == 0
        assert result.headers_removed_count >= 3
        assert result.latency_ms >= 0
        assert result.extraction_method in ("pymupdf", "pdfplumber")

        pages = {s.page_number for s in result.segments}
        assert pages == {1, 2, 3}

        headings = {s.section_heading for s in result.segments if s.section_heading}
        assert any("COVERAGE OVERVIEW" in h for h in headings)
        assert any("REIMBURSEMENT LIMITS" in h for h in headings)
        assert any("EXCLUSIONS" in h for h in headings)

        assert all(s.bbox is not None and len(s.bbox) == 4 for s in result.segments)

        combined_clean = "\n".join(s.text_content for s in result.segments)
        combined_raw = "\n".join(s.raw_text for s in result.segments)
        assert "CONFIDENTIAL POLICY DOCUMENT" not in combined_clean
        assert "CONFIDENTIAL POLICY DOCUMENT" in combined_raw

    def test_handles_empty_page(self, tmp_path: Path):
        pdf_path = tmp_path / "empty.pdf"
        pdf_path.write_bytes(_make_empty_page_pdf())

        result = extract_pdf_text(pdf_path)
        assert result.page_count == 1
        assert result.empty_pages == 1
        assert result.segments[0].extraction_method == "empty"
        assert result.segments[0].text_content == ""

    def test_detects_scanned_pdf(self, tmp_path: Path):
        pdf_path = tmp_path / "scanned.pdf"
        pdf_path.write_bytes(_make_scanned_pdf())

        result = extract_pdf_text(pdf_path, ocr_enabled=False)
        assert result.page_count == 1
        assert result.is_scanned is True
        assert result.scanned_pages == 1

    def test_rejects_corrupted_pdf(self, tmp_path: Path):
        pdf_path = tmp_path / "corrupt.pdf"
        pdf_path.write_bytes(b"%PDF-1.4 this is corrupted garbage data!!!")

        with pytest.raises(CorruptedPDFError):
            extract_pdf_text(pdf_path)

    def test_rejects_password_protected_pdf(self, tmp_path: Path):
        pdf_path = tmp_path / "locked.pdf"
        pdf_path.write_bytes(_make_encrypted_pdf())

        with pytest.raises(PasswordProtectedPDFError):
            extract_pdf_text(pdf_path)


# ---------------------------------------------------------------------------
# Integration tests: FastAPI /api/policies endpoints
# ---------------------------------------------------------------------------

class TestPolicyUploadAPI:
    def test_valid_upload_and_auto_extraction(self, env):
        client, store, storage_dir, _, _ = env
        pdf_bytes = _make_multipage_policy_pdf()

        res = client.post(
            "/api/policies/upload",
            files={"file": ("apex_policy.pdf", pdf_bytes, "application/pdf")},
            data={
                "payer_name": "Apex Synthetic Health",
                "policy_name": "Inpatient Hospitalization Policy",
                "policy_version": "2.0",
                "policy_number": "APX-2026-01",
                "effective_date": "2026-01-01",
                "expiration_date": "2026-12-31",
            },
        )
        assert res.status_code == 201
        body = res.json()
        assert body["success"] is True
        doc = body["document"]
        assert doc["document_id"].startswith("POL-")
        assert doc["processing_status"] == "extracted"
        assert doc["page_count"] == 3
        assert doc["segment_count"] > 0
        assert len(doc["file_hash"]) == 64

        stored_files = list(storage_dir.glob("*.pdf"))
        assert len(stored_files) == 1

        assert len(store.audit_events) >= 2
        for ev in store.audit_events:
            assert "Joint Replacement" not in (ev.get("detail") or "")

    def test_duplicate_document_rejected(self, env):
        client, _, _, _, _ = env
        pdf_bytes = _make_multipage_policy_pdf()

        first = client.post(
            "/api/policies/upload",
            files={"file": ("one.pdf", pdf_bytes, "application/pdf")},
            data={"payer_name": "Payer A", "policy_name": "Policy One"},
        )
        assert first.status_code == 201

        second = client.post(
            "/api/policies/upload",
            files={"file": ("renamed_copy.pdf", pdf_bytes, "application/pdf")},
            data={"payer_name": "Payer A", "policy_name": "Policy Duplicate"},
        )
        assert second.status_code == 409
        assert "Duplicate document" in second.json()["detail"]

    def test_invalid_file_type_rejected(self, env):
        client, _, _, _, _ = env
        res = client.post(
            "/api/policies/upload",
            files={"file": ("notes.txt", b"hello world", "text/plain")},
            data={"payer_name": "Payer A", "policy_name": "Bad File"},
        )
        assert res.status_code == 400

    def test_spoofed_pdf_magic_bytes_rejected(self, env):
        client, _, _, _, _ = env
        res = client.post(
            "/api/policies/upload",
            files={"file": ("fake.pdf", b"NOT_A_PDF_HEADER", "application/pdf")},
            data={"payer_name": "Payer A", "policy_name": "Spoofed"},
        )
        assert res.status_code == 400

    def test_oversized_file_rejected(self, env):
        client, _, _, _, _ = env
        big = b"%PDF-1.4\n" + (b"0" * (1024 * 1024 + 1024))
        res = client.post(
            "/api/policies/upload",
            files={"file": ("huge.pdf", big, "application/pdf")},
            data={"payer_name": "Payer A", "policy_name": "Huge"},
        )
        assert res.status_code == 413

    def test_invalid_date_range_rejected(self, env):
        client, _, _, _, _ = env
        res = client.post(
            "/api/policies/upload",
            files={"file": ("d.pdf", _make_multipage_policy_pdf(), "application/pdf")},
            data={
                "payer_name": "Payer A",
                "policy_name": "Bad Dates",
                "effective_date": "2026-12-31",
                "expiration_date": "2026-01-01",
            },
        )
        assert res.status_code == 422

    def test_corrupted_pdf_marks_failed_gracefully(self, env):
        client, _, _, _, _ = env
        corrupt = b"%PDF-1.4\ncorrupted-bytes-no-xref"
        res = client.post(
            "/api/policies/upload",
            files={"file": ("corrupt.pdf", corrupt, "application/pdf")},
            data={"payer_name": "Payer A", "policy_name": "Corrupt PDF"},
        )
        assert res.status_code == 201
        doc = res.json()["document"]
        assert doc["processing_status"] == "failed"
        assert doc["error_message"] is not None
        assert "Traceback" not in doc["error_message"]

    def test_password_protected_pdf_marks_failed_gracefully(self, env):
        client, _, _, _, _ = env
        res = client.post(
            "/api/policies/upload",
            files={"file": ("locked.pdf", _make_encrypted_pdf(), "application/pdf")},
            data={"payer_name": "Payer A", "policy_name": "Locked PDF"},
        )
        assert res.status_code == 201
        doc = res.json()["document"]
        assert doc["processing_status"] == "failed"
        assert "Password-protected" in doc["error_message"]

    def test_batch_upload_handles_mixed_outcomes(self, env):
        client, _, _, _, _ = env
        pdf1 = _make_multipage_policy_pdf(payer="Payer Batch", unique_tag="batch1")
        pdf2 = _make_multipage_policy_pdf(payer="Payer Batch", unique_tag="batch2")

        res = client.post(
            "/api/policies/upload-batch",
            files=[
                ("files", ("policy_1.pdf", pdf1, "application/pdf")),
                ("files", ("policy_2.pdf", pdf2, "application/pdf")),
                ("files", ("dup.pdf", pdf1, "application/pdf")),
                ("files", ("bad.txt", b"text", "text/plain")),
            ],
            data={"payer_name": "Payer Batch"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["total"] == 4
        assert body["succeeded"] == 2
        assert body["duplicates"] == 1
        assert body["failed"] == 1


class TestPolicyQueryDownloadAndRBAC:
    def test_segments_search_download_history_reextract_delete(self, env):
        client, _, storage_dir, _, _ = env
        pdf_bytes = _make_multipage_policy_pdf(payer="CarePlus Synthetic")

        up = client.post(
            "/api/policies/upload",
            files={"file": ("careplus.pdf", pdf_bytes, "application/pdf")},
            data={"payer_name": "CarePlus Synthetic", "policy_name": "Gold Inpatient"},
        )
        policy_id = up.json()["document"]["document_id"]

        summary = client.get("/api/policies/summary")
        assert summary.status_code == 200
        assert summary.json()["total_policies"] == 1
        assert summary.json()["extracted_count"] == 1

        segs = client.get(f"/api/policies/{policy_id}/segments?page_number=2&search=20,000")
        assert segs.status_code == 200
        assert segs.json()["total"] >= 1
        assert all(s["page_number"] == 2 for s in segs.json()["segments"])

        st = client.get(f"/api/policies/{policy_id}/status")
        assert st.status_code == 200
        assert st.json()["processing_status"] == "extracted"
        assert st.json()["latest_job"]["status"] == "completed"

        dl = client.get(f"/api/policies/{policy_id}/document")
        assert dl.status_code == 200
        assert dl.headers["content-type"] == "application/pdf"
        assert dl.headers["x-content-type-options"] == "nosniff"
        assert "private" in dl.headers["cache-control"]
        assert dl.content.startswith(b"%PDF-")

        re_ext = client.post(f"/api/policies/{policy_id}/extract")
        assert re_ext.status_code == 200
        assert re_ext.json()["success"] is True

        hist = client.get(f"/api/policies/{policy_id}/history")
        assert hist.status_code == 200
        assert len(hist.json()["versions"]) == 1
        assert len(hist.json()["extraction_jobs"]) == 2
        assert len(hist.json()["audit_events"]) >= 3

        deleted = client.delete(f"/api/policies/{policy_id}")
        assert deleted.status_code == 200
        assert list(storage_dir.glob("*.pdf")) == []
        assert client.get(f"/api/policies/{policy_id}").status_code == 404

    def test_rbac_denies_patient_and_hospital(self, env):
        client, _, _, user_holder, _ = env

        user_holder["user"] = {
            "user_id": "PATIENT-01",
            "email": "patient@healthclaim.com",
            "user_type": "patient",
            "full_name": "John Doe",
            "is_verified": True,
        }
        assert client.get("/api/policies").status_code == 403

        user_holder["user"] = {
            "user_id": "HOSPITAL-01",
            "email": "hospital@healthclaim.com",
            "user_type": "hospital",
            "full_name": "General City Hospital",
            "is_verified": True,
        }
        assert client.get("/api/policies/summary").status_code == 403

        user_holder["user"] = {
            "user_id": "ADMIN-01",
            "email": "admin@healthclaim.com",
            "user_type": "admin",
            "full_name": "System Admin",
            "is_verified": True,
        }
        assert client.get("/api/policies").status_code == 200
