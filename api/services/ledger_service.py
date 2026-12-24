"""
api/services/ledger_service.py — Business logic layer.

Decouples route handlers from domain objects so routers stay thin.
All domain exceptions are caught here and re-raised as HTTPExceptions.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import HTTPException, status

from ledger.audit import AuditAction, AuditLogger, AuditStatus
from psycopg2.errors import UniqueViolation

from ledger.bill_hasher import BillHasher, DuplicateBillError, InvalidBillError
from ledger.blockchain import BlockchainLedger
from ledger.verifier import BillVerifier

from api.schemas.ledger import (
    AddBillResponse,
    AuditResponse,
    ChainError,
    VerifyBillResponse,
)

logger = logging.getLogger(__name__)


class LedgerService:
    """Orchestrates BillHasher, BlockchainLedger, and BillVerifier.

    Instantiated once per request via FastAPI dependency injection.
    """

    def __init__(
        self,
        db: Any,
        ledger: BlockchainLedger,
        verifier: BillVerifier,
        audit_logger: Optional[AuditLogger] = None,
    ) -> None:
        self._db           = db
        self._ledger       = ledger
        self._verifier     = verifier
        self._audit_logger = audit_logger
        self._hasher       = BillHasher(db)

    # ── POST /ledger/add ─────────────────────────────────────────────────────

    def add_bill(self, bill: Dict[str, Any]) -> AddBillResponse:
        """Hash *bill*, append it to the ledger, return confirmation.

        Raises:
            HTTPException 409: duplicate bill already in ledger.
            HTTPException 422: invalid bill format.
            HTTPException 500: unexpected persistence error.
        """
        logger.info("add_bill called | keys=%s", list(bill.keys()))

        # 1. Hash (also validates + deduplicates)
        try:
            hash_result = self._hasher.hash_bill(bill)
        except InvalidBillError as exc:
            logger.warning("add_bill rejected — invalid format: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            )
        except DuplicateBillError as exc:
            logger.warning("add_bill rejected — duplicate: %s", exc.bill_hash[:16])
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Bill already exists in ledger (hash: {exc.bill_hash[:16]}…)",
            )

        # 2. Append to blockchain ledger
        try:
            record = self._ledger.add_record(bill)
        except UniqueViolation:
            # The same bill was added by another request after the check above.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Bill already exists in ledger (hash: {hash_result.hash[:16]}…)",
            )
        except RuntimeError as exc:
            logger.error("add_bill persistence error: %s", exc, exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Ledger persistence error — please retry.",
            )

        logger.info(
            "add_bill success | block_index=%d hash=%s…",
            record.index, record.bill_hash[:16],
        )

        # Emit audit event
        self._emit(AuditAction.UPLOAD, AuditStatus.SUCCESS,
                   bill_hash=record.bill_hash, block_index=record.index,
                   detail=f"Bill added at block #{record.index}")

        return AddBillResponse(
            success=True,
            hash=record.bill_hash,
            timestamp=record.timestamp.isoformat(),
            block_index=record.index,
            message=f"Bill added to ledger at block #{record.index}",
        )

    # ── GET /ledger/verify/{hash} ─────────────────────────────────────────────

    def verify_bill_by_hash(self, bill_hash: str) -> VerifyBillResponse:
        """Verify bill authenticity by its SHA-256 hash.

        Raises:
            HTTPException 400: malformed hash string.
            HTTPException 500: unexpected error during verification.
        """
        logger.info("verify_bill_by_hash called | hash=%s…", bill_hash[:16])

        if len(bill_hash) != 64 or not all(c in "0123456789abcdef" for c in bill_hash):
            logger.warning("verify_bill_by_hash — invalid hash format: %s", bill_hash)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid hash: must be a 64-character lowercase hex string.",
            )

        try:
            result = self._verifier.verify_by_hash(bill_hash)
        except Exception as exc:
            logger.error("verify_bill_by_hash error: %s", exc, exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Verification failed due to an internal error.",
            )

        logger.info(
            "verify_bill_by_hash result | verified=%s tampered=%s",
            result.verified, result.tampered,
        )

        # Emit audit event
        audit_status = AuditStatus.SUCCESS if result.verified else (
            AuditStatus.TAMPERED if result.tampered else AuditStatus.FAILURE
        )
        self._emit(AuditAction.VERIFICATION, audit_status,
                   bill_hash=bill_hash,
                   block_index=result.block_index,
                   detail=result.message)

        return VerifyBillResponse(
            verified=result.verified,
            tampered=result.tampered,
            message=result.message,
            block_index=result.block_index,
            checked_at=result.checked_at.isoformat(),
            chain_errors=[
                ChainError(index=e["index"], reason=e["reason"])
                for e in result.chain_errors
            ],
        )

    # ── GET /ledger/audit ─────────────────────────────────────────────────────

    def audit_chain(self) -> AuditResponse:
        """Run a full chain integrity scan and return a status report.

        Raises:
            HTTPException 500: unexpected error during scan.
        """
        logger.info("audit_chain called")

        try:
            integrity = self._ledger.verify_chain_integrity()
            tamper    = self._ledger.detect_tampering()
        except Exception as exc:
            logger.error("audit_chain error: %s", exc, exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Audit failed due to an internal error.",
            )

        logger.info(
            "audit_chain result | valid=%s blocks=%d broken=%d",
            integrity.is_valid, integrity.total_blocks, len(integrity.broken_links),
        )

        summary = str(integrity)   # ✅ Chain VALID … / ❌ Chain INVALID …

        return AuditResponse(
            is_valid=integrity.is_valid,
            total_blocks=integrity.total_blocks,
            tampered=tamper.tampered,
            broken_links=[
                ChainError(index=b["index"], reason=b["reason"])
                for b in integrity.broken_links
            ],
            summary=summary,
        )

    # ── Private helper ───────────────────────────────────────────────────────────

    def _emit(
        self,
        action: AuditAction,
        status: AuditStatus,
        *,
        bill_hash:   Optional[str] = None,
        block_index: Optional[int] = None,
        detail:      Optional[str] = None,
    ) -> None:
        """Fire-and-forget audit event; silently skips if no logger configured."""
        if self._audit_logger:
            self._audit_logger.log(
                action,
                status=status,
                bill_hash=bill_hash,
                block_index=block_index,
                detail=detail,
            )
