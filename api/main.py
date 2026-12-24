"""
api/main.py — FastAPI application factory.

Startup sequence:
  1. Load .env (python-dotenv)
  2. Validate typed Settings (pydantic-settings) — fails fast on bad config
  3. Configure structured logging
  4. Connect to PostgreSQL (shared singleton on app.state)
  5. Instantiate ConnectionManager for real-time WebSocket push
  6. Register middleware stack (CORS → RateLimit → RequestLogging)
  7. Register routers (health, ledger, audit, users, claims, websocket)
  8. Expose OpenAPI docs at /docs and /redoc

Shutdown sequence:
  1. Close the database connection gracefully
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from typing import AsyncGenerator, List

import psycopg2
from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

# Load .env before anything else
try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

from ledger.audit import AuditLogger
from ledger.blockchain import BlockchainLedger
from ledger.cache import HashCache
from ledger.config import configure_logging, get_dsn
from ledger.db import Database
from ledger.settings import get_settings
from ledger.verifier import BillVerifier

from api.services.audit_service import AuditReportCache
from api.middleware import RequestLoggingMiddleware, RateLimitMiddleware
from api.ws import ConnectionManager
from api.routers import ledger as ledger_router
from api.routers import audit as audit_router
from api.routers import users as users_router
from api.routers import claims as claims_router
from api.routers import health as health_router
from api.routers import ws as ws_router
from api.routers import provider as provider_router
from api.routers import benchmark as benchmark_router
from api.routers import mrf as mrf_router
from api.routers import policy_comparison as policy_comparison_router

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Lifespan (replaces deprecated on_event)
# ─────────────────────────────────────────────────────────────────────────────


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Manage application-wide resources with proper error handling and cleanup."""

    db = None
    connection_manager = None

    try:
        # ── 1. Load and validate typed settings ──────────────────────────────────
        settings = get_settings()
        configure_logging(settings.ledger_log_level, settings.ledger_log_format)

        logger.info("🚀 MediVerify API starting up …")
        logger.info(
            "Config: log_level=%s log_format=%s rate_limit=%d auth_limit=%d",
            settings.ledger_log_level,
            settings.ledger_log_format,
            settings.rate_limit_per_minute,
            settings.auth_rate_limit_per_minute,
        )

        # ── 2. Connect to database ────────────────────────────────────────────────
        dsn = settings.get_dsn()
        logger.info("Connecting to PostgreSQL @ %s", dsn.split("@")[-1])  # mask creds

        try:
            db = Database(
                dsn, pool_min=settings.db_pool_min, pool_max=settings.db_pool_max
            )
            db.connect()
            logger.info("✅ Database connection pool established")
        except Exception as exc:
            logger.error("Failed to connect to database: %s", exc, exc_info=True)
            raise RuntimeError("Database initialization failed") from exc

        # ── 3. Instantiate core services ──────────────────────────────────────────
        try:
            cache = HashCache(maxsize=4096)
            ledger = BlockchainLedger(db)
            verifier = BillVerifier(db, ledger, cache)
            audit_logger = AuditLogger(db)
            connection_manager = ConnectionManager()
        except Exception as exc:
            logger.error("Failed to instantiate services: %s", exc, exc_info=True)
            if db:
                db.close()
            raise RuntimeError("Service initialization failed") from exc

        # ── 4. Attach everything to app.state ─────────────────────────────────────
        app.state.db = db
        app.state.ledger = ledger
        app.state.verifier = verifier
        app.state.audit_logger = audit_logger
        app.state.audit_report_cache = AuditReportCache()
        app.state.connection_manager = connection_manager
        app.state.settings = settings

        try:
            chain_length = ledger.chain_length()
            logger.info("✅ Connected. Ledger length = %d block(s).", chain_length)
        except Exception as exc:
            logger.error("Failed to query chain length: %s", exc, exc_info=True)
            logger.warning("Proceeding anyway, but chain may be inaccessible")

    except Exception as startup_exc:
        logger.error("Failed to start application: %s", startup_exc, exc_info=True)
        raise

    try:
        yield  # ← application runs here
    finally:
        # ── Graceful shutdown ──────────────────────────────────────────────────────
        logger.info("🛑 MediVerify API shutting down …")

        # Clean up WebSocket connections
        if connection_manager is not None:
            try:
                await connection_manager.disconnect_all()
                logger.info("✅ WebSocket connections closed")
            except Exception as exc:
                logger.error(
                    "Error closing WebSocket connections: %s", exc, exc_info=True
                )

        # Close database connection
        if db is not None:
            try:
                db.close()
                logger.info("✅ Database connection pool closed")
            except Exception as exc:
                logger.error("Error closing database: %s", exc, exc_info=True)


# ─────────────────────────────────────────────────────────────────────────────
# App factory
# ─────────────────────────────────────────────────────────────────────────────


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title="MediVerify Ledger API",
        description=(
            "Append-only blockchain ledger for medical bill verification.\n\n"
            "## Endpoints\n"
            "| Method | Path | Purpose |\n"
            "|--------|------|---------|\n"
            "| GET    | `/health`                         | Liveness probe |\n"
            "| GET    | `/health/db`                      | DB readiness probe |\n"
            "| GET    | `/health/chain`                   | Chain length + tip |\n"
            "| POST   | `/ledger/add`                     | Hash and store a bill |\n"
            "| GET    | `/ledger/verify/{hash}`           | Verify bill authenticity |\n"
            "| GET    | `/ledger/audit`                   | Full chain integrity audit |\n"
            "| GET    | `/audit/report`                   | Deep-scan integrity report |\n"
            "| POST   | `/audit/report/trigger`           | Trigger background scan |\n"
            "| GET    | `/audit/report/cached`            | Last cached audit result |\n"
            "| GET    | `/audit/log`                      | Paginated audit event trail |\n"
            "| WS     | `/ws/claims?token=<jwt>`          | Real-time claim updates |\n"
            "| GET    | `/api/benchmark/drg/{drg}`        | DRG price benchmark across hospitals and payers |\n"
            "| GET    | `/api/benchmark/anomalies`        | Unusual prices with explanations |\n"
            "| POST   | `/api/provider/token`             | **[Provider]** Exchange client credentials for JWT |\n"
            "| POST   | `/api/provider/records`           | **[Provider]** Push a medical record |\n"
            "| GET    | `/api/provider/records/{id}`      | **[Provider]** Retrieve a pushed record |\n"
        ),
        version="1.0.0",
        contact={"name": "MediVerify Team"},
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
    )

    # ── Add security headers middleware ──────────────────────────────────────────
    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        """Add security headers to all responses."""
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        response.headers["Strict-Transport-Security"] = (
            "max-age=31536000; includeSubDomains"
        )
        response.headers["Content-Security-Policy"] = "default-src 'self'"
        return response

    # ── Middleware stack ───────────────────────────────────────────────────────
    # Order matters: outermost middleware runs first on request, last on response.
    # Stack (request order): CORS → RateLimit → RequestLogging → route handler

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.get_allowed_origins(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(
        RateLimitMiddleware,
        requests_per_minute=settings.rate_limit_per_minute,
        auth_requests_per_minute=settings.auth_rate_limit_per_minute,
    )
    app.add_middleware(RequestLoggingMiddleware)

    # ── Routers ───────────────────────────────────────────────────────────────
    # Health endpoints — no /api prefix, no auth, used by infra probes
    app.include_router(health_router.router)

    # Ledger & audit endpoints (legacy prefix from original implementation)
    app.include_router(ledger_router.router)
    app.include_router(audit_router.router)

    # User / claims endpoints (scoped under /api)
    app.include_router(users_router.router, prefix="/api")
    app.include_router(claims_router.router, prefix="/api")

    # Third-Party Provider API (scoped under /api)
    app.include_router(provider_router.router, prefix="/api")

    # DRG price benchmarking (public data, no database)
    app.include_router(benchmark_router.router, prefix="/api")
    app.include_router(mrf_router.router, prefix="/api")
    app.include_router(policy_comparison_router.router, prefix="/api")

    # WebSocket endpoint for real-time push notifications
    app.include_router(ws_router.router)

    # ── Exception handlers ────────────────────────────────────────────────────
    _register_exception_handlers(app)

    return app


# ─────────────────────────────────────────────────────────────────────────────
# Exception handlers
# ─────────────────────────────────────────────────────────────────────────────


def _register_exception_handlers(app: FastAPI) -> None:

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        """Return a clean 422 body instead of FastAPI's verbose default."""
        logger.warning("Validation error on %s: %s", request.url.path, exc.errors())
        first = exc.errors()[0] if exc.errors() else {}
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "error": "Validation error",
                "detail": first.get("msg", "Invalid input"),
                "code": 422,
            },
        )

    @app.exception_handler(psycopg2.DataError)
    async def unstorable_value_handler(
        request: Request, exc: psycopg2.DataError
    ) -> JSONResponse:
        """Text too long for its column, a number out of range, or characters the database cannot hold."""
        logger.warning("Unstorable value on %s: %s", request.url.path, exc)
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "error": "Validation error",
                "detail": "A value is too long, too large, or contains characters that cannot be stored.",
                "code": 422,
            },
        )

    @app.exception_handler(Exception)
    async def generic_error_handler(request: Request, exc: Exception) -> JSONResponse:
        """Catch-all: log the full traceback, return a safe 500."""
        logger.error(
            "Unhandled exception on %s %s: %s",
            request.method,
            request.url.path,
            exc,
            exc_info=True,
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "error": "Internal server error",
                "detail": "An unexpected error occurred. Please try again later.",
                "code": 500,
            },
        )


# ─────────────────────────────────────────────────────────────────────────────
# ASGI entry point
# ─────────────────────────────────────────────────────────────────────────────

app = create_app()
