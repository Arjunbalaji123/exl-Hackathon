"""
api/routers/policy_comparison.py — REST endpoints for Cross-Payer Policy Comparison.

RBAC:
  • Read endpoints  : all authenticated users (patient, hospital, insurer, admin).
  • Write endpoints : admin (any policy) and owner-scoped insurer (own user_id only).
                      Enforced both here and in PolicyComparisonService.

NOTE: Static paths (/filters, /compare, /compare-matrix, /compare/export) are
declared BEFORE /{policy_id} to prevent FastAPI path-parameter shadowing.
"""
from __future__ import annotations

from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, Path, Query, Response, status

from api.dependencies import get_current_user, get_policy_comparison_service
from api.schemas.policy_comparison import (
    ComparisonFiltersResponse,
    CrossPayerComparisonResponse,
    PolicyCreateRequest,
    PolicyDetailResponse,
    PolicyMatrixRequest,
    PolicyMatrixResponse,
    PolicyRulesUpsertRequest,
    PolicySummary,
    PolicyUpdateRequest,
)
from api.services.policy_comparison_service import PolicyComparisonService

router = APIRouter(prefix="/policies", tags=["Cross-Payer Policy Comparison"])


# ── Static read / comparison routes (MUST precede /{policy_id}) ──────────────

@router.get(
    "/filters",
    response_model=ComparisonFiltersResponse,
    status_code=status.HTTP_200_OK,
    summary="List available payer, hospital, setting, and code facets",
)
def get_comparison_filters(
    current_user: dict = Depends(get_current_user),
    svc: PolicyComparisonService = Depends(get_policy_comparison_service),
) -> ComparisonFiltersResponse:
    return svc.get_filters()


@router.get(
    "/compare",
    response_model=CrossPayerComparisonResponse,
    status_code=status.HTTP_200_OK,
    summary="Compare payer pricing and policy terms for a billing or DRG code",
)
def compare_cross_payer(
    billing_code: Optional[str] = Query(None, description="Billing code (e.g. CPT/HCPCS/DRG)"),
    drg_code: Optional[str] = Query(None, description="MS-DRG code"),
    hospital_name: Optional[str] = Query(None, description="Optional hospital filter"),
    setting: Optional[str] = Query(None, description="INPATIENT | OUTPATIENT | BOTH | UNKNOWN"),
    payers: Optional[List[str]] = Query(None, description="Optional payer names to filter"),
    benchmark_only: bool = Query(True, description="Exclude rejected / non-benchmark MRF rows"),
    include_non_dollar: bool = Query(False, description="Include percentage/algorithm/unknown rows"),
    current_user: dict = Depends(get_current_user),
    svc: PolicyComparisonService = Depends(get_policy_comparison_service),
) -> CrossPayerComparisonResponse:
    return svc.compare_cross_payer(
        billing_code=billing_code,
        drg_code=drg_code,
        hospital_name=hospital_name,
        payers=payers,
        setting=setting,
        benchmark_only=benchmark_only,
        include_non_dollar=include_non_dollar,
    )


@router.post(
    "/compare-matrix",
    response_model=PolicyMatrixResponse,
    status_code=status.HTTP_200_OK,
    summary="Side-by-side policy terms and coverage diff matrix",
)
def compare_policy_matrix(
    body: PolicyMatrixRequest,
    current_user: dict = Depends(get_current_user),
    svc: PolicyComparisonService = Depends(get_policy_comparison_service),
) -> PolicyMatrixResponse:
    return svc.compare_policy_matrix(body)


@router.get(
    "/compare/export",
    status_code=status.HTTP_200_OK,
    summary="Export cross-payer comparison as JSON or CSV",
)
def export_comparison(
    billing_code: Optional[str] = Query(None),
    drg_code: Optional[str] = Query(None),
    hospital_name: Optional[str] = Query(None),
    setting: Optional[str] = Query(None),
    payers: Optional[List[str]] = Query(None),
    benchmark_only: bool = Query(True),
    include_non_dollar: bool = Query(False),
    format: Literal["json", "csv"] = Query("csv"),
    current_user: dict = Depends(get_current_user),
    svc: PolicyComparisonService = Depends(get_policy_comparison_service),
) -> Response:
    comparison = svc.compare_cross_payer(
        billing_code=billing_code,
        drg_code=drg_code,
        hospital_name=hospital_name,
        payers=payers,
        setting=setting,
        benchmark_only=benchmark_only,
        include_non_dollar=include_non_dollar,
    )
    if format == "json":
        return Response(
            content=comparison.model_dump_json(indent=2),
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="cross_payer_comparison.json"'},
        )
    csv_text = svc.format_comparison_csv(comparison)
    return Response(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="cross_payer_comparison.csv"'},
    )


# ── Policy collection routes ─────────────────────────────────────────────────

@router.get(
    "",
    response_model=List[PolicySummary],
    status_code=status.HTTP_200_OK,
    summary="List stored payer policies",
)
def list_policies(
    payer_name: Optional[str] = Query(None),
    plan_type: Optional[str] = Query(None),
    is_active: Optional[bool] = Query(None),
    current_user: dict = Depends(get_current_user),
    svc: PolicyComparisonService = Depends(get_policy_comparison_service),
) -> List[PolicySummary]:
    return svc.list_policies(
        payer_name=payer_name,
        plan_type=plan_type,
        is_active=is_active,
    )


@router.post(
    "",
    response_model=PolicyDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a payer policy (admin or owner-scoped insurer)",
)
def create_policy(
    body: PolicyCreateRequest,
    current_user: dict = Depends(get_current_user),
    svc: PolicyComparisonService = Depends(get_policy_comparison_service),
) -> PolicyDetailResponse:
    return svc.create_policy(body, current_user)


# ── Dynamic policy ID routes (MUST be last) ──────────────────────────────────

@router.get(
    "/{policy_id}",
    response_model=PolicyDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Get a payer policy and its coverage rules",
)
def get_policy(
    policy_id: str = Path(..., description="Policy identifier"),
    current_user: dict = Depends(get_current_user),
    svc: PolicyComparisonService = Depends(get_policy_comparison_service),
) -> PolicyDetailResponse:
    return svc.get_policy(policy_id)


@router.put(
    "/{policy_id}",
    response_model=PolicyDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Update a payer policy (admin or owner insurer only)",
)
def update_policy(
    body: PolicyUpdateRequest,
    policy_id: str = Path(..., description="Policy identifier"),
    current_user: dict = Depends(get_current_user),
    svc: PolicyComparisonService = Depends(get_policy_comparison_service),
) -> PolicyDetailResponse:
    return svc.update_policy(policy_id, body, current_user)


@router.put(
    "/{policy_id}/rules",
    response_model=PolicyDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Bulk upsert coverage rules on a policy (admin or owner insurer only)",
)
def upsert_policy_rules(
    body: PolicyRulesUpsertRequest,
    policy_id: str = Path(..., description="Policy identifier"),
    current_user: dict = Depends(get_current_user),
    svc: PolicyComparisonService = Depends(get_policy_comparison_service),
) -> PolicyDetailResponse:
    return svc.upsert_policy_rules(policy_id, body, current_user)
