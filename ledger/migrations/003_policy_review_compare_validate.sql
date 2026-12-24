-- Migration 003: Analyst Review, Cross-Payer Comparison & Claim Validation (Phases 4-6)
-- Safe, idempotent migration — does not alter or drop any existing tables.

-- 1. Clause Review / Revision History (Phase 4)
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

-- 2. Cross-Payer Policy Comparisons (Phase 5)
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

-- 3. Policy-Based Claim Validation Results (Phase 6)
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
