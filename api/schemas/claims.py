from __future__ import annotations

from typing import List, Optional
from pydantic import BaseModel, Field


class BillItemRequest(BaseModel):
    bill_category: str
    bill_item_name: str
    quantity: int = Field(default=1, ge=1)
    unit_price: float = Field(..., ge=0.0)
    total_price: float = Field(..., ge=0.0)


class ClaimSubmitRequest(BaseModel):
    patient_id: str = Field(..., min_length=1)
    hospital_id: str = Field(..., min_length=1)
    total_amount: float = Field(..., ge=0.0)
    bill_items: List[BillItemRequest] = Field(..., min_length=1)


class ClaimSubmitResponse(BaseModel):
    success: bool
    claim_id: str
    claim_number: str
    fraud_score: float
    fraud_risk_level: str
    message: str


class ClaimApproveRequest(BaseModel):
    claim_id: str


class ClaimRejectRequest(BaseModel):
    claim_id: str
    rejection_reason: str = Field(..., description="Predefined reason or custom message")


class ActionResponse(BaseModel):
    success: bool
    message: str


class EvidenceSubmitRequest(BaseModel):
    item_id: int
    evidence: str = Field(..., pattern=r"\S", description="Explanation; must not be blank")


class BillItemResponse(BaseModel):
    id: int
    claim_id: str
    bill_category: str
    bill_item_name: str
    quantity: int
    unit_price: float
    total_price: float
    price_deviation: float
    is_validated: bool
    xai_reason: Optional[str] = None
    patient_evidence: Optional[str] = None
    is_overturned: bool = False


class ClaimInfo(BaseModel):
    claim_id: str
    claim_number: str
    patient_id: str
    patient_name: str
    hospital_id: str
    hospital_name: str
    total_amount: float
    claim_status: str
    fraud_score: float
    fraud_risk_level: str
    ai_verification_result: Optional[str] = None
    blockchain_tx_hash: Optional[str] = None
    blockchain_verified: bool
    created_at: str
    items: List[BillItemResponse] = []


class PricingItem(BaseModel):
    id: int
    bill_category: str
    bill_item_name: str
    standard_price: float


class UpdatePricingRequest(BaseModel):
    id: int
    standard_price: float = Field(..., ge=0.0)


class HospitalPerformanceRow(BaseModel):
    hospital_id: str
    hospital_name: str
    total_claims: int
    approved_claims: int
    rejected_claims: int
    fraud_claims: int
    avg_fraud_score: float
