"""
api/services/policy_service.py — Secure policy PDF ingestion, storage, and text extraction service.

Security controls:
  - Extension + MIME + %PDF- magic-byte validation
  - Configurable max file size (default 25 MB)
  - Filename sanitization + UUID-based server-side storage names
  - Path traversal protection (.resolve().is_relative_to(storage_root))
  - Private storage directory outside any public web root
  - SHA-256 content-hash duplicate detection (chunked streaming)
  - Audit events written via existing AuditLogger (without leaking PDF contents)
  - Safe error messages (no stack traces returned to clients)
"""
from __future__ import annotations

import hashlib
import logging
import re
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException, UploadFile, status

from api.services.pdf_extractor import (
    CorruptedPDFError,
    EmptyPDFError,
    PasswordProtectedPDFError,
    PDFExtractionError,
    extract_pdf_text,
    has_pdf_magic_bytes,
)
from ledger.audit import AuditAction, AuditStatus
from ledger.policy_db import PolicyRepository
from ledger.settings import Settings, get_settings

logger = logging.getLogger(__name__)

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._\- ]+")
_CHUNK_SIZE = 1024 * 1024  # 1 MiB
_ALLOWED_MIME_TYPES = {
    "application/pdf",
    "application/x-pdf",
    "application/octet-stream",
    "",
}


def sanitize_filename(filename: Optional[str]) -> str:
    """Strip directory components, control chars, and unsafe characters."""
    if not filename:
        return "policy.pdf"
    # Normalize slashes across OSes and take basename only
    base = filename.replace("\\", "/").split("/")[-1]
    base = base.replace("\x00", "").strip()
    base = _SAFE_FILENAME_RE.sub("_", base)
    base = re.sub(r"\s+", " ", base).strip(" ._")
    if not base:
        base = "policy.pdf"
    if not base.lower().endswith(".pdf"):
        base = f"{base}.pdf"
    # Cap length while keeping .pdf extension
    if len(base) > 180:
        stem = base[:-4][:176].rstrip(" ._")
        base = f"{stem}.pdf"
    return base


_HTTP_422 = getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", status.HTTP_422_UNPROCESSABLE_ENTITY)
_HTTP_413 = getattr(status, "HTTP_413_CONTENT_TOO_LARGE", status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)


def _parse_iso_date(value: Optional[str], field_name: str) -> Optional[date]:
    if value is None or not str(value).strip():
        return None
    raw = str(value).strip()
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise HTTPException(
            status_code=_HTTP_422,
            detail=f"Invalid date format for {field_name}. Expected YYYY-MM-DD.",
        ) from exc


class PolicyService:
    """Orchestrates policy PDF upload, storage, extraction, and retrieval."""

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
        self._storage_root = Path(self._settings.policy_storage_dir).resolve()
        self._max_bytes = max(1, int(self._settings.policy_max_file_size_mb)) * 1024 * 1024

    def _ensure_storage_root(self) -> Path:
        self._storage_root.mkdir(parents=True, exist_ok=True)
        return self._storage_root

    def _resolve_safe_path(self, stored_path_or_name: str) -> Path:
        """Resolve a stored file path and guarantee it sits inside storage_root."""
        root = self._ensure_storage_root()
        candidate = Path(stored_path_or_name)
        if not candidate.is_absolute():
            resolved = (root / candidate.name).resolve()
        else:
            resolved = candidate.resolve()

        if not resolved.is_relative_to(root):
            logger.error("Blocked path traversal attempt: %s", stored_path_or_name)
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access to requested document path is forbidden.",
            )
        return resolved

    def _log_audit(
        self,
        action: AuditAction,
        audit_status: AuditStatus,
        actor: Optional[str],
        detail: str,
        file_hash: Optional[str] = None,
    ) -> None:
        if self._audit_logger is None:
            return
        try:
            self._audit_logger.log(
                action,
                status=audit_status,
                bill_hash=file_hash if (file_hash and len(file_hash) == 64) else None,
                block_index=None,
                actor=actor,
                detail=detail,
            )
        except Exception as exc:
            logger.warning("Policy audit logging failed: %s", exc)

    # ── Upload & validation ────────────────────────────────────────────────

    async def _read_and_validate_pdf(self, upload: UploadFile) -> Tuple[str, str, str, int, Path]:
        """Stream-validate an uploaded PDF to a temp file inside storage_root.

        Returns: (sanitized_name, stored_filename, sha256_hex, size_bytes, temp_path)
        """
        raw_name = upload.filename or ""
        if not raw_name.lower().endswith(".pdf"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid file type. Only PDF (.pdf) policy documents are allowed.",
            )

        content_type = (upload.content_type or "").lower().split(";")[0].strip()
        if content_type not in _ALLOWED_MIME_TYPES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported MIME type '{content_type}'. Expected application/pdf.",
            )

        sanitized_name = sanitize_filename(raw_name)
        stored_filename = f"{uuid.uuid4().hex}.pdf"
        root = self._ensure_storage_root()
        target_path = (root / stored_filename).resolve()
        if not target_path.is_relative_to(root):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid target storage path.",
            )

        hasher = hashlib.sha256()
        total_bytes = 0
        first_chunk_checked = False

        try:
            with target_path.open("wb") as out_file:
                while True:
                    chunk = await upload.read(_CHUNK_SIZE)
                    if not chunk:
                        break
                    if not first_chunk_checked:
                        if not has_pdf_magic_bytes(chunk):
                            raise HTTPException(
                                status_code=status.HTTP_400_BAD_REQUEST,
                                detail="File content does not match a valid PDF document header.",
                            )
                        first_chunk_checked = True

                    total_bytes += len(chunk)
                    if total_bytes > self._max_bytes:
                        raise HTTPException(
                            status_code=_HTTP_413,
                            detail=(
                                f"File exceeds the maximum allowed size of "
                                f"{self._settings.policy_max_file_size_mb} MB."
                            ),
                        )
                    hasher.update(chunk)
                    out_file.write(chunk)

            if total_bytes == 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Uploaded PDF file is empty.",
                )
        except Exception:
            if target_path.exists():
                try:
                    target_path.unlink()
                except OSError:
                    pass
            raise

        return sanitized_name, stored_filename, hasher.hexdigest(), total_bytes, target_path

    async def upload_policy(
        self,
        *,
        file: UploadFile,
        payer_name: str,
        policy_name: str,
        policy_version: str = "1.0",
        policy_number: Optional[str] = None,
        effective_date: Optional[str] = None,
        expiration_date: Optional[str] = None,
        auto_extract: bool = True,
        use_ocr: Optional[bool] = None,
        actor_id: str,
    ) -> dict:
        payer_clean = payer_name.strip()
        policy_clean = policy_name.strip()
        version_clean = (policy_version or "1.0").strip() or "1.0"
        number_clean = policy_number.strip() if policy_number and policy_number.strip() else None

        if not payer_clean:
            raise HTTPException(
                status_code=_HTTP_422,
                detail="payer_name is required.",
            )
        if not policy_clean:
            raise HTTPException(
                status_code=_HTTP_422,
                detail="policy_name is required.",
            )

        eff_date = _parse_iso_date(effective_date, "effective_date")
        exp_date = _parse_iso_date(expiration_date, "expiration_date")
        if eff_date and exp_date and exp_date < eff_date:
            raise HTTPException(
                status_code=_HTTP_422,
                detail="expiration_date cannot be earlier than effective_date.",
            )

        sanitized_name, stored_filename, file_hash, size_bytes, target_path = (
            await self._read_and_validate_pdf(file)
        )

        # Duplicate detection by SHA-256 hash
        existing = self._repo.fetch_policy_by_hash(file_hash)
        if existing is not None:
            if target_path.exists():
                try:
                    target_path.unlink()
                except OSError:
                    pass
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Duplicate document detected. This file matches existing policy "
                    f"{existing['document_id']} ({existing['payer_name']} — {existing['policy_name']})."
                ),
            )

        document_id = f"POL-{uuid.uuid4().hex[:8].upper()}"
        version_id = f"VER-{uuid.uuid4().hex[:8].upper()}"

        doc_record = {
            "document_id": document_id,
            "payer_name": payer_clean,
            "policy_name": policy_clean,
            "policy_number": number_clean,
            "current_version": version_clean,
            "effective_date": eff_date,
            "expiration_date": exp_date,
            "original_filename": sanitized_name,
            "stored_filename": stored_filename,
            "storage_path": stored_filename,  # store relative filename only (safe across moves)
            "file_hash": file_hash,
            "file_size_bytes": size_bytes,
            "mime_type": "application/pdf",
            "page_count": 0,
            "is_scanned": False,
            "extraction_method": None,
            "processing_status": "uploaded",
            "error_message": None,
            "uploaded_by": actor_id,
        }
        version_record = {
            "version_id": version_id,
            "document_id": document_id,
            "version_label": version_clean,
            "effective_date": eff_date,
            "expiration_date": exp_date,
            "file_hash": file_hash,
            "storage_path": stored_filename,
            "file_size_bytes": size_bytes,
            "page_count": 0,
            "created_by": actor_id,
        }

        try:
            created = self._repo.insert_policy_document(doc_record, version_record)
        except Exception as exc:
            if target_path.exists():
                try:
                    target_path.unlink()
                except OSError:
                    pass
            logger.error("Failed to persist policy metadata for %s: %s", document_id, exc, exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to save policy document metadata.",
            ) from exc

        self._log_audit(
            AuditAction.UPLOAD,
            AuditStatus.SUCCESS,
            actor_id,
            f"[POLICY] [{document_id}] Uploaded policy '{policy_clean}' v{version_clean} for payer '{payer_clean}' ({size_bytes} bytes).",
            file_hash=file_hash,
        )

        extraction_job = None
        message = f"Policy document {document_id} uploaded successfully."
        if auto_extract:
            extraction_result = self.run_text_extraction(
                document_id,
                actor_id=actor_id,
                use_ocr=use_ocr,
            )
            created = extraction_result["document"]
            extraction_job = extraction_result["extraction_job"]
            if created["processing_status"] == "extracted":
                message = (
                    f"Policy document {document_id} uploaded and extracted "
                    f"({created['page_count']} page(s))."
                )
            else:
                message = (
                    f"Policy document {document_id} uploaded, but text extraction failed: "
                    f"{created.get('error_message') or 'See processing status.'}"
                )

        created["segment_count"] = self._repo.count_segments_for_document(document_id)
        return {
            "success": True,
            "message": message,
            "document": created,
            "extraction_job": extraction_job,
        }

    # ── Extraction ─────────────────────────────────────────────────────────

    def run_text_extraction(
        self,
        document_id: str,
        *,
        actor_id: str,
        use_ocr: Optional[bool] = None,
    ) -> dict:
        doc = self._repo.fetch_policy_by_id(document_id)
        if not doc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Policy document not found.",
            )

        file_path = self._resolve_safe_path(doc["stored_filename"])
        ocr_flag = self._settings.policy_ocr_enabled if use_ocr is None else bool(use_ocr)
        job_id = f"JOB-{uuid.uuid4().hex[:8].upper()}"
        started_at = datetime.now(timezone.utc)

        self._repo.update_policy_extraction_state(
            document_id,
            processing_status="processing",
            error_message=None,
        )
        self._repo.create_extraction_job(
            {
                "job_id": job_id,
                "document_id": document_id,
                "job_type": "text_extraction",
                "status": "processing",
                "pages_total": 0,
                "pages_processed": 0,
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

        self._log_audit(
            AuditAction.VALIDATION,
            AuditStatus.SUCCESS,
            actor_id,
            f"[POLICY] [{document_id}] Text extraction started (job {job_id}, ocr={ocr_flag}).",
            file_hash=doc["file_hash"],
        )

        try:
            result = extract_pdf_text(
                file_path,
                ocr_enabled=ocr_flag,
                ocr_dpi=self._settings.policy_ocr_dpi,
                ocr_min_chars=self._settings.policy_ocr_min_chars,
            )
            segment_dicts = [
                {
                    "page_number": seg.page_number,
                    "segment_index": seg.segment_index,
                    "section_heading": seg.section_heading,
                    "text_content": seg.text_content,
                    "raw_text": seg.raw_text,
                    "bbox": seg.bbox,
                    "extraction_method": seg.extraction_method,
                    "is_scanned_page": seg.is_scanned_page,
                    "char_count": seg.char_count,
                }
                for seg in result.segments
            ]
            stored_count = self._repo.replace_text_segments(document_id, segment_dicts)
            completed_at = datetime.now(timezone.utc)
            warning_note = "; ".join(result.warnings) if result.warnings else None

            job = self._repo.update_extraction_job(
                job_id,
                {
                    "status": "completed",
                    "pages_total": result.page_count,
                    "pages_processed": result.page_count,
                    "scanned_pages": result.scanned_pages,
                    "empty_pages": result.empty_pages,
                    "headers_removed_count": result.headers_removed_count,
                    "ocr_used": result.ocr_used,
                    "extraction_method": result.extraction_method,
                    "latency_ms": result.latency_ms,
                    "error_message": warning_note,
                    "completed_at": completed_at,
                },
            )
            updated_doc = self._repo.update_policy_extraction_state(
                document_id,
                processing_status="extracted",
                page_count=result.page_count,
                is_scanned=result.is_scanned,
                extraction_method=result.extraction_method,
                error_message=warning_note,
            )
            if updated_doc is not None:
                updated_doc["segment_count"] = stored_count

            self._log_audit(
                AuditAction.VALIDATION,
                AuditStatus.WARNING if result.warnings else AuditStatus.SUCCESS,
                actor_id,
                (
                    f"[POLICY] [{document_id}] Text extraction completed (job {job_id}): "
                    f"{result.page_count} page(s), {stored_count} segment(s), "
                    f"scanned_pages={result.scanned_pages}, method={result.extraction_method}, "
                    f"latency={result.latency_ms:.1f}ms."
                ),
                file_hash=doc["file_hash"],
            )
            return {"document": updated_doc, "extraction_job": job}

        except (CorruptedPDFError, PasswordProtectedPDFError, EmptyPDFError, PDFExtractionError) as exc:
            err_msg = str(exc)
            completed_at = datetime.now(timezone.utc)
            job = self._repo.update_extraction_job(
                job_id,
                {
                    "status": "failed",
                    "pages_total": 0,
                    "pages_processed": 0,
                    "scanned_pages": 0,
                    "empty_pages": 0,
                    "headers_removed_count": 0,
                    "ocr_used": False,
                    "extraction_method": None,
                    "latency_ms": round((completed_at - started_at).total_seconds() * 1000.0, 2),
                    "error_message": err_msg,
                    "completed_at": completed_at,
                },
            )
            updated_doc = self._repo.update_policy_extraction_state(
                document_id,
                processing_status="failed",
                error_message=err_msg,
            )
            self._log_audit(
                AuditAction.VALIDATION,
                AuditStatus.FAILURE,
                actor_id,
                f"[POLICY] [{document_id}] Text extraction failed (job {job_id}): {err_msg}",
                file_hash=doc["file_hash"],
            )
            return {"document": updated_doc, "extraction_job": job}

        except Exception as exc:
            logger.error("Unexpected extraction error for %s: %s", document_id, exc, exc_info=True)
            safe_msg = "An unexpected error occurred while extracting text from the PDF."
            completed_at = datetime.now(timezone.utc)
            job = self._repo.update_extraction_job(
                job_id,
                {
                    "status": "failed",
                    "pages_total": 0,
                    "pages_processed": 0,
                    "scanned_pages": 0,
                    "empty_pages": 0,
                    "headers_removed_count": 0,
                    "ocr_used": False,
                    "extraction_method": None,
                    "latency_ms": round((completed_at - started_at).total_seconds() * 1000.0, 2),
                    "error_message": safe_msg,
                    "completed_at": completed_at,
                },
            )
            updated_doc = self._repo.update_policy_extraction_state(
                document_id,
                processing_status="failed",
                error_message=safe_msg,
            )
            self._log_audit(
                AuditAction.VALIDATION,
                AuditStatus.FAILURE,
                actor_id,
                f"[POLICY] [{document_id}] Text extraction failed unexpectedly (job {job_id}).",
                file_hash=doc["file_hash"],
            )
            return {"document": updated_doc, "extraction_job": job}

    # ── Read / Query / Delete ──────────────────────────────────────────────

    def list_policies(
        self,
        *,
        payer_name: Optional[str] = None,
        processing_status: Optional[str] = None,
        search: Optional[str] = None,
        skip: int = 0,
        limit: int = 50,
    ) -> dict:
        policies, total = self._repo.list_policies(
            payer_name=payer_name,
            processing_status=processing_status,
            search=search,
            limit=limit,
            offset=skip,
        )
        for p in policies:
            p["segment_count"] = self._repo.count_segments_for_document(p["document_id"])
        return {
            "total": total,
            "skip": skip,
            "limit": limit,
            "policies": policies,
        }

    def get_policy_detail(self, document_id: str) -> dict:
        doc = self._repo.fetch_policy_by_id(document_id)
        if not doc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Policy document not found.",
            )
        versions = self._repo.fetch_policy_versions(document_id)
        jobs = self._repo.fetch_extraction_jobs(document_id)
        seg_count = self._repo.count_segments_for_document(document_id)
        doc["segment_count"] = seg_count
        return {
            "document": doc,
            "versions": versions,
            "latest_job": jobs[0] if jobs else None,
            "segment_count": seg_count,
        }

    def get_policy_status(self, document_id: str) -> dict:
        doc = self._repo.fetch_policy_by_id(document_id)
        if not doc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Policy document not found.",
            )
        jobs = self._repo.fetch_extraction_jobs(document_id)
        seg_count = self._repo.count_segments_for_document(document_id)
        return {
            "document_id": document_id,
            "processing_status": doc["processing_status"],
            "page_count": doc["page_count"],
            "is_scanned": doc["is_scanned"],
            "extraction_method": doc["extraction_method"],
            "error_message": doc["error_message"],
            "segment_count": seg_count,
            "latest_job": jobs[0] if jobs else None,
            "updated_at": doc["updated_at"],
        }

    def get_policy_segments(
        self,
        document_id: str,
        *,
        page_number: Optional[int] = None,
        search: Optional[str] = None,
        skip: int = 0,
        limit: int = 200,
    ) -> dict:
        doc = self._repo.fetch_policy_by_id(document_id)
        if not doc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Policy document not found.",
            )
        segments, total = self._repo.fetch_text_segments(
            document_id,
            page_number=page_number,
            search=search,
            limit=limit,
            offset=skip,
        )
        return {
            "document_id": document_id,
            "total": total,
            "skip": skip,
            "limit": limit,
            "page_number": page_number,
            "segments": segments,
        }

    def get_policy_file(self, document_id: str) -> Tuple[Path, str]:
        doc = self._repo.fetch_policy_by_id(document_id)
        if not doc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Policy document not found.",
            )
        file_path = self._resolve_safe_path(doc["stored_filename"])
        if not file_path.exists():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Stored PDF document file is missing on server.",
            )
        return file_path, sanitize_filename(doc["original_filename"])

    def get_policy_history(self, document_id: str) -> dict:
        doc = self._repo.fetch_policy_by_id(document_id)
        if not doc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Policy document not found.",
            )
        return {
            "document_id": document_id,
            "versions": self._repo.fetch_policy_versions(document_id),
            "extraction_jobs": self._repo.fetch_extraction_jobs(document_id),
            "audit_events": self._repo.fetch_policy_audit_events(document_id),
        }

    def get_summary(self) -> dict:
        return self._repo.fetch_summary()

    def delete_policy(self, document_id: str, actor_id: str) -> dict:
        deleted = self._repo.delete_policy(document_id)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Policy document not found.",
            )
        try:
            file_path = self._resolve_safe_path(deleted["stored_filename"])
            if file_path.exists():
                file_path.unlink()
        except Exception as exc:
            logger.warning("Failed to delete stored file for %s: %s", document_id, exc)

        self._log_audit(
            AuditAction.VALIDATION,
            AuditStatus.WARNING,
            actor_id,
            f"[POLICY] [{document_id}] Deleted policy '{deleted['policy_name']}' ({deleted['payer_name']}).",
            file_hash=deleted.get("file_hash"),
        )
        return {
            "success": True,
            "document_id": document_id,
            "message": f"Policy document {document_id} deleted successfully.",
        }
