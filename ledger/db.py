"""
db.py — PostgreSQL persistence layer for the blockchain ledger.

Performance profile (per operation at 10 K records)
─────────────────────────────────────────────────────
  insert_block          :  ~3 ms   (indexed primary key insert)
  fetch_latest_block    :  ~1 ms   (index DESC LIMIT 1)
  fetch_block_by_bill_hash :  ~1 ms   (UNIQUE index hit)
  bill_hash_exists      :  ~0.5 ms (EXISTS on UNIQUE index)
  fetch_all_blocks      :  ~50 ms  (full sequential scan — use streaming for >1K)
  fetch_blocks_streaming:  ~2 ms per batch (server-side cursor, constant memory)

Connection model
─────────────────
  Uses psycopg2.pool.ThreadedConnectionPool (min=1, max=10).
  Each call borrows a connection, executes, then immediately returns it.
  Never holds a connection across requests.
"""
from __future__ import annotations

import logging
import threading
import os
from contextlib import contextmanager
from datetime import date, datetime, timezone
from typing import Generator, Iterator, List, Optional

import psycopg2
import psycopg2.extras
import psycopg2.pool
from psycopg2 import sql

from .models import LedgerRecord

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# DDL
# ---------------------------------------------------------------------------

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS ledger_blocks (
    index          BIGINT PRIMARY KEY,
    timestamp      TIMESTAMPTZ  NOT NULL,
    bill_hash      CHAR(64)     NOT NULL UNIQUE,  -- fast O(1) dedup + verify
    previous_hash  CHAR(64)     NOT NULL,
    current_hash   CHAR(64)     NOT NULL UNIQUE
);

-- Primary scan path: ordered sequential read for integrity checks
CREATE INDEX IF NOT EXISTS idx_ledger_blocks_index
    ON ledger_blocks (index ASC);

-- Fast bill lookup (verify path — most frequent hot query)
CREATE UNIQUE INDEX IF NOT EXISTS idx_ledger_bill_hash
    ON ledger_blocks (bill_hash);

-- Fast chain tip lookup (add_record path)
CREATE INDEX IF NOT EXISTS idx_ledger_latest
    ON ledger_blocks (index DESC);

-- ── Audit log ──────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS audit_log (
    id           BIGSERIAL    PRIMARY KEY,
    action       VARCHAR(32)  NOT NULL,   -- upload | validation | verification
    status       VARCHAR(16)  NOT NULL,   -- success | failure | warning | tampered
    bill_hash    CHAR(64),               -- nullable
    block_index  BIGINT,                 -- nullable
    actor        VARCHAR(256),           -- client IP or user identifier
    detail       TEXT,                   -- free-text description
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_audit_log_action
    ON audit_log (action, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_log_bill_hash
    ON audit_log (bill_hash)
    WHERE bill_hash IS NOT NULL;

-- ── Users ──────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS users (
    user_id        VARCHAR(64)  PRIMARY KEY,
    email          VARCHAR(256) NOT NULL UNIQUE,
    password_hash  VARCHAR(256) NOT NULL,
    user_type      VARCHAR(32)  NOT NULL,  -- patient | hospital | insurer | admin
    full_name      VARCHAR(256) NOT NULL,
    is_verified    BOOLEAN      NOT NULL DEFAULT TRUE,
    is_active      BOOLEAN      NOT NULL DEFAULT TRUE
);

-- ── Claims ─────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS claims (
    claim_id               VARCHAR(64)  PRIMARY KEY,
    claim_number           VARCHAR(64)  NOT NULL UNIQUE,
    patient_id             VARCHAR(64)  NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    hospital_id            VARCHAR(64)  NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    total_amount           NUMERIC      NOT NULL,
    claim_status           VARCHAR(32)  NOT NULL DEFAULT 'pending',  -- pending | approved | rejected | fraud_detected
    fraud_score            NUMERIC      NOT NULL DEFAULT 0.0,
    fraud_risk_level       VARCHAR(32)  NOT NULL DEFAULT 'low',      -- low | medium | high | critical
    ai_verification_result TEXT,
    blockchain_tx_hash     VARCHAR(64),
    blockchain_verified    BOOLEAN      NOT NULL DEFAULT FALSE,
    created_at             TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_claims_patient ON claims(patient_id);
CREATE INDEX IF NOT EXISTS idx_claims_hospital ON claims(hospital_id);
CREATE INDEX IF NOT EXISTS idx_claims_status ON claims(claim_status);

-- ── Bill Items ─────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS bill_items (
    id               BIGSERIAL    PRIMARY KEY,
    claim_id         VARCHAR(64)  NOT NULL REFERENCES claims(claim_id) ON DELETE CASCADE,
    bill_category    VARCHAR(128) NOT NULL,
    bill_item_name   VARCHAR(256) NOT NULL,
    quantity         INTEGER      NOT NULL DEFAULT 1,
    unit_price       NUMERIC      NOT NULL,
    total_price      NUMERIC      NOT NULL,
    price_deviation  NUMERIC      NOT NULL DEFAULT 0.0,
    is_validated     BOOLEAN      NOT NULL DEFAULT TRUE,
    xai_reason       TEXT,
    patient_evidence TEXT,
    is_overturned    BOOLEAN      NOT NULL DEFAULT FALSE
);

-- ── Standard Pricing Reference ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS standard_pricing (
    id               SERIAL       PRIMARY KEY,
    bill_category    VARCHAR(128) NOT NULL,
    bill_item_name   VARCHAR(256) NOT NULL UNIQUE,
    standard_price   NUMERIC      NOT NULL
);

-- ── Hospital MRF ingestion ─────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS mrf_files (
    id                  VARCHAR(64) PRIMARY KEY,
    file_name           VARCHAR(512) NOT NULL,
    file_type           VARCHAR(16) NOT NULL,
    hospital_name       VARCHAR(512),
    schema_version      VARCHAR(64),
    source_type         VARCHAR(32) NOT NULL,
    source_url          TEXT,
    file_hash           CHAR(64) NOT NULL UNIQUE,
    file_size           BIGINT NOT NULL,
    raw_payload         BYTEA,
    record_count        INTEGER NOT NULL DEFAULT 0,
    processing_status   VARCHAR(32) NOT NULL DEFAULT 'DETECTED',
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS mrf_ingestion_jobs (
    id                  VARCHAR(64) PRIMARY KEY,
    mrf_file_id         VARCHAR(64) NOT NULL REFERENCES mrf_files(id) ON DELETE CASCADE,
    status              VARCHAR(32) NOT NULL,
    progress            INTEGER NOT NULL DEFAULT 0,
    records_processed   INTEGER NOT NULL DEFAULT 0,
    records_normalized  INTEGER NOT NULL DEFAULT 0,
    errors              INTEGER NOT NULL DEFAULT 0,
    warnings            INTEGER NOT NULL DEFAULT 0,
    message             TEXT,
    started_at          TIMESTAMPTZ NOT NULL,
    completed_at        TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS mrf_hospital_prices (
    id                      VARCHAR(64) PRIMARY KEY,
    mrf_file_id             VARCHAR(64) NOT NULL REFERENCES mrf_files(id) ON DELETE CASCADE,
    hospital_name           VARCHAR(512),
    payer_name              VARCHAR(512),
    plan_name               VARCHAR(512),
    billing_code            VARCHAR(128),
    billing_code_type       VARCHAR(128),
    drg_code                VARCHAR(128),
    service_description     TEXT,
    setting                 VARCHAR(32) NOT NULL,
    price_type              VARCHAR(64) NOT NULL,
    price_representation    VARCHAR(32) NOT NULL,
    price_amount            NUMERIC,
    price_percentage        NUMERIC,
    price_algorithm         TEXT,
    currency                VARCHAR(16),
    validation_status       VARCHAR(32) NOT NULL,
    quality_score           INTEGER NOT NULL,
    is_benchmark_eligible   BOOLEAN NOT NULL,
    errors                  JSONB NOT NULL DEFAULT '[]'::jsonb,
    warnings                JSONB NOT NULL DEFAULT '[]'::jsonb,
    source_record_index     INTEGER NOT NULL,
    original_record         JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_mrf_prices_drg ON mrf_hospital_prices(drg_code);
CREATE INDEX IF NOT EXISTS idx_mrf_prices_hospital ON mrf_hospital_prices(hospital_name);
CREATE INDEX IF NOT EXISTS idx_mrf_prices_payer ON mrf_hospital_prices(payer_name);

CREATE TABLE IF NOT EXISTS mrf_quality_reports (
    mrf_file_id             VARCHAR(64) PRIMARY KEY REFERENCES mrf_files(id) ON DELETE CASCADE,
    total_records           INTEGER NOT NULL,
    valid_records           INTEGER NOT NULL,
    warning_records         INTEGER NOT NULL,
    rejected_records        INTEGER NOT NULL,
    overall_quality         INTEGER NOT NULL,
    structural_quality      INTEGER NOT NULL,
    financial_quality       INTEGER NOT NULL,
    code_quality            INTEGER NOT NULL,
    payer_quality           INTEGER NOT NULL,
    errors                  JSONB NOT NULL DEFAULT '[]'::jsonb,
    warnings                JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Additional comparison indexes on mrf_hospital_prices (PK schema unchanged)
CREATE INDEX IF NOT EXISTS idx_mrf_prices_billing_code
    ON mrf_hospital_prices(billing_code);
CREATE INDEX IF NOT EXISTS idx_mrf_prices_code_setting
    ON mrf_hospital_prices(billing_code, setting);
CREATE INDEX IF NOT EXISTS idx_mrf_prices_benchmark
    ON mrf_hospital_prices(is_benchmark_eligible, validation_status);

-- ── Cross-Payer Policies & Coverage Rules ──────────────────────────────────
CREATE TABLE IF NOT EXISTS payer_policies (
    policy_id               VARCHAR(64)  PRIMARY KEY,
    payer_name              VARCHAR(512) NOT NULL,
    plan_name               VARCHAR(512) NOT NULL,
    plan_type               VARCHAR(64),
    insurer_user_id         VARCHAR(64)  REFERENCES users(user_id) ON DELETE SET NULL,
    effective_date          DATE,
    expiry_date             DATE,
    annual_deductible       NUMERIC,
    oop_max                 NUMERIC,
    default_coinsurance_pct NUMERIC,
    default_copay           NUMERIC,
    requires_pre_auth       BOOLEAN,
    is_default_for_payer    BOOLEAN      NOT NULL DEFAULT FALSE,
    is_active               BOOLEAN      NOT NULL DEFAULT TRUE,
    notes                   TEXT,
    created_at              TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    UNIQUE (payer_name, plan_name)
);

CREATE INDEX IF NOT EXISTS idx_payer_policies_payer
    ON payer_policies(payer_name);
CREATE INDEX IF NOT EXISTS idx_payer_policies_plan_type
    ON payer_policies(plan_type);
CREATE INDEX IF NOT EXISTS idx_payer_policies_active
    ON payer_policies(is_active);
CREATE INDEX IF NOT EXISTS idx_payer_policies_insurer
    ON payer_policies(insurer_user_id);

CREATE TABLE IF NOT EXISTS policy_coverage_rules (
    id                      BIGSERIAL    PRIMARY KEY,
    policy_id               VARCHAR(64)  NOT NULL REFERENCES payer_policies(policy_id) ON DELETE CASCADE,
    billing_code            VARCHAR(128) NOT NULL,
    billing_code_type       VARCHAR(128),
    service_description     TEXT,
    setting                 VARCHAR(32)  NOT NULL DEFAULT 'BOTH',
    is_covered              BOOLEAN,
    requires_pre_auth       BOOLEAN,
    copay_amount            NUMERIC,
    coinsurance_pct         NUMERIC,
    coverage_limit          NUMERIC,
    exclusion_reason        TEXT,
    UNIQUE (policy_id, billing_code, setting)
);

CREATE INDEX IF NOT EXISTS idx_policy_rules_policy
    ON policy_coverage_rules(policy_id);
CREATE INDEX IF NOT EXISTS idx_policy_rules_code
    ON policy_coverage_rules(billing_code);
"""

_INSERT_SQL = """
INSERT INTO ledger_blocks
    (index, timestamp, bill_hash, previous_hash, current_hash)
VALUES
    (%(index)s, %(timestamp)s, %(bill_hash)s, %(previous_hash)s, %(current_hash)s)
ON CONFLICT (index) DO NOTHING
RETURNING index;
"""

_SELECT_ALL_SQL = """
SELECT index, timestamp, bill_hash, previous_hash, current_hash
FROM ledger_blocks
ORDER BY index ASC;
"""

_SELECT_LATEST_SQL = """
SELECT index, timestamp, bill_hash, previous_hash, current_hash
FROM ledger_blocks
ORDER BY index DESC
LIMIT 1;
"""

_SELECT_BY_INDEX_SQL = """
SELECT index, timestamp, bill_hash, previous_hash, current_hash
FROM ledger_blocks
WHERE index = %(index)s;
"""

_SELECT_SINCE_INDEX_SQL = """
SELECT index, timestamp, bill_hash, previous_hash, current_hash
FROM ledger_blocks
WHERE index > %(index)s
ORDER BY index ASC;
"""

_EXISTS_BY_BILL_HASH_SQL = """
SELECT 1
FROM ledger_blocks
WHERE bill_hash = %(bill_hash)s
LIMIT 1;
"""

_SELECT_BY_BILL_HASH_SQL = """
SELECT index, timestamp, bill_hash, previous_hash, current_hash
FROM ledger_blocks
WHERE bill_hash = %(bill_hash)s
LIMIT 1;
"""


# ---------------------------------------------------------------------------
# Connection pool
# ---------------------------------------------------------------------------

_POOL_MIN = 1
_POOL_MAX = 10
_POOL_WAIT_SECONDS = 30


class Database:
    """PostgreSQL access layer backed by a **ThreadedConnectionPool**."""

    def __init__(self, dsn: str, pool_min: int = _POOL_MIN, pool_max: int = _POOL_MAX) -> None:
        self._dsn      = dsn
        self._pool_min = pool_min
        self._pool_max = pool_max
        self._pool: Optional[psycopg2.pool.ThreadedConnectionPool] = None
        # psycopg2's pool raises when it is empty; this makes extra requests wait their turn.
        self._slots = threading.BoundedSemaphore(pool_max)

    # ------------------------------------------------------------------
    # Connection lifecycle
    # ------------------------------------------------------------------

    def connect(self) -> None:
        """Establish database connection pool and initialize schema."""
        logger.info(
            "Opening PostgreSQL pool (min=%d, max=%d) …",
            self._pool_min, self._pool_max,
        )
        try:
            self._pool = psycopg2.pool.ThreadedConnectionPool(
                self._pool_min,
                self._pool_max,
                self._dsn,
            )
        except psycopg2.OperationalError as exc:
            logger.error("Failed to connect to PostgreSQL: %s", exc, exc_info=True)
            raise RuntimeError(
                f"Database connection failed: {exc}. "
                "Please check LEDGER_DATABASE_URL and database availability."
            ) from exc
        except Exception as exc:
            logger.error("Unexpected error during database connection: %s", exc, exc_info=True)
            raise RuntimeError(f"Database initialization failed: {exc}") from exc

        try:
            self._init_schema()
            self._seed_data()
            logger.info("✅ Database pool established and schema verified.")
        except Exception as exc:
            logger.error("Failed to initialize schema: %s", exc, exc_info=True)
            if self._pool:
                self._pool.closeall()
                self._pool = None
            raise RuntimeError(f"Schema initialization failed: {exc}") from exc

    def close(self) -> None:
        """Close all database connections gracefully."""
        if self._pool and not self._pool.closed:
            try:
                self._pool.closeall()
                logger.info("✅ PostgreSQL connection pool closed.")
            except Exception as exc:
                logger.error("Error closing connection pool: %s", exc, exc_info=True)
        self._pool = None

    def __enter__(self) -> "Database":
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    @contextmanager
    def _slot(self) -> Generator:
        if not self._slots.acquire(timeout=_POOL_WAIT_SECONDS):
            raise RuntimeError("Timed out waiting for a free database connection.")
        try:
            yield
        finally:
            self._slots.release()

    @contextmanager
    def _cursor(self) -> Generator:
        if self._pool is None or self._pool.closed:
            raise RuntimeError("Database pool is not open. Call connect() first.")
        with self._slot(), self._pooled_cursor() as cur:
            yield cur

    @contextmanager
    def _pooled_cursor(self) -> Generator:
        conn = self._pool.getconn()
        try:
            conn.autocommit = False
            cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            try:
                yield cur
                conn.commit()
            except ValueError as exc:
                # psycopg2 raises ValueError for text PostgreSQL cannot hold (NUL, half a surrogate pair)
                conn.rollback()
                raise psycopg2.DataError(str(exc)) from exc
            except Exception:
                conn.rollback()
                raise
            finally:
                cur.close()
        finally:
            self._pool.putconn(conn)

    # ------------------------------------------------------------------
    # Schema
    # ------------------------------------------------------------------

    def _init_schema(self) -> None:
        """Initialize database schema if not already present."""
        try:
            from .policy_db import init_policy_schema

            with self._cursor() as cur:
                cur.execute(_CREATE_TABLE_SQL)
                cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;")
                cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email_lower ON users (LOWER(email));")
                init_policy_schema(cur)
            logger.debug("✅ Database schema initialized successfully")
        except Exception as exc:
            logger.error("Failed to initialize schema: %s", exc, exc_info=True)
            raise RuntimeError(f"Schema initialization failed: {exc}") from exc

    def _seed_data(self) -> None:
        """Seed default standard pricing and static users (admin, hospital, insurer) if empty."""
        seed_pricing = [
            ("Diagnostics", "MRI Scan", 1200.0),
            ("Diagnostics", "X-Ray", 150.0),
            ("Diagnostics", "CT Scan", 800.0),
            ("Diagnostics", "Ultrasound", 250.0),
            ("Diagnostics", "Blood Panel", 100.0),
            ("Consultation", "General Physician Visit", 150.0),
            ("Consultation", "Specialist Consultation", 300.0),
            ("Consultation", "Emergency Room Visit", 500.0),
            ("Procedure", "Knee Surgery", 8000.0),
            ("Procedure", "Appendectomy", 5000.0),
            ("Procedure", "Cataract Surgery", 3000.0),
            ("Procedure", "Dental Filling", 200.0),
            ("Pharmacy", "Antibiotics Course", 50.0),
            ("Pharmacy", "Pain Relievers", 30.0),
            ("Pharmacy", "Insulin Supply", 200.0),
        ]

        with self._cursor() as cur:
            # Check standard pricing
            cur.execute("SELECT COUNT(*) FROM standard_pricing;")
            if cur.fetchone()["count"] == 0:
                logger.info("Seeding standard pricing list...")
                insert_pricing_sql = """
                INSERT INTO standard_pricing (bill_category, bill_item_name, standard_price)
                VALUES (%s, %s, %s);
                """
                cur.executemany(insert_pricing_sql, seed_pricing)

            # Check users
            cur.execute("SELECT COUNT(*) FROM users;")
            if cur.fetchone()["count"] == 0:
                logger.info("Seeding default role users (hashed password: 'password')...")
                # Using dummy hash for testing convenience
                import hashlib
                pw_hash = hashlib.sha256(b"password").hexdigest()
                dummy_hash = f"sha256:{pw_hash}"  # simple format, we will verify this format
                users = [
                    ("ADMIN-01", "admin@healthclaim.com", dummy_hash, "admin", "System Admin", True),
                    ("INSURER-01", "insurer@healthclaim.com", dummy_hash, "insurer", "Shield Insurance Ltd", True),
                    ("HOSPITAL-01", "hospital@healthclaim.com", dummy_hash, "hospital", "General City Hospital", True),
                    ("HOSPITAL-02", "stjude@healthclaim.com", dummy_hash, "hospital", "St. Jude Medical Clinic", False),
                    ("PATIENT-01", "patient@healthclaim.com", dummy_hash, "patient", "John Doe", True),
                ]
                insert_user_sql = """
                INSERT INTO users (user_id, email, password_hash, user_type, full_name, is_verified)
                VALUES (%s, %s, %s, %s, %s, %s);
                """
                cur.executemany(insert_user_sql, users)

        # Policies remain empty by default; opt-in via SEED_DEMO_POLICIES=true
        if os.environ.get("SEED_DEMO_POLICIES", "").strip().lower() in ("1", "true", "yes"):
            self.seed_demo_policies()

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    def insert_block(self, record: LedgerRecord) -> bool:
        params = {
            "index":         record.index,
            "timestamp":     record.timestamp,
            "bill_hash":     record.bill_hash,
            "previous_hash": record.previous_hash,
            "current_hash":  record.current_hash,
        }
        with self._cursor() as cur:
            cur.execute(_INSERT_SQL, params)
            row = cur.fetchone()
            inserted = row is not None
        if inserted:
            logger.debug("Inserted block index=%d", record.index)
        else:
            logger.warning("Block index=%d already exists — skipped.", record.index)
        return inserted

    def fetch_all_blocks(self) -> List[LedgerRecord]:
        with self._cursor() as cur:
            cur.execute(_SELECT_ALL_SQL)
            rows = cur.fetchall()
        return [_row_to_record(r) for r in rows]

    def fetch_latest_block(self) -> Optional[LedgerRecord]:
        with self._cursor() as cur:
            cur.execute(_SELECT_LATEST_SQL)
            row = cur.fetchone()
        return _row_to_record(row) if row else None

    def fetch_block_by_index(self, index: int) -> Optional[LedgerRecord]:
        with self._cursor() as cur:
            cur.execute(_SELECT_BY_INDEX_SQL, {"index": index})
            row = cur.fetchone()
        return _row_to_record(row) if row else None

    def fetch_blocks_since(self, index: int) -> List[LedgerRecord]:
        with self._cursor() as cur:
            cur.execute(_SELECT_SINCE_INDEX_SQL, {"index": index})
            rows = cur.fetchall()
        return [_row_to_record(r) for r in rows]

    def bill_hash_exists(self, bill_hash: str) -> bool:
        with self._cursor() as cur:
            cur.execute(_EXISTS_BY_BILL_HASH_SQL, {"bill_hash": bill_hash})
            row = cur.fetchone()
        exists = row is not None
        logger.debug("bill_hash_exists(%s…) → %s", bill_hash[:16], exists)
        return exists

    def fetch_block_by_bill_hash(self, bill_hash: str) -> Optional[LedgerRecord]:
        with self._cursor() as cur:
            cur.execute(_SELECT_BY_BILL_HASH_SQL, {"bill_hash": bill_hash})
            row = cur.fetchone()
        if row:
            logger.debug("fetch_block_by_bill_hash(%s…) -> index=%d", bill_hash[:16], row["index"])
        else:
            logger.debug("fetch_block_by_bill_hash(%s…) -> None", bill_hash[:16])
        return _row_to_record(row) if row else None

    def chain_length(self) -> int:
        sql_count = "SELECT COUNT(*) AS n FROM ledger_blocks;"
        with self._cursor() as cur:
            cur.execute(sql_count)
            row = cur.fetchone()
        return int(row["n"]) if row else 0

    def fetch_blocks_streaming(
        self,
        batch_size: int = 500,
    ) -> Iterator[List[LedgerRecord]]:
        if self._pool is None or self._pool.closed:
            raise RuntimeError("Database pool is not open.")
        with self._slot():
            yield from self._stream_blocks(batch_size)

    def _stream_blocks(self, batch_size: int) -> Iterator[List[LedgerRecord]]:
        conn = self._pool.getconn()
        try:
            conn.autocommit = False
            with conn.cursor(
                name="ledger_stream",
                cursor_factory=psycopg2.extras.RealDictCursor,
            ) as cur:
                cur.itersize = batch_size
                cur.execute(_SELECT_ALL_SQL)
                while True:
                    rows = cur.fetchmany(batch_size)
                    if not rows:
                        break
                    yield [_row_to_record(r) for r in rows]
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            self._pool.putconn(conn)

    def bulk_insert_blocks(self, records: List[LedgerRecord]) -> int:
        if not records:
            return 0
        rows = [
            (r.index, r.timestamp, r.bill_hash, r.previous_hash, r.current_hash)
            for r in records
        ]
        sql_bulk = """
        INSERT INTO ledger_blocks
            (index, timestamp, bill_hash, previous_hash, current_hash)
        VALUES %s
        ON CONFLICT (index) DO NOTHING
        RETURNING index;
        """
        with self._cursor() as cur:
            psycopg2.extras.execute_values(cur, sql_bulk, rows, page_size=500)
            inserted = cur.fetchall()
        n = len(inserted)
        logger.info("bulk_insert_blocks: %d/%d inserted", n, len(records))
        return n

    # ── Audit log methods ──────────────────────────────────────────────────

    def insert_audit_event(
        self,
        action:      str,
        status:      str,
        bill_hash:   Optional[str] = None,
        block_index: Optional[int] = None,
        actor:       Optional[str] = None,
        detail:      Optional[str] = None,
    ) -> None:
        sql = """
        INSERT INTO audit_log (action, status, bill_hash, block_index, actor, detail)
        VALUES (%(action)s, %(status)s, %(bill_hash)s, %(block_index)s,
                %(actor)s, %(detail)s);
        """
        with self._cursor() as cur:
            cur.execute(sql, {
                "action":      action,
                "status":      status,
                "bill_hash":   bill_hash,
                "block_index": block_index,
                "actor":       actor,
                "detail":      detail,
            })
        logger.debug("audit_log: %s / %s", action, status)

    def fetch_audit_events(
        self,
        action:   Optional[str] = None,
        limit:    int           = 100,
        offset:   int           = 0,
    ) -> list:
        if action:
            sql = """
            SELECT id, action, status, bill_hash, block_index, actor, detail, created_at
            FROM audit_log
            WHERE action = %(action)s
            ORDER BY created_at DESC
            LIMIT %(limit)s OFFSET %(offset)s;
            """
            params = {"action": action, "limit": limit, "offset": offset}
        else:
            sql = """
            SELECT id, action, status, bill_hash, block_index, actor, detail, created_at
            FROM audit_log
            ORDER BY created_at DESC
            LIMIT %(limit)s OFFSET %(offset)s;
            """
            params = {"limit": limit, "offset": offset}

        with self._cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()
        return [dict(r) for r in rows]

    def count_audit_events(self, action: Optional[str] = None) -> int:
        sql = "SELECT COUNT(*) AS n FROM audit_log WHERE %(action)s::text IS NULL OR action = %(action)s;"
        with self._cursor() as cur:
            cur.execute(sql, {"action": action})
            row = cur.fetchone()
        return int(row["n"]) if row else 0

    # ── User CRUD ──────────────────────────────────────────────────────────

    def insert_user(self, user: dict) -> bool:
        sql = """
        INSERT INTO users (user_id, email, password_hash, user_type, full_name, is_verified)
        VALUES (%(user_id)s, %(email)s, %(password_hash)s, %(user_type)s, %(full_name)s, %(is_verified)s)
        ON CONFLICT (email) DO NOTHING
        RETURNING user_id;
        """
        with self._cursor() as cur:
            cur.execute(sql, user)
            row = cur.fetchone()
            return row is not None

    def fetch_user_by_email(self, email: str) -> Optional[dict]:
        sql = "SELECT * FROM users WHERE LOWER(email) = LOWER(%s) LIMIT 1;"
        with self._cursor() as cur:
            cur.execute(sql, (email.strip(),))
            row = cur.fetchone()
            return dict(row) if row else None

    def fetch_user_by_id(self, user_id: str) -> Optional[dict]:
        sql = "SELECT * FROM users WHERE user_id = %s;"
        with self._cursor() as cur:
            cur.execute(sql, (user_id,))
            row = cur.fetchone()
            return dict(row) if row else None

    def fetch_all_users(self) -> List[dict]:
        sql = "SELECT user_id, email, user_type, full_name, is_verified, COALESCE(is_active, TRUE) AS is_active FROM users ORDER BY user_id ASC;"
        with self._cursor() as cur:
            cur.execute(sql)
            return [dict(r) for r in cur.fetchall()]

    def update_user_verification(self, user_id: str, is_verified: bool) -> bool:
        sql = "UPDATE users SET is_verified = %s WHERE user_id = %s RETURNING user_id;"
        with self._cursor() as cur:
            cur.execute(sql, (is_verified, user_id))
            return cur.fetchone() is not None

    def update_user_role(self, user_id: str, user_type: str) -> bool:
        sql = "UPDATE users SET user_type = %s WHERE user_id = %s RETURNING user_id;"
        with self._cursor() as cur:
            cur.execute(sql, (user_type, user_id))
            return cur.fetchone() is not None

    # ── Claims CRUD ─────────────────────────────────────────────────────────

    def insert_claim(self, claim: dict, items: List[dict]) -> bool:
        claim_sql = """
        INSERT INTO claims (claim_id, claim_number, patient_id, hospital_id, total_amount, claim_status, fraud_score, fraud_risk_level, ai_verification_result, blockchain_tx_hash, blockchain_verified)
        VALUES (%(claim_id)s, %(claim_number)s, %(patient_id)s, %(hospital_id)s, %(total_amount)s, %(claim_status)s, %(fraud_score)s, %(fraud_risk_level)s, %(ai_verification_result)s, %(blockchain_tx_hash)s, %(blockchain_verified)s);
        """
        item_sql = """
        INSERT INTO bill_items (claim_id, bill_category, bill_item_name, quantity, unit_price, total_price, price_deviation, is_validated, xai_reason, patient_evidence, is_overturned)
        VALUES (%(claim_id)s, %(bill_category)s, %(bill_item_name)s, %(quantity)s, %(unit_price)s, %(total_price)s, %(price_deviation)s, %(is_validated)s, %(xai_reason)s, %(patient_evidence)s, %(is_overturned)s);
        """
        try:
            with self._cursor() as cur:
                cur.execute(claim_sql, claim)
                for item in items:
                    item["claim_id"] = claim["claim_id"]
                    cur.execute(item_sql, item)
            return True
        except Exception as e:
            logger.error("Failed to insert claim: %s", e)
            raise

    def fetch_claim_by_id(self, claim_id: str) -> Optional[dict]:
        claim_sql = """
        SELECT c.*, p.full_name as patient_name, h.full_name as hospital_name
        FROM claims c
        JOIN users p ON c.patient_id = p.user_id
        JOIN users h ON c.hospital_id = h.user_id
        WHERE c.claim_id = %s;
        """
        items_sql = "SELECT * FROM bill_items WHERE claim_id = %s;"
        with self._cursor() as cur:
            cur.execute(claim_sql, (claim_id,))
            claim_row = cur.fetchone()
            if not claim_row:
                return None
            claim = dict(claim_row)

            # Map numeric values
            claim["total_amount"] = float(claim["total_amount"])
            claim["fraud_score"] = float(claim["fraud_score"])
            # Convert datetime to ISO string for JSON serialization
            if hasattr(claim.get("created_at"), "isoformat"):
                claim["created_at"] = claim["created_at"].isoformat()


            cur.execute(items_sql, (claim_id,))
            items = []
            for item_row in cur.fetchall():
                item = dict(item_row)
                item["unit_price"] = float(item["unit_price"])
                item["total_price"] = float(item["total_price"])
                item["price_deviation"] = float(item["price_deviation"])
                items.append(item)
            claim["items"] = items
            return claim

    def fetch_claims_by_user(self, user_id: str, user_type: str) -> List[dict]:
        """Return claims with both patient_name and hospital_name always populated.

        BUG-006 fix: previous per-type queries omitted one of the name joins,
        causing Pydantic validation errors on the claims-list endpoint.
        BUG-014 fix: use parameterized query for all user types; pass empty
        tuple instead of None for admin/insurer so the cursor stays clean.
        """
        if user_type == "patient":
            sql = """
            SELECT c.*,
                   p.full_name AS patient_name,
                   h.full_name AS hospital_name
            FROM claims c
            JOIN users p ON c.patient_id  = p.user_id
            JOIN users h ON c.hospital_id = h.user_id
            WHERE c.patient_id = %s
            ORDER BY c.created_at DESC;
            """
            params = (user_id,)
        elif user_type == "hospital":
            sql = """
            SELECT c.*,
                   p.full_name AS patient_name,
                   h.full_name AS hospital_name
            FROM claims c
            JOIN users p ON c.patient_id  = p.user_id
            JOIN users h ON c.hospital_id = h.user_id
            WHERE c.hospital_id = %s
            ORDER BY c.created_at DESC;
            """
            params = (user_id,)
        else:
            # insurer / admin — return all claims
            sql = """
            SELECT c.*,
                   p.full_name AS patient_name,
                   h.full_name AS hospital_name
            FROM claims c
            JOIN users p ON c.patient_id  = p.user_id
            JOIN users h ON c.hospital_id = h.user_id
            ORDER BY c.created_at DESC;
            """
            params = ()  # BUG-014 fix: empty tuple instead of None

        with self._cursor() as cur:
            cur.execute(sql, params)
            claims = []
            for r in cur.fetchall():
                d = dict(r)
                d["total_amount"] = float(d["total_amount"])
                d["fraud_score"]  = float(d["fraud_score"])
                if hasattr(d.get("created_at"), "isoformat"):
                    d["created_at"] = d["created_at"].isoformat()
                claims.append(d)
            return claims


    def fetch_all_claims(self) -> List[dict]:
        sql = """
        SELECT c.*, p.full_name as patient_name, h.full_name as hospital_name
        FROM claims c
        JOIN users p ON c.patient_id = p.user_id
        JOIN users h ON c.hospital_id = h.user_id
        ORDER BY c.created_at DESC;
        """
        with self._cursor() as cur:
            cur.execute(sql)
            claims = []
            for r in cur.fetchall():
                d = dict(r)
                d["total_amount"] = float(d["total_amount"])
                d["fraud_score"] = float(d["fraud_score"])
                if hasattr(d.get("created_at"), "isoformat"):
                    d["created_at"] = d["created_at"].isoformat()
                claims.append(d)
            return claims




    def update_claim_status(
        self,
        claim_id: str,
        status: str,
        blockchain_tx_hash: Optional[str] = None,
        blockchain_verified: Optional[bool] = None,
    ) -> bool:
        sql = """
        UPDATE claims
        SET claim_status = %(status)s,
            blockchain_tx_hash = COALESCE(%(blockchain_tx_hash)s, blockchain_tx_hash),
            blockchain_verified = COALESCE(%(blockchain_verified)s, blockchain_verified)
        WHERE claim_id = %(claim_id)s
        RETURNING claim_id;
        """
        params = {
            "claim_id": claim_id,
            "status": status,
            "blockchain_tx_hash": blockchain_tx_hash,
            "blockchain_verified": blockchain_verified,
        }
        with self._cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone() is not None

    def submit_evidence(self, claim_id: str, item_id: int, evidence: str) -> bool:
        update_item_sql = """
        UPDATE bill_items
        SET patient_evidence = %s, is_overturned = TRUE
        WHERE id = %s AND claim_id = %s
        RETURNING is_validated;
        """
        # Same scoring as ClaimsService.submit_claim: +0.25 per open price flag, +0.30 when the
        # bill does not add up (beyond $1 or 1%). Evidence on an item cannot clear the latter.
        recalc_sql = """
        WITH item_stats AS (
            SELECT COUNT(*) FILTER (WHERE NOT is_validated AND NOT is_overturned) AS flagged_count,
                   COALESCE(BOOL_OR(ABS(total_price - quantity * unit_price)
                                    > GREATEST(1, 0.01 * quantity * unit_price)), FALSE) AS bad_line,
                   COALESCE(SUM(total_price), 0) AS items_total
            FROM bill_items
            WHERE claim_id = %s
        ), scored AS (
            SELECT c.claim_id, s.flagged_count, m.mismatch,
                   LEAST(ROUND(0.05 + s.flagged_count * 0.25 + CASE WHEN m.mismatch THEN 0.30 ELSE 0 END, 2), 1.00) AS score
            FROM claims c
            CROSS JOIN item_stats s
            CROSS JOIN LATERAL (
                SELECT s.bad_line OR ABS(c.total_amount - s.items_total) > GREATEST(1, 0.01 * s.items_total) AS mismatch
            ) m
            WHERE c.claim_id = %s
        )
        UPDATE claims
        SET fraud_score = scored.score,
            fraud_risk_level = CASE
                WHEN scored.score < 0.35 THEN 'low'
                WHEN scored.score < 0.70 THEN 'medium'
                WHEN scored.score < 0.90 THEN 'high'
                ELSE 'critical'
            END,
            ai_verification_result =
                CASE WHEN scored.mismatch THEN 'Billing mismatch: the claim total and its items do not add up. ' ELSE '' END ||
                CASE
                    WHEN scored.flagged_count > 0 THEN 'Flagged alert. ' || scored.flagged_count || ' item(s) exceed standard pricing limits by >30%%. Recommended for audit.'
                    WHEN scored.mismatch THEN 'Recommended for standard review.'
                    ELSE 'Claim validated. All pricing deviations are within acceptable ranges or overturned with evidence.'
                END
        FROM scored
        WHERE claims.claim_id = scored.claim_id
        RETURNING claims.claim_id;
        """
        with self._cursor() as cur:
            cur.execute(update_item_sql, (evidence, item_id, claim_id))
            if cur.fetchone() is None:
                return False
            cur.execute(recalc_sql, (claim_id, claim_id))
            return cur.fetchone() is not None

    # ── Standard Pricing CRUD ────────────────────────────────────────────────

    def fetch_standard_pricing(self) -> List[dict]:
        sql = "SELECT id, bill_category, bill_item_name, standard_price FROM standard_pricing ORDER BY bill_category, bill_item_name ASC;"
        with self._cursor() as cur:
            cur.execute(sql)
            pricing = []
            for r in cur.fetchall():
                d = dict(r)
                d["standard_price"] = float(d["standard_price"])
                pricing.append(d)
            return pricing

    def update_standard_price(self, id: int, price: float) -> bool:
        sql = "UPDATE standard_pricing SET standard_price = %s WHERE id = %s RETURNING id;"
        with self._cursor() as cur:
            cur.execute(sql, (price, id))
            return cur.fetchone() is not None

    # ── Hospital MRF ingestion CRUD ──────────────────────────────────────────

    def insert_mrf_file(self, record: dict) -> None:
        sql = """
        INSERT INTO mrf_files
            (id, file_name, file_type, hospital_name, schema_version, source_type,
             source_url, file_hash, file_size, raw_payload, record_count, processing_status)
        VALUES
            (%(id)s, %(file_name)s, %(file_type)s, %(hospital_name)s, %(schema_version)s,
             %(source_type)s, %(source_url)s, %(file_hash)s, %(file_size)s, %(raw_payload)s,
             %(record_count)s, %(processing_status)s);
        """
        params = dict(record)
        params["raw_payload"] = record.get("raw_payload")
        with self._cursor() as cur:
            cur.execute(sql, params)

    def find_mrf_file_by_hash(self, file_hash: str) -> Optional[dict]:
        with self._cursor() as cur:
            cur.execute("SELECT * FROM mrf_files WHERE file_hash = %s LIMIT 1;", (file_hash,))
            row = cur.fetchone()
            return self._mrf_file_dict(row) if row else None

    def find_mrf_file(self, file_id: str) -> Optional[dict]:
        with self._cursor() as cur:
            cur.execute("SELECT * FROM mrf_files WHERE id = %s LIMIT 1;", (file_id,))
            row = cur.fetchone()
            return self._mrf_file_dict(row) if row else None

    def update_mrf_file(self, record: dict) -> None:
        sql = """
        UPDATE mrf_files
        SET hospital_name = %(hospital_name)s, schema_version = %(schema_version)s,
            record_count = %(record_count)s, processing_status = %(processing_status)s
        WHERE id = %(id)s;
        """
        with self._cursor() as cur:
            cur.execute(sql, record)

    def list_mrf_files(self) -> List[dict]:
        with self._cursor() as cur:
            cur.execute("SELECT * FROM mrf_files ORDER BY created_at DESC;")
            return [self._mrf_file_dict(row) for row in cur.fetchall()]

    def get_mrf_file_content(self, file_id: str) -> Optional[bytes]:
        with self._cursor() as cur:
            cur.execute("SELECT raw_payload FROM mrf_files WHERE id = %s;", (file_id,))
            row = cur.fetchone()
            if not row or row["raw_payload"] is None:
                return None
            value = row["raw_payload"]
            return bytes(value) if not isinstance(value, bytes) else value

    def insert_mrf_job(self, job: dict) -> None:
        sql = """
        INSERT INTO mrf_ingestion_jobs
            (id, mrf_file_id, status, progress, records_processed, records_normalized,
             errors, warnings, message, started_at, completed_at)
        VALUES
            (%(id)s, %(mrf_file_id)s, %(status)s, %(progress)s, %(records_processed)s,
             %(records_normalized)s, %(errors)s, %(warnings)s, %(message)s,
             %(started_at)s, %(completed_at)s);
        """
        with self._cursor() as cur:
            cur.execute(sql, job)

    def find_mrf_job(self, job_id: str) -> Optional[dict]:
        with self._cursor() as cur:
            cur.execute("SELECT * FROM mrf_ingestion_jobs WHERE id = %s LIMIT 1;", (job_id,))
            row = cur.fetchone()
            return self._mrf_job_dict(row) if row else None

    def find_mrf_job_for_file(self, file_id: str) -> Optional[dict]:
        with self._cursor() as cur:
            cur.execute(
                "SELECT * FROM mrf_ingestion_jobs WHERE mrf_file_id = %s ORDER BY started_at DESC LIMIT 1;",
                (file_id,),
            )
            row = cur.fetchone()
            return self._mrf_job_dict(row) if row else None

    def update_mrf_job(self, job: dict) -> None:
        sql = """
        UPDATE mrf_ingestion_jobs
        SET status = %(status)s, progress = %(progress)s,
            records_processed = %(records_processed)s, records_normalized = %(records_normalized)s,
            errors = %(errors)s, warnings = %(warnings)s, message = %(message)s,
            completed_at = %(completed_at)s
        WHERE id = %(id)s;
        """
        params = dict(job)
        if isinstance(params.get("completed_at"), str):
            params["completed_at"] = datetime.fromisoformat(params["completed_at"])
        with self._cursor() as cur:
            cur.execute(sql, params)

    def save_mrf_records(self, file_id: str, records: List[dict]) -> None:
        with self._cursor() as cur:
            cur.execute("DELETE FROM mrf_hospital_prices WHERE mrf_file_id = %s;", (file_id,))
            for record in records:
                sql = """
                INSERT INTO mrf_hospital_prices
                    (id, mrf_file_id, hospital_name, payer_name, plan_name, billing_code,
                     billing_code_type, drg_code, service_description, setting, price_type,
                     price_representation, price_amount, price_percentage, price_algorithm,
                     currency, validation_status, quality_score, is_benchmark_eligible,
                     errors, warnings, source_record_index, original_record)
                VALUES
                    (%(id)s, %(mrf_file_id)s, %(hospital_name)s, %(payer_name)s, %(plan_name)s,
                     %(billing_code)s, %(billing_code_type)s, %(drg_code)s, %(service_description)s,
                     %(setting)s, %(price_type)s, %(price_representation)s, %(price_amount)s,
                     %(price_percentage)s, %(price_algorithm)s, %(currency)s, %(validation_status)s,
                     %(quality_score)s, %(is_benchmark_eligible)s, %(errors)s, %(warnings)s,
                     %(source_record_index)s, %(original_record)s);
                """
                params = dict(record)
                params["mrf_file_id"] = file_id
                params["errors"] = psycopg2.extras.Json(record.get("errors", []))
                params["warnings"] = psycopg2.extras.Json(record.get("warnings", []))
                params["original_record"] = psycopg2.extras.Json(record.get("original_record", {}))
                cur.execute(sql, params)

    def list_mrf_records(self, file_id: str) -> List[dict]:
        with self._cursor() as cur:
            cur.execute(
                "SELECT * FROM mrf_hospital_prices WHERE mrf_file_id = %s ORDER BY source_record_index;",
                (file_id,),
            )
            return [self._mrf_record_dict(row) for row in cur.fetchall()]

    def list_all_mrf_records(self) -> List[dict]:
        with self._cursor() as cur:
            cur.execute("SELECT * FROM mrf_hospital_prices ORDER BY created_at DESC LIMIT 5000;")
            return [self._mrf_record_dict(row) for row in cur.fetchall()]

    def find_mrf_record(self, record_id: str) -> Optional[dict]:
        with self._cursor() as cur:
            cur.execute("SELECT * FROM mrf_hospital_prices WHERE id = %s LIMIT 1;", (record_id,))
            row = cur.fetchone()
            return self._mrf_record_dict(row) if row else None

    def save_mrf_quality(self, file_id: str, quality: dict) -> None:
        sql = """
        INSERT INTO mrf_quality_reports
            (mrf_file_id, total_records, valid_records, warning_records, rejected_records,
             overall_quality, structural_quality, financial_quality, code_quality,
             payer_quality, errors, warnings)
        VALUES
            (%(file_id)s, %(total_records)s, %(valid_records)s, %(warning_records)s,
             %(rejected_records)s, %(overall_quality)s, %(structural_quality)s,
             %(financial_quality)s, %(code_quality)s, %(payer_quality)s,
             %(errors)s, %(warnings)s)
        ON CONFLICT (mrf_file_id) DO UPDATE SET
            total_records = EXCLUDED.total_records,
            valid_records = EXCLUDED.valid_records,
            warning_records = EXCLUDED.warning_records,
            rejected_records = EXCLUDED.rejected_records,
            overall_quality = EXCLUDED.overall_quality,
            structural_quality = EXCLUDED.structural_quality,
            financial_quality = EXCLUDED.financial_quality,
            code_quality = EXCLUDED.code_quality,
            payer_quality = EXCLUDED.payer_quality,
            errors = EXCLUDED.errors,
            warnings = EXCLUDED.warnings;
        """
        params = dict(quality)
        params["errors"] = psycopg2.extras.Json(quality.get("errors", []))
        params["warnings"] = psycopg2.extras.Json(quality.get("warnings", []))
        with self._cursor() as cur:
            cur.execute(sql, params)

    def get_mrf_quality(self, file_id: str) -> Optional[dict]:
        with self._cursor() as cur:
            cur.execute("SELECT * FROM mrf_quality_reports WHERE mrf_file_id = %s;", (file_id,))
            row = cur.fetchone()
            if not row:
                return None
            return {
                "file_id": file_id,
                "total_records": int(row["total_records"]),
                "valid_records": int(row["valid_records"]),
                "warning_records": int(row["warning_records"]),
                "rejected_records": int(row["rejected_records"]),
                "overall_quality": int(row["overall_quality"]),
                "structural_quality": int(row["structural_quality"]),
                "financial_quality": int(row["financial_quality"]),
                "code_quality": int(row["code_quality"]),
                "payer_quality": int(row["payer_quality"]),
                "errors": list(row["errors"]),
                "warnings": list(row["warnings"]),
            }

    # ── Cross-Payer Policies & Comparison CRUD ───────────────────────────────

    def insert_policy(self, policy: dict) -> dict:
        sql = """
        INSERT INTO payer_policies
            (policy_id, payer_name, plan_name, plan_type, insurer_user_id,
             effective_date, expiry_date, annual_deductible, oop_max,
             default_coinsurance_pct, default_copay, requires_pre_auth,
             is_default_for_payer, is_active, notes)
        VALUES
            (%(policy_id)s, %(payer_name)s, %(plan_name)s, %(plan_type)s, %(insurer_user_id)s,
             %(effective_date)s, %(expiry_date)s, %(annual_deductible)s, %(oop_max)s,
             %(default_coinsurance_pct)s, %(default_copay)s, %(requires_pre_auth)s,
             %(is_default_for_payer)s, %(is_active)s, %(notes)s)
        RETURNING *;
        """
        with self._cursor() as cur:
            cur.execute(sql, policy)
            row = cur.fetchone()
        return self._policy_dict(row)

    def fetch_policy_by_id(self, policy_id: str) -> Optional[dict]:
        with self._cursor() as cur:
            cur.execute("SELECT * FROM payer_policies WHERE policy_id = %s LIMIT 1;", (policy_id,))
            row = cur.fetchone()
        return self._policy_dict(row) if row else None

    def list_policies(
        self,
        payer_name: Optional[str] = None,
        plan_type: Optional[str] = None,
        is_active: Optional[bool] = None,
        insurer_user_id: Optional[str] = None,
    ) -> List[dict]:
        clauses: List[str] = []
        params: dict = {}
        if payer_name is not None:
            clauses.append("LOWER(payer_name) = LOWER(%(payer_name)s)")
            params["payer_name"] = payer_name
        if plan_type is not None:
            clauses.append("LOWER(plan_type) = LOWER(%(plan_type)s)")
            params["plan_type"] = plan_type
        if is_active is not None:
            clauses.append("is_active = %(is_active)s")
            params["is_active"] = is_active
        if insurer_user_id is not None:
            clauses.append("insurer_user_id = %(insurer_user_id)s")
            params["insurer_user_id"] = insurer_user_id

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM payer_policies {where} ORDER BY payer_name ASC, plan_name ASC;"
        with self._cursor() as cur:
            cur.execute(sql, params)
            return [self._policy_dict(r) for r in cur.fetchall()]

    def update_policy(self, policy_id: str, updates: dict) -> Optional[dict]:
        allowed_fields = {
            "payer_name",
            "plan_name",
            "plan_type",
            "insurer_user_id",
            "effective_date",
            "expiry_date",
            "annual_deductible",
            "oop_max",
            "default_coinsurance_pct",
            "default_copay",
            "requires_pre_auth",
            "is_default_for_payer",
            "is_active",
            "notes",
        }
        filtered = {k: v for k, v in updates.items() if k in allowed_fields}
        if not filtered:
            return self.fetch_policy_by_id(policy_id)

        set_parts = [f"{col} = %({col})s" for col in filtered]
        set_parts.append("updated_at = NOW()")
        params = dict(filtered)
        params["policy_id"] = policy_id
        sql = f"UPDATE payer_policies SET {', '.join(set_parts)} WHERE policy_id = %(policy_id)s RETURNING *;"
        with self._cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
        return self._policy_dict(row) if row else None

    def upsert_policy_coverage_rules(self, policy_id: str, rules: List[dict]) -> List[dict]:
        sql = """
        INSERT INTO policy_coverage_rules
            (policy_id, billing_code, billing_code_type, service_description,
             setting, is_covered, requires_pre_auth, copay_amount,
             coinsurance_pct, coverage_limit, exclusion_reason)
        VALUES
            (%(policy_id)s, %(billing_code)s, %(billing_code_type)s, %(service_description)s,
             %(setting)s, %(is_covered)s, %(requires_pre_auth)s, %(copay_amount)s,
             %(coinsurance_pct)s, %(coverage_limit)s, %(exclusion_reason)s)
        ON CONFLICT (policy_id, billing_code, setting) DO UPDATE SET
            billing_code_type = EXCLUDED.billing_code_type,
            service_description = EXCLUDED.service_description,
            is_covered = EXCLUDED.is_covered,
            requires_pre_auth = EXCLUDED.requires_pre_auth,
            copay_amount = EXCLUDED.copay_amount,
            coinsurance_pct = EXCLUDED.coinsurance_pct,
            coverage_limit = EXCLUDED.coverage_limit,
            exclusion_reason = EXCLUDED.exclusion_reason
        RETURNING *;
        """
        saved: List[dict] = []
        with self._cursor() as cur:
            for rule in rules:
                params = dict(rule)
                params["policy_id"] = policy_id
                cur.execute(sql, params)
                saved.append(self._policy_rule_dict(cur.fetchone()))
        return saved

    def fetch_policy_coverage_rules(
        self,
        policy_id: str,
        billing_code: Optional[str] = None,
    ) -> List[dict]:
        if billing_code:
            sql = """
            SELECT * FROM policy_coverage_rules
            WHERE policy_id = %s AND LOWER(billing_code) = LOWER(%s)
            ORDER BY billing_code ASC, setting ASC;
            """
            params = (policy_id, billing_code)
        else:
            sql = """
            SELECT * FROM policy_coverage_rules
            WHERE policy_id = %s
            ORDER BY billing_code ASC, setting ASC;
            """
            params = (policy_id,)
        with self._cursor() as cur:
            cur.execute(sql, params)
            return [self._policy_rule_dict(r) for r in cur.fetchall()]

    def fetch_coverage_rules_for_policies(
        self,
        policy_ids: List[str],
        billing_codes: Optional[List[str]] = None,
    ) -> List[dict]:
        if not policy_ids:
            return []
        clauses = ["policy_id = ANY(%(policy_ids)s)"]
        params: dict = {"policy_ids": policy_ids}
        if billing_codes:
            clauses.append("LOWER(billing_code) = ANY(%(billing_codes)s)")
            params["billing_codes"] = [c.lower() for c in billing_codes]
        sql = f"""
        SELECT * FROM policy_coverage_rules
        WHERE {' AND '.join(clauses)}
        ORDER BY billing_code ASC, setting ASC, policy_id ASC;
        """
        with self._cursor() as cur:
            cur.execute(sql, params)
            return [self._policy_rule_dict(r) for r in cur.fetchall()]

    def fetch_mrf_prices_for_comparison(
        self,
        billing_code: Optional[str] = None,
        drg_code: Optional[str] = None,
        hospital_name: Optional[str] = None,
        payer_names: Optional[List[str]] = None,
        setting: Optional[str] = None,
        benchmark_only: bool = True,
        include_non_dollar: bool = False,
    ) -> List[dict]:
        clauses: List[str] = []
        params: dict = {}

        if billing_code and drg_code:
            clauses.append(
                "(LOWER(billing_code) = LOWER(%(billing_code)s) OR LOWER(drg_code) = LOWER(%(drg_code)s))"
            )
            params["billing_code"] = billing_code
            params["drg_code"] = drg_code
        elif billing_code:
            clauses.append("LOWER(billing_code) = LOWER(%(billing_code)s)")
            params["billing_code"] = billing_code
        elif drg_code:
            clauses.append("LOWER(drg_code) = LOWER(%(drg_code)s)")
            params["drg_code"] = drg_code

        if hospital_name:
            clauses.append("LOWER(hospital_name) = LOWER(%(hospital_name)s)")
            params["hospital_name"] = hospital_name

        if payer_names:
            clauses.append("LOWER(payer_name) = ANY(%(payer_names)s)")
            params["payer_names"] = [p.lower() for p in payer_names]

        if setting and setting != "BOTH":
            clauses.append("setting = %(setting)s")
            params["setting"] = setting

        if benchmark_only:
            clauses.append("validation_status <> 'REJECTED'")
            if not include_non_dollar:
                clauses.append("is_benchmark_eligible = TRUE")

        if not include_non_dollar:
            clauses.append("price_representation = 'dollar'")
            clauses.append("price_amount IS NOT NULL")

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
        SELECT * FROM mrf_hospital_prices
        {where}
        ORDER BY price_amount ASC NULLS LAST, payer_name ASC NULLS LAST, plan_name ASC NULLS LAST;
        """
        with self._cursor() as cur:
            cur.execute(sql, params)
            return [self._mrf_record_dict(r) for r in cur.fetchall()]

    def fetch_distinct_mrf_payers(self) -> List[str]:
        sql = """
        SELECT DISTINCT payer_name FROM mrf_hospital_prices
        WHERE payer_name IS NOT NULL AND TRIM(payer_name) <> ''
        ORDER BY payer_name ASC;
        """
        with self._cursor() as cur:
            cur.execute(sql)
            return [str(r["payer_name"]) for r in cur.fetchall()]

    def fetch_distinct_mrf_hospitals(self) -> List[str]:
        sql = """
        SELECT DISTINCT hospital_name FROM mrf_hospital_prices
        WHERE hospital_name IS NOT NULL AND TRIM(hospital_name) <> ''
        ORDER BY hospital_name ASC;
        """
        with self._cursor() as cur:
            cur.execute(sql)
            return [str(r["hospital_name"]) for r in cur.fetchall()]

    def fetch_distinct_mrf_settings(self) -> List[str]:
        sql = """
        SELECT DISTINCT setting FROM mrf_hospital_prices
        WHERE setting IS NOT NULL AND TRIM(setting) <> ''
        ORDER BY setting ASC;
        """
        with self._cursor() as cur:
            cur.execute(sql)
            return [str(r["setting"]) for r in cur.fetchall()]

    def fetch_distinct_mrf_codes(self, limit: int = 200) -> List[dict]:
        sql = """
        SELECT billing_code, drg_code, billing_code_type,
               MAX(service_description) AS service_description,
               COUNT(*) AS record_count
        FROM mrf_hospital_prices
        WHERE billing_code IS NOT NULL OR drg_code IS NOT NULL
        GROUP BY billing_code, drg_code, billing_code_type
        ORDER BY COUNT(*) DESC, billing_code ASC NULLS LAST
        LIMIT %s;
        """
        with self._cursor() as cur:
            cur.execute(sql, (limit,))
            return [
                {
                    "billing_code": r["billing_code"],
                    "drg_code": r["drg_code"],
                    "billing_code_type": r["billing_code_type"],
                    "service_description": r["service_description"],
                    "record_count": int(r["record_count"]),
                }
                for r in cur.fetchall()
            ]

    def seed_demo_policies(self) -> int:
        """Idempotently seed clearly labeled demo policies (opt-in only)."""
        demo_policies = [
            {
                "policy_id": "POL-DEMO-UHC-PPO",
                "payer_name": "UnitedHealthcare",
                "plan_name": "PPO",
                "plan_type": "PPO",
                "insurer_user_id": None,
                "effective_date": "2026-01-01",
                "expiry_date": "2026-12-31",
                "annual_deductible": 1500.0,
                "oop_max": 6000.0,
                "default_coinsurance_pct": 20.0,
                "default_copay": 250.0,
                "requires_pre_auth": True,
                "is_default_for_payer": True,
                "is_active": True,
                "notes": "DEMO DATA — opt-in seeded sample policy.",
            },
            {
                "policy_id": "POL-DEMO-CIGNA-CHOICE",
                "payer_name": "Cigna",
                "plan_name": "Choice",
                "plan_type": "HMO",
                "insurer_user_id": None,
                "effective_date": "2026-01-01",
                "expiry_date": "2026-12-31",
                "annual_deductible": 750.0,
                "oop_max": 4500.0,
                "default_coinsurance_pct": 15.0,
                "default_copay": 150.0,
                "requires_pre_auth": False,
                "is_default_for_payer": True,
                "is_active": True,
                "notes": "DEMO DATA — opt-in seeded sample policy.",
            },
            {
                "policy_id": "POL-DEMO-AETNA-PPO",
                "payer_name": "Aetna",
                "plan_name": "PPO",
                "plan_type": "PPO",
                "insurer_user_id": None,
                "effective_date": "2026-01-01",
                "expiry_date": "2026-12-31",
                "annual_deductible": 2000.0,
                "oop_max": 7000.0,
                "default_coinsurance_pct": 20.0,
                "default_copay": 300.0,
                "requires_pre_auth": True,
                "is_default_for_payer": True,
                "is_active": True,
                "notes": "DEMO DATA — opt-in seeded sample policy.",
            },
            {
                "policy_id": "POL-DEMO-BCBS-PPO",
                "payer_name": "Blue Cross Blue Shield",
                "plan_name": "PPO",
                "plan_type": "PPO",
                "insurer_user_id": None,
                "effective_date": "2026-01-01",
                "expiry_date": "2026-12-31",
                "annual_deductible": 1200.0,
                "oop_max": 5500.0,
                "default_coinsurance_pct": 18.0,
                "default_copay": 200.0,
                "requires_pre_auth": True,
                "is_default_for_payer": True,
                "is_active": True,
                "notes": "DEMO DATA — opt-in seeded sample policy.",
            },
        ]
        demo_rules = [
            {
                "policy_id": "POL-DEMO-UHC-PPO",
                "billing_code": "470",
                "billing_code_type": "MS-DRG",
                "service_description": "Major joint replacement",
                "setting": "INPATIENT",
                "is_covered": True,
                "requires_pre_auth": True,
                "copay_amount": 250.0,
                "coinsurance_pct": 20.0,
                "coverage_limit": None,
                "exclusion_reason": None,
            },
            {
                "policy_id": "POL-DEMO-CIGNA-CHOICE",
                "billing_code": "470",
                "billing_code_type": "MS-DRG",
                "service_description": "Major joint replacement",
                "setting": "INPATIENT",
                "is_covered": True,
                "requires_pre_auth": False,
                "copay_amount": 150.0,
                "coinsurance_pct": 15.0,
                "coverage_limit": None,
                "exclusion_reason": None,
            },
            {
                "policy_id": "POL-DEMO-AETNA-PPO",
                "billing_code": "470",
                "billing_code_type": "MS-DRG",
                "service_description": "Major joint replacement",
                "setting": "INPATIENT",
                "is_covered": True,
                "requires_pre_auth": True,
                "copay_amount": 300.0,
                "coinsurance_pct": 20.0,
                "coverage_limit": 50000.0,
                "exclusion_reason": None,
            },
            {
                "policy_id": "POL-DEMO-BCBS-PPO",
                "billing_code": "470",
                "billing_code_type": "MS-DRG",
                "service_description": "Major joint replacement",
                "setting": "INPATIENT",
                "is_covered": False,
                "requires_pre_auth": None,
                "copay_amount": None,
                "coinsurance_pct": None,
                "coverage_limit": None,
                "exclusion_reason": "DEMO: Requires in-network center of excellence.",
            },
        ]

        insert_policy_sql = """
        INSERT INTO payer_policies
            (policy_id, payer_name, plan_name, plan_type, insurer_user_id,
             effective_date, expiry_date, annual_deductible, oop_max,
             default_coinsurance_pct, default_copay, requires_pre_auth,
             is_default_for_payer, is_active, notes)
        VALUES
            (%(policy_id)s, %(payer_name)s, %(plan_name)s, %(plan_type)s, %(insurer_user_id)s,
             %(effective_date)s, %(expiry_date)s, %(annual_deductible)s, %(oop_max)s,
             %(default_coinsurance_pct)s, %(default_copay)s, %(requires_pre_auth)s,
             %(is_default_for_payer)s, %(is_active)s, %(notes)s)
        ON CONFLICT (payer_name, plan_name) DO NOTHING
        RETURNING policy_id;
        """
        insert_rule_sql = """
        INSERT INTO policy_coverage_rules
            (policy_id, billing_code, billing_code_type, service_description,
             setting, is_covered, requires_pre_auth, copay_amount,
             coinsurance_pct, coverage_limit, exclusion_reason)
        VALUES
            (%(policy_id)s, %(billing_code)s, %(billing_code_type)s, %(service_description)s,
             %(setting)s, %(is_covered)s, %(requires_pre_auth)s, %(copay_amount)s,
             %(coinsurance_pct)s, %(coverage_limit)s, %(exclusion_reason)s)
        ON CONFLICT (policy_id, billing_code, setting) DO NOTHING;
        """
        inserted = 0
        with self._cursor() as cur:
            for policy in demo_policies:
                cur.execute(insert_policy_sql, policy)
                if cur.fetchone():
                    inserted += 1
            for rule in demo_rules:
                cur.execute("SELECT 1 FROM payer_policies WHERE policy_id = %s;", (rule["policy_id"],))
                if cur.fetchone():
                    cur.execute(insert_rule_sql, rule)
        if inserted:
            logger.info("Seeded %d demo payer policies (SEED_DEMO_POLICIES enabled).", inserted)
        return inserted

    # ── Custom Analytics Queries ─────────────────────────────────────────────

    def _mrf_file_dict(self, row: dict) -> dict:
        result = dict(row)
        result.pop("raw_payload", None)
        if hasattr(result.get("created_at"), "isoformat"):
            result["created_at"] = result["created_at"].isoformat()
        result["file_size"] = int(result["file_size"])
        result["record_count"] = int(result["record_count"])
        return result

    def _mrf_job_dict(self, row: dict) -> dict:
        result = dict(row)
        for key in ("started_at", "completed_at"):
            if hasattr(result.get(key), "isoformat"):
                result[key] = result[key].isoformat()
        for key in ("progress", "records_processed", "records_normalized", "errors", "warnings"):
            result[key] = int(result[key])
        return result

    def _mrf_record_dict(self, row: dict) -> dict:
        result = dict(row)
        for key in ("price_amount", "price_percentage"):
            if result.get(key) is not None:
                result[key] = float(result[key])
        result["quality_score"] = int(result["quality_score"])
        result["source_record_index"] = int(result["source_record_index"])
        result["errors"] = list(result.get("errors") or [])
        result["warnings"] = list(result.get("warnings") or [])
        result.pop("mrf_file_id", None)
        result.pop("created_at", None)
        return result

    def _policy_dict(self, row: dict) -> dict:
        result = dict(row)
        for key in (
            "annual_deductible",
            "oop_max",
            "default_coinsurance_pct",
            "default_copay",
        ):
            if result.get(key) is not None:
                result[key] = float(result[key])
        for key in ("effective_date", "expiry_date", "created_at", "updated_at"):
            val = result.get(key)
            if isinstance(val, (date, datetime)):
                result[key] = val.isoformat()
        return result

    def _policy_rule_dict(self, row: dict) -> dict:
        result = dict(row)
        result["id"] = int(result["id"])
        for key in ("copay_amount", "coinsurance_pct", "coverage_limit"):
            if result.get(key) is not None:
                result[key] = float(result[key])
        return result

    def fetch_hospital_performance(self) -> List[dict]:
        """Compile claims metrics per hospital (fraud count, total claims, rate)."""
        sql = """
        SELECT
            h.user_id as hospital_id,
            h.full_name as hospital_name,
            COUNT(c.claim_id) as total_claims,
            SUM(CASE WHEN c.claim_status = 'approved' THEN 1 ELSE 0 END) as approved_claims,
            SUM(CASE WHEN c.claim_status = 'rejected' THEN 1 ELSE 0 END) as rejected_claims,
            SUM(CASE WHEN c.claim_status = 'fraud_detected' THEN 1 ELSE 0 END) as fraud_claims,
            ROUND(AVG(c.fraud_score), 3) as avg_fraud_score
        FROM users h
        LEFT JOIN claims c ON h.user_id = c.hospital_id
        WHERE h.user_type = 'hospital'
        GROUP BY h.user_id, h.full_name
        ORDER BY avg_fraud_score DESC NULLS LAST;
        """
        with self._cursor() as cur:
            cur.execute(sql)
            report = []
            for r in cur.fetchall():
                d = dict(r)
                # BUG-011 fix: LEFT JOIN can produce NULL aggregate values for
                # hospitals with zero claims; guard all numeric columns explicitly.
                d["total_claims"]    = int(d["total_claims"])    if d["total_claims"]    is not None else 0
                d["approved_claims"] = int(d["approved_claims"]) if d["approved_claims"] is not None else 0
                d["rejected_claims"] = int(d["rejected_claims"]) if d["rejected_claims"] is not None else 0
                d["fraud_claims"]    = int(d["fraud_claims"])    if d["fraud_claims"]    is not None else 0
                d["avg_fraud_score"] = float(d["avg_fraud_score"]) if d["avg_fraud_score"] is not None else 0.0
                report.append(d)
            return report



# ---------------------------------------------------------------------------
# Internal helper
# ---------------------------------------------------------------------------

def _row_to_record(row: dict) -> LedgerRecord:
    ts = row["timestamp"]
    if isinstance(ts, str):
        ts = datetime.fromisoformat(ts)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    # Block hashes cover the UTC text of the timestamp, but PostgreSQL returns the session's time zone.
    ts = ts.astimezone(timezone.utc)
    return LedgerRecord(
        index=int(row["index"]),
        timestamp=ts,
        bill_hash=str(row["bill_hash"]).strip(),
        previous_hash=str(row["previous_hash"]).strip(),
        current_hash=str(row["current_hash"]).strip(),
    )
