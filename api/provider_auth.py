"""
api/provider_auth.py — OAuth2 client-credentials authentication helper.

Design decisions
────────────────
• Client credentials (client_id → secret) are loaded from the PROVIDER_CLIENTS
  environment variable at import time.  In production, swap the env-var loader
  with a database or secret-manager lookup.
• Tokens are short-lived HS256 JWTs that reuse the existing JWT helpers in
  api/services/users_service.py — no new crypto dependency required.
• The ``verify_provider_token`` FastAPI Dependency raises HTTP 401 on any
  failure so routes stay clean.

Environment variable expected (set in .env):
    PROVIDER_CLIENTS=hospital_a:secret_a,lab_xyz:secret_xyz

    Format: comma-separated  <client_id>:<secret>  pairs.

Public surface
──────────────
    from api.provider_auth import (
        create_provider_token,   # build a signed JWT for a valid client
        verify_provider_token,   # FastAPI Depends() → returns client_id str
        get_client_db,           # expose registry for unit tests
    )
"""
from __future__ import annotations

import logging
import os
from typing import Dict

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from api.services.users_service import decode_jwt, encode_jwt

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Client registry — loaded once at import time
# ─────────────────────────────────────────────────────────────────────────────

def _load_client_db() -> Dict[str, str]:
    """Parse PROVIDER_CLIENTS env-var into a {client_id: secret} dict."""
    raw = os.environ.get("PROVIDER_CLIENTS", "")
    if not raw:
        logger.warning(
            "PROVIDER_CLIENTS env-var is not set. "
            "No external clients will be able to authenticate. "
            "Set PROVIDER_CLIENTS=<client_id>:<secret>,... in your .env file."
        )
        return {}

    registry: Dict[str, str] = {}
    for entry in raw.split(","):
        entry = entry.strip()
        if not entry:
            continue
        if ":" not in entry:
            logger.warning(
                "PROVIDER_CLIENTS entry %r has no colon separator — skipping.", entry
            )
            continue
        client_id, secret = entry.split(":", 1)
        registry[client_id.strip()] = secret.strip()

    logger.info("Loaded %d provider client(s) from PROVIDER_CLIENTS.", len(registry))
    return registry


# Module-level singleton — can be patched in tests
_CLIENT_DB: Dict[str, str] = _load_client_db()


def get_client_db() -> Dict[str, str]:
    """Return the current client registry (injectable for tests)."""
    return _CLIENT_DB


# ─────────────────────────────────────────────────────────────────────────────
# Token creation
# ─────────────────────────────────────────────────────────────────────────────

PROVIDER_TOKEN_SECONDS = 3600  # also reported to clients as `expires_in`


def create_provider_token(client_id: str, scope: str | None = None) -> str:
    """Mint a short-lived HS256 JWT for a verified external client."""
    payload: dict = {
        "client_id":  client_id,
        "token_type": "provider_access_token",
    }
    if scope:
        payload["scope"] = scope
    return encode_jwt(payload, expires_in=PROVIDER_TOKEN_SECONDS)


# ─────────────────────────────────────────────────────────────────────────────
# FastAPI dependency — verify incoming bearer token
# ─────────────────────────────────────────────────────────────────────────────

_bearer_scheme = HTTPBearer(
    scheme_name="ProviderBearerToken",
    description="JWT obtained from POST /api/provider/token (client-credentials grant).",
    auto_error=False,  # return None instead of raising so we can give a clean 401
)

_CREDENTIALS_EXCEPTION = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Invalid or expired provider access token.",
    headers={"WWW-Authenticate": "Bearer"},
)


def verify_provider_token(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> str:
    """FastAPI dependency: decode & validate a provider JWT.

    Returns:
        The ``client_id`` embedded in the token (str).

    Raises:
        HTTP 401 if the token is missing, expired, or malformed.
    """
    if credentials is None:
        raise _CREDENTIALS_EXCEPTION

    payload = decode_jwt(credentials.credentials)
    if not payload:
        logger.warning("Provider token decode failed — empty payload.")
        raise _CREDENTIALS_EXCEPTION

    if payload.get("token_type") != "provider_access_token":
        logger.warning(
            "Provider token has wrong token_type: %r", payload.get("token_type")
        )
        raise _CREDENTIALS_EXCEPTION

    client_id: str | None = payload.get("client_id")
    if not client_id:
        logger.warning("Provider token missing client_id claim.")
        raise _CREDENTIALS_EXCEPTION

    logger.debug("Provider token verified | client_id=%s", client_id)
    return client_id
