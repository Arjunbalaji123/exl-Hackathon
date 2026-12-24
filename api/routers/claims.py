from __future__ import annotations

import logging
from typing import List

from fastapi import APIRouter, Depends, HTTPException, Path, Request, status
from fastapi.concurrency import run_in_threadpool

from api.dependencies import get_claims_service, get_current_user
from api.schemas.claims import (
    ClaimSubmitRequest,
    ClaimSubmitResponse,
    ClaimApproveRequest,
    ClaimRejectRequest,
    ActionResponse,
    EvidenceSubmitRequest,
    ClaimInfo,
    PricingItem,
    UpdatePricingRequest,
    HospitalPerformanceRow,
)
from api.services.claims_service import ClaimsService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/claims", tags=["Claims Management"])


def _require_own_claim(user: dict, claim: dict) -> None:
    """Patients and hospitals may only act on claims that name them; insurers and admins see all."""
    if user["user_type"] in ("insurer", "admin"):
        return
    if user["user_type"] in ("patient", "hospital") and claim[f"{user['user_type']}_id"] == user["user_id"]:
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Access denied. This claim belongs to another user."
    )


@router.post(
    "/submit",
    response_model=ClaimSubmitResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit a new medical claim",
)
def submit_claim(
    body: ClaimSubmitRequest,
    current_user: dict = Depends(get_current_user),
    svc: ClaimsService = Depends(get_claims_service),
) -> dict:
    if current_user["user_type"] not in ("hospital", "patient"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only patients or hospitals can submit claims."
        )
    _require_own_claim(current_user, body.model_dump())
    return svc.submit_claim(body)


@router.get(
    "/user",
    response_model=List[ClaimInfo],
    status_code=status.HTTP_200_OK,
    summary="Get claims for current user",
)
def get_user_claims(
    current_user: dict = Depends(get_current_user),
    svc: ClaimsService = Depends(get_claims_service),
) -> List[dict]:
    # Returns claims filtered by patient/hospital or all for insurer/admin
    return svc.fetch_user_claims(current_user["user_id"], current_user["user_type"])


@router.post(
    "/approve",
    response_model=ActionResponse,
    status_code=status.HTTP_200_OK,
    summary="Approve claim and lock on blockchain (Insurer only)",
)
async def approve_claim(
    body: ClaimApproveRequest,
    request: Request,
    current_user: dict = Depends(get_current_user),
    svc: ClaimsService = Depends(get_claims_service),
) -> dict:
    if current_user["user_type"] != "insurer":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. Insurers only."
        )
    # Fetch claim first so we know the patient_id for WS targeting
    claim = await run_in_threadpool(svc.fetch_claim_by_id, body.claim_id)
    result = await run_in_threadpool(svc.approve_claim, body.claim_id, current_user["user_id"])

    # Push real-time status update to the claim's patient (fire-and-forget)
    try:
        mgr = request.app.state.connection_manager
        await mgr.broadcast_to_user(
            claim["patient_id"],
            {
                "type":         "claim_update",
                "claim_id":     body.claim_id,
                "claim_number": claim["claim_number"],
                "new_status":   "approved",
                "actor_id":     current_user["user_id"],
                "message":      result.get("message", "Claim approved."),
            },
        )
    except Exception as exc:
        logger.warning("WS broadcast failed (approve): %s", exc)

    return result


@router.post(
    "/reject",
    response_model=ActionResponse,
    status_code=status.HTTP_200_OK,
    summary="Reject claim with reason (Insurer only)",
)
async def reject_claim(
    body: ClaimRejectRequest,
    request: Request,
    current_user: dict = Depends(get_current_user),
    svc: ClaimsService = Depends(get_claims_service),
) -> dict:
    if current_user["user_type"] != "insurer":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. Insurers only."
        )
    # Fetch claim first so we know the patient_id for WS targeting
    claim = await run_in_threadpool(svc.fetch_claim_by_id, body.claim_id)
    result = await run_in_threadpool(
        svc.reject_claim, body.claim_id, body.rejection_reason, current_user["user_id"]
    )

    # Push real-time status update to the claim's patient (fire-and-forget)
    new_status = "fraud_detected" if "fraud" in body.rejection_reason.lower() else "rejected"
    try:
        mgr = request.app.state.connection_manager
        await mgr.broadcast_to_user(
            claim["patient_id"],
            {
                "type":         "claim_update",
                "claim_id":     body.claim_id,
                "claim_number": claim["claim_number"],
                "new_status":   new_status,
                "actor_id":     current_user["user_id"],
                "message":      result.get("message", "Claim rejected."),
            },
        )
    except Exception as exc:
        logger.warning("WS broadcast failed (reject): %s", exc)

    return result



# ── Standard Pricing Reference Endpoints ─────────────────────────────────────
# NOTE: These MUST be defined before /{claim_id} to avoid path-parameter shadowing.

@router.get(
    "/pricing/list",
    response_model=List[PricingItem],
    status_code=status.HTTP_200_OK,
    summary="Get standard pricing list",
)
def get_pricing_list(
    current_user: dict = Depends(get_current_user),
    svc: ClaimsService = Depends(get_claims_service),
) -> List[dict]:
    return svc.list_pricing()


@router.post(
    "/pricing/update",
    response_model=ActionResponse,
    status_code=status.HTTP_200_OK,
    summary="Update item pricing (Admin only)",
)
def update_pricing(
    body: UpdatePricingRequest,
    current_user: dict = Depends(get_current_user),
    svc: ClaimsService = Depends(get_claims_service),
) -> dict:
    if current_user["user_type"] != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. Administrators only."
        )
    return svc.update_pricing(body.id, body.standard_price)


# ── Hospital Performance Endpoints ───────────────────────────────────────────
# NOTE: Also must be before /{claim_id} — "hospitals" would otherwise be
# captured as a claim_id path parameter.

@router.get(
    "/hospitals/performance",
    response_model=List[HospitalPerformanceRow],
    status_code=status.HTTP_200_OK,
    summary="Get hospital fraud statistics (Admin/Insurer only)",
)
def get_hospital_performance(
    current_user: dict = Depends(get_current_user),
    svc: ClaimsService = Depends(get_claims_service),
) -> List[dict]:
    if current_user["user_type"] not in ("admin", "insurer"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied."
        )
    return svc.fetch_hospital_performance()


# ── Dynamic path — MUST be last to avoid shadowing static routes above ────────

@router.post(
    "/{claim_id}/evidence",
    response_model=ActionResponse,
    status_code=status.HTTP_200_OK,
    summary="Submit evidence to overturn a flagged item",
)
def submit_evidence(
    body: EvidenceSubmitRequest,
    claim_id: str = Path(..., description="The ID of the claim"),
    current_user: dict = Depends(get_current_user),
    svc: ClaimsService = Depends(get_claims_service),
) -> dict:
    if current_user["user_type"] not in ("patient", "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied."
        )
    _require_own_claim(current_user, svc.fetch_claim_by_id(claim_id))
    return svc.submit_evidence(claim_id, body.item_id, body.evidence)


@router.get(
    "/{claim_id}",
    response_model=ClaimInfo,
    status_code=status.HTTP_200_OK,
    summary="Get detailed claim information",
)
def get_claim_details(
    claim_id: str = Path(..., description="The ID of the claim"),
    current_user: dict = Depends(get_current_user),
    svc: ClaimsService = Depends(get_claims_service),
) -> dict:
    claim = svc.fetch_claim_by_id(claim_id)
    _require_own_claim(current_user, claim)
    return claim
    claim = svc.fetch_claim_by_id(claim_id)
    role = current_user.get("user_type")
    if role == "patient" and claim.get("patient_id") != current_user.get("user_id"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied.",
        )
    if role == "hospital" and claim.get("hospital_id") != current_user.get("user_id"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied.",
        )
    return claim
