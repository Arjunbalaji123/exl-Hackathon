"""
api/schemas/provider.py — Pydantic models for the Third-Party Provider API.

Covers:
    • OAuth2 client-credentials token request / response
    • ProviderRecordCreate  — inbound payload from hospital / lab
    • ProviderRecordResponse — outbound confirmation with blockchain hash
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


# ─────────────────────────────────────────────────────────────────────────────
# OAuth2 token endpoint schemas
# ─────────────────────────────────────────────────────────────────────────────

class TokenRequest(BaseModel):
    """Body sent by an external client to obtain an access token.

    Follows RFC 6749 §4.4 (client credentials grant).
    """
    grant_type: str = Field(
        "client_credentials",
        description="Must be 'client_credentials'.",
    )
    client_id: str = Field(..., description="Registered client identifier.", example="hospital_a")
    client_secret: str = Field(..., description="Shared client secret.", example="secret_a")
    scope: Optional[str] = Field(
        None,
        description="Space-separated list of requested scopes (optional).",
        example="records:write records:read",
    )


class TokenResponse(BaseModel):
    """Response returned after a successful client-credentials grant."""
    access_token: str
    token_type: str = "bearer"
    expires_in: int = Field(3600, description="Token lifetime in seconds.")
    scope: Optional[str] = None


# ─────────────────────────────────────────────────────────────────────────────
# Bill item nested model (mirrors existing ClaimSubmitRequest structure)
# ─────────────────────────────────────────────────────────────────────────────

class ProviderBillItem(BaseModel):
    """One line item in a medical bill submitted by an external provider."""
    bill_category: str = Field(..., example="Radiology")
    bill_item_name: str = Field(..., example="MRI Scan")
    quantity: int = Field(default=1, ge=1)
    unit_price: float = Field(..., ge=0.0, allow_inf_nan=False, example=850.00)
    total_price: float = Field(..., ge=0.0, allow_inf_nan=False, example=850.00)


# ─────────────────────────────────────────────────────────────────────────────
# Record submission
# ─────────────────────────────────────────────────────────────────────────────

class ProviderRecordCreate(BaseModel):
    """Payload pushed by an external hospital or lab.

    The ``provider_id`` is the authenticated client_id extracted from the
    token and injected by the dependency — callers do not send it manually.
    """
    patient_id: str = Field(
        ...,
        description="MediVerify patient identifier.",
        example="PATIENT-abc123",
    )
    hospital_id: str = Field(
        ...,
        description="MediVerify hospital user identifier.",
        example="HOSPITAL-001",
    )
    total_amount: float = Field(..., ge=0.0, allow_inf_nan=False, example=1500.00)
    bill_items: List[ProviderBillItem] = Field(
        ...,
        description="At least one itemised bill line.",
        min_length=1,
    )
    metadata: Optional[Dict[str, Any]] = Field(
        None,
        description="Free-form provider-specific metadata (not stored on-chain).",
    )
    submitted_at: datetime = Field(
        default_factory=datetime.utcnow,
        description="ISO-8601 UTC timestamp of the original submission.",
    )


# ─────────────────────────────────────────────────────────────────────────────
# Record response
# ─────────────────────────────────────────────────────────────────────────────

class ProviderRecordResponse(BaseModel):
    """Confirmation returned to the external provider after ingestion."""
    success: bool
    claim_id: str = Field(..., description="Internal MediVerify claim identifier.")
    claim_number: str = Field(..., description="Human-readable claim reference.")
    fraud_score: float = Field(..., description="AI-computed fraud probability (0–1).")
    fraud_risk_level: str = Field(..., description="'low' | 'medium' | 'high' | 'critical'.")
    status: str = Field("pending", description="Current claim lifecycle status.")
    message: str = Field(..., description="Human-readable outcome summary.")
    provider_client_id: str = Field(
        ..., description="The client_id used to authenticate this push."
    )
