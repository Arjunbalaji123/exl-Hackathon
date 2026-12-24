"""
api/schemas/policy_workflow.py — Pydantic v2 schemas for Phases 4, 5, and 6:
  - Phase 4: Clause edit, approve, reject, revision history
  - Phase 5: Cross-payer policy comparison & export
  - Phase 6: Policy-based claim validation results
"""
from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


# ── Phase 4: Review & Revision History ───────────────────────────────────────

class ClauseUpdateRequest(BaseModel):
    category: Optional[str] = None
    procedure_name: Optional[str] = None
    coverage_status: Optional[str] = None
    drg_codes: Optional[List[str]] = None
    prior_authorization: Optional[bool] = None
    precertification_required: Optional[bool] = None
    referral_required: Optional[bool] = None
    emergency_exception: Optional[bool] = None
    reimbursement_limit: Optional[float] = Field(default=None, ge=0.0)
    min_reimbursement: Optional[float] = Field(default=None, ge=0.0)
    reimbursement_pct: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    deductible: Optional[float] = Field(default=None, ge=0.0)
    copayment: Optional[float] = Field(default=None, ge=0.0)
    coinsurance_pct: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    currency: Optional[str] = None
    limit_type: Optional[str] = None
    submission_deadline_days: Optional[int] = Field(default=None, ge=0)
    length_of_stay_days: Optional[int] = Field(default=None, ge=0)
    frequency_limit: Optional[str] = None
    age_restriction: Optional[str] = None
    medical_necessity_required: Optional[bool] = None
    required_documentation: Optional[List[str]] = None
    exceptions: Optional[List[str]] = None
    review_comment: Optional[str] = None


class ClauseReviewActionRequest(BaseModel):
    comment: Optional[str] = Field(default=None, max_length=1000)


class PolicyRevisionResponse(BaseModel):
    review_id: int
    clause_id: str
    document_id: str
    action: str
    reviewer_id: Optional[str] = None
    comment: Optional[str] = None
    previous_snapshot: Optional[Dict[str, Any]] = None
    new_snapshot: Optional[Dict[str, Any]] = None
    created_at: Optional[str] = None


class PolicyRevisionsListResponse(BaseModel):
    clause_id: str
    revisions: List[PolicyRevisionResponse]


# ── Phase 5: Cross-Payer Policy Comparison ───────────────────────────────────

class ComparisonStatus(str, Enum):
    SAME = "same"
    DIFFERENT = "different"
    CONDITIONAL = "conditional"
    NOT_SPECIFIED = "not_specified"
    REQUIRES_REVIEW = "requires_review"


class PolicyCompareRequest(BaseModel):
    policy_ids: List[str] = Field(..., min_length=2, description="Two or more policy document IDs to compare")
    procedure: Optional[str] = Field(default=None, description="Optional procedure name filter")
    drg_code: Optional[str] = Field(default=None, description="Optional explicit DRG code filter (e.g. DRG-470)")
    categories: Optional[List[str]] = Field(default=None, description="Optional comparison categories subset")


class ComparisonPayerCell(BaseModel):
    document_id: str
    payer_name: str
    policy_name: str
    policy_version: str
    display_value: str
    raw_value: Any = None
    clause_id: Optional[str] = None
    source_page: Optional[int] = None
    source_text: Optional[str] = None
    review_status: Optional[str] = None
    currency: Optional[str] = None
    limit_type: Optional[str] = None


class ComparisonMatrixRow(BaseModel):
    requirement_key: str
    requirement_label: str
    category: str
    status: ComparisonStatus
    note: Optional[str] = None
    values: Dict[str, ComparisonPayerCell] = Field(default_factory=dict)


class PolicyCompareResponse(BaseModel):
    comparison_id: str
    policy_ids: List[str]
    policies: List[Dict[str, Any]]
    procedure: Optional[str] = None
    drg_code: Optional[str] = None
    matrix: List[ComparisonMatrixRow]
    compatibility_warnings: List[str] = Field(default_factory=list)
    summary: str
    latency_ms: float = 0.0
    created_at: Optional[str] = None


# ── Phase 6: Policy-Based Claim Validation ───────────────────────────────────

class RuleResultEnum(str, Enum):
    PASS = "pass"
    FLAG_FOR_REVIEW = "flag_for_review"
    REQUIRES_REVIEW = "requires_review"
    NOT_APPLICABLE = "not_applicable"


class ClaimValidationRequest(BaseModel):
    claim_id: str = Field(..., description="Existing MediVerify claim ID or synthetic demo claim ID")
    policy_id: Optional[str] = Field(default=None, description="Optional specific policy document ID")
    payer_name: Optional[str] = Field(default=None, description="Payer name for applicability matching")
    procedure_name: Optional[str] = Field(default=None, description="Procedure performed (overrides/supplements claim items)")
    drg_code: Optional[str] = Field(default=None, description="Explicit DRG code on the claim, if any")
    claimed_amount: Optional[float] = Field(default=None, ge=0.0)
    currency: Optional[str] = Field(default="USD")
    service_date: Optional[str] = Field(default=None, description="YYYY-MM-DD")
    submission_date: Optional[str] = Field(default=None, description="YYYY-MM-DD")
    prior_authorization_provided: Optional[bool] = Field(default=None)
    is_emergency: Optional[bool] = Field(default=False)
    submitted_documents: Optional[List[str]] = Field(default=None)


class ValidationRuleResult(BaseModel):
    validation_id: str
    claim_id: str
    policy_id: Optional[str] = None
    policy_version: Optional[str] = None
    rule_id: str
    rule_result: RuleResultEnum
    risk_severity: str
    explanation: str
    clause_id: Optional[str] = None
    source_page: Optional[int] = None
    source_evidence: Optional[str] = None
    recommended_action: str
    created_at: Optional[str] = None


class ClaimValidationResponse(BaseModel):
    claim_id: str
    policy_id: Optional[str] = None
    policy_name: Optional[str] = None
    policy_version: Optional[str] = None
    overall_status: RuleResultEnum
    risk_score: float = Field(default=0.0, ge=0.0, le=1.0)
    verified_clauses_evaluated: int = 0
    unverified_clauses_skipped: int = 0
    results: List[ValidationRuleResult]
    advisory_notice: str = (
        "Policy validation flags claims for analyst review only. "
        "It never automatically denies a claim."
    )
