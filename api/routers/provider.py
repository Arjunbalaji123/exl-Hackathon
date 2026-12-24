"""
api/routers/provider.py — Third-Party Provider API router.

Endpoints
─────────
    POST /api/provider/token        — Exchange client credentials for a JWT.
    POST /api/provider/records      — Push a medical record (requires JWT).
    GET  /api/provider/records/{id} — Retrieve a previously pushed record (requires JWT).

Auth model
──────────
    1. Client calls POST /api/provider/token with {client_id, client_secret}.
    2. Server validates credentials against PROVIDER_CLIENTS env-var registry.
    3. Server returns a bearer JWT (HS256, 1-hour expiry).
    4. Client includes "Authorization: Bearer <token>" on subsequent calls.
    5. verify_provider_token() Depends() validates the JWT and extracts client_id.

Rate-limit behaviour
────────────────────
    The existing RateLimitMiddleware (global 120 req/min per IP, 30 req/min
    for /api/auth/* paths) already covers these endpoints at the network level.
    The /api/provider/token path additionally falls under the stricter auth limit
    because it shares the /api/auth-adjacent threat model; we set its prefix in
    middleware.py — see the note in api/middleware.py.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Path, status
from fastapi.concurrency import run_in_threadpool

from api.provider_auth import (
    PROVIDER_TOKEN_SECONDS,
    create_provider_token,
    get_client_db,
    verify_provider_token,
)
from api.dependencies import get_claims_service
from ledger.audit import AuditLogger
from api.schemas.provider import (
    ProviderRecordCreate,
    ProviderRecordResponse,
    TokenRequest,
    TokenResponse,
)
from api.services.claims_service import ClaimsService
from api.services.provider_service import ProviderService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/provider", tags=["Third-Party Provider API"])


# ─────────────────────────────────────────────────────────────────────────────
# POST /api/provider/token
# OAuth2 client-credentials token issuance
# ─────────────────────────────────────────────────────────────────────────────

@router.post(
    "/token",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Obtain a bearer token (client-credentials grant)",
    description=(
        "Exchange a registered `client_id` / `client_secret` pair for a "
        "short-lived HS256 JWT.  Pass the returned `access_token` as "
        "`Authorization: Bearer <token>` on subsequent calls to this API.\n\n"
        "**`grant_type` must be `client_credentials`.**"
    ),
)
async def get_access_token(
    body: TokenRequest,
    client_db: dict = Depends(get_client_db),
) -> TokenResponse:
    """Validate client credentials and return a bearer JWT."""
    # ── 1. Validate grant type ────────────────────────────────────────────────
    if body.grant_type != "client_credentials":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported grant_type '{body.grant_type}'. Only 'client_credentials' is accepted.",
        )

    # ── 2. Look up client ─────────────────────────────────────────────────────
    expected_secret = client_db.get(body.client_id)
    if expected_secret is None or expected_secret != body.client_secret:
        logger.warning(
            "Provider token request FAILED | client_id=%s reason=bad_credentials",
            body.client_id,
        )
        # Return a generic message — do not hint whether client_id was unknown
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid client credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # ── 3. Mint JWT ───────────────────────────────────────────────────────────
    token = create_provider_token(body.client_id, scope=body.scope)
    logger.info("Provider token issued | client_id=%s", body.client_id)

    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=PROVIDER_TOKEN_SECONDS,
        scope=body.scope,
    )


# ─────────────────────────────────────────────────────────────────────────────
# POST /api/provider/records
# Push a new medical record
# ─────────────────────────────────────────────────────────────────────────────

def _get_provider_service(
    claims_svc: ClaimsService = Depends(get_claims_service),
) -> ProviderService:
    """Compose a ProviderService from the injected ClaimsService dependencies."""
    return ProviderService(
        db=claims_svc._db,
        ledger=claims_svc._ledger,
        audit_logger=AuditLogger(claims_svc._db),
    )


@router.post(
    "/records",
    response_model=ProviderRecordResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Push a medical record into MediVerify (provider-authenticated)",
    description=(
        "Allows an external hospital or lab to submit a medical bill / claim "
        "into MediVerify for fraud screening and blockchain anchoring.\n\n"
        "**Requirements:**\n"
        "- The caller must present a valid bearer token (see `POST /api/provider/token`).\n"
        "- `hospital_id` in the payload **must match** the `client_id` used to authenticate.\n"
        "- The hospital must be registered and verified in MediVerify.\n\n"
        "The submitted record undergoes the same AI fraud-scoring and pricing "
        "deviation checks as internally submitted claims."
    ),
)
async def push_record(
    body: ProviderRecordCreate,
    client_id: str = Depends(verify_provider_token),
    svc: ProviderService = Depends(_get_provider_service),
) -> ProviderRecordResponse:
    """Ingest an external medical record and return a confirmation with claim ID."""
    logger.info(
        "POST /api/provider/records | client=%s hospital=%s patient=%s",
        client_id,
        body.hospital_id,
        body.patient_id,
    )
    return await run_in_threadpool(svc.push_record, body, client_id=client_id)


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/provider/records/{claim_id}
# Retrieve a previously pushed record
# ─────────────────────────────────────────────────────────────────────────────

@router.get(
    "/records/{claim_id}",
    status_code=status.HTTP_200_OK,
    summary="Retrieve a previously pushed record by claim ID (provider-authenticated)",
    description=(
        "Allows an authenticated external provider to poll the status of a "
        "record it previously submitted.  Returns the full claim detail from "
        "the existing MediVerify claim store."
    ),
)
async def get_record(
    claim_id: str = Path(..., description="The MediVerify claim identifier returned at submission."),
    client_id: str = Depends(verify_provider_token),
    claims_svc: ClaimsService = Depends(get_claims_service),
) -> dict:
    """Fetch a single claim by ID (provider must own the hospital on the claim)."""
    claim = await run_in_threadpool(claims_svc.fetch_claim_by_id, claim_id)

    # Authorisation: provider may only read claims it submitted
    if claim.get("hospital_id") != client_id:
        logger.warning(
            "Provider read DENIED | client=%s tried to read claim owned by hospital=%s",
            client_id,
            claim.get("hospital_id"),
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not authorised to view this claim.",
        )

    return claim
