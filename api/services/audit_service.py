"""
api/services/audit_service.py — Orchestration layer for the audit system.

Provides two scan modes:
  • Synchronous  (get_report)         — existing behaviour, unchanged
  • Background   (run_in_background)  — runs in a thread pool, returns
                                        immediately; result accessible via
                                        get_cached_report()
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import HTTPException, status
from fastapi.concurrency import run_in_threadpool

from ledger.audit import AuditAnalyzer, AuditLogger, AuditAction, AuditStatus

from api.schemas.audit import (
    AuditEventSchema,
    AuditLogResponse,
    AuditReportResponse,
    IssueSchema,
)

logger = logging.getLogger(__name__)


# ── Cache dataclass ───────────────────────────────────────────────────────────

@dataclass
class AuditReportCache:
    """Holds the most recently completed audit scan result."""
    report:     Optional[AuditReportResponse]  = field(default=None)
    completed_at: Optional[datetime]           = field(default=None)
    is_running:   bool                         = field(default=False)
    error:        Optional[str]                = field(default=None)
    lock:         Any                          = field(default_factory=threading.Lock, repr=False)

    def age_seconds(self) -> float:
        """Seconds since the last completed scan, or infinity if never run."""
        if self.completed_at is None:
            return float("inf")
        return (datetime.now(timezone.utc) - self.completed_at).total_seconds()


# ── Service ───────────────────────────────────────────────────────────────────

class AuditService:
    """Wraps AuditAnalyzer and AuditLogger for the API layer."""

    def __init__(self, db: Any, ledger: Any, audit_logger: AuditLogger,
                 cache: Optional[AuditReportCache] = None) -> None:
        self._db           = db
        self._ledger       = ledger
        self._audit_logger = audit_logger
        # A service is built per request, so the cache must be passed in to outlive it.
        self._cache      = cache or AuditReportCache()
        self._cache_lock = self._cache.lock

    # ── GET /audit/report ─────────────────────────────────────────────────────

    def get_report(self) -> AuditReportResponse:
        """Run a full deep scan and return the integrity report."""
        logger.info("AuditService.get_report() called")

        try:
            analyzer = AuditAnalyzer(self._db, self._ledger)
            report   = analyzer.run()
        except Exception as exc:
            logger.error("AuditAnalyzer failed: %s", exc, exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Audit scan failed due to an internal error.",
            )

        # Log the validation action itself
        self._audit_logger.log(
            AuditAction.VALIDATION,
            status=AuditStatus.SUCCESS if report.integrity.value == "SAFE"
                   else AuditStatus.WARNING,
            detail=report.summary,
        )

        return AuditReportResponse(
            integrity=report.integrity.value,
            issues=[
                IssueSchema(
                    type=i.type,
                    severity=i.severity.value,
                    block_index=i.block_index,
                    bill_hash=i.bill_hash,
                    reason=i.reason,
                )
                for i in report.issues
            ],
            total_blocks=report.total_blocks,
            events_logged=report.events_logged,
            checked_at=report.checked_at.isoformat(),
            summary=report.summary,
        )

    # ── GET /audit/log ────────────────────────────────────────────────────────

    def get_log(
        self,
        action: Optional[str] = None,
        limit:  int           = 100,
        offset: int           = 0,
    ) -> AuditLogResponse:
        """Fetch paginated audit events."""
        logger.info(
            "AuditService.get_log() | action=%s limit=%d offset=%d",
            action, limit, offset,
        )

        try:
            rows  = self._db.fetch_audit_events(action=action, limit=limit, offset=offset)
            total = self._db.count_audit_events(action) if action else self._db.count_audit_events()
        except Exception as exc:
            logger.error("fetch_audit_events failed: %s", exc, exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to retrieve audit log.",
            )

        events = [
            AuditEventSchema(
                id=r["id"],
                action=r["action"],
                status=r["status"],
                bill_hash=r.get("bill_hash"),
                block_index=r.get("block_index"),
                actor=r.get("actor"),
                detail=r.get("detail"),
                created_at=r["created_at"].isoformat()
                    if hasattr(r["created_at"], "isoformat")
                    else str(r["created_at"]),
            )
            for r in rows
        ]

        return AuditLogResponse(
            total=total,
            limit=limit,
            offset=offset,
            action=action,
            events=events,
        )

    # ── Background scan ───────────────────────────────────────────────────────

    async def run_in_background(
        self,
        ttl_seconds: int = 300,
    ) -> dict:
        """Trigger an asynchronous chain scan in a thread-pool worker.

        If a scan is already running, or the cached result is fresher than
        *ttl_seconds*, the call is a no-op and returns immediately.

        Returns a status dict indicating whether a new scan was started.
        """
        with self._cache_lock:
            if self._cache.is_running:
                return {"triggered": False, "reason": "scan already in progress"}
            if self._cache.age_seconds() < ttl_seconds:
                return {
                    "triggered": False,
                    "reason": "cached result is still fresh",
                    "age_seconds": round(self._cache.age_seconds(), 1),
                }
            # Mark as running before releasing the lock
            self._cache.is_running = True

        logger.info("Background audit scan triggered.")

        # Run the CPU-bound scan in a thread-pool so it does not block the event loop
        await run_in_threadpool(self._run_scan)

        return {"triggered": True, "reason": "scan started in background"}

    def _run_scan(self) -> None:
        """Execute the audit scan synchronously (called inside thread pool)."""
        try:
            response = self.get_report()
            with self._cache_lock:
                self._cache.report       = response
                self._cache.completed_at = datetime.now(timezone.utc)
                self._cache.error        = None
            logger.info("Background audit scan completed — integrity=%s", response.integrity)
        except Exception as exc:
            with self._cache_lock:
                self._cache.error = str(exc)
            logger.error("Background audit scan failed: %s", exc, exc_info=True)
        finally:
            with self._cache_lock:
                self._cache.is_running = False

    def get_cached_report(self) -> dict:
        """Return the last cached audit result without triggering a new scan.

        Returns a dict with:
          - ``available``   — True if a cached report exists
          - ``report``      — the :class:`AuditReportResponse` or ``None``
          - ``age_seconds`` — seconds since the last scan completed
          - ``is_running``  — True if a scan is currently in progress
          - ``error``       — last scan error message, if any
        """
        with self._cache_lock:
            return {
                "available":   self._cache.report is not None,
                "report":      self._cache.report,
                "age_seconds": round(self._cache.age_seconds(), 1)
                               if self._cache.completed_at else None,
                "is_running":  self._cache.is_running,
                "error":       self._cache.error,
            }
