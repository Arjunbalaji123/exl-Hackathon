"""
api/schemas/policy_clauses.py — Pydantic v2 schemas for Phase 3 structured clause extraction.
"""
from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class ClauseCategory(str, Enum):
    COVERAGE = "coverage"
    EXCLUSION = "exclusion"
    FINANCIAL = "financial"
    AUTHORIZATION = "authorization"
    MEDICAL_NECESSITY = "medical_necessity"
    CLAIM_SUBMISSION = "claim_submission"
    DRG_RULE = "drg_rule"
    GENERAL = "general"


class CoverageStatus(str, Enum):
    COVERED = "covered"
    CONDITIONAL = "conditional"
    EXCLUDED = "excluded"
    NOT_SPECIFIED = "not_specified"
    REQUIRES_REVIEW = "requires_review"


class ValidationStatus(str, Enum):
    GROUNDED = "grounded"
    REQUIRES_REVIEW = "requires_review"
    UNVERIFIED = "unverified"


class ReviewStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EDITED = "edited"


class ConditionType(str, Enum):
    COVERAGE = "coverage"
    EXCLUSION = "exclusion"
    PAYMENT = "payment"
    AUTHORIZATION = "authorization"
    NECESSITY = "necessity"
    SUBMISSION = "submission"
    EXCEPTION = "exception"


class EvidenceMatchType(str, Enum):
    EXACT = "exact"
    NORMALIZED = "normalized"
    PARTIAL = "partial"
    UNVERIFIED = "unverified"


class ClauseConditionSchema(BaseModel):
    condition_id: Optional[int] = None
    condition_type: ConditionType = ConditionType.COVERAGE
    description: str
    operator: Optional[str] = None
    threshold_value: Optional[float] = None
    threshold_unit: Optional[str] = None


class ClauseEvidenceSchema(BaseModel):
    evidence_id: Optional[int] = None
    page_number: int = Field(..., ge=1)
    segment_id: Optional[int] = None
    section_heading: Optional[str] = None
    quoted_text: str
    bbox: Optional[List[float]] = None
    match_type: EvidenceMatchType = EvidenceMatchType.EXACT


class ExtractedMetadataSchema(BaseModel):
    document_id: Optional[str] = None
    detected_payer_name: Optional[str] = None
    detected_policy_name: Optional[str] = None
    detected_policy_number: Optional[str] = None
    detected_policy_version: Optional[str] = None
    detected_effective_date: Optional[str] = None
    detected_expiration_date: Optional[str] = None
    policy_category: Optional[str] = None
    applicable_plan: Optional[str] = None
    geographic_applicability: Optional[str] = None
    extraction_method: str = "deterministic"
    source_pages: Dict[str, int] = Field(default_factory=dict)
    updated_at: Optional[str] = None


class PolicyClauseCandidate(BaseModel):
    """Normalized clause produced by deterministic or LLM stage before DB persistence."""
    category: ClauseCategory = ClauseCategory.GENERAL
    procedure_name: Optional[str] = None
    coverage_status: CoverageStatus = CoverageStatus.NOT_SPECIFIED
    drg_codes: List[str] = Field(default_factory=list)
    procedure_codes: List[str] = Field(default_factory=list)
    diagnosis_codes: List[str] = Field(default_factory=list)
    prior_authorization: Optional[bool] = None
    precertification_required: Optional[bool] = None
    referral_required: Optional[bool] = None
    emergency_exception: Optional[bool] = None
    reimbursement_limit: Optional[float] = None
    min_reimbursement: Optional[float] = None
    reimbursement_pct: Optional[float] = None
    deductible: Optional[float] = None
    copayment: Optional[float] = None
    coinsurance_pct: Optional[float] = None
    currency: Optional[str] = None
    limit_type: Optional[str] = None
    submission_deadline_days: Optional[int] = None
    length_of_stay_days: Optional[int] = None
    frequency_limit: Optional[str] = None
    age_restriction: Optional[str] = None
    medical_necessity_required: Optional[bool] = None
    required_documentation: List[str] = Field(default_factory=list)
    conditions: List[ClauseConditionSchema] = Field(default_factory=list)
    exceptions: List[str] = Field(default_factory=list)
    source_page: Optional[int] = Field(default=None, ge=1)
    source_text: str = ""
    section_heading: Optional[str] = None
    segment_id: Optional[int] = None
    bbox: Optional[List[float]] = None
    extraction_method: str = "deterministic"
    validation_status: ValidationStatus = ValidationStatus.REQUIRES_REVIEW
    validation_flags: List[str] = Field(default_factory=list)
    evidence: List[ClauseEvidenceSchema] = Field(default_factory=list)


class PolicyClauseResponse(BaseModel):
    clause_id: str
    document_id: str
    payer_name: Optional[str] = None
    policy_name: Optional[str] = None
    version_id: Optional[str] = None
    category: str
    procedure_name: Optional[str] = None
    coverage_status: str
    drg_codes: List[str] = Field(default_factory=list)
    procedure_codes: List[str] = Field(default_factory=list)
    diagnosis_codes: List[str] = Field(default_factory=list)
    prior_authorization: Optional[bool] = None
    precertification_required: Optional[bool] = None
    referral_required: Optional[bool] = None
    emergency_exception: Optional[bool] = None
    reimbursement_limit: Optional[float] = None
    min_reimbursement: Optional[float] = None
    reimbursement_pct: Optional[float] = None
    deductible: Optional[float] = None
    copayment: Optional[float] = None
    coinsurance_pct: Optional[float] = None
    currency: Optional[str] = None
    limit_type: Optional[str] = None
    submission_deadline_days: Optional[int] = None
    length_of_stay_days: Optional[int] = None
    frequency_limit: Optional[str] = None
    age_restriction: Optional[str] = None
    medical_necessity_required: Optional[bool] = None
    required_documentation: List[str] = Field(default_factory=list)
    exceptions: List[str] = Field(default_factory=list)
    conditions: List[ClauseConditionSchema] = Field(default_factory=list)
    evidence: List[ClauseEvidenceSchema] = Field(default_factory=list)
    source_page: Optional[int] = None
    source_text: str
    extraction_method: str
    validation_status: str
    validation_flags: List[str] = Field(default_factory=list)
    review_status: str = "pending"
    reviewer_id: Optional[str] = None
    review_comment: Optional[str] = None
    reviewed_at: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class ContradictionWarning(BaseModel):
    procedure_name: str
    clause_ids: List[str]
    statuses: List[str]
    detail: str


class ValidationSummary(BaseModel):
    total_clauses: int = 0
    grounded_count: int = 0
    requires_review_count: int = 0
    unverified_count: int = 0
    contradictions: List[ContradictionWarning] = Field(default_factory=list)
    currencies_detected: List[str] = Field(default_factory=list)
    date_consistency_ok: bool = True
    flags_breakdown: Dict[str, int] = Field(default_factory=dict)


class ExtractClausesRequest(BaseModel):
    use_llm: Optional[bool] = Field(
        default=None,
        description="Use configured LLM provider in addition to deterministic extraction (requires env key + external opt-in).",
    )
    force_refresh: bool = Field(
        default=False,
        description="Bypass extraction cache and re-run pipeline.",
    )


class ExtractClausesResponse(BaseModel):
    success: bool
    document_id: str
    extraction_method: str
    cache_hit: bool = False
    llm_used: bool = False
    llm_provider: Optional[str] = None
    llm_warning: Optional[str] = None
    clause_count: int = 0
    metadata: ExtractedMetadataSchema
    validation_summary: ValidationSummary
    job_id: Optional[str] = None
    latency_ms: float = 0.0
    message: str


class PolicyClausesListResponse(BaseModel):
    document_id: Optional[str] = None
    total: int
    skip: int
    limit: int
    clauses: List[PolicyClauseResponse]


class PolicyMetadataResponse(BaseModel):
    document_id: str
    analyst_metadata: Dict[str, Any]
    extracted_metadata: Optional[ExtractedMetadataSchema] = None


class PolicyExportResponse(BaseModel):
    document_id: str
    payer_name: str
    policy_name: str
    policy_number: Optional[str] = None
    policy_version: str
    effective_date: Optional[str] = None
    expiration_date: Optional[str] = None
    extracted_metadata: Optional[ExtractedMetadataSchema] = None
    validation_summary: ValidationSummary
    clauses: List[Dict[str, Any]]
