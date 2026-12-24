-- Migration 002: Structured Policy Clause Extraction (Phase 3)
-- Safe, idempotent migration — does not alter or drop any existing tables.

-- 1. Extracted Policy Metadata (side-by-side with analyst-supplied metadata)
CREATE TABLE IF NOT EXISTS policy_extracted_metadata (
    document_id             VARCHAR(64) PRIMARY KEY REFERENCES policy_documents(document_id) ON DELETE CASCADE,
    detected_payer_name     VARCHAR(256),
    detected_policy_name    VARCHAR(256),
    detected_policy_number  VARCHAR(128),
    detected_policy_version VARCHAR(64),
    detected_effective_date DATE,
    detected_expiration_date DATE,
    policy_category         VARCHAR(128),
    applicable_plan         VARCHAR(256),
    geographic_applicability VARCHAR(256),
    extraction_method       VARCHAR(32) NOT NULL DEFAULT 'deterministic',
    source_pages_json       JSONB,
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. Structured Policy Clauses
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

-- 3. Clause Evidence References (supports multiple source citations per clause)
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

-- 4. Clause Conditions & Exceptions (supports multiple conditions per clause)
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

-- 5. Extraction Cache (avoids redundant LLM API calls for identical inputs)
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
