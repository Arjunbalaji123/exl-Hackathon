from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, status
from ledger.settings import get_settings

logger = logging.getLogger(__name__)

# Authoritative allowed roles in MediVerify
ALLOWED_ROLES = frozenset({"patient", "hospital", "insurer", "admin"})

# Generic authentication failure message (prevents account / role enumeration)
GENERIC_AUTH_ERROR = "Invalid credentials or access not permitted for this login portal."

# Server-side revoked token IDs (jti -> exp timestamp)
_REVOKED_TOKENS: Dict[str, float] = {}
_REVOKED_LOCK = threading.Lock()


def revoke_jwt(token: str) -> bool:
    """Revoke a JWT by recording its jti until natural expiry."""
    payload = decode_jwt(token)
    if not payload or "jti" not in payload:
        return False
    exp = float(payload.get("exp", time.time() + JWT_EXPIRY_SECONDS))
    now = time.time()
    with _REVOKED_LOCK:
        # Opportunistically prune expired entries
        expired = [k for k, v in _REVOKED_TOKENS.items() if v < now]
        for k in expired:
            _REVOKED_TOKENS.pop(k, None)
        _REVOKED_TOKENS[str(payload["jti"])] = exp
    return True


def is_jti_revoked(jti: Optional[str]) -> bool:
    if not jti:
        return False
    with _REVOKED_LOCK:
        exp = _REVOKED_TOKENS.get(str(jti))
        if exp is None:
            return False
        if exp < time.time():
            _REVOKED_TOKENS.pop(str(jti), None)
            return False
        return True

# ── JWT secret loaded from centralized settings (Pydantic-validated) ──────────
def _get_jwt_secret() -> str:
    """Get JWT secret from centralized settings, validated at startup."""
    settings = get_settings()
    if "CHANGE_ME" in settings.jwt_secret_key:
        logger.error(
            "JWT_SECRET_KEY is not properly configured! "
            "Set JWT_SECRET_KEY environment variable before running in production."
        )
        raise ValueError(
            "JWT_SECRET_KEY must be set to a secure random string before running in production. "
            "Set the JWT_SECRET_KEY environment variable."
        )
    return settings.jwt_secret_key

# Token lifetime in seconds (24 hours)
JWT_EXPIRY_SECONDS = 86_400


# ─────────────────────────────────────────────────────────────────────────────
# JWT helpers
# ─────────────────────────────────────────────────────────────────────────────

def encode_jwt(payload: dict) -> str:
    """Sign and encode a JWT with a 24-hour expiry."""
    try:
        secret = _get_jwt_secret()
    except ValueError as exc:
        logger.error("Cannot encode JWT: %s", exc)
        raise ValueError(f"JWT configuration error: {exc}") from exc

    now = int(time.time())
    full_payload = {
        **payload,
        "jti": uuid.uuid4().hex,
        "iat": now,
        "exp": now + JWT_EXPIRY_SECONDS,
    }
    header = {"alg": "HS256", "typ": "JWT"}
    header_json  = json.dumps(header,       separators=(",", ":"))
    payload_json = json.dumps(full_payload, separators=(",", ":"))

    header_b64  = base64.urlsafe_b64encode(header_json.encode()).decode().rstrip("=")
    payload_b64 = base64.urlsafe_b64encode(payload_json.encode()).decode().rstrip("=")

    sig = hmac.new(
        secret.encode(),
        f"{header_b64}.{payload_b64}".encode(),
        hashlib.sha256,
    ).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).decode().rstrip("=")
    return f"{header_b64}.{payload_b64}.{sig_b64}"


def decode_jwt(token: str) -> dict:
    """Verify signature and expiry; return payload dict or empty dict on failure."""
    try:
        parts = token.split(".")
        if len(parts) != 3:
            logger.debug("JWT token has incorrect format (expected 3 parts, got %d)", len(parts))
            return {}
        header_b64, payload_b64, signature_b64 = parts

        try:
            secret = _get_jwt_secret()
        except ValueError:
            logger.error("Cannot decode JWT: secret not configured")
            return {}

        # 1. Verify HMAC signature
        sig_check = hmac.new(
            secret.encode(),
            f"{header_b64}.{payload_b64}".encode(),
            hashlib.sha256,
        ).digest()
        sig_check_b64 = base64.urlsafe_b64encode(sig_check).decode().rstrip("=")

        if not hmac.compare_digest(signature_b64, sig_check_b64):
            logger.warning("JWT signature verification failed for token")
            return {}

        # 2. Decode payload — restore Base64 padding
        pad_len = 4 - (len(payload_b64) % 4)
        if pad_len < 4:
            payload_b64 += "=" * pad_len
        payload_data = base64.urlsafe_b64decode(payload_b64.encode()).decode()
        payload = json.loads(payload_data)

        # 3. Check expiry
        if payload.get("exp", 0) < time.time():
            logger.debug("JWT token has expired (exp: %s)", payload.get("exp"))
            return {}

        # 4. Check server-side revocation (logout invalidation)
        if is_jti_revoked(payload.get("jti")):
            logger.debug("JWT token has been revoked (logout).")
            return {}

        return payload

    except Exception as exc:
        logger.warning("JWT decode failed: %s", exc, exc_info=True)
        return {}


# ─────────────────────────────────────────────────────────────────────────────
# Password helpers — PBKDF2-HMAC-SHA256 with per-user salt
# ─────────────────────────────────────────────────────────────────────────────

_PBKDF2_ITERATIONS = 260_000   # NIST recommended minimum (2023)
_PBKDF2_ALGO       = "sha256"
_SALT_BYTES        = 32


def hash_password(password: str) -> str:
    """Return a salted PBKDF2-HMAC-SHA256 hash in 'pbkdf2:salt_hex:hash_hex' format."""
    salt  = os.urandom(_SALT_BYTES)
    dk    = hashlib.pbkdf2_hmac(_PBKDF2_ALGO, password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return f"pbkdf2:{salt.hex()}:{dk.hex()}"


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify *plain_password* against a stored hash.

    Supports two stored formats:
      - ``pbkdf2:<salt_hex>:<hash_hex>``  — new secure format
      - ``sha256:<hex>``                  — legacy format (seeded dev users)

    The legacy format is accepted so seeded demo accounts still work, but
    all *new* registrations always use PBKDF2.
    """
    try:
        if hashed_password.startswith("pbkdf2:"):
            _, salt_hex, stored_hex = hashed_password.split(":", 2)
            salt = bytes.fromhex(salt_hex)
            dk   = hashlib.pbkdf2_hmac(
                _PBKDF2_ALGO,
                plain_password.encode("utf-8"),
                salt,
                _PBKDF2_ITERATIONS,
            )
            # Constant-time comparison to avoid timing attacks
            return hmac.compare_digest(dk.hex(), stored_hex)

        if hashed_password.startswith("sha256:"):
            # Legacy format — still used by seeded demo users only
            expected = "sha256:" + hashlib.sha256(plain_password.encode("utf-8")).hexdigest()
            return hmac.compare_digest(hashed_password, expected)

        return False

    except Exception as exc:
        logger.warning("verify_password error: %s", exc)
        return False


# ─────────────────────────────────────────────────────────────────────────────
# UsersService
# ─────────────────────────────────────────────────────────────────────────────

class UsersService:
    def __init__(self, db: Any) -> None:
        self._db = db

    def register(self, req: Any) -> dict:
        norm_email = req.email.strip().lower()
        requested_role = str(req.user_type).strip().lower()
        if requested_role not in ALLOWED_ROLES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid account role.",
            )

        user_id     = f"{requested_role.upper()}-{uuid.uuid4().hex[:6]}"
        is_verified = False if requested_role == "hospital" else True
        password_hashed = hash_password(req.password)

        user_record = {
            "user_id":       user_id,
            "email":         norm_email,
            "password_hash": password_hashed,
            "user_type":     requested_role,
            "full_name":     req.full_name.strip(),
            "is_verified":   is_verified,
            "is_active":     True,
        }

        success = self._db.insert_user(user_record)
        if not success:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A user with this email address already exists.",
            )

        token = encode_jwt({
            "user_id":   user_id,
            "email":     norm_email,
            "user_type": requested_role,
        })
        return {
            "success":     True,
            "user_id":     user_id,
            "email":       norm_email,
            "user_type":   requested_role,
            "full_name":   user_record["full_name"],
            "is_verified": is_verified,
            "token":       token,
            "message":     "User registered successfully.",
        }

    def login(self, req: Any) -> dict:
        # 1. Validate requested login portal role strictly
        raw_role = getattr(req, "user_type", None)
        if not raw_role or not str(raw_role).strip():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=GENERIC_AUTH_ERROR,
            )
        portal_role = str(raw_role).strip().lower()
        if portal_role not in ALLOWED_ROLES:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=GENERIC_AUTH_ERROR,
            )

        # 2. Retrieve authoritative user record from database (case-insensitive email)
        norm_email = str(req.email or "").strip().lower()
        user = self._db.fetch_user_by_email(norm_email)
        if not user or not verify_password(req.password, user["password_hash"]):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=GENERIC_AUTH_ERROR,
            )

        # 3. Verify account is active (never authenticate disabled accounts)
        if user.get("is_active", True) is False:
            logger.warning("Blocked login for disabled account user_id=%s", user.get("user_id"))
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=GENERIC_AUTH_ERROR,
            )

        # 4. Enforce strict portal role isolation against DB role (NEVER trust frontend role)
        stored_role = str(user.get("user_type") or "").strip().lower()
        if stored_role not in ALLOWED_ROLES or stored_role != portal_role:
            logger.warning(
                "Blocked cross-role login attempt | user_id=%s stored_role=%s portal_role=%s",
                user.get("user_id"),
                stored_role,
                portal_role,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=GENERIC_AUTH_ERROR,
            )

        # 5. Mint JWT only after ALL checks pass, using verified DB identity & role
        token = encode_jwt({
            "user_id":   user["user_id"],
            "email":     user["email"],
            "user_type": stored_role,
        })
        return {
            "success":     True,
            "user_id":     user["user_id"],
            "email":       user["email"],
            "user_type":   stored_role,
            "full_name":   user["full_name"],
            "is_verified": user["is_verified"],
            "token":       token,
            "message":     "Login successful.",
        }

    def list_users(self) -> List[dict]:
        return self._db.fetch_all_users()

    def list_users_paginated(self, skip: int, limit: int) -> dict:
        """Return paginated list of all users."""
        all_users = self._db.fetch_all_users()
        total = len(all_users)
        paginated = all_users[skip:skip + limit]
        return {
            "total": total,
            "skip": skip,
            "limit": limit,
            "users": paginated,
        }

    def list_hospitals(self) -> List[dict]:
        return [u for u in self._db.fetch_all_users() if u["user_type"] == "hospital"]

    def list_hospitals_paginated(self, skip: int, limit: int) -> dict:
        """Return paginated list of hospital users."""
        all_hospitals = [u for u in self._db.fetch_all_users() if u["user_type"] == "hospital"]
        total = len(all_hospitals)
        paginated = all_hospitals[skip:skip + limit]
        return {
            "total": total,
            "skip": skip,
            "limit": limit,
            "users": paginated,
        }

    def verify_hospital(self, hospital_id: str, is_verified: bool) -> dict:
        success = self._db.update_user_verification(hospital_id, is_verified)
        if not success:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Hospital user not found.",
            )
        return {
            "success": True,
            "message": f"Hospital verification updated to {is_verified}.",
        }

    def update_user_role(self, user_id: str, new_role: str) -> dict:
        success = self._db.update_user_role(user_id, new_role)
        if not success:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found.",
            )
        return {
            "success": True,
            "message": f"User role updated to {new_role}.",
        }
