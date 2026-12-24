from __future__ import annotations

import logging
from typing import List
from fastapi import APIRouter, Depends, HTTPException, Query, status

from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from api.dependencies import get_users_service, get_current_user, security
from api.schemas.users import (
    UserRegisterRequest,
    UserLoginRequest,
    UserAuthResponse,
    UserInfo,
    HospitalVerifyRequest,
    UserVerifyResponse,
    UserRoleUpdateRequest,
    PaginatedUserResponse,
)
from api.services.users_service import UsersService, revoke_jwt

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Authentication & Users"])


@router.post(
    "/auth/register",
    response_model=UserAuthResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user account",
)
def register(
    body: UserRegisterRequest,
    svc: UsersService = Depends(get_users_service),
) -> dict:
    return svc.register(body)


@router.post(
    "/auth/login",
    response_model=UserAuthResponse,
    status_code=status.HTTP_200_OK,
    summary="Log in with email, password, and selected login portal role",
)
def login(
    body: UserLoginRequest,
    svc: UsersService = Depends(get_users_service),
) -> dict:
    return svc.login(body)


@router.get(
    "/auth/me",
    response_model=UserInfo,
    status_code=status.HTTP_200_OK,
    summary="Return authoritative authenticated user profile from database",
)
def get_me(
    current_user: dict = Depends(get_current_user),
) -> dict:
    return {
        "user_id": current_user["user_id"],
        "email": current_user["email"],
        "user_type": current_user["user_type"],
        "full_name": current_user["full_name"],
        "is_verified": bool(current_user.get("is_verified", True)),
        "is_active": bool(current_user.get("is_active", True)),
    }


@router.post(
    "/auth/logout",
    response_model=UserVerifyResponse,
    status_code=status.HTTP_200_OK,
    summary="Revoke the current bearer JWT token server-side",
)
def logout(
    cred: HTTPAuthorizationCredentials = Depends(security),
) -> dict:
    revoke_jwt(cred.credentials)
    return {"success": True, "message": "Logged out successfully."}


@router.get(
    "/users",
    response_model=PaginatedUserResponse,
    status_code=status.HTTP_200_OK,
    summary="Get all registered users with pagination (Admin only)",
)
def list_users(
    skip: int = Query(0, ge=0, description="Number of records to skip"),
    limit: int = Query(50, ge=1, le=1000, description="Maximum records to return"),
    current_user: dict = Depends(get_current_user),
    svc: UsersService = Depends(get_users_service),
) -> dict:
    if current_user["user_type"] != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. Administrators only."
        )
    return svc.list_users_paginated(skip, limit)


@router.get(
    "/hospitals",
    response_model=PaginatedUserResponse,
    status_code=status.HTTP_200_OK,
    summary="Get hospital providers with pagination",
)
def list_hospitals(
    skip: int = Query(0, ge=0, description="Number of records to skip"),
    limit: int = Query(50, ge=1, le=1000, description="Maximum records to return"),
    current_user: dict = Depends(get_current_user),
    svc: UsersService = Depends(get_users_service),
) -> dict:
    return svc.list_hospitals_paginated(skip, limit)


@router.post(
    "/hospitals/verify",
    response_model=UserVerifyResponse,
    status_code=status.HTTP_200_OK,
    summary="Verify hospital credential (Admin only)",
)
def verify_hospital(
    body: HospitalVerifyRequest,
    current_user: dict = Depends(get_current_user),
    svc: UsersService = Depends(get_users_service),
) -> dict:
    if current_user["user_type"] != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. Administrators only."
        )
    return svc.verify_hospital(body.hospital_id, body.is_verified)


@router.post(
    "/users/role",
    response_model=UserVerifyResponse,
    status_code=status.HTTP_200_OK,
    summary="Update user role (Admin only)",
)
def update_user_role(
    body: UserRoleUpdateRequest,
    current_user: dict = Depends(get_current_user),
    svc: UsersService = Depends(get_users_service),
) -> dict:
    if current_user["user_type"] != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. Administrators only."
        )
    return svc.update_user_role(body.user_id, body.user_type)
