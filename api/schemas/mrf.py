from __future__ import annotations

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class MRFIngestURLRequest(BaseModel):
    source_url: str = Field(..., description="Public HTTP(S) URL for the MRF")
    hospital_name: Optional[str] = None


class MRFFileResponse(BaseModel):
    id: str
    file_name: str
    file_type: str
    hospital_name: Optional[str] = None
    schema_version: Optional[str] = None
    source_type: str
    source_url: Optional[str] = None
    file_hash: str
    file_size: int
    record_count: int
    processing_status: str
    created_at: str


class MRFJobResponse(BaseModel):
    id: str
    mrf_file_id: str
    status: str
    progress: int
    records_processed: int
    records_normalized: int
    errors: int
    warnings: int
    message: str
    started_at: str
    completed_at: Optional[str] = None


class MRFQualityResponse(BaseModel):
    file_id: str
    total_records: int
    valid_records: int
    warning_records: int
    rejected_records: int
    overall_quality: int
    structural_quality: int
    financial_quality: int
    code_quality: int
    payer_quality: int
    errors: List[Dict[str, Any]]
    warnings: List[Dict[str, Any]]


class MRFRecordResponse(BaseModel):
    id: str
    hospital_name: Optional[str] = None
    payer_name: Optional[str] = None
    plan_name: Optional[str] = None
    billing_code: Optional[str] = None
    billing_code_type: Optional[str] = None
    drg_code: Optional[str] = None
    service_description: Optional[str] = None
    setting: str = "UNKNOWN"
    price_type: str
    price_representation: str
    price_amount: Optional[float] = None
    price_percentage: Optional[float] = None
    price_algorithm: Optional[str] = None
    currency: str = "USD"
    validation_status: str
    quality_score: int
    is_benchmark_eligible: bool
    errors: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    source_record_index: int
    original_record: Dict[str, Any] = Field(default_factory=dict)
