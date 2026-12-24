"""
api/schemas/policy_comparison.py — Pydantic models for Cross-Payer Policy Comparison.

All policy cost-sharing and coverage fields are explicitly nullable so that
missing attributes stay `null` instead of being coerced to `0` or `false`.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, model_validator


SettingType = Literal["INPATIENT", "OUTPATIENT", "BOTH", "UNKNOWN"]
RowSourceType = Literal["mrf_and_policy", "mrf_only", "policy_only"]
MatchType = Literal["exact_plan", "payer_fallback", "unmatched"]
PolicyStatusType = Literal["complete", "partial", "missing"]


# ─────────────────────────────────────────────────────────────────────────────
# Policy & Coverage Rule Schemas
# ─────────────────────────────────────────────────────────────────────────────

class PolicyCoverageRuleInput(BaseModel):
    billing_code: str = Field(..., min_length=1, max_length=128)
    billing_code_type: Optional[str] = Field(None, max_length=128)
    service_description: Optional[str] = None
    setting: SettingType = "BOTH"
    is_covered: Optional[bool] = None
    requires_pre_auth: Optional[bool] = None
    copay_amount: Optional[float] = Field(None, ge=0.0)
    coinsurance_pct: Optional[float] = Field(None, ge=0.0, le=100.0)
    coverage_limit: Optional[float] = Field(None, ge=0.0)
    exclusion_reason: Optional[str] = None


class PolicyCoverageRuleResponse(PolicyCoverageRuleInput):
    id: int
    policy_id: str


class PolicyCreateRequest(BaseModel):
    payer_name: str = Field(..., min_length=1, max_length=512)
    plan_name: str = Field(..., min_length=1, max_length=512)
    plan_type: Optional[str] = Field(None, max_length=64)
    insurer_user_id: Optional[str] = Field(None, max_length=64)
    effective_date: Optional[date] = None
    expiry_date: Optional[date] = None
    annual_deductible: Optional[float] = Field(None, ge=0.0)
    oop_max: Optional[float] = Field(None, ge=0.0)
    default_coinsurance_pct: Optional[float] = Field(None, ge=0.0, le=100.0)
    default_copay: Optional[float] = Field(None, ge=0.0)
    requires_pre_auth: Optional[bool] = None
    is_default_for_payer: bool = False
    is_active: bool = True
    notes: Optional[str] = None
    coverage_rules: List[PolicyCoverageRuleInput] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_dates(self) -> "PolicyCreateRequest":
        if self.effective_date and self.expiry_date and self.expiry_date < self.effective_date:
            raise ValueError("expiry_date must be on or after effective_date")
        return self


class PolicyUpdateRequest(BaseModel):
    payer_name: Optional[str] = Field(None, min_length=1, max_length=512)
    plan_name: Optional[str] = Field(None, min_length=1, max_length=512)
    plan_type: Optional[str] = Field(None, max_length=64)
    insurer_user_id: Optional[str] = Field(None, max_length=64)
    effective_date: Optional[date] = None
    expiry_date: Optional[date] = None
    annual_deductible: Optional[float] = Field(None, ge=0.0)
    oop_max: Optional[float] = Field(None, ge=0.0)
    default_coinsurance_pct: Optional[float] = Field(None, ge=0.0, le=100.0)
    default_copay: Optional[float] = Field(None, ge=0.0)
    requires_pre_auth: Optional[bool] = None
    is_default_for_payer: Optional[bool] = None
    is_active: Optional[bool] = None
    notes: Optional[str] = None

    @model_validator(mode="after")
    def validate_dates(self) -> "PolicyUpdateRequest":
        if self.effective_date and self.expiry_date and self.expiry_date < self.effective_date:
            raise ValueError("expiry_date must be on or after effective_date")
        return self


class PolicyRulesUpsertRequest(BaseModel):
    rules: List[PolicyCoverageRuleInput] = Field(..., min_length=1)


class PolicySummary(BaseModel):
    policy_id: str
    payer_name: str
    plan_name: str
    plan_type: Optional[str] = None
    insurer_user_id: Optional[str] = None
    effective_date: Optional[str] = None
    expiry_date: Optional[str] = None
    annual_deductible: Optional[float] = None
    oop_max: Optional[float] = None
    default_coinsurance_pct: Optional[float] = None
    default_copay: Optional[float] = None
    requires_pre_auth: Optional[bool] = None
    is_default_for_payer: bool = False
    is_active: bool = True
    notes: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class PolicyDetailResponse(PolicySummary):
    coverage_rules: List[PolicyCoverageRuleResponse] = Field(default_factory=list)


# ─────────────────────────────────────────────────────────────────────────────
# Filter Facets
# ─────────────────────────────────────────────────────────────────────────────

class CodeFacet(BaseModel):
    billing_code: Optional[str] = None
    drg_code: Optional[str] = None
    billing_code_type: Optional[str] = None
    service_description: Optional[str] = None
    record_count: int


class ComparisonFiltersResponse(BaseModel):
    payers: List[str] = Field(default_factory=list)
    hospitals: List[str] = Field(default_factory=list)
    settings: List[str] = Field(default_factory=list)
    codes: List[CodeFacet] = Field(default_factory=list)


# ─────────────────────────────────────────────────────────────────────────────
# Cross-Payer Rate + Policy Comparison
# ─────────────────────────────────────────────────────────────────────────────

class PayerOfferRow(BaseModel):
    mrf_record_id: Optional[str] = None
    payer_name: Optional[str] = None
    plan_name: Optional[str] = None
    policy_id: Optional[str] = None
    hospital_name: Optional[str] = None
    setting: str = "UNKNOWN"
    source: RowSourceType
    match_type: MatchType
    policy_status: PolicyStatusType
    missing_policy_fields: List[str] = Field(default_factory=list)

    price_type: Optional[str] = None
    price_representation: Optional[str] = None
    price_amount: Optional[float] = None
    price_percentage: Optional[float] = None
    price_algorithm: Optional[str] = None
    currency: Optional[str] = None

    rank: Optional[int] = None
    delta_from_min: Optional[float] = None
    delta_from_min_pct: Optional[float] = None
    delta_from_median: Optional[float] = None
    delta_from_median_pct: Optional[float] = None

    is_covered: Optional[bool] = None
    requires_pre_auth: Optional[bool] = None
    annual_deductible: Optional[float] = None
    oop_max: Optional[float] = None
    copay_amount: Optional[float] = None
    coinsurance_pct: Optional[float] = None
    coverage_limit: Optional[float] = None
    exclusion_reason: Optional[str] = None

    estimated_patient_oop: Optional[float] = None
    oop_assumption: Optional[str] = None

    validation_status: Optional[str] = None
    quality_score: Optional[int] = None
    is_benchmark_eligible: Optional[bool] = None
    record_warnings: List[str] = Field(default_factory=list)


class ComparisonSummaryStats(BaseModel):
    payer_count: int = 0
    offer_count: int = 0
    dollar_offer_count: int = 0
    non_dollar_offer_count: int = 0
    min_price: Optional[float] = None
    max_price: Optional[float] = None
    median_price: Optional[float] = None
    mean_price: Optional[float] = None
    price_spread: Optional[float] = None
    spread_pct: Optional[float] = None
    lowest_payer: Optional[str] = None
    highest_payer: Optional[str] = None


class CrossPayerComparisonResponse(BaseModel):
    billing_code: Optional[str] = None
    drg_code: Optional[str] = None
    service_description: Optional[str] = None
    hospital_name: Optional[str] = None
    setting: Optional[str] = None
    filters_applied: Dict[str, Any] = Field(default_factory=dict)
    summary: ComparisonSummaryStats
    rows: List[PayerOfferRow] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)


# ─────────────────────────────────────────────────────────────────────────────
# Policy-to-Policy Matrix Comparison
# ─────────────────────────────────────────────────────────────────────────────

class PolicyMatrixRequest(BaseModel):
    policy_ids: List[str] = Field(..., min_length=2, max_length=10)
    billing_codes: Optional[List[str]] = None


class PolicyCoverageCell(BaseModel):
    is_covered: Optional[bool] = None
    requires_pre_auth: Optional[bool] = None
    copay_amount: Optional[float] = None
    coinsurance_pct: Optional[float] = None
    coverage_limit: Optional[float] = None
    exclusion_reason: Optional[str] = None
    source: Literal["rule_override", "policy_default", "missing"] = "missing"


class PolicyCoverageMatrixRow(BaseModel):
    billing_code: str
    billing_code_type: Optional[str] = None
    service_description: Optional[str] = None
    setting: str
    comparison_status: Literal[
        "identical",
        "coverage_differs",
        "pre_auth_differs",
        "cost_sharing_differs",
        "multiple_differences",
        "incomplete",
    ]
    by_policy: Dict[str, PolicyCoverageCell] = Field(default_factory=dict)


class PolicyMatrixSummary(BaseModel):
    total_codes_compared: int = 0
    covered_by_all: int = 0
    covered_by_some: int = 0
    pre_auth_differences: int = 0
    cost_sharing_differences: int = 0


class PolicyMatrixResponse(BaseModel):
    policies: List[PolicySummary] = Field(default_factory=list)
    plan_differences: Dict[str, Any] = Field(default_factory=dict)
    coverage_rows: List[PolicyCoverageMatrixRow] = Field(default_factory=list)
    summary: PolicyMatrixSummary
    warnings: List[str] = Field(default_factory=list)
