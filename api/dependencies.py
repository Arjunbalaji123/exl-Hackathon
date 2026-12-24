from __future__ import annotations

import logging
from typing import Generator

from fastapi import Request, Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

from ledger.audit import AuditLogger
from ledger.blockchain import BlockchainLedger
from ledger.db import Database
from ledger.verifier import BillVerifier
from api.services.ledger_service import LedgerService
from api.services.audit_service import AuditService
from api.services.users_service import UsersService, decode_jwt
from api.services.claims_service import ClaimsService
from api.services.policy_service import PolicyService
from api.services.clause_extraction_service import ClauseExtractionService
from api.services.policy_review_service import PolicyReviewService
from api.services.policy_comparison_service import PolicyComparisonService
from api.services.policy_validation_service import PolicyValidationService

logger = logging.getLogger(__name__)

security = HTTPBearer()


def get_db(request: Request) -> Database:
    """Return the shared Database instance from app.state."""
    return request.app.state.db


def get_ledger(request: Request) -> BlockchainLedger:
    """Return the shared BlockchainLedger from app.state."""
    return request.app.state.ledger


def get_verifier(request: Request) -> BillVerifier:
    """Return the shared BillVerifier from app.state."""
    return request.app.state.verifier


def get_ledger_service(request: Request) -> LedgerService:
    """Compose and return a LedgerService for this request."""
    return LedgerService(
        db=request.app.state.db,
        ledger=request.app.state.ledger,
        verifier=request.app.state.verifier,
        audit_logger=request.app.state.audit_logger,
    )


def get_audit_logger(request: Request) -> AuditLogger:
    """Return the shared AuditLogger from app.state."""
    return request.app.state.audit_logger


def get_audit_service(request: Request) -> AuditService:
    """Compose and return an AuditService for this request."""
    return AuditService(
        db=request.app.state.db,
        ledger=request.app.state.ledger,
        audit_logger=request.app.state.audit_logger,
    )


def get_users_service(request: Request) -> UsersService:
    """Compose and return a UsersService for this request."""
    return UsersService(db=request.app.state.db)


def get_claims_service(request: Request) -> ClaimsService:
    """Compose and return a ClaimsService for this request."""
    return ClaimsService(
        db=request.app.state.db,
        ledger=request.app.state.ledger,
        audit_logger=request.app.state.audit_logger
    )


def get_policy_service(request: Request) -> PolicyService:
    """Compose and return a PolicyService for this request."""
    return PolicyService(
        db=request.app.state.db,
        audit_logger=request.app.state.audit_logger,
        settings=getattr(request.app.state, "settings", None),
    )


def get_clause_extraction_service(request: Request) -> ClauseExtractionService:
    """Compose and return a ClauseExtractionService for this request."""
    return ClauseExtractionService(
        db=request.app.state.db,
        audit_logger=request.app.state.audit_logger,
        settings=getattr(request.app.state, "settings", None),
    )


def get_policy_review_service(request: Request) -> PolicyReviewService:
    """Compose and return a PolicyReviewService for this request."""
    return PolicyReviewService(
        db=request.app.state.db,
        audit_logger=request.app.state.audit_logger,
    )


def get_policy_comparison_service(request: Request) -> PolicyComparisonService:
    """Compose and return a PolicyComparisonService for this request."""
    return PolicyComparisonService(
        db=request.app.state.db,
        audit_logger=request.app.state.audit_logger,
    )


def get_policy_validation_service(request: Request) -> PolicyValidationService:
    """Compose and return a PolicyValidationService for this request."""
    return PolicyValidationService(
        db=request.app.state.db,
        audit_logger=request.app.state.audit_logger,
    )


def get_current_user(
    cred: HTTPAuthorizationCredentials = Depends(security),
    db: Database = Depends(get_db)
) -> dict:
    """Validate bearer JWT token, DB existence, active state, and authoritative role."""
    payload = decode_jwt(cred.credentials)
    if not payload or "user_id" not in payload or "user_type" not in payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid, expired, or malformed authentication credentials."
        )

    user = db.fetch_user_by_id(payload["user_id"])
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authenticated user no longer exists in database."
        )

    if user.get("is_active", True) is False:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is disabled."
        )

    # Reject stale or tampered tokens whose role claim differs from authoritative DB role
    if str(payload["user_type"]).strip().lower() != str(user["user_type"]).strip().lower():
        logger.warning(
            "JWT role mismatch for user_id=%s (token=%s db=%s)",
            user["user_id"],
            payload["user_type"],
            user["user_type"],
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid, expired, or malformed authentication credentials."
        )

    return user
