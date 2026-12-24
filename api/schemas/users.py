from typing import List, Optional, Literal
from pydantic import BaseModel, Field, field_validator


class PaginationParams(BaseModel):
    """Pagination parameters for list endpoints."""
    skip: int = Field(0, ge=0, description="Number of records to skip (offset)")
    limit: int = Field(50, ge=1, le=1000, description="Maximum number of records to return")


class UserRegisterRequest(BaseModel):
    email: str = Field(..., pattern=r"^[a-zA-Z0-9_.+-]+@([a-zA-Z0-9-]+\.)+[a-zA-Z0-9-]+$", max_length=256, description="User email address")
    password: str = Field(..., min_length=8, max_length=128, description="User password (8+ characters)")
    user_type: Literal["patient", "hospital", "insurer", "admin"] = Field(..., description="User role")
    full_name: str = Field(..., min_length=2, max_length=256, description="User full name")
    
    @field_validator("email")
    @classmethod
    def lowercase_email(cls, v: str) -> str:
        return v.lower()

    @field_validator("full_name")
    @classmethod
    def require_real_name(cls, v: str) -> str:
        if len(v.strip()) < 2:
            raise ValueError("Full name must contain at least 2 characters")
        return v.strip()

    @field_validator("password")
    @classmethod
    def validate_password_strength(cls, v: str) -> str:
        """Ensure password meets minimum security requirements."""
        if not any(c.isupper() for c in v):
            raise ValueError("Password must contain at least one uppercase letter")
        if not any(c.isdigit() for c in v):
            raise ValueError("Password must contain at least one digit")
        return v


class UserLoginRequest(BaseModel):
    email: str = Field(..., pattern=r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$", max_length=256, description="User email address")
    password: str = Field(..., min_length=1, max_length=128, description="User password")
    user_type: str = Field(..., min_length=1, max_length=32, description="Selected login portal role (verified against database)")


class UserInfo(BaseModel):
    user_id: str
    email: str
    user_type: str
    full_name: str
    is_verified: bool
    is_active: bool = True


class UserAuthResponse(BaseModel):
    success: bool
    user_id: str
    email: str
    user_type: str
    full_name: str
    is_verified: bool
    token: str
    message: str


class HospitalVerifyRequest(BaseModel):
    hospital_id: str = Field(..., description="ID of hospital user to verify")
    is_verified: bool = Field(True, description="Verification status")


class UserVerifyResponse(BaseModel):
    success: bool
    message: str


class UserRoleUpdateRequest(BaseModel):
    user_id: str = Field(..., max_length=64, description="The ID of the user")
    user_type: Literal["patient", "hospital", "insurer", "admin"] = Field(..., description="The role to assign")


class PaginatedUserResponse(BaseModel):
    """Paginated response for user lists."""
    total: int = Field(..., description="Total number of users")
    skip: int = Field(..., description="Number of records skipped")
    limit: int = Field(..., description="Maximum records returned")
    users: List[UserInfo]
