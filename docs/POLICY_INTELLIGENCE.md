# MediVerify — Policy Intelligence & Document Extraction Module

Branch: `Arjun` | Integrated inside the existing MediVerify FastAPI + PostgreSQL + React application.

## Architecture Overview

| Phase | Module | Key Files |
|---|---|---|
| 1 | Architecture & Schema Planning | `ledger/migrations/001..003_*.sql`, `ledger/policy_db.py` |
| 2 | Secure PDF Upload & Text Extraction | `api/services/policy_service.py`, `api/services/pdf_extractor.py`, `api/schemas/policies.py` |
| 3 | Hybrid Structured Clause Extraction | `api/services/deterministic_extractor.py`, `api/services/llm_extractor.py`, `api/services/clause_validator.py`, `api/services/clause_extraction_service.py` |
| 4 | Evidence Viewer & Analyst Verification | `api/services/policy_review_service.py`, `frontend/src/components/policy/PolicyEvidenceViewer.tsx` |
| 5 | Cross-Payer Policy Comparison | `api/services/policy_comparison_service.py`, `frontend/src/components/policy/PolicyComparisonPanel.tsx` |
| 6 | Policy-Based Claim Validation & Audit | `api/services/policy_validation_service.py`, `frontend/src/components/policy/PolicyValidationPanel.tsx` |
| 7 | Testing, Demo Fixtures & Docs | `tests/test_policy_phase2.py`, `tests/test_policy_phase3.py`, `tests/test_policy_phases4_6.py`, `tests/eval_extraction_metrics.py`, `scripts/generate_demo_policies.py` |

## Database Tables (Idempotent Migrations)

Auto-created on startup via `Database._init_schema()` → `init_policy_schema(cur)`. SQL files are also provided under `ledger/migrations/`:
- `001_policy_phase2.sql`: `policy_documents`, `policy_versions`, `policy_text_segments`, `extraction_jobs`
- `002_policy_clauses_phase3.sql`: `policy_extracted_metadata`, `policy_clauses`, `clause_evidence`, `clause_conditions`, `policy_extraction_cache`
- `003_policy_review_compare_validate.sql`: `policy_reviews`, `policy_comparisons`, `policy_validation_results`

Existing MediVerify tables (`ledger_blocks`, `audit_log`, `users`, `claims`, `bill_items`, `standard_pricing`) are **never altered or dropped**.

## API Endpoints (`/api/policies`, RBAC: `insurer` | `admin`)

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/api/policies/summary` | KPI overview counts |
| `POST` | `/api/policies/upload` | Single PDF upload + optional auto-extraction |
| `POST` | `/api/policies/upload-batch` | Multi-PDF batch upload |
| `GET` | `/api/policies` | Paginated, filtered document list |
| `GET` | `/api/policies/{policy_id}` | Metadata, versions, latest extraction job |
| `GET` | `/api/policies/{policy_id}/document` | Authenticated private PDF stream (`nosniff`, `private, no-store`) |
| `POST` | `/api/policies/{policy_id}/extract` | Re-run page-by-page PDF text extraction |
| `GET` | `/api/policies/{policy_id}/status` | Processing status & latest job metrics |
| `GET` | `/api/policies/{policy_id}/segments` | Paginated extracted text segments + bboxes |
| `GET` | `/api/policies/{policy_id}/history` | Versions, extraction jobs, policy audit trail |
| `DELETE` | `/api/policies/{policy_id}` | Delete policy metadata + private PDF file |
| `POST` | `/api/policies/{policy_id}/extract-clauses` | Run 3-stage hybrid clause extraction (cached) |
| `GET` | `/api/policies/{policy_id}/clauses` | Clauses for a policy (filterable) |
| `GET` | `/api/policies/clauses/all` | Cross-policy clause search |
| `GET` | `/api/policies/clauses/{clause_id}` | Single clause with evidence & conditions |
| `GET` | `/api/policies/{policy_id}/metadata` | Analyst-supplied vs auto-extracted metadata |
| `GET` | `/api/policies/{policy_id}/export` | Standardized JSON export |
| `PATCH` | `/api/policies/clauses/{clause_id}` | Edit clause values + record revision |
| `POST` | `/api/policies/clauses/{clause_id}/approve` | Approve clause for claim validation |
| `POST` | `/api/policies/clauses/{clause_id}/reject` | Reject clause |
| `GET` | `/api/policies/clauses/{clause_id}/revisions` | Full revision history |
| `POST` | `/api/policies/compare` | Compare 2+ policies across structured requirements |
| `GET` | `/api/policies/comparisons` | List saved comparison runs |
| `GET` | `/api/policies/comparisons/{id}/export` | Export comparison matrix as CSV |
| `POST` | `/api/policies/validate-claim` | Evaluate claim against verified clauses (advisory only) |
| `GET` | `/api/policies/validations/{claim_id}` | Fetch persisted validation results for a claim |

## Environment Variables

See `.env.example`:
- `POLICY_STORAGE_DIR` (default: `storage/policies` — gitignored, private)
- `POLICY_MAX_FILE_SIZE_MB` (default: `25`)
- `POLICY_OCR_ENABLED` (default: `false`; optional Tesseract fallback)
- `POLICY_LLM_PROVIDER` (`gemini` | `openai` | `anthropic` | empty for deterministic-only)
- `POLICY_LLM_API_KEY` (never commit)
- `POLICY_LLM_MODEL` (optional override)
- `POLICY_LLM_ALLOW_EXTERNAL_DOCS` (default: `false` — explicit opt-in required before sending text to external LLMs)

## Security Controls
- Extension, MIME, `%PDF-` magic-byte, empty-file, and configurable max-size checks.
- Filename sanitization, UUID server-side filenames, `.resolve().is_relative_to(storage_root)` path-traversal protection.
- SHA-256 duplicate detection (`409 Conflict`).
- Untrusted document text isolated in `<UNTRUSTED_POLICY_DOCUMENT>` delimiters to prevent prompt injection.
- External LLM calls disabled unless explicitly opted in.
- Tamper-evident audit events recorded via existing `AuditLogger` without logging raw PDF clause bodies.
- Claim validation uses **analyst-approved clauses only** and **never auto-denies claims**.

## PDF Engine Resilience
`api/services/pdf_extractor.py` uses **PyMuPDF (`fitz`)** as primary engine and automatically falls back to pure-Python **`pdfplumber` + `pypdf`** when PyMuPDF is unavailable or blocked by OS policies (e.g., Windows Smart App Control / WDAC).

## Hackathon Demo Workflow (Synthetic Data)
1. Generate 3 synthetic payer PDFs + sample claims:
   ```powershell
   .\.venv\Scripts\python.exe scripts/generate_demo_policies.py
   ```
2. Start backend & frontend and sign in as `insurer@healthclaim.com` or `admin@healthclaim.com`.
3. Open **Policy Intelligence** → **Upload** → upload the 3 PDFs from `demo_data/`.
4. Open **Clauses** → run **Extract Clauses** for each policy.
5. Open **Evidence Review** → verify source highlights, edit if needed, and **Approve** clauses.
6. Open **Compare** → select all 3 policies, filter by `Joint Replacement` / `DRG-470`, inspect matrix & export CSV/JSON.
7. Open **Validate Claim** → test `CLM-DEMO-001` (flagged: over limit + missing prior auth), `CLM-DEMO-002` (pass), and `CLM-DEMO-003` (critical exclusion flag).
8. Check **Audit Trail** for tamper-evident event records.

## Teammate Integration Notes
- Claims rules engine can query `PolicyValidationService.validate_claim()` or `POST /api/policies/validate-claim` as an advisory signal alongside existing price-deviation scoring.
- All frontend widgets live cleanly under `frontend/src/components/policy/` and reuse existing `api` Axios JWT interceptor and TanStack Query conventions.
