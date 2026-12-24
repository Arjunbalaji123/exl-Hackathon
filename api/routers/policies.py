"""
api/routers/policies.py — REST API endpoints for Policy Intelligence (Phase 2).

All endpoints require a valid JWT bearer token (get_current_user) and are
restricted to authorized roles ('insurer' or 'admin').

NOTE: Static routes (/summary, /upload, /upload-batch) are declared BEFORE
dynamic /{policy_id} routes to prevent FastAPI path-parameter shadowing.
"""
from __future__ import annotations

import logging
from typing import List, Optional

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Path,
    Query,
    UploadFile,
    status,
)
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response

from api.dependencies import (
    get_clause_extraction_service,
    get_current_user,
    get_policy_comparison_service,
    get_policy_review_service,
    get_policy_service,
    get_policy_validation_service,
)
from api.schemas.policy_workflow import (
    ClaimValidationRequest,
    ClaimValidationResponse,
    ClauseReviewActionRequest,
    ClauseUpdateRequest,
    PolicyCompareRequest,
    PolicyCompareResponse,
    PolicyRevisionsListResponse,
    ValidationRuleResult,
)
from api.services.policy_comparison_service import PolicyComparisonService
from api.services.policy_review_service import PolicyReviewService
from api.services.policy_validation_service import PolicyValidationService
from api.schemas.policy_clauses import (
    ExtractClausesRequest,
    ExtractClausesResponse,
    PolicyClauseResponse,
    PolicyClausesListResponse,
    PolicyExportResponse,
    PolicyMetadataResponse,
)
from api.services.clause_extraction_service import ClauseExtractionService
from api.schemas.policies import (
    BatchUploadItemResult,
    ExtractRequest,
    PolicyBatchUploadResponse,
    PolicyDeleteResponse,
    PolicyDetailResponse,
    PolicyHistoryResponse,
    PolicyListResponse,
    PolicySegmentsResponse,
    PolicyStatusResponse,
    PolicySummaryResponse,
    PolicyUploadResponse,
)
from api.services.policy_service import PolicyService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/policies", tags=["Policy Intelligence"])

_ALLOWED_ROLES = ("insurer", "admin")


def _require_policy_role(current_user: dict) -> None:
    if current_user.get("user_type") not in _ALLOWED_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. Insurer or Administrator role required.",
        )


# ── Static routes (MUST precede /{policy_id}) ────────────────────────────────

@router.get(
    "/summary",
    response_model=PolicySummaryResponse,
    status_code=status.HTTP_200_OK,
    summary="Get Policy Intelligence overview counts",
)
def get_policy_summary(
    current_user: dict = Depends(get_current_user),
    svc: PolicyService = Depends(get_policy_service),
) -> dict:
    _require_policy_role(current_user)
    return svc.get_summary()


@router.get(
    "/clauses/all",
    response_model=PolicyClausesListResponse,
    status_code=status.HTTP_200_OK,
    summary="Search and filter extracted clauses across all policies",
)
def list_all_clauses(
    payer_name: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    coverage_status: Optional[str] = Query(default=None),
    review_status: Optional[str] = Query(default=None),
    validation_status: Optional[str] = Query(default=None),
    drg_code: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    current_user: dict = Depends(get_current_user),
    clause_svc: ClauseExtractionService = Depends(get_clause_extraction_service),
) -> dict:
    _require_policy_role(current_user)
    return clause_svc.list_clauses(
        payer_name=payer_name,
        category=category,
        coverage_status=coverage_status,
        review_status=review_status,
        validation_status=validation_status,
        drg_code=drg_code,
        search=search,
        skip=skip,
        limit=limit,
    )


@router.get(
    "/clauses/{clause_id}",
    response_model=PolicyClauseResponse,
    status_code=status.HTTP_200_OK,
    summary="Get single structured policy clause with evidence and conditions",
)
def get_clause_detail(
    clause_id: str = Path(..., description="Clause identifier (e.g. CL-XXXXXXXX-001)"),
    current_user: dict = Depends(get_current_user),
    clause_svc: ClauseExtractionService = Depends(get_clause_extraction_service),
) -> dict:
    _require_policy_role(current_user)
    return clause_svc.get_clause(clause_id)


# ── Phase 4: Analyst Review & Revisions ──────────────────────────────────────

@router.patch(
    "/clauses/{clause_id}",
    response_model=PolicyClauseResponse,
    status_code=status.HTTP_200_OK,
    summary="Edit extracted values of a policy clause (records revision history)",
)
def update_clause(
    body: ClauseUpdateRequest,
    clause_id: str = Path(..., description="Clause identifier"),
    current_user: dict = Depends(get_current_user),
    review_svc: PolicyReviewService = Depends(get_policy_review_service),
) -> dict:
    _require_policy_role(current_user)
    return review_svc.update_clause(clause_id, body, actor_id=current_user["user_id"])


@router.post(
    "/clauses/{clause_id}/approve",
    response_model=PolicyClauseResponse,
    status_code=status.HTTP_200_OK,
    summary="Approve an extracted policy clause for use in claim validation",
)
def approve_clause(
    clause_id: str = Path(..., description="Clause identifier"),
    body: Optional[ClauseReviewActionRequest] = None,
    current_user: dict = Depends(get_current_user),
    review_svc: PolicyReviewService = Depends(get_policy_review_service),
) -> dict:
    _require_policy_role(current_user)
    return review_svc.approve_clause(
        clause_id,
        comment=body.comment if body else None,
        actor_id=current_user["user_id"],
    )


@router.post(
    "/clauses/{clause_id}/reject",
    response_model=PolicyClauseResponse,
    status_code=status.HTTP_200_OK,
    summary="Reject an extracted policy clause",
)
def reject_clause(
    clause_id: str = Path(..., description="Clause identifier"),
    body: Optional[ClauseReviewActionRequest] = None,
    current_user: dict = Depends(get_current_user),
    review_svc: PolicyReviewService = Depends(get_policy_review_service),
) -> dict:
    _require_policy_role(current_user)
    return review_svc.reject_clause(
        clause_id,
        comment=body.comment if body else None,
        actor_id=current_user["user_id"],
    )


@router.get(
    "/clauses/{clause_id}/revisions",
    response_model=PolicyRevisionsListResponse,
    status_code=status.HTTP_200_OK,
    summary="Get full analyst revision history for a clause",
)
def get_clause_revisions(
    clause_id: str = Path(..., description="Clause identifier"),
    current_user: dict = Depends(get_current_user),
    review_svc: PolicyReviewService = Depends(get_policy_review_service),
) -> dict:
    _require_policy_role(current_user)
    return review_svc.get_revisions(clause_id)


# ── Phase 5: Cross-Payer Policy Comparison ───────────────────────────────────

@router.post(
    "/compare",
    response_model=PolicyCompareResponse,
    status_code=status.HTTP_200_OK,
    summary="Compare two or more insurance policies across structured requirements",
)
def compare_policies(
    body: PolicyCompareRequest,
    current_user: dict = Depends(get_current_user),
    comp_svc: PolicyComparisonService = Depends(get_policy_comparison_service),
) -> dict:
    _require_policy_role(current_user)
    return comp_svc.compare_policies(
        policy_ids=body.policy_ids,
        procedure=body.procedure,
        drg_code=body.drg_code,
        categories=body.categories,
        actor_id=current_user["user_id"],
    )


@router.get(
    "/comparisons",
    status_code=status.HTTP_200_OK,
    summary="List recent saved cross-payer policy comparisons",
)
def list_comparisons(
    limit: int = Query(default=30, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    comp_svc: PolicyComparisonService = Depends(get_policy_comparison_service),
) -> list:
    _require_policy_role(current_user)
    return comp_svc.list_comparisons(limit=limit)


@router.get(
    "/comparisons/{comparison_id}/export",
    status_code=status.HTTP_200_OK,
    summary="Export a saved policy comparison matrix as CSV",
)
def export_comparison_csv(
    comparison_id: str = Path(..., description="Comparison ID (e.g. CMP-XXXXXXXX)"),
    current_user: dict = Depends(get_current_user),
    comp_svc: PolicyComparisonService = Depends(get_policy_comparison_service),
) -> Response:
    _require_policy_role(current_user)
    csv_text, filename = comp_svc.export_comparison_csv(comparison_id)
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ── Phase 6: Policy-Based Claim Validation ───────────────────────────────────

@router.post(
    "/validate-claim",
    response_model=ClaimValidationResponse,
    status_code=status.HTTP_200_OK,
    summary="Validate a claim against analyst-verified clauses of an applicable policy",
)
def validate_claim_against_policy(
    body: ClaimValidationRequest,
    current_user: dict = Depends(get_current_user),
    val_svc: PolicyValidationService = Depends(get_policy_validation_service),
) -> dict:
    _require_policy_role(current_user)
    return val_svc.validate_claim(body, actor_id=current_user["user_id"])


@router.get(
    "/validations/{claim_id}",
    response_model=List[ValidationRuleResult],
    status_code=status.HTTP_200_OK,
    summary="Get persisted policy validation results for a claim",
)
def get_claim_policy_validations(
    claim_id: str = Path(..., description="Claim ID"),
    current_user: dict = Depends(get_current_user),
    val_svc: PolicyValidationService = Depends(get_policy_validation_service),
) -> list:
    _require_policy_role(current_user)
    return val_svc.get_claim_validations(claim_id)


@router.post(
    "/upload",
    response_model=PolicyUploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a policy PDF document and optionally extract text",
)
async def upload_policy_document(
    file: UploadFile = File(..., description="Insurance policy PDF file"),
    payer_name: str = Form(..., description="Insurance payer name"),
    policy_name: str = Form(..., description="Policy document name"),
    policy_version: str = Form(default="1.0", description="Policy version label"),
    policy_number: Optional[str] = Form(default=None, description="Optional policy number"),
    effective_date: Optional[str] = Form(default=None, description="Effective date (YYYY-MM-DD)"),
    expiration_date: Optional[str] = Form(default=None, description="Expiration date (YYYY-MM-DD)"),
    auto_extract: bool = Form(default=True, description="Automatically run PDF text extraction"),
    use_ocr: Optional[bool] = Form(default=None, description="Override OCR fallback setting"),
    current_user: dict = Depends(get_current_user),
    svc: PolicyService = Depends(get_policy_service),
) -> dict:
    _require_policy_role(current_user)
    return await svc.upload_policy(
        file=file,
        payer_name=payer_name,
        policy_name=policy_name,
        policy_version=policy_version,
        policy_number=policy_number,
        effective_date=effective_date,
        expiration_date=expiration_date,
        auto_extract=auto_extract,
        use_ocr=use_ocr,
        actor_id=current_user["user_id"],
    )


@router.post(
    "/upload-batch",
    response_model=PolicyBatchUploadResponse,
    status_code=status.HTTP_200_OK,
    summary="Upload multiple policy PDF documents in one request",
)
async def upload_policy_batch(
    files: List[UploadFile] = File(..., description="One or more PDF policy files"),
    payer_name: str = Form(..., description="Insurance payer name applied to batch"),
    policy_name_prefix: Optional[str] = Form(
        default=None,
        description="Optional prefix; defaults to sanitized filename stem per file",
    ),
    policy_version: str = Form(default="1.0", description="Policy version label"),
    effective_date: Optional[str] = Form(default=None, description="Effective date (YYYY-MM-DD)"),
    expiration_date: Optional[str] = Form(default=None, description="Expiration date (YYYY-MM-DD)"),
    auto_extract: bool = Form(default=True, description="Automatically run PDF text extraction"),
    use_ocr: Optional[bool] = Form(default=None, description="Override OCR fallback setting"),
    current_user: dict = Depends(get_current_user),
    svc: PolicyService = Depends(get_policy_service),
) -> dict:
    _require_policy_role(current_user)
    if not files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one PDF file must be provided.",
        )

    results: List[BatchUploadItemResult] = []
    succeeded = 0
    failed = 0
    duplicates = 0

    for idx, upload in enumerate(files):
        fname = upload.filename or f"policy_{idx + 1}.pdf"
        stem = fname.rsplit(".", 1)[0].replace("_", " ").replace("-", " ").strip() or f"Policy {idx + 1}"
        derived_name = (
            f"{policy_name_prefix.strip()} - {stem}"
            if policy_name_prefix and policy_name_prefix.strip()
            else stem
        )
        try:
            res = await svc.upload_policy(
                file=upload,
                payer_name=payer_name,
                policy_name=derived_name,
                policy_version=policy_version,
                effective_date=effective_date,
                expiration_date=expiration_date,
                auto_extract=auto_extract,
                use_ocr=use_ocr,
                actor_id=current_user["user_id"],
            )
            doc = res["document"]
            succeeded += 1
            results.append(
                BatchUploadItemResult(
                    filename=fname,
                    success=True,
                    status_code=status.HTTP_201_CREATED,
                    document_id=doc["document_id"],
                    processing_status=doc["processing_status"],
                    page_count=doc["page_count"],
                )
            )
        except HTTPException as exc:
            if exc.status_code == status.HTTP_409_CONFLICT:
                duplicates += 1
            else:
                failed += 1
            results.append(
                BatchUploadItemResult(
                    filename=fname,
                    success=False,
                    status_code=exc.status_code,
                    error=str(exc.detail),
                )
            )
        except Exception:
            failed += 1
            results.append(
                BatchUploadItemResult(
                    filename=fname,
                    success=False,
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    error="Unexpected error while processing uploaded file.",
                )
            )

    return {
        "total": len(files),
        "succeeded": succeeded,
        "failed": failed,
        "duplicates": duplicates,
        "results": results,
    }


@router.get(
    "",
    response_model=PolicyListResponse,
    status_code=status.HTTP_200_OK,
    summary="List uploaded policy documents with filtering and pagination",
)
def list_policies(
    payer_name: Optional[str] = Query(default=None, description="Filter by exact payer name"),
    processing_status: Optional[str] = Query(
        default=None,
        alias="status",
        pattern="^(uploaded|processing|extracted|pending_review|verified|failed)$",
        description="Filter by processing status",
    ),
    search: Optional[str] = Query(default=None, description="Search name, payer, filename, or ID"),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    current_user: dict = Depends(get_current_user),
    svc: PolicyService = Depends(get_policy_service),
) -> dict:
    _require_policy_role(current_user)
    return svc.list_policies(
        payer_name=payer_name,
        processing_status=processing_status,
        search=search,
        skip=skip,
        limit=limit,
    )


# ── Dynamic routes (/{policy_id}) ────────────────────────────────────────────

@router.get(
    "/{policy_id}",
    response_model=PolicyDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Get full metadata, versions, and latest extraction job for a policy",
)
def get_policy_detail(
    policy_id: str = Path(..., description="Policy document ID (e.g. POL-XXXXXXXX)"),
    current_user: dict = Depends(get_current_user),
    svc: PolicyService = Depends(get_policy_service),
) -> dict:
    _require_policy_role(current_user)
    return svc.get_policy_detail(policy_id)


@router.get(
    "/{policy_id}/document",
    status_code=status.HTTP_200_OK,
    summary="Stream the original private policy PDF (authenticated)",
)
def download_policy_document(
    policy_id: str = Path(..., description="Policy document ID"),
    current_user: dict = Depends(get_current_user),
    svc: PolicyService = Depends(get_policy_service),
) -> FileResponse:
    _require_policy_role(current_user)
    file_path, safe_filename = svc.get_policy_file(policy_id)
    return FileResponse(
        path=str(file_path),
        media_type="application/pdf",
        filename=safe_filename,
        headers={
            "Content-Disposition": f'inline; filename="{safe_filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.post(
    "/{policy_id}/extract",
    response_model=PolicyUploadResponse,
    status_code=status.HTTP_200_OK,
    summary="Run or re-run page-by-page PDF text extraction for a policy",
)
async def extract_policy_text(
    policy_id: str = Path(..., description="Policy document ID"),
    body: Optional[ExtractRequest] = None,
    current_user: dict = Depends(get_current_user),
    svc: PolicyService = Depends(get_policy_service),
) -> dict:
    _require_policy_role(current_user)
    use_ocr = body.use_ocr if body is not None else None
    result = await run_in_threadpool(
        svc.run_text_extraction,
        policy_id,
        actor_id=current_user["user_id"],
        use_ocr=use_ocr,
    )
    doc = result["document"]
    ok = doc["processing_status"] == "extracted"
    return {
        "success": ok,
        "message": (
            f"Text extraction completed ({doc['page_count']} page(s))."
            if ok
            else f"Text extraction failed: {doc.get('error_message') or 'Unknown error'}"
        ),
        "document": doc,
        "extraction_job": result["extraction_job"],
    }


@router.get(
    "/{policy_id}/status",
    response_model=PolicyStatusResponse,
    status_code=status.HTTP_200_OK,
    summary="Get processing status and latest extraction job metrics",
)
def get_policy_status(
    policy_id: str = Path(..., description="Policy document ID"),
    current_user: dict = Depends(get_current_user),
    svc: PolicyService = Depends(get_policy_service),
) -> dict:
    _require_policy_role(current_user)
    return svc.get_policy_status(policy_id)


@router.get(
    "/{policy_id}/segments",
    response_model=PolicySegmentsResponse,
    status_code=status.HTTP_200_OK,
    summary="Get paginated extracted text segments with page numbers and headings",
)
def get_policy_segments(
    policy_id: str = Path(..., description="Policy document ID"),
    page_number: Optional[int] = Query(default=None, ge=1, description="Filter by 1-indexed page"),
    search: Optional[str] = Query(default=None, description="Search extracted text or heading"),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=500),
    current_user: dict = Depends(get_current_user),
    svc: PolicyService = Depends(get_policy_service),
) -> dict:
    _require_policy_role(current_user)
    return svc.get_policy_segments(
        policy_id,
        page_number=page_number,
        search=search,
        skip=skip,
        limit=limit,
    )


@router.get(
    "/{policy_id}/history",
    response_model=PolicyHistoryResponse,
    status_code=status.HTTP_200_OK,
    summary="Get version history, extraction jobs, and audit trail for a policy",
)
def get_policy_history(
    policy_id: str = Path(..., description="Policy document ID"),
    current_user: dict = Depends(get_current_user),
    svc: PolicyService = Depends(get_policy_service),
) -> dict:
    _require_policy_role(current_user)
    return svc.get_policy_history(policy_id)


@router.delete(
    "/{policy_id}",
    response_model=PolicyDeleteResponse,
    status_code=status.HTTP_200_OK,
    summary="Delete a policy document and its stored file (Admin/Insurer only)",
)
def delete_policy_document(
    policy_id: str = Path(..., description="Policy document ID"),
    current_user: dict = Depends(get_current_user),
    svc: PolicyService = Depends(get_policy_service),
) -> dict:
    _require_policy_role(current_user)
    return svc.delete_policy(policy_id, actor_id=current_user["user_id"])


# ── Phase 3: Structured clause extraction endpoints ──────────────────────────

@router.post(
    "/{policy_id}/extract-clauses",
    response_model=ExtractClausesResponse,
    status_code=status.HTTP_200_OK,
    summary="Run hybrid (deterministic + optional LLM) structured clause extraction",
)
async def extract_policy_clauses(
    policy_id: str = Path(..., description="Policy document ID"),
    body: Optional[ExtractClausesRequest] = None,
    current_user: dict = Depends(get_current_user),
    clause_svc: ClauseExtractionService = Depends(get_clause_extraction_service),
) -> dict:
    _require_policy_role(current_user)
    use_llm = body.use_llm if body is not None else None
    force_refresh = body.force_refresh if body is not None else False
    return await run_in_threadpool(
        clause_svc.extract_clauses,
        policy_id,
        actor_id=current_user["user_id"],
        use_llm=use_llm,
        force_refresh=force_refresh,
    )


@router.get(
    "/{policy_id}/clauses",
    response_model=PolicyClausesListResponse,
    status_code=status.HTTP_200_OK,
    summary="Get structured extracted clauses for a specific policy",
)
def get_policy_clauses(
    policy_id: str = Path(..., description="Policy document ID"),
    category: Optional[str] = Query(default=None),
    coverage_status: Optional[str] = Query(default=None),
    review_status: Optional[str] = Query(default=None),
    validation_status: Optional[str] = Query(default=None),
    drg_code: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    current_user: dict = Depends(get_current_user),
    clause_svc: ClauseExtractionService = Depends(get_clause_extraction_service),
) -> dict:
    _require_policy_role(current_user)
    return clause_svc.list_clauses(
        document_id=policy_id,
        category=category,
        coverage_status=coverage_status,
        review_status=review_status,
        validation_status=validation_status,
        drg_code=drg_code,
        search=search,
        skip=skip,
        limit=limit,
    )


@router.get(
    "/{policy_id}/metadata",
    response_model=PolicyMetadataResponse,
    status_code=status.HTTP_200_OK,
    summary="Get analyst-supplied and auto-extracted metadata for a policy",
)
def get_policy_metadata(
    policy_id: str = Path(..., description="Policy document ID"),
    current_user: dict = Depends(get_current_user),
    clause_svc: ClauseExtractionService = Depends(get_clause_extraction_service),
) -> dict:
    _require_policy_role(current_user)
    return clause_svc.get_policy_metadata(policy_id)


@router.get(
    "/{policy_id}/export",
    response_model=PolicyExportResponse,
    status_code=status.HTTP_200_OK,
    summary="Export structured policy extraction as standardized JSON",
)
def export_policy_json(
    policy_id: str = Path(..., description="Policy document ID"),
    current_user: dict = Depends(get_current_user),
    clause_svc: ClauseExtractionService = Depends(get_clause_extraction_service),
) -> dict:
    _require_policy_role(current_user)
    return clause_svc.export_policy(policy_id)
