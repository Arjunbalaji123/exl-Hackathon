"""
api/services/policy_review_service.py — Phase 4 analyst verification workflow.

Supports editing, approving, and rejecting extracted clauses while maintaining
a complete before/after revision history and logging events to AuditLogger.
"""
from __future__ import annotations

import logging
from typing import Any, List, Optional

from fastapi import HTTPException, status

from api.schemas.policy_workflow import ClauseUpdateRequest
from ledger.audit import AuditAction, AuditStatus
from ledger.policy_db import PolicyRepository

logger = logging.getLogger(__name__)

_SNAPSHOT_FIELDS = (
    "category",
    "procedure_name",
    "coverage_status",
    "drg_codes",
    "prior_authorization",
    "precertification_required",
    "referral_required",
    "emergency_exception",
    "reimbursement_limit",
    "min_reimbursement",
    "reimbursement_pct",
    "deductible",
    "copayment",
    "coinsurance_pct",
    "currency",
    "limit_type",
    "submission_deadline_days",
    "length_of_stay_days",
    "frequency_limit",
    "medical_necessity_required",
    "required_documentation",
    "exceptions",
    "review_status",
)


def _snapshot(clause: dict) -> dict:
    return {k: clause.get(k) for k in _SNAPSHOT_FIELDS}


class PolicyReviewService:
    def __init__(self, db: Any, audit_logger: Any) -> None:
        self._db = db
        self._repo = PolicyRepository(db)
        self._audit_logger = audit_logger

    def _log_audit(
        self,
        action: AuditAction,
        audit_status: AuditStatus,
        actor: str,
        detail: str,
    ) -> None:
        if self._audit_logger is None:
            return
        try:
            self._audit_logger.log(
                action,
                status=audit_status,
                bill_hash=None,
                block_index=None,
                actor=actor,
                detail=detail,
            )
        except Exception as exc:
            logger.warning("Review audit log failed: %s", exc)

    def _sync_document_review_status(self, document_id: str) -> None:
        counts = self._repo.fetch_clause_review_counts(document_id)
        if counts["total"] == 0:
            return
        if counts["pending"] == 0 and counts["edited"] == 0 and counts["approved"] > 0:
            self._repo.update_policy_extraction_state(
                document_id, processing_status="verified", error_message=None
            )
        else:
            self._repo.update_policy_extraction_state(
                document_id, processing_status="pending_review", error_message=None
            )

    def update_clause(
        self,
        clause_id: str,
        patch: ClauseUpdateRequest,
        *,
        actor_id: str,
    ) -> dict:
        existing = self._repo.fetch_clause_by_id(clause_id)
        if not existing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Policy clause not found.",
            )

        updates = patch.model_dump(exclude_unset=True)
        comment = updates.pop("review_comment", None)
        if not updates and comment is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No clause fields provided to update.",
            )

        prev_snap = _snapshot(existing)
        updated = self._repo.update_clause_fields(
            clause_id,
            updates,
            reviewer_id=actor_id,
            review_status="edited",
            comment=comment,
        )
        if not updated:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Policy clause not found.",
            )

        new_snap = _snapshot(updated)
        self._repo.insert_policy_review(
            clause_id=clause_id,
            document_id=existing["document_id"],
            action="edited",
            reviewer_id=actor_id,
            comment=comment,
            previous_snapshot=prev_snap,
            new_snapshot=new_snap,
        )
        self._sync_document_review_status(existing["document_id"])
        self._log_audit(
            AuditAction.VALIDATION,
            AuditStatus.SUCCESS,
            actor_id,
            f"[POLICY] [{existing['document_id']}] Clause {clause_id} modified ({', '.join(sorted(updates.keys()))}).",
        )
        return updated

    def approve_clause(
        self,
        clause_id: str,
        *,
        comment: Optional[str],
        actor_id: str,
    ) -> dict:
        existing = self._repo.fetch_clause_by_id(clause_id)
        if not existing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Policy clause not found.",
            )

        prev_snap = _snapshot(existing)
        updated = self._repo.update_clause_fields(
            clause_id,
            {},
            reviewer_id=actor_id,
            review_status="approved",
            comment=comment,
        )
        if not updated:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Policy clause not found.",
            )

        new_snap = _snapshot(updated)
        self._repo.insert_policy_review(
            clause_id=clause_id,
            document_id=existing["document_id"],
            action="approved",
            reviewer_id=actor_id,
            comment=comment,
            previous_snapshot=prev_snap,
            new_snapshot=new_snap,
        )
        self._sync_document_review_status(existing["document_id"])
        self._log_audit(
            AuditAction.VERIFICATION,
            AuditStatus.SUCCESS,
            actor_id,
            f"[POLICY] [{existing['document_id']}] Clause {clause_id} approved.",
        )
        return updated

    def reject_clause(
        self,
        clause_id: str,
        *,
        comment: Optional[str],
        actor_id: str,
    ) -> dict:
        existing = self._repo.fetch_clause_by_id(clause_id)
        if not existing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Policy clause not found.",
            )

        prev_snap = _snapshot(existing)
        updated = self._repo.update_clause_fields(
            clause_id,
            {},
            reviewer_id=actor_id,
            review_status="rejected",
            comment=comment,
        )
        if not updated:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Policy clause not found.",
            )

        new_snap = _snapshot(updated)
        self._repo.insert_policy_review(
            clause_id=clause_id,
            document_id=existing["document_id"],
            action="rejected",
            reviewer_id=actor_id,
            comment=comment,
            previous_snapshot=prev_snap,
            new_snapshot=new_snap,
        )
        self._sync_document_review_status(existing["document_id"])
        self._log_audit(
            AuditAction.VERIFICATION,
            AuditStatus.WARNING,
            actor_id,
            f"[POLICY] [{existing['document_id']}] Clause {clause_id} rejected.",
        )
        return updated

    def get_revisions(self, clause_id: str) -> dict:
        existing = self._repo.fetch_clause_by_id(clause_id)
        if not existing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Policy clause not found.",
            )
        revs = self._repo.fetch_clause_revisions(clause_id)
        return {"clause_id": clause_id, "revisions": revs}
