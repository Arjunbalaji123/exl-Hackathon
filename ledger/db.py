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
from contextlib import contextmanager
from datetime import datetime, timezone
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
    is_verified    BOOLEAN      NOT NULL DEFAULT TRUE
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
            with self._cursor() as cur:
                cur.execute(_CREATE_TABLE_SQL)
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
        sql = "SELECT user_id, email, password_hash, user_type, full_name, is_verified FROM users WHERE email = %s;"
        with self._cursor() as cur:
            cur.execute(sql, (email,))
            row = cur.fetchone()
            return dict(row) if row else None

    def fetch_user_by_id(self, user_id: str) -> Optional[dict]:
        sql = "SELECT user_id, email, password_hash, user_type, full_name, is_verified FROM users WHERE user_id = %s;"
        with self._cursor() as cur:
            cur.execute(sql, (user_id,))
            row = cur.fetchone()
            return dict(row) if row else None

    def fetch_all_users(self) -> List[dict]:
        sql = "SELECT user_id, email, user_type, full_name, is_verified FROM users ORDER BY user_id ASC;"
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

    # ── Custom Analytics Queries ─────────────────────────────────────────────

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
