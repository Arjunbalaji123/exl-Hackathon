-- Migration 001: Policy Intelligence & Document Extraction (Phase 2)
-- Safe, idempotent migration — does not alter or drop any existing tables.

-- 1. Policy Documents (metadata, storage ref, dedup hash, processing status)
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

-- 2. Policy Versions (tracks document versions & dates over time)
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

-- 3. Extracted Text Segments (page-by-page traceability + bounding boxes)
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

-- 4. Extraction Jobs (processing telemetry, retries, latency benchmarks)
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
