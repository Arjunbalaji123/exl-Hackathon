"""
ledger/policy_db.py — PostgreSQL schema & repository for Policy Intelligence (Phase 2).

Follows the exact conventions of ledger/db.py:
  - Parameterized psycopg2 queries only
  - Borrows/returns connections via db._cursor()
  - Safe idempotent CREATE TABLE IF NOT EXISTS schema initialization
  - Never drops or modifies existing MediVerify tables
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# DDL — kept in sync with ledger/migrations/001_policy_phase2.sql
# ---------------------------------------------------------------------------

POLICY_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS policy_documents (
    document_id       VARCHAR(64)  PRIMARY KEY,
    payer_name        VARCHAR(256) NOT NULL,
    policy_name       VARCHAR(256) NOT NULL,
    policy_number     VARCHAR(128),
    current_version   VARCHAR(64)  NOT NULL DEFAULT '1.0',
    effective_date    DATE,
    expiration_date   DATE,
    original_filename VARCHAR(256) NOT NULL,
    stored_filename   VARCHAR(256) NOT NULL UNIQUE,
    storage_path      TEXT         NOT NULL,
    file_hash         CHAR(64)     NOT NULL UNIQUE,
    file_size_bytes   BIGINT       NOT NULL CHECK (file_size_bytes > 0),
    mime_type         VARCHAR(128) NOT NULL DEFAULT 'application/pdf',
    page_count        INTEGER      NOT NULL DEFAULT 0,
    is_scanned        BOOLEAN      NOT NULL DEFAULT FALSE,
    extraction_method VARCHAR(64),
    processing_status VARCHAR(32)  NOT NULL DEFAULT 'uploaded'
        CHECK (processing_status IN (
            'uploaded', 'processing', 'extracted',
            'pending_review', 'verified', 'failed'
        )),
    error_message     TEXT,
    uploaded_by       VARCHAR(64) REFERENCES users(user_id) ON DELETE SET NULL,
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_policy_documents_payer
    ON policy_documents (LOWER(payer_name));
CREATE INDEX IF NOT EXISTS idx_policy_documents_status
    ON policy_documents (processing_status);
CREATE INDEX IF NOT EXISTS idx_policy_documents_created
    ON policy_documents (created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_policy_documents_hash
    ON policy_documents (file_hash);

CREATE TABLE IF NOT EXISTS policy_versions (
    version_id      VARCHAR(64) PRIMARY KEY,
    document_id     VARCHAR(64) NOT NULL REFERENCES policy_documents(document_id) ON DELETE CASCADE,
    version_label   VARCHAR(64) NOT NULL,
    effective_date  DATE,
    expiration_date DATE,
    file_hash       CHAR(64)    NOT NULL,
    storage_path    TEXT        NOT NULL,
    file_size_bytes BIGINT      NOT NULL,
    page_count      INTEGER     NOT NULL DEFAULT 0,
    created_by      VARCHAR(64) REFERENCES users(user_id) ON DELETE SET NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (document_id, version_label)
);

CREATE INDEX IF NOT EXISTS idx_policy_versions_doc
    ON policy_versions (document_id, created_at DESC);

CREATE TABLE IF NOT EXISTS policy_text_segments (
    segment_id        BIGSERIAL    PRIMARY KEY,
    document_id       VARCHAR(64)  NOT NULL REFERENCES policy_documents(document_id) ON DELETE CASCADE,
    page_number       INTEGER      NOT NULL CHECK (page_number >= 1),
    segment_index     INTEGER      NOT NULL CHECK (segment_index >= 0),
    section_heading   TEXT,
    text_content      TEXT         NOT NULL,
    raw_text          TEXT         NOT NULL,
    bbox_json         JSONB,
    extraction_method VARCHAR(32)  NOT NULL DEFAULT 'pymupdf'
        CHECK (extraction_method IN ('pymupdf', 'pdfplumber', 'tesseract_ocr', 'empty')),
    is_scanned_page   BOOLEAN      NOT NULL DEFAULT FALSE,
    char_count        INTEGER      NOT NULL DEFAULT 0,
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_policy_segments_doc_page
    ON policy_text_segments (document_id, page_number, segment_index);

CREATE TABLE IF NOT EXISTS extraction_jobs (
    job_id                VARCHAR(64) PRIMARY KEY,
    document_id           VARCHAR(64) NOT NULL REFERENCES policy_documents(document_id) ON DELETE CASCADE,
    job_type              VARCHAR(32) NOT NULL DEFAULT 'text_extraction'
        CHECK (job_type IN ('text_extraction', 'clause_extraction')),
    status                VARCHAR(32) NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'processing', 'completed', 'failed')),
    pages_total           INTEGER     NOT NULL DEFAULT 0,
    pages_processed       INTEGER     NOT NULL DEFAULT 0,
    scanned_pages         INTEGER     NOT NULL DEFAULT 0,
    empty_pages           INTEGER     NOT NULL DEFAULT 0,
    headers_removed_count INTEGER     NOT NULL DEFAULT 0,
    ocr_used              BOOLEAN     NOT NULL DEFAULT FALSE,
    extraction_method     VARCHAR(64),
    latency_ms            NUMERIC(12, 2),
    error_message         TEXT,
    started_at            TIMESTAMPTZ,
    completed_at          TIMESTAMPTZ,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_extraction_jobs_doc
    ON extraction_jobs (document_id, created_at DESC);
"""


def init_policy_schema(cur: Any) -> None:
    """Create policy-module tables and indexes if they do not exist."""
    cur.execute(POLICY_SCHEMA_SQL)
    cur.execute(POLICY_CLAUSE_SCHEMA_SQL)
    cur.execute(POLICY_WORKFLOW_SCHEMA_SQL)
    logger.debug("Policy Intelligence schema (Phases 2-6) verified.")


POLICY_WORKFLOW_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS policy_reviews (
    review_id         BIGSERIAL   PRIMARY KEY,
    clause_id         VARCHAR(64) NOT NULL REFERENCES policy_clauses(clause_id) ON DELETE CASCADE,
    document_id       VARCHAR(64) NOT NULL REFERENCES policy_documents(document_id) ON DELETE CASCADE,
    action            VARCHAR(32) NOT NULL CHECK (action IN ('edited', 'approved', 'rejected')),
    reviewer_id       VARCHAR(64) REFERENCES users(user_id) ON DELETE SET NULL,
    comment           TEXT,
    previous_snapshot JSONB,
    new_snapshot      JSONB,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_policy_reviews_clause
    ON policy_reviews (clause_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_policy_reviews_doc
    ON policy_reviews (document_id, created_at DESC);

CREATE TABLE IF NOT EXISTS policy_comparisons (
    comparison_id   VARCHAR(64) PRIMARY KEY,
    policy_ids_json JSONB       NOT NULL,
    procedure_query VARCHAR(256),
    drg_code_query  VARCHAR(64),
    matrix_json     JSONB       NOT NULL,
    warnings_json   JSONB       NOT NULL DEFAULT '[]'::jsonb,
    summary_text    TEXT        NOT NULL,
    latency_ms      NUMERIC(12, 2),
    created_by      VARCHAR(64) REFERENCES users(user_id) ON DELETE SET NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_policy_comparisons_created
    ON policy_comparisons (created_at DESC);

CREATE TABLE IF NOT EXISTS policy_validation_results (
    validation_id      VARCHAR(64) PRIMARY KEY,
    claim_id           VARCHAR(64) NOT NULL,
    document_id        VARCHAR(64) REFERENCES policy_documents(document_id) ON DELETE SET NULL,
    policy_version     VARCHAR(64),
    rule_id            VARCHAR(64) NOT NULL,
    rule_result        VARCHAR(32) NOT NULL
        CHECK (rule_result IN ('pass', 'flag_for_review', 'requires_review', 'not_applicable')),
    risk_severity      VARCHAR(32) NOT NULL
        CHECK (risk_severity IN ('low', 'medium', 'high', 'critical')),
    explanation        TEXT        NOT NULL,
    clause_id          VARCHAR(64) REFERENCES policy_clauses(clause_id) ON DELETE SET NULL,
    source_page        INTEGER,
    source_evidence    TEXT,
    recommended_action TEXT        NOT NULL,
    actor_id           VARCHAR(64) REFERENCES users(user_id) ON DELETE SET NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_policy_validations_claim
    ON policy_validation_results (claim_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_policy_validations_doc
    ON policy_validation_results (document_id);
"""


POLICY_CLAUSE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS policy_extracted_metadata (
    document_id              VARCHAR(64) PRIMARY KEY REFERENCES policy_documents(document_id) ON DELETE CASCADE,
    detected_payer_name      VARCHAR(256),
    detected_policy_name     VARCHAR(256),
    detected_policy_number   VARCHAR(128),
    detected_policy_version  VARCHAR(64),
    detected_effective_date  DATE,
    detected_expiration_date DATE,
    policy_category          VARCHAR(128),
    applicable_plan          VARCHAR(256),
    geographic_applicability VARCHAR(256),
    extraction_method        VARCHAR(32) NOT NULL DEFAULT 'deterministic',
    source_pages_json        JSONB,
    updated_at               TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS policy_clauses (
    clause_id                    VARCHAR(64)  PRIMARY KEY,
    document_id                  VARCHAR(64)  NOT NULL REFERENCES policy_documents(document_id) ON DELETE CASCADE,
    version_id                   VARCHAR(64)  REFERENCES policy_versions(version_id) ON DELETE SET NULL,
    category                     VARCHAR(64)  NOT NULL
        CHECK (category IN (
            'coverage', 'exclusion', 'financial', 'authorization',
            'medical_necessity', 'claim_submission', 'drg_rule', 'general'
        )),
    procedure_name               VARCHAR(256),
    coverage_status              VARCHAR(32)  NOT NULL DEFAULT 'not_specified'
        CHECK (coverage_status IN (
            'covered', 'conditional', 'excluded', 'not_specified', 'requires_review'
        )),
    drg_codes_json               JSONB        NOT NULL DEFAULT '[]'::jsonb,
    procedure_codes_json         JSONB        NOT NULL DEFAULT '[]'::jsonb,
    diagnosis_codes_json         JSONB        NOT NULL DEFAULT '[]'::jsonb,
    prior_authorization          BOOLEAN,
    precertification_required    BOOLEAN,
    referral_required            BOOLEAN,
    emergency_exception          BOOLEAN,
    reimbursement_limit          NUMERIC(14, 2),
    min_reimbursement            NUMERIC(14, 2),
    reimbursement_pct            NUMERIC(6, 2),
    deductible                   NUMERIC(14, 2),
    copayment                    NUMERIC(14, 2),
    coinsurance_pct              NUMERIC(6, 2),
    currency                     VARCHAR(12),
    limit_type                   VARCHAR(64),
    submission_deadline_days     INTEGER,
    length_of_stay_days          INTEGER,
    frequency_limit              VARCHAR(128),
    age_restriction              VARCHAR(128),
    medical_necessity_required   BOOLEAN,
    required_documentation_json  JSONB        NOT NULL DEFAULT '[]'::jsonb,
    exceptions_json              JSONB        NOT NULL DEFAULT '[]'::jsonb,
    source_page                  INTEGER      CHECK (source_page IS NULL OR source_page >= 1),
    source_text                  TEXT         NOT NULL,
    extraction_method            VARCHAR(32)  NOT NULL DEFAULT 'deterministic'
        CHECK (extraction_method IN ('deterministic', 'llm', 'hybrid')),
    validation_status            VARCHAR(32)  NOT NULL DEFAULT 'requires_review'
        CHECK (validation_status IN ('grounded', 'requires_review', 'unverified')),
    validation_flags_json        JSONB        NOT NULL DEFAULT '[]'::jsonb,
    review_status                VARCHAR(32)  NOT NULL DEFAULT 'pending'
        CHECK (review_status IN ('pending', 'approved', 'rejected', 'edited')),
    reviewer_id                  VARCHAR(64)  REFERENCES users(user_id) ON DELETE SET NULL,
    review_comment               TEXT,
    reviewed_at                  TIMESTAMPTZ,
    created_at                   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at                   TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_policy_clauses_doc
    ON policy_clauses (document_id, source_page);
CREATE INDEX IF NOT EXISTS idx_policy_clauses_category
    ON policy_clauses (category);
CREATE INDEX IF NOT EXISTS idx_policy_clauses_coverage
    ON policy_clauses (coverage_status);
CREATE INDEX IF NOT EXISTS idx_policy_clauses_review
    ON policy_clauses (review_status);
CREATE INDEX IF NOT EXISTS idx_policy_clauses_validation
    ON policy_clauses (validation_status);
CREATE INDEX IF NOT EXISTS idx_policy_clauses_procedure
    ON policy_clauses (LOWER(COALESCE(procedure_name, '')));
CREATE INDEX IF NOT EXISTS idx_policy_clauses_drg_gin
    ON policy_clauses USING GIN (drg_codes_json);

ALTER TABLE policy_clauses
    ADD COLUMN IF NOT EXISTS age_restriction VARCHAR(128);

CREATE TABLE IF NOT EXISTS clause_evidence (
    evidence_id     BIGSERIAL   PRIMARY KEY,
    clause_id       VARCHAR(64) NOT NULL REFERENCES policy_clauses(clause_id) ON DELETE CASCADE,
    page_number     INTEGER     NOT NULL CHECK (page_number >= 1),
    segment_id      BIGINT      REFERENCES policy_text_segments(segment_id) ON DELETE SET NULL,
    section_heading TEXT,
    quoted_text     TEXT        NOT NULL,
    bbox_json       JSONB,
    match_type      VARCHAR(32) NOT NULL DEFAULT 'exact'
        CHECK (match_type IN ('exact', 'normalized', 'partial', 'unverified')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_clause_evidence_clause
    ON clause_evidence (clause_id);

CREATE TABLE IF NOT EXISTS clause_conditions (
    condition_id    BIGSERIAL   PRIMARY KEY,
    clause_id       VARCHAR(64) NOT NULL REFERENCES policy_clauses(clause_id) ON DELETE CASCADE,
    condition_type  VARCHAR(32) NOT NULL
        CHECK (condition_type IN (
            'coverage', 'exclusion', 'payment', 'authorization',
            'necessity', 'submission', 'exception'
        )),
    description     TEXT        NOT NULL,
    operator        VARCHAR(32),
    threshold_value NUMERIC(14, 2),
    threshold_unit  VARCHAR(32),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_clause_conditions_clause
    ON clause_conditions (clause_id);

CREATE TABLE IF NOT EXISTS policy_extraction_cache (
    cache_key      CHAR(64)     PRIMARY KEY,
    document_hash  CHAR(64)     NOT NULL,
    provider       VARCHAR(64)  NOT NULL,
    model          VARCHAR(128) NOT NULL,
    prompt_version VARCHAR(32)  NOT NULL,
    payload_json   JSONB        NOT NULL,
    created_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_policy_extraction_cache_doc_hash
    ON policy_extraction_cache (document_hash);
"""


# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------

def _serialize_row(row: Optional[dict]) -> Optional[dict]:
    if row is None:
        return None
    out = dict(row)
    for k, v in list(out.items()):
        if isinstance(v, (datetime, date)):
            out[k] = v.isoformat()
        elif k == "file_hash" and isinstance(v, str):
            out[k] = v.strip()
        elif k == "latency_ms" and v is not None:
            out[k] = float(v)
        elif k == "bbox_json" and isinstance(v, str):
            try:
                out[k] = json.loads(v)
            except ValueError:
                out[k] = None
    return out


# ---------------------------------------------------------------------------
# Repository
# ---------------------------------------------------------------------------

class PolicyRepository:
    """Data-access layer for policy documents, versions, segments, and jobs."""

    def __init__(self, db: Any) -> None:
        self._db = db

    # ── Policy documents ───────────────────────────────────────────────────

    def fetch_policy_by_hash(self, file_hash: str) -> Optional[dict]:
        sql = """
        SELECT * FROM policy_documents
        WHERE file_hash = %s
        LIMIT 1;
        """
        with self._db._cursor() as cur:
            cur.execute(sql, (file_hash,))
            return _serialize_row(cur.fetchone())

    def insert_policy_document(self, doc: dict, version: dict) -> dict:
        doc_sql = """
        INSERT INTO policy_documents (
            document_id, payer_name, policy_name, policy_number,
            current_version, effective_date, expiration_date,
            original_filename, stored_filename, storage_path,
            file_hash, file_size_bytes, mime_type,
            page_count, is_scanned, extraction_method,
            processing_status, error_message, uploaded_by
        ) VALUES (
            %(document_id)s, %(payer_name)s, %(policy_name)s, %(policy_number)s,
            %(current_version)s, %(effective_date)s, %(expiration_date)s,
            %(original_filename)s, %(stored_filename)s, %(storage_path)s,
            %(file_hash)s, %(file_size_bytes)s, %(mime_type)s,
            %(page_count)s, %(is_scanned)s, %(extraction_method)s,
            %(processing_status)s, %(error_message)s, %(uploaded_by)s
        )
        RETURNING *;
        """
        ver_sql = """
        INSERT INTO policy_versions (
            version_id, document_id, version_label,
            effective_date, expiration_date, file_hash,
            storage_path, file_size_bytes, page_count, created_by
        ) VALUES (
            %(version_id)s, %(document_id)s, %(version_label)s,
            %(effective_date)s, %(expiration_date)s, %(file_hash)s,
            %(storage_path)s, %(file_size_bytes)s, %(page_count)s, %(created_by)s
        );
        """
        with self._db._cursor() as cur:
            cur.execute(doc_sql, doc)
            created = _serialize_row(cur.fetchone())
            cur.execute(ver_sql, version)
        return created or doc

    def fetch_policy_by_id(self, document_id: str) -> Optional[dict]:
        sql = "SELECT * FROM policy_documents WHERE document_id = %s;"
        with self._db._cursor() as cur:
            cur.execute(sql, (document_id,))
            return _serialize_row(cur.fetchone())

    def list_policies(
        self,
        payer_name: Optional[str] = None,
        processing_status: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[dict], int]:
        where_clauses: List[str] = []
        params: List[Any] = []

        if payer_name:
            where_clauses.append("LOWER(payer_name) = LOWER(%s)")
            params.append(payer_name.strip())
        if processing_status:
            where_clauses.append("processing_status = %s")
            params.append(processing_status.strip().lower())
        if search:
            where_clauses.append(
                "(policy_name ILIKE %s OR payer_name ILIKE %s OR original_filename ILIKE %s "
                "OR COALESCE(policy_number, '') ILIKE %s OR document_id ILIKE %s)"
            )
            pattern = f"%{search.strip()}%"
            params.extend([pattern, pattern, pattern, pattern, pattern])

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

        count_sql = f"SELECT COUNT(*) AS total FROM policy_documents {where_sql};"
        data_sql = f"""
        SELECT * FROM policy_documents
        {where_sql}
        ORDER BY created_at DESC
        LIMIT %s OFFSET %s;
        """
        with self._db._cursor() as cur:
            cur.execute(count_sql, tuple(params))
            total = int(cur.fetchone()["total"])
            cur.execute(data_sql, tuple(params + [limit, offset]))
            rows = [_serialize_row(r) for r in cur.fetchall()]
        return [r for r in rows if r is not None], total

    def update_policy_extraction_state(
        self,
        document_id: str,
        *,
        processing_status: str,
        page_count: Optional[int] = None,
        is_scanned: Optional[bool] = None,
        extraction_method: Optional[str] = None,
        error_message: Optional[str] = None,
    ) -> Optional[dict]:
        sql = """
        UPDATE policy_documents
        SET processing_status = %(processing_status)s,
            page_count        = COALESCE(%(page_count)s, page_count),
            is_scanned        = COALESCE(%(is_scanned)s, is_scanned),
            extraction_method = COALESCE(%(extraction_method)s, extraction_method),
            error_message     = %(error_message)s,
            updated_at        = NOW()
        WHERE document_id = %(document_id)s
        RETURNING *;
        """
        with self._db._cursor() as cur:
            cur.execute(
                sql,
                {
                    "document_id": document_id,
                    "processing_status": processing_status,
                    "page_count": page_count,
                    "is_scanned": is_scanned,
                    "extraction_method": extraction_method,
                    "error_message": error_message,
                },
            )
            row = _serialize_row(cur.fetchone())
            if page_count is not None and row is not None:
                cur.execute(
                    """
                    UPDATE policy_versions
                    SET page_count = %s
                    WHERE document_id = %s AND version_label = %s;
                    """,
                    (page_count, document_id, row["current_version"]),
                )
            return row

    def delete_policy(self, document_id: str) -> Optional[dict]:
        sql = "DELETE FROM policy_documents WHERE document_id = %s RETURNING *;"
        with self._db._cursor() as cur:
            cur.execute(sql, (document_id,))
            return _serialize_row(cur.fetchone())

    # ── Versions ───────────────────────────────────────────────────────────

    def fetch_policy_versions(self, document_id: str) -> List[dict]:
        sql = """
        SELECT * FROM policy_versions
        WHERE document_id = %s
        ORDER BY created_at DESC;
        """
        with self._db._cursor() as cur:
            cur.execute(sql, (document_id,))
            return [_serialize_row(r) for r in cur.fetchall() if r is not None]

    # ── Text segments ──────────────────────────────────────────────────────

    def replace_text_segments(self, document_id: str, segments: List[dict]) -> int:
        """Atomically replace all extracted text segments for a document."""
        delete_sql = "DELETE FROM policy_text_segments WHERE document_id = %s;"
        insert_sql = """
        INSERT INTO policy_text_segments (
            document_id, page_number, segment_index, section_heading,
            text_content, raw_text, bbox_json, extraction_method,
            is_scanned_page, char_count
        ) VALUES (
            %(document_id)s, %(page_number)s, %(segment_index)s, %(section_heading)s,
            %(text_content)s, %(raw_text)s, %(bbox_json)s::jsonb, %(extraction_method)s,
            %(is_scanned_page)s, %(char_count)s
        );
        """
        with self._db._cursor() as cur:
            cur.execute(delete_sql, (document_id,))
            for seg in segments:
                payload = {
                    "document_id": document_id,
                    "page_number": seg["page_number"],
                    "segment_index": seg["segment_index"],
                    "section_heading": seg.get("section_heading"),
                    "text_content": seg["text_content"],
                    "raw_text": seg["raw_text"],
                    "bbox_json": json.dumps(seg["bbox"]) if seg.get("bbox") is not None else None,
                    "extraction_method": seg["extraction_method"],
                    "is_scanned_page": bool(seg.get("is_scanned_page", False)),
                    "char_count": int(seg.get("char_count", len(seg["text_content"]))),
                }
                cur.execute(insert_sql, payload)
        return len(segments)

    def fetch_text_segments(
        self,
        document_id: str,
        page_number: Optional[int] = None,
        search: Optional[str] = None,
        limit: int = 200,
        offset: int = 0,
    ) -> Tuple[List[dict], int]:
        where_clauses = ["document_id = %s"]
        params: List[Any] = [document_id]

        if page_number is not None:
            where_clauses.append("page_number = %s")
            params.append(page_number)
        if search:
            where_clauses.append(
                "(text_content ILIKE %s OR COALESCE(section_heading, '') ILIKE %s)"
            )
            pattern = f"%{search.strip()}%"
            params.extend([pattern, pattern])

        where_sql = " AND ".join(where_clauses)
        count_sql = f"SELECT COUNT(*) AS total FROM policy_text_segments WHERE {where_sql};"
        data_sql = f"""
        SELECT segment_id, document_id, page_number, segment_index,
               section_heading, text_content, raw_text, bbox_json,
               extraction_method, is_scanned_page, char_count, created_at
        FROM policy_text_segments
        WHERE {where_sql}
        ORDER BY page_number ASC, segment_index ASC
        LIMIT %s OFFSET %s;
        """
        with self._db._cursor() as cur:
            cur.execute(count_sql, tuple(params))
            total = int(cur.fetchone()["total"])
            cur.execute(data_sql, tuple(params + [limit, offset]))
            rows = []
            for r in cur.fetchall():
                item = _serialize_row(r)
                if item is not None:
                    item["bbox"] = item.pop("bbox_json", None)
                    rows.append(item)
        return rows, total

    def count_segments_for_document(self, document_id: str) -> int:
        sql = "SELECT COUNT(*) AS n FROM policy_text_segments WHERE document_id = %s;"
        with self._db._cursor() as cur:
            cur.execute(sql, (document_id,))
            return int(cur.fetchone()["n"])

    # ── Extraction jobs ────────────────────────────────────────────────────

    def create_extraction_job(self, job: dict) -> dict:
        sql = """
        INSERT INTO extraction_jobs (
            job_id, document_id, job_type, status,
            pages_total, pages_processed, scanned_pages, empty_pages,
            headers_removed_count, ocr_used, extraction_method,
            latency_ms, error_message, started_at, completed_at
        ) VALUES (
            %(job_id)s, %(document_id)s, %(job_type)s, %(status)s,
            %(pages_total)s, %(pages_processed)s, %(scanned_pages)s, %(empty_pages)s,
            %(headers_removed_count)s, %(ocr_used)s, %(extraction_method)s,
            %(latency_ms)s, %(error_message)s, %(started_at)s, %(completed_at)s
        )
        RETURNING *;
        """
        with self._db._cursor() as cur:
            cur.execute(sql, job)
            return _serialize_row(cur.fetchone()) or job

    def update_extraction_job(self, job_id: str, fields: dict) -> Optional[dict]:
        sql = """
        UPDATE extraction_jobs
        SET status                = %(status)s,
            pages_total           = %(pages_total)s,
            pages_processed       = %(pages_processed)s,
            scanned_pages         = %(scanned_pages)s,
            empty_pages           = %(empty_pages)s,
            headers_removed_count = %(headers_removed_count)s,
            ocr_used              = %(ocr_used)s,
            extraction_method     = %(extraction_method)s,
            latency_ms            = %(latency_ms)s,
            error_message         = %(error_message)s,
            completed_at          = %(completed_at)s
        WHERE job_id = %(job_id)s
        RETURNING *;
        """
        params = dict(fields)
        params["job_id"] = job_id
        with self._db._cursor() as cur:
            cur.execute(sql, params)
            return _serialize_row(cur.fetchone())

    def fetch_extraction_jobs(self, document_id: str) -> List[dict]:
        sql = """
        SELECT * FROM extraction_jobs
        WHERE document_id = %s
        ORDER BY created_at DESC;
        """
        with self._db._cursor() as cur:
            cur.execute(sql, (document_id,))
            return [_serialize_row(r) for r in cur.fetchall() if r is not None]

    # ── Summary & payers ───────────────────────────────────────────────────

    def fetch_summary(self) -> dict:
        sql = """
        SELECT
            COUNT(*) AS total_policies,
            COUNT(DISTINCT LOWER(payer_name)) AS total_payers,
            COUNT(*) FILTER (WHERE processing_status = 'uploaded') AS uploaded_count,
            COUNT(*) FILTER (WHERE processing_status = 'processing') AS processing_count,
            COUNT(*) FILTER (WHERE processing_status = 'extracted') AS extracted_count,
            COUNT(*) FILTER (WHERE processing_status = 'pending_review') AS pending_review_count,
            COUNT(*) FILTER (WHERE processing_status = 'verified') AS verified_count,
            COUNT(*) FILTER (WHERE processing_status = 'failed') AS failed_count,
            COUNT(*) FILTER (WHERE is_scanned = TRUE) AS scanned_count,
            COALESCE(SUM(page_count), 0) AS total_pages
        FROM policy_documents;
        """
        seg_sql = "SELECT COUNT(*) AS total_segments FROM policy_text_segments;"
        payers_sql = """
        SELECT DISTINCT payer_name FROM policy_documents
        ORDER BY payer_name ASC;
        """
        with self._db._cursor() as cur:
            cur.execute(sql)
            row = dict(cur.fetchone())
            cur.execute(seg_sql)
            total_segments = int(cur.fetchone()["total_segments"])
            cur.execute(payers_sql)
            payers = [r["payer_name"] for r in cur.fetchall()]
        return {
            "total_policies": int(row["total_policies"]),
            "total_payers": int(row["total_payers"]),
            "uploaded_count": int(row["uploaded_count"]),
            "processing_count": int(row["processing_count"]),
            "extracted_count": int(row["extracted_count"]),
            "pending_review_count": int(row["pending_review_count"]),
            "verified_count": int(row["verified_count"]),
            "failed_count": int(row["failed_count"]),
            "scanned_count": int(row["scanned_count"]),
            "total_pages": int(row["total_pages"]),
            "total_segments": total_segments,
            "payers": payers,
        }

    def fetch_policy_audit_events(self, document_id: str, limit: int = 50) -> List[dict]:
        sql = """
        SELECT id, action, status, bill_hash, block_index, actor, detail, created_at
        FROM audit_log
        WHERE detail LIKE %s
        ORDER BY created_at DESC
        LIMIT %s;
        """
        with self._db._cursor() as cur:
            cur.execute(sql, (f"%[{document_id}]%", limit))
            return [_serialize_row(r) for r in cur.fetchall() if r is not None]

    # ── Phase 3: Extracted metadata ────────────────────────────────────────

    def upsert_extracted_metadata(self, document_id: str, meta: dict) -> dict:
        sql = """
        INSERT INTO policy_extracted_metadata (
            document_id, detected_payer_name, detected_policy_name,
            detected_policy_number, detected_policy_version,
            detected_effective_date, detected_expiration_date,
            policy_category, applicable_plan, geographic_applicability,
            extraction_method, source_pages_json, updated_at
        ) VALUES (
            %(document_id)s, %(detected_payer_name)s, %(detected_policy_name)s,
            %(detected_policy_number)s, %(detected_policy_version)s,
            %(detected_effective_date)s, %(detected_expiration_date)s,
            %(policy_category)s, %(applicable_plan)s, %(geographic_applicability)s,
            %(extraction_method)s, %(source_pages_json)s::jsonb, NOW()
        )
        ON CONFLICT (document_id) DO UPDATE SET
            detected_payer_name      = EXCLUDED.detected_payer_name,
            detected_policy_name     = EXCLUDED.detected_policy_name,
            detected_policy_number   = EXCLUDED.detected_policy_number,
            detected_policy_version  = EXCLUDED.detected_policy_version,
            detected_effective_date  = EXCLUDED.detected_effective_date,
            detected_expiration_date = EXCLUDED.detected_expiration_date,
            policy_category          = EXCLUDED.policy_category,
            applicable_plan          = EXCLUDED.applicable_plan,
            geographic_applicability = EXCLUDED.geographic_applicability,
            extraction_method        = EXCLUDED.extraction_method,
            source_pages_json        = EXCLUDED.source_pages_json,
            updated_at               = NOW()
        RETURNING *;
        """
        payload = {
            "document_id": document_id,
            "detected_payer_name": meta.get("detected_payer_name"),
            "detected_policy_name": meta.get("detected_policy_name"),
            "detected_policy_number": meta.get("detected_policy_number"),
            "detected_policy_version": meta.get("detected_policy_version"),
            "detected_effective_date": meta.get("detected_effective_date"),
            "detected_expiration_date": meta.get("detected_expiration_date"),
            "policy_category": meta.get("policy_category"),
            "applicable_plan": meta.get("applicable_plan"),
            "geographic_applicability": meta.get("geographic_applicability"),
            "extraction_method": meta.get("extraction_method", "deterministic"),
            "source_pages_json": json.dumps(meta.get("source_pages") or {}),
        }
        with self._db._cursor() as cur:
            cur.execute(sql, payload)
            row = _serialize_row(cur.fetchone()) or dict(payload)
            if "source_pages_json" in row:
                raw_sp = row.pop("source_pages_json")
                row["source_pages"] = json.loads(raw_sp) if isinstance(raw_sp, str) else (raw_sp or {})
            return row

    def fetch_extracted_metadata(self, document_id: str) -> Optional[dict]:
        sql = "SELECT * FROM policy_extracted_metadata WHERE document_id = %s;"
        with self._db._cursor() as cur:
            cur.execute(sql, (document_id,))
            row = _serialize_row(cur.fetchone())
            if row is not None and "source_pages_json" in row:
                raw_sp = row.pop("source_pages_json")
                row["source_pages"] = json.loads(raw_sp) if isinstance(raw_sp, str) else (raw_sp or {})
            return row

    # ── Phase 3: Clauses, evidence, conditions ─────────────────────────────

    def replace_policy_clauses(self, document_id: str, clauses: List[dict]) -> List[dict]:
        """Atomically replace all clauses, evidence, and conditions for a document."""
        delete_sql = "DELETE FROM policy_clauses WHERE document_id = %s;"
        insert_clause_sql = """
        INSERT INTO policy_clauses (
            clause_id, document_id, version_id, category, procedure_name,
            coverage_status, drg_codes_json, procedure_codes_json, diagnosis_codes_json,
            prior_authorization, precertification_required, referral_required, emergency_exception,
            reimbursement_limit, min_reimbursement, reimbursement_pct,
            deductible, copayment, coinsurance_pct, currency, limit_type,
            submission_deadline_days, length_of_stay_days, frequency_limit, age_restriction,
            medical_necessity_required, required_documentation_json, exceptions_json,
            source_page, source_text, extraction_method,
            validation_status, validation_flags_json, review_status
        ) VALUES (
            %(clause_id)s, %(document_id)s, %(version_id)s, %(category)s, %(procedure_name)s,
            %(coverage_status)s, %(drg_codes_json)s::jsonb, %(procedure_codes_json)s::jsonb, %(diagnosis_codes_json)s::jsonb,
            %(prior_authorization)s, %(precertification_required)s, %(referral_required)s, %(emergency_exception)s,
            %(reimbursement_limit)s, %(min_reimbursement)s, %(reimbursement_pct)s,
            %(deductible)s, %(copayment)s, %(coinsurance_pct)s, %(currency)s, %(limit_type)s,
            %(submission_deadline_days)s, %(length_of_stay_days)s, %(frequency_limit)s, %(age_restriction)s,
            %(medical_necessity_required)s, %(required_documentation_json)s::jsonb, %(exceptions_json)s::jsonb,
            %(source_page)s, %(source_text)s, %(extraction_method)s,
            %(validation_status)s, %(validation_flags_json)s::jsonb, %(review_status)s
        );
        """
        insert_evidence_sql = """
        INSERT INTO clause_evidence (
            clause_id, page_number, segment_id, section_heading,
            quoted_text, bbox_json, match_type
        ) VALUES (
            %(clause_id)s, %(page_number)s, %(segment_id)s, %(section_heading)s,
            %(quoted_text)s, %(bbox_json)s::jsonb, %(match_type)s
        );
        """
        insert_condition_sql = """
        INSERT INTO clause_conditions (
            clause_id, condition_type, description,
            operator, threshold_value, threshold_unit
        ) VALUES (
            %(clause_id)s, %(condition_type)s, %(description)s,
            %(operator)s, %(threshold_value)s, %(threshold_unit)s
        );
        """

        stored: List[dict] = []
        with self._db._cursor() as cur:
            cur.execute(delete_sql, (document_id,))
            for c in clauses:
                params = {
                    "clause_id": c["clause_id"],
                    "document_id": document_id,
                    "version_id": c.get("version_id"),
                    "category": c["category"],
                    "procedure_name": c.get("procedure_name"),
                    "coverage_status": c["coverage_status"],
                    "drg_codes_json": json.dumps(c.get("drg_codes") or []),
                    "procedure_codes_json": json.dumps(c.get("procedure_codes") or []),
                    "diagnosis_codes_json": json.dumps(c.get("diagnosis_codes") or []),
                    "prior_authorization": c.get("prior_authorization"),
                    "precertification_required": c.get("precertification_required"),
                    "referral_required": c.get("referral_required"),
                    "emergency_exception": c.get("emergency_exception"),
                    "reimbursement_limit": c.get("reimbursement_limit"),
                    "min_reimbursement": c.get("min_reimbursement"),
                    "reimbursement_pct": c.get("reimbursement_pct"),
                    "deductible": c.get("deductible"),
                    "copayment": c.get("copayment"),
                    "coinsurance_pct": c.get("coinsurance_pct"),
                    "currency": c.get("currency"),
                    "limit_type": c.get("limit_type"),
                    "submission_deadline_days": c.get("submission_deadline_days"),
                    "length_of_stay_days": c.get("length_of_stay_days"),
                    "frequency_limit": c.get("frequency_limit"),
                    "age_restriction": c.get("age_restriction"),
                    "medical_necessity_required": c.get("medical_necessity_required"),
                    "required_documentation_json": json.dumps(c.get("required_documentation") or []),
                    "exceptions_json": json.dumps(c.get("exceptions") or []),
                    "source_page": c.get("source_page"),
                    "source_text": c.get("source_text") or "",
                    "extraction_method": c.get("extraction_method", "deterministic"),
                    "validation_status": c.get("validation_status", "requires_review"),
                    "validation_flags_json": json.dumps(c.get("validation_flags") or []),
                    "review_status": c.get("review_status", "pending"),
                }
                cur.execute(insert_clause_sql, params)
                for ev in c.get("evidence") or []:
                    cur.execute(
                        insert_evidence_sql,
                        {
                            "clause_id": c["clause_id"],
                            "page_number": ev["page_number"],
                            "segment_id": ev.get("segment_id"),
                            "section_heading": ev.get("section_heading"),
                            "quoted_text": ev.get("quoted_text") or "",
                            "bbox_json": json.dumps(ev["bbox"]) if ev.get("bbox") is not None else None,
                            "match_type": ev.get("match_type", "exact"),
                        },
                    )
                for cond in c.get("conditions") or []:
                    cur.execute(
                        insert_condition_sql,
                        {
                            "clause_id": c["clause_id"],
                            "condition_type": cond.get("condition_type", "coverage"),
                            "description": cond["description"],
                            "operator": cond.get("operator"),
                            "threshold_value": cond.get("threshold_value"),
                            "threshold_unit": cond.get("threshold_unit"),
                        },
                    )
                stored.append(dict(c))
        return stored

    def _hydrate_clause_row(self, cur: Any, row: dict) -> dict:
        item = _serialize_row(row) or {}
        json_map = {
            "drg_codes_json": "drg_codes",
            "procedure_codes_json": "procedure_codes",
            "diagnosis_codes_json": "diagnosis_codes",
            "required_documentation_json": "required_documentation",
            "exceptions_json": "exceptions",
            "validation_flags_json": "validation_flags",
        }
        for src_col, dst_key in json_map.items():
            raw = item.pop(src_col, None)
            if isinstance(raw, str):
                try:
                    item[dst_key] = json.loads(raw)
                except ValueError:
                    item[dst_key] = []
            else:
                item[dst_key] = raw if isinstance(raw, list) else []

        for num_key in (
            "reimbursement_limit", "min_reimbursement", "reimbursement_pct",
            "deductible", "copayment", "coinsurance_pct",
        ):
            if item.get(num_key) is not None:
                item[num_key] = float(item[num_key])

        cid = item["clause_id"]
        cur.execute(
            """
            SELECT evidence_id, page_number, segment_id, section_heading,
                   quoted_text, bbox_json, match_type
            FROM clause_evidence WHERE clause_id = %s ORDER BY evidence_id ASC;
            """,
            (cid,),
        )
        ev_list = []
        for er in cur.fetchall():
            ed = _serialize_row(er) or {}
            ed["bbox"] = ed.pop("bbox_json", None)
            ev_list.append(ed)
        item["evidence"] = ev_list

        cur.execute(
            """
            SELECT condition_id, condition_type, description,
                   operator, threshold_value, threshold_unit
            FROM clause_conditions WHERE clause_id = %s ORDER BY condition_id ASC;
            """,
            (cid,),
        )
        cond_list = []
        for cr in cur.fetchall():
            cd = _serialize_row(cr) or {}
            if cd.get("threshold_value") is not None:
                cd["threshold_value"] = float(cd["threshold_value"])
            cond_list.append(cd)
        item["conditions"] = cond_list
        return item

    def fetch_clauses(
        self,
        *,
        document_id: Optional[str] = None,
        payer_name: Optional[str] = None,
        category: Optional[str] = None,
        coverage_status: Optional[str] = None,
        review_status: Optional[str] = None,
        validation_status: Optional[str] = None,
        drg_code: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Tuple[List[dict], int]:
        where: List[str] = []
        params: List[Any] = []

        if document_id:
            where.append("c.document_id = %s")
            params.append(document_id)
        if payer_name:
            where.append("LOWER(d.payer_name) = LOWER(%s)")
            params.append(payer_name.strip())
        if category:
            where.append("c.category = %s")
            params.append(category.strip().lower())
        if coverage_status:
            where.append("c.coverage_status = %s")
            params.append(coverage_status.strip().lower())
        if review_status:
            where.append("c.review_status = %s")
            params.append(review_status.strip().lower())
        if validation_status:
            where.append("c.validation_status = %s")
            params.append(validation_status.strip().lower())
        if drg_code:
            where.append("c.drg_codes_json @> %s::jsonb")
            params.append(json.dumps([drg_code.strip().upper()]))
        if search:
            pattern = f"%{search.strip()}%"
            where.append(
                "(COALESCE(c.procedure_name, '') ILIKE %s OR c.source_text ILIKE %s "
                "OR d.policy_name ILIKE %s OR d.payer_name ILIKE %s OR c.clause_id ILIKE %s)"
            )
            params.extend([pattern, pattern, pattern, pattern, pattern])

        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        count_sql = f"""
        SELECT COUNT(*) AS total
        FROM policy_clauses c
        JOIN policy_documents d ON c.document_id = d.document_id
        {where_sql};
        """
        data_sql = f"""
        SELECT c.*, d.payer_name, d.policy_name
        FROM policy_clauses c
        JOIN policy_documents d ON c.document_id = d.document_id
        {where_sql}
        ORDER BY c.document_id ASC, COALESCE(c.source_page, 999999) ASC, c.clause_id ASC
        LIMIT %s OFFSET %s;
        """
        with self._db._cursor() as cur:
            cur.execute(count_sql, tuple(params))
            total = int(cur.fetchone()["total"])
            cur.execute(data_sql, tuple(params + [limit, offset]))
            rows = cur.fetchall()
            clauses = [self._hydrate_clause_row(cur, r) for r in rows]
        return clauses, total

    def fetch_clause_by_id(self, clause_id: str) -> Optional[dict]:
        sql = """
        SELECT c.*, d.payer_name, d.policy_name
        FROM policy_clauses c
        JOIN policy_documents d ON c.document_id = d.document_id
        WHERE c.clause_id = %s;
        """
        with self._db._cursor() as cur:
            cur.execute(sql, (clause_id,))
            row = cur.fetchone()
            return self._hydrate_clause_row(cur, row) if row else None

    def count_clauses_for_document(self, document_id: str) -> int:
        sql = "SELECT COUNT(*) AS n FROM policy_clauses WHERE document_id = %s;"
        with self._db._cursor() as cur:
            cur.execute(sql, (document_id,))
            return int(cur.fetchone()["n"])

    # ── Phase 3: Extraction cache ──────────────────────────────────────────

    def get_extraction_cache(self, cache_key: str) -> Optional[dict]:
        sql = "SELECT payload_json FROM policy_extraction_cache WHERE cache_key = %s;"
        with self._db._cursor() as cur:
            cur.execute(sql, (cache_key,))
            row = cur.fetchone()
            if not row:
                return None
            raw = row["payload_json"]
            if isinstance(raw, str):
                return json.loads(raw)
            return dict(raw) if raw is not None else None

    def set_extraction_cache(
        self,
        cache_key: str,
        document_hash: str,
        provider: str,
        model: str,
        prompt_version: str,
        payload: dict,
    ) -> None:
        sql = """
        INSERT INTO policy_extraction_cache (
            cache_key, document_hash, provider, model, prompt_version, payload_json
        ) VALUES (%s, %s, %s, %s, %s, %s::jsonb)
        ON CONFLICT (cache_key) DO UPDATE SET
            payload_json = EXCLUDED.payload_json,
            created_at   = NOW();
        """
        with self._db._cursor() as cur:
            cur.execute(
                sql,
                (cache_key, document_hash, provider, model, prompt_version, json.dumps(payload)),
            )

    # ── Phase 4: Review, Edit, Revisions ───────────────────────────────────

    def update_clause_fields(
        self,
        clause_id: str,
        updates: dict,
        *,
        reviewer_id: str,
        review_status: str,
        comment: Optional[str] = None,
    ) -> Optional[dict]:
        """Update clause fields dynamically (allowlisted columns only)."""
        col_map = {
            "category": ("category", False),
            "procedure_name": ("procedure_name", False),
            "coverage_status": ("coverage_status", False),
            "drg_codes": ("drg_codes_json", True),
            "prior_authorization": ("prior_authorization", False),
            "precertification_required": ("precertification_required", False),
            "referral_required": ("referral_required", False),
            "emergency_exception": ("emergency_exception", False),
            "reimbursement_limit": ("reimbursement_limit", False),
            "min_reimbursement": ("min_reimbursement", False),
            "reimbursement_pct": ("reimbursement_pct", False),
            "deductible": ("deductible", False),
            "copayment": ("copayment", False),
            "coinsurance_pct": ("coinsurance_pct", False),
            "currency": ("currency", False),
            "limit_type": ("limit_type", False),
            "submission_deadline_days": ("submission_deadline_days", False),
            "length_of_stay_days": ("length_of_stay_days", False),
            "frequency_limit": ("frequency_limit", False),
            "age_restriction": ("age_restriction", False),
            "medical_necessity_required": ("medical_necessity_required", False),
            "required_documentation": ("required_documentation_json", True),
            "exceptions": ("exceptions_json", True),
        }
        set_parts: List[str] = [
            "review_status = %(review_status)s",
            "reviewer_id = %(reviewer_id)s",
            "reviewed_at = NOW()",
            "updated_at = NOW()",
        ]
        params: Dict[str, Any] = {
            "clause_id": clause_id,
            "review_status": review_status,
            "reviewer_id": reviewer_id,
        }
        if comment is not None:
            set_parts.append("review_comment = %(review_comment)s")
            params["review_comment"] = comment

        for key, value in updates.items():
            if key not in col_map:
                continue
            col, is_json = col_map[key]
            param_name = f"u_{key}"
            if is_json:
                set_parts.append(f"{col} = %({param_name})s::jsonb")
                params[param_name] = json.dumps(value)
            else:
                set_parts.append(f"{col} = %({param_name})s")
                params[param_name] = value

        sql = f"""
        UPDATE policy_clauses
        SET {', '.join(set_parts)}
        WHERE clause_id = %(clause_id)s
        RETURNING clause_id;
        """
        with self._db._cursor() as cur:
            cur.execute(sql, params)
            if cur.fetchone() is None:
                return None
        return self.fetch_clause_by_id(clause_id)

    def insert_policy_review(
        self,
        *,
        clause_id: str,
        document_id: str,
        action: str,
        reviewer_id: str,
        comment: Optional[str],
        previous_snapshot: Optional[dict],
        new_snapshot: Optional[dict],
    ) -> dict:
        sql = """
        INSERT INTO policy_reviews (
            clause_id, document_id, action, reviewer_id,
            comment, previous_snapshot, new_snapshot
        ) VALUES (
            %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb
        )
        RETURNING *;
        """
        with self._db._cursor() as cur:
            cur.execute(
                sql,
                (
                    clause_id,
                    document_id,
                    action,
                    reviewer_id,
                    comment,
                    json.dumps(previous_snapshot) if previous_snapshot is not None else None,
                    json.dumps(new_snapshot) if new_snapshot is not None else None,
                ),
            )
            row = _serialize_row(cur.fetchone()) or {}
            for k in ("previous_snapshot", "new_snapshot"):
                if isinstance(row.get(k), str):
                    row[k] = json.loads(row[k])
            return row

    def fetch_clause_revisions(self, clause_id: str) -> List[dict]:
        sql = """
        SELECT * FROM policy_reviews
        WHERE clause_id = %s
        ORDER BY created_at DESC, review_id DESC;
        """
        with self._db._cursor() as cur:
            cur.execute(sql, (clause_id,))
            rows = []
            for r in cur.fetchall():
                item = _serialize_row(r) or {}
                for k in ("previous_snapshot", "new_snapshot"):
                    if isinstance(item.get(k), str):
                        item[k] = json.loads(item[k])
                rows.append(item)
            return rows

    def fetch_clause_review_counts(self, document_id: str) -> dict:
        sql = """
        SELECT
            COUNT(*) AS total,
            COUNT(*) FILTER (WHERE review_status = 'pending') AS pending,
            COUNT(*) FILTER (WHERE review_status = 'approved') AS approved,
            COUNT(*) FILTER (WHERE review_status = 'rejected') AS rejected,
            COUNT(*) FILTER (WHERE review_status = 'edited') AS edited
        FROM policy_clauses
        WHERE document_id = %s;
        """
        with self._db._cursor() as cur:
            cur.execute(sql, (document_id,))
            row = dict(cur.fetchone())
            return {k: int(v or 0) for k, v in row.items()}

    # ── Phase 5: Comparisons ───────────────────────────────────────────────

    def insert_policy_comparison(self, comp: dict) -> dict:
        sql = """
        INSERT INTO policy_comparisons (
            comparison_id, policy_ids_json, procedure_query, drg_code_query,
            matrix_json, warnings_json, summary_text, latency_ms, created_by
        ) VALUES (
            %(comparison_id)s, %(policy_ids_json)s::jsonb, %(procedure_query)s, %(drg_code_query)s,
            %(matrix_json)s::jsonb, %(warnings_json)s::jsonb, %(summary_text)s, %(latency_ms)s, %(created_by)s
        )
        RETURNING *;
        """
        payload = {
            "comparison_id": comp["comparison_id"],
            "policy_ids_json": json.dumps(comp["policy_ids"]),
            "procedure_query": comp.get("procedure"),
            "drg_code_query": comp.get("drg_code"),
            "matrix_json": json.dumps(comp["matrix"]),
            "warnings_json": json.dumps(comp.get("compatibility_warnings") or []),
            "summary_text": comp["summary"],
            "latency_ms": comp.get("latency_ms"),
            "created_by": comp.get("created_by"),
        }
        with self._db._cursor() as cur:
            cur.execute(sql, payload)
            return _serialize_row(cur.fetchone()) or payload

    def fetch_policy_comparisons(self, limit: int = 30) -> List[dict]:
        sql = "SELECT * FROM policy_comparisons ORDER BY created_at DESC LIMIT %s;"
        with self._db._cursor() as cur:
            cur.execute(sql, (limit,))
            rows = []
            for r in cur.fetchall():
                item = _serialize_row(r) or {}
                item["policy_ids"] = json.loads(item.pop("policy_ids_json")) if isinstance(item.get("policy_ids_json"), str) else item.pop("policy_ids_json", [])
                item["matrix"] = json.loads(item.pop("matrix_json")) if isinstance(item.get("matrix_json"), str) else item.pop("matrix_json", [])
                item["compatibility_warnings"] = json.loads(item.pop("warnings_json")) if isinstance(item.get("warnings_json"), str) else item.pop("warnings_json", [])
                item["procedure"] = item.pop("procedure_query", None)
                item["drg_code"] = item.pop("drg_code_query", None)
                item["summary"] = item.pop("summary_text", "")
                rows.append(item)
            return rows

    def fetch_policy_comparison_by_id(self, comparison_id: str) -> Optional[dict]:
        sql = "SELECT * FROM policy_comparisons WHERE comparison_id = %s;"
        with self._db._cursor() as cur:
            cur.execute(sql, (comparison_id,))
            r = cur.fetchone()
            if not r:
                return None
            item = _serialize_row(r) or {}
            item["policy_ids"] = json.loads(item.pop("policy_ids_json")) if isinstance(item.get("policy_ids_json"), str) else item.pop("policy_ids_json", [])
            item["matrix"] = json.loads(item.pop("matrix_json")) if isinstance(item.get("matrix_json"), str) else item.pop("matrix_json", [])
            item["compatibility_warnings"] = json.loads(item.pop("warnings_json")) if isinstance(item.get("warnings_json"), str) else item.pop("warnings_json", [])
            item["procedure"] = item.pop("procedure_query", None)
            item["drg_code"] = item.pop("drg_code_query", None)
            item["summary"] = item.pop("summary_text", "")
            return item

    # ── Phase 6: Claim Validations ─────────────────────────────────────────

    def insert_validation_results(self, results: List[dict]) -> None:
        sql = """
        INSERT INTO policy_validation_results (
            validation_id, claim_id, document_id, policy_version,
            rule_id, rule_result, risk_severity, explanation,
            clause_id, source_page, source_evidence, recommended_action, actor_id
        ) VALUES (
            %(validation_id)s, %(claim_id)s, %(document_id)s, %(policy_version)s,
            %(rule_id)s, %(rule_result)s, %(risk_severity)s, %(explanation)s,
            %(clause_id)s, %(source_page)s, %(source_evidence)s, %(recommended_action)s, %(actor_id)s
        );
        """
        with self._db._cursor() as cur:
            for r in results:
                cur.execute(
                    sql,
                    {
                        "validation_id": r["validation_id"],
                        "claim_id": r["claim_id"],
                        "document_id": r.get("policy_id"),
                        "policy_version": r.get("policy_version"),
                        "rule_id": r["rule_id"],
                        "rule_result": r["rule_result"],
                        "risk_severity": r["risk_severity"],
                        "explanation": r["explanation"],
                        "clause_id": r.get("clause_id"),
                        "source_page": r.get("source_page"),
                        "source_evidence": r.get("source_evidence"),
                        "recommended_action": r["recommended_action"],
                        "actor_id": r.get("actor_id"),
                    },
                )

    def fetch_validation_results_for_claim(self, claim_id: str) -> List[dict]:
        sql = """
        SELECT * FROM policy_validation_results
        WHERE claim_id = %s
        ORDER BY created_at DESC;
        """
        with self._db._cursor() as cur:
            cur.execute(sql, (claim_id,))
            rows = []
            for r in cur.fetchall():
                item = _serialize_row(r) or {}
                item["policy_id"] = item.pop("document_id", None)
                rows.append(item)
            return rows
