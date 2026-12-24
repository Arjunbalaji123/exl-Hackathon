"""
api/schemas/policies.py — Pydantic v2 schemas for Policy Intelligence (Phase 2).
"""
from __future__ import annotations

from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field


class PolicyProcessingStatus(str, Enum):
    UPLOADED = "uploaded"
    PROCESSING = "processing"
    EXTRACTED = "extracted"
    PENDING_REVIEW = "pending_review"
    VERIFIED = "verified"
    FAILED = "failed"


class ExtractionJobResponse(BaseModel):
    job_id: str
    document_id: str
    job_type: str
    status: str
    pages_total: int = 0
    pages_processed: int = 0
    scanned_pages: int = 0
    empty_pages: int = 0
    headers_removed_count: int = 0
    ocr_used: bool = False
    extraction_method: Optional[str] = None
    latency_ms: Optional[float] = None
    error_message: Optional[str] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    created_at: Optional[str] = None


class PolicyVersionResponse(BaseModel):
    version_id: str
    document_id: str
    version_label: str
    effective_date: Optional[str] = None
    expiration_date: Optional[str] = None
    file_hash: str
    file_size_bytes: int
    page_count: int = 0
    created_by: Optional[str] = None
    created_at: Optional[str] = None


class PolicyDocumentResponse(BaseModel):
    document_id: str
    payer_name: str
    policy_name: str
    policy_number: Optional[str] = None
    current_version: str
    effective_date: Optional[str] = None
    expiration_date: Optional[str] = None
    original_filename: str
    file_hash: str
    file_size_bytes: int
    mime_type: str
    page_count: int = 0
    is_scanned: bool = False
    extraction_method: Optional[str] = None
    processing_status: PolicyProcessingStatus
    error_message: Optional[str] = None
    uploaded_by: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    segment_count: Optional[int] = None


class PolicyUploadResponse(BaseModel):
    success: bool
    message: str
    document: PolicyDocumentResponse
    extraction_job: Optional[ExtractionJobResponse] = None


class BatchUploadItemResult(BaseModel):
    filename: str
    success: bool
    status_code: int
    document_id: Optional[str] = None
    processing_status: Optional[str] = None
    duplicate_of: Optional[str] = None
    error: Optional[str] = None
    page_count: Optional[int] = None


class PolicyBatchUploadResponse(BaseModel):
    total: int
    succeeded: int
    failed: int
    duplicates: int
    results: List[BatchUploadItemResult]


class PolicyListResponse(BaseModel):
    total: int
    skip: int
    limit: int
    policies: List[PolicyDocumentResponse]


class PolicyDetailResponse(BaseModel):
    document: PolicyDocumentResponse
    versions: List[PolicyVersionResponse] = Field(default_factory=list)
    latest_job: Optional[ExtractionJobResponse] = None
    segment_count: int = 0


class PolicyStatusResponse(BaseModel):
    document_id: str
    processing_status: PolicyProcessingStatus
    page_count: int = 0
    is_scanned: bool = False
    extraction_method: Optional[str] = None
    error_message: Optional[str] = None
    segment_count: int = 0
    latest_job: Optional[ExtractionJobResponse] = None
    updated_at: Optional[str] = None


class PolicyTextSegmentResponse(BaseModel):
    segment_id: int
    document_id: str
    page_number: int
    segment_index: int
    section_heading: Optional[str] = None
    text_content: str
    raw_text: str
    bbox: Optional[List[float]] = None
    extraction_method: str
    is_scanned_page: bool = False
    char_count: int = 0
    created_at: Optional[str] = None


class PolicySegmentsResponse(BaseModel):
    document_id: str
    total: int
    skip: int
    limit: int
    page_number: Optional[int] = None
    segments: List[PolicyTextSegmentResponse]


class PolicyAuditEntry(BaseModel):
    id: int
    action: str
    status: str
    bill_hash: Optional[str] = None
    block_index: Optional[int] = None
    actor: Optional[str] = None
    detail: Optional[str] = None
    created_at: Optional[str] = None


class PolicyHistoryResponse(BaseModel):
    document_id: str
    versions: List[PolicyVersionResponse] = Field(default_factory=list)
    extraction_jobs: List[ExtractionJobResponse] = Field(default_factory=list)
    audit_events: List[PolicyAuditEntry] = Field(default_factory=list)


class PolicySummaryResponse(BaseModel):
    total_policies: int
    total_payers: int
    uploaded_count: int
    processing_count: int
    extracted_count: int
    pending_review_count: int
    verified_count: int
    failed_count: int
    scanned_count: int
    total_pages: int
    total_segments: int
    payers: List[str] = Field(default_factory=list)


class PolicyDeleteResponse(BaseModel):
    success: bool
    document_id: str
    message: str


class ExtractRequest(BaseModel):
    use_ocr: Optional[bool] = Field(
        default=None,
        description="Override default OCR fallback setting for scanned pages.",
    )
