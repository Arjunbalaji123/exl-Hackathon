"""
ledger/settings.py — Centralised, typed application configuration.

Uses pydantic-settings to validate environment variables at startup.
The application will fail fast with a clear error message if a required
variable is missing or has the wrong type — rather than crashing later
mid-request with an obscure KeyError.

Usage
-----
    from ledger.settings import get_settings
    settings = get_settings()
    dsn = settings.get_dsn()

All values can be overridden via environment variables or a .env file.
The existing ledger/config.py helpers (get_dsn, configure_logging) are
left completely intact — settings supplements rather than replaces them.
"""
from __future__ import annotations

import functools
from typing import List, Optional

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Validated application settings sourced from environment / .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",            # ignore unknown env vars silently
        case_sensitive=False,
    )

    # ── Database ─────────────────────────────────────────────────────────────
    # Priority: LEDGER_DATABASE_URL > individual LEDGER_DB_* vars
    ledger_database_url: Optional[str] = None
    ledger_db_host: str = "localhost"
    ledger_db_port: int = 5432
    ledger_db_name: str = "medverify"
    ledger_db_user: str = "postgres"
    ledger_db_password: str = ""

    # ── Connection pool ───────────────────────────────────────────────────────
    db_pool_min: int = 1
    db_pool_max: int = 10

    # ── Security ──────────────────────────────────────────────────────────────
    jwt_secret_key: str = "CHANGE_ME_set_JWT_SECRET_KEY_in_dot_env"

    # ── CORS ──────────────────────────────────────────────────────────────────
    # Comma-separated, e.g. "http://localhost:5173,http://localhost:3000"
    frontend_origins: str = ""

    # ── Logging ───────────────────────────────────────────────────────────────
    ledger_log_level: str = "INFO"
    # "text" → human-readable  |  "json" → structured JSON lines for log aggregators
    ledger_log_format: str = "text"

    # ── Rate limiting ─────────────────────────────────────────────────────────
    rate_limit_per_minute: int = 120       # global limit per IP
    auth_rate_limit_per_minute: int = 30   # stricter limit for /api/auth/* paths

    # ── Audit cache ───────────────────────────────────────────────────────────
    # How many seconds a background audit report is considered fresh
    audit_cache_ttl_seconds: int = 300  # 5 minutes

    # ── Policy Intelligence & Document Extraction ─────────────────────────────
    policy_storage_dir: str = "storage/policies"
    policy_max_file_size_mb: int = 25
    policy_ocr_enabled: bool = False
    policy_ocr_dpi: int = 200
    policy_ocr_min_chars: int = 40

    # ── Policy Phase 3: Configurable LLM Extraction (optional) ────────────────
    # If unset/empty, extraction runs cleanly using deterministic rules only.
    policy_llm_provider: str = ""  # "" | "gemini" | "openai" | "anthropic"
    policy_llm_api_key: str = ""
    policy_llm_model: str = ""
    policy_llm_timeout_seconds: int = 45
    policy_llm_max_retries: int = 2
    policy_llm_chunk_chars: int = 9000
    policy_llm_allow_external_docs: bool = False  # explicit opt-in guard

    # ── Validators ────────────────────────────────────────────────────────────

    @field_validator("ledger_log_level")
    @classmethod
    def _validate_log_level(cls, v: str) -> str:
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        up = v.upper()
        if up not in allowed:
            raise ValueError(f"LEDGER_LOG_LEVEL must be one of {allowed}, got {v!r}")
        return up

    @field_validator("ledger_log_format")
    @classmethod
    def _validate_log_format(cls, v: str) -> str:
        allowed = {"text", "json"}
        low = v.lower()
        if low not in allowed:
            raise ValueError(f"LEDGER_LOG_FORMAT must be one of {allowed}, got {v!r}")
        return low

    @field_validator("db_pool_max")
    @classmethod
    def _validate_pool(cls, v: int) -> int:
        if v < 1:
            raise ValueError("db_pool_max must be >= 1")
        return v

    @model_validator(mode="after")
    def _warn_insecure_secret(self) -> "Settings":
        insecure = "CHANGE_ME"
        if insecure in self.jwt_secret_key:
            import warnings
            warnings.warn(
                "JWT_SECRET_KEY is set to the insecure default. "
                "Set JWT_SECRET_KEY in your .env before deploying to production.",
                stacklevel=2,
            )
        return self

    # ── Helpers ───────────────────────────────────────────────────────────────

    def get_dsn(self) -> str:
        """Return the PostgreSQL DSN, mirroring the logic in ledger/config.py."""
        if self.ledger_database_url:
            return self.ledger_database_url
        return (
            f"postgresql://{self.ledger_db_user}:{self.ledger_db_password}"
            f"@{self.ledger_db_host}:{self.ledger_db_port}/{self.ledger_db_name}"
        )

    def get_allowed_origins(self) -> List[str]:
        """Parse FRONTEND_ORIGINS into a list, falling back to local dev defaults."""
        if self.frontend_origins:
            return [o.strip() for o in self.frontend_origins.split(",") if o.strip()]
        return [
            "http://localhost:5173",
            "http://localhost:3000",
            "http://127.0.0.1:5173",
        ]


# ── Module-level singleton ─────────────────────────────────────────────────────

@functools.lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the application settings singleton (cached after first call)."""
    return Settings()
