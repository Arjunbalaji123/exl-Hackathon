"""
api/services/clause_extraction_service.py — Phase 3 hybrid extraction orchestrator.

Pipeline:
  1. Load Phase 2 extracted text segments for the policy document.
  2. Check SHA-256 content-addressed extraction cache (unless force_refresh=True).
  3. Stage 1 — Deterministic metadata & clause extraction (always runs, offline).
  4. Stage 2 — Optional configurable LLM extraction (only if provider+key configured
               AND POLICY_LLM_ALLOW_EXTERNAL_DOCS=true).
  5. Merge Stage 1 + Stage 2 results without duplicating identical quotes.
  6. Stage 3 — Source-grounding, numeric/currency/date, explicit-DRG, and
               contradiction validation against actual document text.
  7. Persist clauses, evidence, conditions, extracted metadata, and job record.
  8. Record tamper-evident audit event (no sensitive PDF content logged).
"""
from __future__ import annotations

import hashlib
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, List, Optional

from fastapi import HTTPException, status

from api.schemas.policy_clauses import (
    ExtractedMetadataSchema,
    PolicyClauseCandidate,
    ValidationStatus,
    ValidationSummary,
)
from api.services.clause_validator import merge_hybrid_clauses, validate_clauses
from api.services.deterministic_extractor import (
    extract_clauses_deterministic,
    extract_metadata_deterministic,
)
from api.services.llm_extractor import PROMPT_VERSION, extract_clauses_with_llm
from ledger.audit import AuditAction, AuditStatus
from ledger.policy_db import PolicyRepository
from ledger.settings import Settings, get_settings

logger = logging.getLogger(__name__)


def _compute_cache_key(file_hash: str, provider: str, model: str, use_llm: bool) -> str:
    raw = f"{file_hash}|{provider or 'none'}|{model or 'none'}|{PROMPT_VERSION}|llm={use_llm}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _serialize_clause_for_db(
    candidate: PolicyClauseCandidate,
    document_id: str,
    version_id: Optional[str],
    index: int,
) -> dict:
    clause_id = f"CL-{document_id.replace('POL-', '')}-{index:03d}"
    return {
        "clause_id": clause_id,
        "document_id": document_id,
        "version_id": version_id,
        "category": candidate.category.value,
        "procedure_name": candidate.procedure_name,
        "coverage_status": candidate.coverage_status.value,
        "drg_codes": candidate.drg_codes,
        "procedure_codes": candidate.procedure_codes,
        "diagnosis_codes": candidate.diagnosis_codes,
        "prior_authorization": candidate.prior_authorization,
        "precertification_required": candidate.precertification_required,
        "referral_required": candidate.referral_required,
        "emergency_exception": candidate.emergency_exception,
        "reimbursement_limit": candidate.reimbursement_limit,
        "min_reimbursement": candidate.min_reimbursement,
        "reimbursement_pct": candidate.reimbursement_pct,
        "deductible": candidate.deductible,
        "copayment": candidate.copayment,
        "coinsurance_pct": candidate.coinsurance_pct,
        "currency": candidate.currency,
        "limit_type": candidate.limit_type,
        "submission_deadline_days": candidate.submission_deadline_days,
        "length_of_stay_days": candidate.length_of_stay_days,
        "frequency_limit": candidate.frequency_limit,
        "age_restriction": candidate.age_restriction,
        "medical_necessity_required": candidate.medical_necessity_required,
        "required_documentation": candidate.required_documentation,
        "exceptions": candidate.exceptions,
        "conditions": [cd.model_dump(mode="json") for cd in candidate.conditions],
        "evidence": [ev.model_dump(mode="json") for ev in candidate.evidence],
        "source_page": candidate.source_page,
        "source_text": candidate.source_text,
        "extraction_method": candidate.extraction_method,
        "validation_status": candidate.validation_status.value,
        "validation_flags": candidate.validation_flags,
        "review_status": "pending",
    }


def _compute_validation_summary_from_stored(
    clauses: List[dict],
    doc: dict,
    extracted_meta: Optional[dict],
) -> ValidationSummary:
    from collections import Counter, defaultdict
    from datetime import date
    from api.schemas.policy_clauses import ContradictionWarning

    grounded = 0
    requires_review = 0
    unverified = 0
    flags_counter: Counter[str] = Counter()
    currencies: set[str] = set()
    proc_map = defaultdict(list)

    for c in clauses:
        vs = c.get("validation_status")
        if vs == "grounded":
            grounded += 1
        elif vs == "unverified":
            unverified += 1
        else:
            requires_review += 1
        for fl in c.get("validation_flags") or []:
            flags_counter[fl] += 1
        if c.get("currency"):
            currencies.add(str(c["currency"]).upper())
        if c.get("procedure_name"):
            proc_map[str(c["procedure_name"]).strip().lower()].append(c)

    contradictions: List[ContradictionWarning] = []
    for proc_low, items in proc_map.items():
        statuses = {str(i.get("coverage_status")) for i in items}
        if "covered" in statuses and "excluded" in statuses:
            display = items[0].get("procedure_name") or proc_low
            contradictions.append(
                ContradictionWarning(
                    procedure_name=display,
                    clause_ids=[i["clause_id"] for i in items],
                    statuses=sorted(statuses),
                    detail=f"'{display}' appears with conflicting coverage statuses ({', '.join(sorted(statuses))}).",
                )
            )

    date_ok = True
    eff = doc.get("effective_date") or (extracted_meta or {}).get("detected_effective_date")
    exp = doc.get("expiration_date") or (extracted_meta or {}).get("detected_expiration_date")
    if eff and exp:
        try:
            if date.fromisoformat(str(exp)) < date.fromisoformat(str(eff)):
                date_ok = False
        except ValueError:
            date_ok = False

    return ValidationSummary(
        total_clauses=len(clauses),
        grounded_count=grounded,
        requires_review_count=requires_review,
        unverified_count=unverified,
        contradictions=contradictions,
        currencies_detected=sorted(currencies),
        date_consistency_ok=date_ok,
        flags_breakdown=dict(flags_counter),
    )


class ClauseExtractionService:
    def __init__(
        self,
        db: Any,
        audit_logger: Any,
        settings: Optional[Settings] = None,
    ) -> None:
        self._db = db
        self._repo = PolicyRepository(db)
        self._audit_logger = audit_logger
        self._settings = settings or get_settings()

    def _log_audit(
        self,
        status_enum: AuditStatus,
        actor: str,
        detail: str,
        file_hash: Optional[str] = None,
    ) -> None:
        if self._audit_logger is None:
            return
        try:
            self._audit_logger.log(
                AuditAction.VALIDATION,
                status=status_enum,
                bill_hash=file_hash if (file_hash and len(file_hash) == 64) else None,
                block_index=None,
                actor=actor,
                detail=detail,
            )
        except Exception as exc:
            logger.warning("Clause audit log failed: %s", exc)

    def extract_clauses(
        self,
        document_id: str,
        *,
        actor_id: str,
        use_llm: Optional[bool] = None,
        force_refresh: bool = False,
    ) -> dict:
        t0 = time.perf_counter()
        doc = self._repo.fetch_policy_by_id(document_id)
        if not doc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Policy document not found.",
            )

        segments, seg_total = self._repo.fetch_text_segments(document_id, limit=5000, offset=0)
        if seg_total == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No extracted text segments found for this policy. Run PDF text extraction first.",
            )

        versions = self._repo.fetch_policy_versions(document_id)
        version_id = versions[0]["version_id"] if versions else None

        provider = (self._settings.policy_llm_provider or "").strip().lower()
        model = (self._settings.policy_llm_model or "").strip()
        api_key = (self._settings.policy_llm_api_key or "").strip()
        should_try_llm = (
            bool(provider and api_key and self._settings.policy_llm_allow_external_docs)
            if use_llm is None
            else bool(use_llm)
        )

        cache_key = _compute_cache_key(
            doc["file_hash"],
            provider if should_try_llm else "none",
            model if should_try_llm else "none",
            should_try_llm,
        )

        job_id = f"JOB-{uuid.uuid4().hex[:8].upper()}"
        started_at = datetime.now(timezone.utc)
        self._repo.create_extraction_job(
            {
                "job_id": job_id,
                "document_id": document_id,
                "job_type": "clause_extraction",
                "status": "processing",
                "pages_total": doc.get("page_count") or 0,
                "pages_processed": doc.get("page_count") or 0,
                "scanned_pages": 0,
                "empty_pages": 0,
                "headers_removed_count": 0,
                "ocr_used": False,
                "extraction_method": None,
                "latency_ms": None,
                "error_message": None,
                "started_at": started_at,
                "completed_at": None,
            }
        )

        cache_hit = False
        llm_used = False
        llm_warning: Optional[str] = None
        overall_method = "deterministic"

        try:
            cached = None if force_refresh else self._repo.get_extraction_cache(cache_key)
            if cached is not None:
                cache_hit = True
                overall_method = cached.get("extraction_method", "deterministic")
                llm_used = bool(cached.get("llm_used", False))
                llm_warning = cached.get("llm_warning")
                metadata = ExtractedMetadataSchema.model_validate(cached["metadata"])
                candidates = [
                    PolicyClauseCandidate.model_validate(c)
                    for c in cached.get("candidates", [])
                ]
            else:
                # Stage 1: Deterministic extraction
                metadata = extract_metadata_deterministic(segments)
                det_candidates = extract_clauses_deterministic(segments)

                # Stage 2: Optional LLM extraction
                llm_candidates: List[PolicyClauseCandidate] = []
                if should_try_llm:
                    llm_res = extract_clauses_with_llm(
                        segments,
                        provider=provider,
                        api_key=api_key,
                        model=model or None,
                        allow_external_docs=self._settings.policy_llm_allow_external_docs,
                        timeout_seconds=self._settings.policy_llm_timeout_seconds,
                        max_retries=self._settings.policy_llm_max_retries,
                        chunk_chars=self._settings.policy_llm_chunk_chars,
                    )
                    llm_candidates = llm_res.clauses
                    llm_used = llm_res.llm_used
                    llm_warning = llm_res.warning
                    if llm_used:
                        metadata.extraction_method = "hybrid"

                candidates, overall_method = merge_hybrid_clauses(det_candidates, llm_candidates)

                # Cache Stage 1+2 result
                try:
                    self._repo.set_extraction_cache(
                        cache_key=cache_key,
                        document_hash=doc["file_hash"],
                        provider=provider if should_try_llm else "deterministic",
                        model=model if should_try_llm else "rules-v1",
                        prompt_version=PROMPT_VERSION,
                        payload={
                            "extraction_method": overall_method,
                            "llm_used": llm_used,
                            "llm_warning": llm_warning,
                            "metadata": metadata.model_dump(mode="json"),
                            "candidates": [c.model_dump(mode="json") for c in candidates],
                        },
                    )
                except Exception as cache_exc:
                    logger.warning("Failed to write extraction cache: %s", cache_exc)

            # Stage 3: Always validate against actual document text
            validated_clauses, validation_summary = validate_clauses(
                candidates,
                segments,
                page_count=int(doc.get("page_count") or 0),
                effective_date=doc.get("effective_date"),
                expiration_date=doc.get("expiration_date"),
                extracted_metadata=metadata,
            )

            db_clauses = [
                _serialize_clause_for_db(c, document_id, version_id, idx)
                for idx, c in enumerate(validated_clauses, start=1)
            ]
            # Fix contradiction clause IDs to match persisted CL-... IDs
            for cw in validation_summary.contradictions:
                resolved_ids = []
                for ref in cw.clause_ids:
                    if ref.startswith("IDX-"):
                        pos = int(ref.split("-")[1]) - 1
                        if 0 <= pos < len(db_clauses):
                            resolved_ids.append(db_clauses[pos]["clause_id"])
                    else:
                        resolved_ids.append(ref)
                cw.clause_ids = resolved_ids

            stored_meta = self._repo.upsert_extracted_metadata(
                document_id,
                metadata.model_dump(mode="json"),
            )
            self._repo.replace_policy_clauses(document_id, db_clauses)

            # Transition status to pending_review once clauses exist
            if doc.get("processing_status") in ("extracted", "uploaded", "pending_review"):
                self._repo.update_policy_extraction_state(
                    document_id,
                    processing_status="pending_review" if db_clauses else "extracted",
                    error_message=doc.get("error_message"),
                )

            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            self._repo.update_extraction_job(
                job_id,
                {
                    "status": "completed",
                    "pages_total": doc.get("page_count") or 0,
                    "pages_processed": doc.get("page_count") or 0,
                    "scanned_pages": 0,
                    "empty_pages": 0,
                    "headers_removed_count": 0,
                    "ocr_used": False,
                    "extraction_method": overall_method,
                    "latency_ms": latency_ms,
                    "error_message": llm_warning,
                    "completed_at": datetime.now(timezone.utc),
                },
            )

            self._log_audit(
                AuditStatus.WARNING if validation_summary.contradictions else AuditStatus.SUCCESS,
                actor_id,
                (
                    f"[POLICY] [{document_id}] Clause extraction completed (job {job_id}): "
                    f"{len(db_clauses)} clause(s), grounded={validation_summary.grounded_count}, "
                    f"review={validation_summary.requires_review_count}, method={overall_method}, "
                    f"cache_hit={cache_hit}, latency={latency_ms:.1f}ms."
                ),
                file_hash=doc["file_hash"],
            )

            meta_out = ExtractedMetadataSchema.model_validate(
                {**metadata.model_dump(mode="json"), **stored_meta}
            )
            return {
                "success": True,
                "document_id": document_id,
                "extraction_method": overall_method,
                "cache_hit": cache_hit,
                "llm_used": llm_used,
                "llm_provider": provider if llm_used else None,
                "llm_warning": llm_warning,
                "clause_count": len(db_clauses),
                "metadata": meta_out,
                "validation_summary": validation_summary,
                "job_id": job_id,
                "latency_ms": latency_ms,
                "message": (
                    f"Extracted {len(db_clauses)} structured clause(s) using {overall_method} pipeline"
                    + (" (cached)." if cache_hit else ".")
                ),
            }

        except HTTPException:
            raise
        except Exception as exc:
            logger.error("Clause extraction failed for %s: %s", document_id, exc, exc_info=True)
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            self._repo.update_extraction_job(
                job_id,
                {
                    "status": "failed",
                    "pages_total": doc.get("page_count") or 0,
                    "pages_processed": 0,
                    "scanned_pages": 0,
                    "empty_pages": 0,
                    "headers_removed_count": 0,
                    "ocr_used": False,
                    "extraction_method": overall_method,
                    "latency_ms": latency_ms,
                    "error_message": "Unexpected error during clause extraction.",
                    "completed_at": datetime.now(timezone.utc),
                },
            )
            self._log_audit(
                AuditStatus.FAILURE,
                actor_id,
                f"[POLICY] [{document_id}] Clause extraction failed (job {job_id}).",
                file_hash=doc["file_hash"],
            )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Clause extraction failed due to an internal error.",
            ) from exc

    def list_clauses(
        self,
        *,
        document_id: Optional[str] = None,
        payer_name: Optional[str] = None,
        category: Optional[str] = None,
        coverage_status: Optional[str] = None,
        review_status: Optional[str] = None,
        validation_status: Optional[str] = None,
        drg_code: Optional[str] = None,
        search: Optional[str] = None,
        skip: int = 0,
        limit: int = 100,
    ) -> dict:
        if document_id is not None:
            doc = self._repo.fetch_policy_by_id(document_id)
            if not doc:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Policy document not found.",
                )
        clauses, total = self._repo.fetch_clauses(
            document_id=document_id,
            payer_name=payer_name,
            category=category,
            coverage_status=coverage_status,
            review_status=review_status,
            validation_status=validation_status,
            drg_code=drg_code,
            search=search,
            limit=limit,
            offset=skip,
        )
        return {
            "document_id": document_id,
            "total": total,
            "skip": skip,
            "limit": limit,
            "clauses": clauses,
        }

    def get_clause(self, clause_id: str) -> dict:
        clause = self._repo.fetch_clause_by_id(clause_id)
        if not clause:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Policy clause not found.",
            )
        return clause

    def get_policy_metadata(self, document_id: str) -> dict:
        doc = self._repo.fetch_policy_by_id(document_id)
        if not doc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Policy document not found.",
            )
        extracted = self._repo.fetch_extracted_metadata(document_id)
        return {
            "document_id": document_id,
            "analyst_metadata": {
                "payer_name": doc.get("payer_name"),
                "policy_name": doc.get("policy_name"),
                "policy_number": doc.get("policy_number"),
                "policy_version": doc.get("current_version"),
                "effective_date": doc.get("effective_date"),
                "expiration_date": doc.get("expiration_date"),
            },
            "extracted_metadata": (
                ExtractedMetadataSchema.model_validate(extracted) if extracted else None
            ),
        }

    def export_policy(self, document_id: str) -> dict:
        doc = self._repo.fetch_policy_by_id(document_id)
        if not doc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Policy document not found.",
            )
        clauses, _ = self._repo.fetch_clauses(document_id=document_id, limit=1000, offset=0)
        extracted = self._repo.fetch_extracted_metadata(document_id)
        summary = _compute_validation_summary_from_stored(clauses, doc, extracted)

        export_clauses = [
            {
                "clause_id": c["clause_id"],
                "category": c["category"],
                "procedure": c.get("procedure_name"),
                "drg_codes": c.get("drg_codes") or [],
                "procedure_codes": c.get("procedure_codes") or [],
                "diagnosis_codes": c.get("diagnosis_codes") or [],
                "coverage_status": c["coverage_status"],
                "prior_authorization": c.get("prior_authorization"),
                "precertification_required": c.get("precertification_required"),
                "referral_required": c.get("referral_required"),
                "emergency_exception": c.get("emergency_exception"),
                "reimbursement_limit": c.get("reimbursement_limit"),
                "min_reimbursement": c.get("min_reimbursement"),
                "reimbursement_pct": c.get("reimbursement_pct"),
                "deductible": c.get("deductible"),
                "copayment": c.get("copayment"),
                "coinsurance_pct": c.get("coinsurance_pct"),
                "currency": c.get("currency"),
                "limit_type": c.get("limit_type"),
                "submission_deadline_days": c.get("submission_deadline_days"),
                "length_of_stay_days": c.get("length_of_stay_days"),
                "frequency_limit": c.get("frequency_limit"),
                "age_restriction": c.get("age_restriction"),
                "medical_necessity_required": c.get("medical_necessity_required"),
                "required_documentation": c.get("required_documentation") or [],
                "conditions": c.get("conditions") or [],
                "exceptions": c.get("exceptions") or [],
                "source_page": c.get("source_page"),
                "source_text": c.get("source_text"),
                "evidence": c.get("evidence") or [],
                "extraction_method": c.get("extraction_method"),
                "validation_status": c.get("validation_status"),
                "validation_flags": c.get("validation_flags") or [],
                "review_status": c.get("review_status"),
            }
            for c in clauses
        ]

        return {
            "document_id": doc["document_id"],
            "payer_name": doc["payer_name"],
            "policy_name": doc["policy_name"],
            "policy_number": doc.get("policy_number"),
            "policy_version": doc["current_version"],
            "effective_date": doc.get("effective_date"),
            "expiration_date": doc.get("expiration_date"),
            "extracted_metadata": (
                ExtractedMetadataSchema.model_validate(extracted) if extracted else None
            ),
            "validation_summary": summary,
            "clauses": export_clauses,
        }
