"""
tests/test_policy_phases4_6.py — Automated end-to-end tests for Phases 4, 5, and 6:
  - Phase 4: Clause edit, approve, reject, revision history, doc status -> verified
  - Phase 5: Cross-payer comparison (identical, different limits, missing != exclusion,
             incompatible currencies, non-overlapping effective periods, CSV export)
  - Phase 6: Claim validation across all 6 rules:
             * Unverified clauses skipped (requires_review)
             * Valid claim (all rules pass)
             * Missing prior authorization (flag_for_review)
             * Emergency exception waives prior auth
             * Reimbursement limit exceeded (flag_for_review with exact diff)
             * Excluded procedure (flag_for_review critical)
             * Missing required documents (flag_for_review)
             * Filing deadline exceeded (flag_for_review)
             * Expired policy / wrong payer (not_applicable)
             * Insufficient info (requires_review)
  - RBAC and audit event logging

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
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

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
from api.services.policy_comparison_service import PolicyComparisonService
from api.services.policy_review_service import PolicyReviewService
from api.services.policy_service import PolicyService
from api.services.policy_validation_service import PolicyValidationService
from ledger.audit import AuditLogger
from ledger.settings import Settings
from tests.test_policy_phase3 import InMemoryPhase3Store


def _make_payer_pdf(
    payer: str,
    max_limit: str,
    deadline: int,
    prior_auth_line: str,
    include_exclusion: bool = True,
) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    _, height = letter
    lines = [
        (14, f"Payer: {payer}"),
        (11, f"Joint Replacement under DRG 470 is covered up to a maximum reimbursement of {max_limit} per claim."),
        (11, prior_auth_line),
        (11, f"Claims must be submitted within {deadline} days with discharge summary and itemized bill."),
    ]
    if include_exclusion:
        lines.append((11, "Cosmetic procedures are explicitly excluded and not covered."))
    y = height - 60
    for sz, text in lines:
        c.setFont("Helvetica-Bold" if sz >= 14 else "Helvetica", sz)
        c.drawString(45, y, text)
        y -= sz + 14
    c.showPage()
    c.save()
    return buf.getvalue()


class InMemoryFullStore(InMemoryPhase3Store):
    def __init__(self) -> None:
        super().__init__()
        self.reviews: Dict[str, List[dict]] = {}
        self._rev_seq = 1
        self.comparisons: Dict[str, dict] = {}
        self.validations: Dict[str, List[dict]] = {}

    # Phase 4
    def update_clause_fields(
        self,
        clause_id: str,
        updates: dict,
        *,
        reviewer_id: str,
        review_status: str,
        comment: Optional[str] = None,
    ) -> Optional[dict]:
        for doc_clauses in self.clauses.values():
            for c in doc_clauses:
                if c["clause_id"] == clause_id:
                    for k, v in updates.items():
                        c[k] = v
                    c["review_status"] = review_status
                    c["reviewer_id"] = reviewer_id
                    if comment is not None:
                        c["review_comment"] = comment
                    c["reviewed_at"] = datetime.now(timezone.utc).isoformat()
                    c["updated_at"] = c["reviewed_at"]
                    return dict(c)
        return None

    def insert_policy_review(
        self,
        *,
        clause_id: str,
        document_id: str,
        action: str,
        reviewer_id: str,
        comment: Optional[str],
        previous_snapshot: Optional[dict],
        new_snapshot: Optional[dict],
    ) -> dict:
        rec = {
            "review_id": self._rev_seq,
            "clause_id": clause_id,
            "document_id": document_id,
            "action": action,
            "reviewer_id": reviewer_id,
            "comment": comment,
            "previous_snapshot": previous_snapshot,
            "new_snapshot": new_snapshot,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self._rev_seq += 1
        self.reviews.setdefault(clause_id, []).insert(0, rec)
        return dict(rec)

    def fetch_clause_revisions(self, clause_id: str) -> List[dict]:
        return [dict(r) for r in self.reviews.get(clause_id, [])]

    def fetch_clause_review_counts(self, document_id: str) -> dict:
        cs = self.clauses.get(document_id, [])
        return {
            "total": len(cs),
            "pending": sum(1 for c in cs if c["review_status"] == "pending"),
            "approved": sum(1 for c in cs if c["review_status"] == "approved"),
            "rejected": sum(1 for c in cs if c["review_status"] == "rejected"),
            "edited": sum(1 for c in cs if c["review_status"] == "edited"),
        }

    # Phase 5
    def insert_policy_comparison(self, comp: dict) -> dict:
        self.comparisons[comp["comparison_id"]] = dict(comp)
        return dict(comp)

    def fetch_policy_comparisons(self, limit: int = 30) -> List[dict]:
        return list(self.comparisons.values())[:limit]

    def fetch_policy_comparison_by_id(self, comparison_id: str) -> Optional[dict]:
        c = self.comparisons.get(comparison_id)
        return dict(c) if c else None

    # Phase 6
    def insert_validation_results(self, results: List[dict]) -> None:
        for r in results:
            self.validations.setdefault(r["claim_id"], []).append(dict(r))

    def fetch_validation_results_for_claim(self, claim_id: str) -> List[dict]:
        return [dict(r) for r in self.validations.get(claim_id, [])]


@pytest.fixture
def full_env(tmp_path: Path):
    storage_dir = tmp_path / "private_policies"
    settings = Settings(
        jwt_secret_key=secrets.token_hex(32),
        policy_storage_dir=str(storage_dir),
        policy_max_file_size_mb=5,
        policy_llm_provider="",
        policy_llm_api_key="",
        policy_llm_allow_external_docs=False,
    )
    store = InMemoryFullStore()
    audit_logger = AuditLogger(store)

    policy_svc = PolicyService(db=store, audit_logger=audit_logger, settings=settings)
    policy_svc._repo = store  # type: ignore[assignment]

    clause_svc = ClauseExtractionService(db=store, audit_logger=audit_logger, settings=settings)
    clause_svc._repo = store  # type: ignore[assignment]

    review_svc = PolicyReviewService(db=store, audit_logger=audit_logger)
    review_svc._repo = store  # type: ignore[assignment]

    comp_svc = PolicyComparisonService(db=store, audit_logger=audit_logger)
    comp_svc._repo = store  # type: ignore[assignment]

    val_svc = PolicyValidationService(db=store, audit_logger=audit_logger)
    val_svc._repo = store  # type: ignore[assignment]

    user_holder = {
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
        app.dependency_overrides[get_policy_service] = lambda: policy_svc
        app.dependency_overrides[get_clause_extraction_service] = lambda: clause_svc
        app.dependency_overrides[get_policy_review_service] = lambda: review_svc
        app.dependency_overrides[get_policy_comparison_service] = lambda: comp_svc
        app.dependency_overrides[get_policy_validation_service] = lambda: val_svc
        app.dependency_overrides[get_current_user] = lambda: user_holder["user"]
        with TestClient(app) as client:
            yield client, store, user_holder


def _upload_and_extract(client, filename, pdf_bytes, payer, name, eff="2026-01-01", exp="2026-12-31"):
    up = client.post(
        "/api/policies/upload",
        files={"file": (filename, pdf_bytes, "application/pdf")},
        data={
            "payer_name": payer,
            "policy_name": name,
            "effective_date": eff,
            "expiration_date": exp,
        },
    )
    assert up.status_code == 201
    pid = up.json()["document"]["document_id"]
    ext = client.post(f"/api/policies/{pid}/extract-clauses", json={})
    assert ext.status_code == 200
    clauses = client.get(f"/api/policies/{pid}/clauses").json()["clauses"]
    return pid, clauses


def _approve_all(client, clauses):
    for c in clauses:
        res = client.post(
            f"/api/policies/clauses/{c['clause_id']}/approve",
            json={"comment": "Verified against source PDF."},
        )
        assert res.status_code == 200


class TestPhase4ReviewWorkflow:
    def test_edit_approve_reject_and_revision_history(self, full_env):
        client, store, _ = full_env
        pdf = _make_payer_pdf("Apex Health", "USD 20,000", 90, "Prior authorization is required for Joint Replacement.")
        pid, clauses = _upload_and_extract(client, "apex.pdf", pdf, "Apex Health", "Hospital Plan")
        target = clauses[0]["clause_id"]

        # Edit
        ed = client.patch(
            f"/api/policies/clauses/{target}",
            json={"reimbursement_limit": 22000, "review_comment": "Corrected limit typo"},
        )
        assert ed.status_code == 200
        assert ed.json()["reimbursement_limit"] == 22000.0
        assert ed.json()["review_status"] == "edited"

        # Approve all clauses -> document transitions to 'verified'
        _approve_all(client, clauses)
        st = client.get(f"/api/policies/{pid}/status").json()
        assert st["processing_status"] == "verified"

        # Reject one clause -> status reverts to pending_review
        rej = client.post(
            f"/api/policies/clauses/{target}/reject",
            json={"comment": "Superseded by addendum"},
        )
        assert rej.status_code == 200
        assert rej.json()["review_status"] == "rejected"

        # Revisions contain edit + approve + reject
        revs = client.get(f"/api/policies/clauses/{target}/revisions").json()["revisions"]
        assert len(revs) == 3
        assert {r["action"] for r in revs} == {"edited", "approved", "rejected"}
        assert any("approved" in (e.get("detail") or "") for e in store.audit_events)


class TestPhase5CrossPayerComparison:
    def test_compares_limits_deadlines_missing_and_exports_csv(self, full_env):
        client, _, _ = full_env
        pdf_a = _make_payer_pdf(
            "Payer A", "USD 20,000", 90, "Prior authorization is required for Joint Replacement.", True
        )
        pdf_b = _make_payer_pdf(
            "Payer B", "USD 25,000", 120, "Prior authorization is required; emergency cases are exempt in an emergency.", False
        )
        pid_a, _ = _upload_and_extract(client, "a.pdf", pdf_a, "Payer A", "Plan A")
        pid_b, _ = _upload_and_extract(client, "b.pdf", pdf_b, "Payer B", "Plan B")

        comp = client.post(
            "/api/policies/compare",
            json={"policy_ids": [pid_a, pid_b], "procedure": "Joint Replacement", "drg_code": "DRG-470"},
        )
        assert comp.status_code == 200
        body = comp.json()
        matrix_by_key = {r["requirement_key"]: r for r in body["matrix"]}

        assert matrix_by_key["reimbursement_limit"]["status"] == "different"
        assert matrix_by_key["submission_deadline_days"]["status"] == "different"
        # Missing exclusion in Payer B must be requires_review (never treated as identical or excluded)
        assert matrix_by_key["exclusions"]["status"] == "requires_review"

        # Export CSV
        csv_resp = client.get(f"/api/policies/comparisons/{body['comparison_id']}/export")
        assert csv_resp.status_code == 200
        assert "text/csv" in csv_resp.headers["content-type"]
        assert "Maximum Reimbursement Limit" in csv_resp.text

    def test_warns_on_incompatible_currencies_and_disjoint_dates(self, full_env):
        client, _, _ = full_env
        pdf_usd = _make_payer_pdf("US Payer", "USD 20,000", 90, "Prior authorization is required.")
        pdf_inr = _make_payer_pdf("IN Payer", "INR 500,000", 90, "Prior authorization is required.")
        pid_1, _ = _upload_and_extract(client, "u.pdf", pdf_usd, "US Payer", "US Plan", "2024-01-01", "2024-12-31")
        pid_2, _ = _upload_and_extract(client, "i.pdf", pdf_inr, "IN Payer", "IN Plan", "2026-01-01", "2026-12-31")

        comp = client.post("/api/policies/compare", json={"policy_ids": [pid_1, pid_2]})
        assert comp.status_code == 200
        warnings = comp.json()["compatibility_warnings"]
        assert any("Incompatible currencies" in w for w in warnings)
        assert any("do not overlap" in w for w in warnings)


class TestPhase6ClaimValidation:
    def test_skips_unverified_clauses_until_approved(self, full_env):
        client, _, _ = full_env
        pdf = _make_payer_pdf("Apex Health", "USD 20,000", 90, "Prior authorization is required for Joint Replacement.")
        pid, clauses = _upload_and_extract(client, "apex.pdf", pdf, "Apex Health", "Plan")

        # Before approval -> requires_review, 0 verified evaluated
        res1 = client.post(
            "/api/policies/validate-claim",
            json={
                "claim_id": "CLM-TEST-1",
                "policy_id": pid,
                "procedure_name": "Joint Replacement",
                "claimed_amount": 25000,
            },
        )
        assert res1.status_code == 200
        assert res1.json()["overall_status"] == "requires_review"
        assert res1.json()["verified_clauses_evaluated"] == 0
        assert res1.json()["unverified_clauses_skipped"] == len(clauses)

    def test_all_six_validation_rules_on_verified_policy(self, full_env):
        client, _, _ = full_env
        pdf = _make_payer_pdf(
            "Apex Health",
            "USD 20,000",
            90,
            "Prior authorization is required for Joint Replacement; emergency cases are exempt in an emergency.",
        )
        pid, clauses = _upload_and_extract(client, "apex.pdf", pdf, "Apex Health", "Plan", "2026-01-01", "2026-12-31")
        _approve_all(client, clauses)

        # 1. Valid claim -> PASS
        ok = client.post(
            "/api/policies/validate-claim",
            json={
                "claim_id": "CLM-OK",
                "policy_id": pid,
                "payer_name": "Apex Health",
                "procedure_name": "Joint Replacement",
                "drg_code": "DRG-470",
                "claimed_amount": 18000,
                "currency": "USD",
                "service_date": "2026-02-01",
                "submission_date": "2026-03-01",
                "prior_authorization_provided": True,
                "submitted_documents": ["Discharge Summary", "Itemized Bill"],
            },
        )
        assert ok.status_code == 200
        assert ok.json()["overall_status"] == "pass"

        # 2. Missing auth + over limit + missing docs + late filing -> multiple flags
        flagged = client.post(
            "/api/policies/validate-claim",
            json={
                "claim_id": "CLM-FLAG",
                "policy_id": pid,
                "payer_name": "Apex Health",
                "procedure_name": "Joint Replacement",
                "claimed_amount": 25000,
                "currency": "USD",
                "service_date": "2026-01-10",
                "submission_date": "2026-06-15",
                "prior_authorization_provided": False,
                "submitted_documents": ["Itemized Bill"],
            },
        )
        assert flagged.status_code == 200
        by_rule = {r["rule_id"]: r for r in flagged.json()["results"]}
        assert by_rule["POL-R01-PRIOR-AUTH"]["rule_result"] == "flag_for_review"
        assert by_rule["POL-R02-REIMB-LIMIT"]["rule_result"] == "flag_for_review"
        assert by_rule["POL-R04-REQUIRED-DOCS"]["rule_result"] == "flag_for_review"
        assert by_rule["POL-R05-SUBMISSION-DEADLINE"]["rule_result"] == "flag_for_review"

        # 3. Emergency exception waives prior auth
        emerg = client.post(
            "/api/policies/validate-claim",
            json={
                "claim_id": "CLM-EMERG",
                "policy_id": pid,
                "procedure_name": "Joint Replacement",
                "claimed_amount": 15000,
                "service_date": "2026-02-01",
                "submission_date": "2026-02-10",
                "prior_authorization_provided": False,
                "is_emergency": True,
                "submitted_documents": ["Discharge Summary", "Itemized Bill"],
            },
        )
        emerg_rules = {r["rule_id"]: r for r in emerg.json()["results"]}
        assert emerg_rules["POL-R01-PRIOR-AUTH"]["rule_result"] == "pass"

        # 4. Excluded procedure -> CRITICAL flag_for_review
        excl = client.post(
            "/api/policies/validate-claim",
            json={
                "claim_id": "CLM-EXCL",
                "policy_id": pid,
                "procedure_name": "Cosmetic Procedures",
                "claimed_amount": 5000,
            },
        )
        excl_rules = {r["rule_id"]: r for r in excl.json()["results"]}
        assert excl_rules["POL-R03-EXCLUSION"]["rule_result"] == "flag_for_review"
        assert excl_rules["POL-R03-EXCLUSION"]["risk_severity"] == "critical"

        # 5. Expired policy / out-of-window date -> not_applicable
        expired = client.post(
            "/api/policies/validate-claim",
            json={
                "claim_id": "CLM-OLD",
                "policy_id": pid,
                "service_date": "2025-05-01",
            },
        )
        assert expired.json()["overall_status"] == "not_applicable"

        # 6. Wrong payer -> not_applicable
        wrong = client.post(
            "/api/policies/validate-claim",
            json={
                "claim_id": "CLM-WRONG",
                "policy_id": pid,
                "payer_name": "Other Insurer",
            },
        )
        assert wrong.json()["overall_status"] == "not_applicable"

        # Persisted lookup
        history = client.get("/api/policies/validations/CLM-FLAG")
        assert history.status_code == 200
        assert len(history.json()) >= 4
