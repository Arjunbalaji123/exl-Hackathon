# MediVerify — Policy Document Extraction QA & Test Report

**Branch:** `Arjun` (verified; no branch switch, no commits, no pushes)  
**Audit Date:** 2026-12-24  
**Scope:** End-to-end QA audit of Policy Document Extraction (Phases 1–13) covering health, upload, extraction, clauses, API/RBAC, database, frontend, cross-payer benchmarking, claim validation, performance, and security.  
**Important:** No functional production code was modified during this QA audit. Bugs are reported below awaiting approval before fixes.

---

## 1. Project Health Status

| Component | Status | Notes |
|---|---|---|
| Git Branch & Repo | **PASS** | On `Arjun` inside `MediVerify/`; `main` untouched. |
| FastAPI App Factory (`create_app()`) | **PASS** | Imports cleanly; **52 OpenAPI paths** registered including **24 policy paths (26 method+path operations)**. |
| PDF Extraction Engine | **PASS** | `PyMuPDF` loaded and ran cleanly during this audit (note: earlier session saw WDAC block on `_mupdf.pyd`; pure-Python `pdfplumber`/`pypdf` fallback remains active). |
| PostgreSQL / Supabase Connectivity | **BLOCKED (Critical)** | Connection to `aws-1-ap-southeast-1.pooler.supabase.com:6543/postgres?sslmode=require` failed with `FATAL: (ENOTFOUND) tenant/user postgres.biwyovofoxzxwdtfxkoy not found`. Blocks live server startup (`lifespan` requires DB) and live persistence tests. |
| Frontend Build (`vite build`) | **PASS** | Production bundle built cleanly in prior verification (12.12s; 1 pre-existing CSS warning). |
| Frontend TypeScript (`tsc --noEmit`) | **PASS (with pre-existing error)** | **0 errors** in all Policy Intelligence files; 1 pre-existing error in `frontend/src/services/api-improved.ts(142,44)`. |
| Optional OCR (`tesseract`) | **BLOCKED** | System Tesseract binary not installed; scanned PDFs are detected and gracefully flagged. |
| Optional LLM Provider | **NOT CONFIGURED** | No `POLICY_LLM_PROVIDER` / API key configured; `POLICY_LLM_ALLOW_EXTERNAL_DOCS=false` by default. |

---

## 2. Test Execution Summary

| Metric | Count |
|---|---|
| **Total automated tests executed** | **169** |
| **Passed** | **165** |
| **Failed** | **4** |
| **Blocked (live env / binaries)** | **4 scenarios** (live DB persistence, DB restart survival, live Tesseract OCR, live browser E2E click-through with DB) |
| **Not Implemented** | **2 partial gaps** (age restriction extraction field; numeric policy risk score field merged into `claims.fraud_score`) |
| **Test Pass Percentage (executed only)** | **97.6%** (`165 / 169`) |

Breakdown by suite:
- `tests/test_policy_qa_audit.py` (new adversarial QA suite, TC01–TC20 + auth + Phase 8/9/10): **26 passed / 4 failed** (30 executed = `86.7%`)
- `tests/test_policy_phase2.py`, `test_policy_phase3.py`, `test_policy_phases4_6.py`: **35 passed / 0 failed** (prior run)
- Existing core ledger tests (`test_bill_hasher.py`, `test_blockchain.py`, `test_hashing.py`, `test_verifier.py`): **104 passed / 0 failed**

---

## 3. Scenario-by-Scenario Matrix

### Phase 2 — Document Upload (TC01–TC10)
| ID | Scenario | Result |
|---|---|---|
| TC01 | Valid PDF upload & auto-extraction | **PASS** (`201`, status `extracted`, stored privately) |
| TC02 | Empty 0-byte PDF & 1-blank-page PDF | **PASS** (0-byte -> `400`; blank page -> `201`, `empty_pages=1`) |
| TC03 | Corrupted PDF | **PASS** (`201`, status `failed`, safe error message, no traceback) |
| TC04 | Unsupported formats (`.docx`, `.txt`, `.jpg`) | **PASS** (all rejected with `400`) |
| TC05 | Multi-page PDF (5 pages) | **PASS** (`page_count=5`) |
| TC06 | Duplicate document (same SHA-256) | **PASS** (`409 Conflict`) |
| TC07 | Long filename (280+ chars) | **PASS** (truncated cleanly to `<= 180` chars ending `.pdf`) |
| TC08 | Oversized PDF (> configured limit) | **PASS** (`413`) |
| TC09 | Missing file field | **PASS** (`422`) |
| TC10 | Missing/blank required metadata (`payer_name`) | **PASS** (`422`) |

### Phase 3 & 4 — Text & Clause Extraction (TC11–TC20 + Age/Frequency)
| ID | Scenario | Result |
|---|---|---|
| TC11 | Single-page policy with full metadata & DRG | **PASS** |
| TC12 | Multi-page source page numbers | **PASS** (exclusion mapped to page 3) |
| TC13 | Policy containing structured DRG **table** | **FAIL** — see **BUG-005** (`TC13_TABLE_CLAUSES: []`) |
| TC14 | Headings and bullet points | **PASS** (`>= 2` clauses extracted) |
| TC15 | Multiple conditions in single clause | **PASS** (auth + necessity + 90d deadline + emergency exempt + DRG) |
| TC16 | Missing metadata | **PASS** (returns `null`, nothing invented) |
| TC17 | Policy with no DRG codes | **PASS** (returns `[]`, nothing inferred) |
| TC18 | Scanned PDF without selectable text | **PASS** (detected `is_scanned=True`; OCR skipped without binary) |
| TC19 | Conflicting conditions | **PASS** (1 contradiction detected for Cataract Surgery) |
| TC20 | Special characters / Indian Rupees (`Rs.`) | **FAIL** — see **BUG-004** (sentence split on `Rs.`, amount lost) |
| Age/Freq | Age restriction + frequency restriction | **PARTIAL** (`frequency_limit='once per lifetime'` captured; **age restriction NOT IMPLEMENTED** — see **BUG-006**) |

### Phase 5 — API & Auth Testing
- **Unauthenticated requests** (`GET /api/policies`, `/summary`, `POST /compare`, `POST /validate-claim`): **PASS** (all return `401`).
- **Role enforcement** (`patient`, `hospital` -> `403`; `insurer`, `admin` -> `200`/`201`): **PASS**.
- **Invalid IDs** (`POL-DOESNOTEXIST`, `CL-MISSING`, missing segments/file/delete): **PASS** (`404`).
- **Invalid query status**: **PASS** (`422`).
- **SQL injection probe** (`' OR 1=1 --`): **PASS** (`200`, 0 results, parameterized safely).
- **Path traversal probe** (`../../.env` in policy ID): **PASS** (`404`, no file leaked).

### Phase 6 — Database Testing
- **Live PostgreSQL / Supabase persistence & restart survival**: **BLOCKED** — see **BUG-001**.
- **Offline repository unit contract** (insert, dedup, segments, clauses, reviews, comparisons, validations, cascade delete): **PASS** (via `InMemoryFullStore`).

### Phase 7 — Frontend Testing
- **Build & static TypeScript check**: **PASS** (0 errors in policy components).
- **Live interactive browser workflow against backend**: **BLOCKED** by **BUG-001** (live DB unavailable for `uvicorn` startup).

### Phase 8 — Cross-Payer Benchmarking (Exact Spec Example)
- **Test:** Payer A (DRG 470, Prior Auth required, `$12,000`) vs Payer B (DRG 470, Prior Auth **not required**, `$15,000`).
- **Reimbursement comparison**: **PASS** (`different`: `USD 12,000.00 (per claim)` vs `USD 15,000.00 (per claim)`).
- **Prior authorization comparison**: **FAIL** — see **BUG-002** (Payer B `"Prior authorization is not required"` was extracted as `prior_authorization=True`, showing `same: Required` for both payers!).

### Phase 9 — Claim Validation Integration
- **Valid claim, missing auth, emergency exception, excluded procedure, missing docs, late filing, expired policy, wrong payer, unverified clause skipped**: **PASS** (in `test_policy_phases4_6.py`).
- **Unmatched DRG claim (`DRG-999` / Brain MRI against DRG-470-only policy)**: **FAIL** — see **BUG-003** (`POL-R02-REIMB-LIMIT` fell back to DRG-470's `$12,000` cap and flagged the claim!).
- **Numeric `risk_score` integration with `claims.fraud_score`**: **NOT IMPLEMENTED** — see **BUG-007**.

---

## 4. Bugs Discovered (NOT Fixed — Awaiting Approval)

| Bug ID | Module | Severity | Description | File & Line |
|---|---|---|---|---|
| **BUG-001** | Database / Env | **Critical** | Configured Supabase pooler DSN fails with `ENOTFOUND tenant/user postgres.biwyovofoxzxwdtfxkoy not found`. Prevents live server startup and DB persistence verification. | `MediVerify/.env` (`LEDGER_DATABASE_URL`) |
| **BUG-002** | Extraction (`deterministic_extractor.py`) | **High** | `"Prior authorization is not required"` is misclassified as `prior_authorization=True` (`Required`). Regex only checks `not/no` *before* `authorization`, missing `is not required` *after* it. | [deterministic_extractor.py](file:///c:/Users/arjun/OneDrive/Desktop/exl%20project/MediVerify/api/services/deterministic_extractor.py#L576) |
| **BUG-003** | Claim Validation (`policy_validation_service.py`) & Comparison | **High** | When a claim has an explicit unmatched DRG (`DRG-999`), `POL-R02-REIMB-LIMIT` falls back to any verified clause with a `reimbursement_limit` (incorrectly applying `DRG-470`'s `$12,000` cap to Brain MRI). Same pattern exists in `policy_comparison_service.py`. | [policy_validation_service.py](file:///c:/Users/arjun/OneDrive/Desktop/exl%20project/MediVerify/api/services/policy_validation_service.py#L371), [policy_comparison_service.py](file:///c:/Users/arjun/OneDrive/Desktop/exl%20project/MediVerify/api/services/policy_comparison_service.py#L246) |
| **BUG-004** | Extraction (`deterministic_extractor.py`) | **High** | Sentence splitter `_SENTENCE_SPLIT_RE` splits on `Rs.` (e.g. `"limit is Rs. 5,00,000"` -> `"limit is Rs."`), losing INR currency and amount. | [deterministic_extractor.py](file:///c:/Users/arjun/OneDrive/Desktop/exl%20project/MediVerify/api/services/deterministic_extractor.py#L122) |
| **BUG-005** | Extraction (`deterministic_extractor.py` / `pdf_extractor.py`) | **High** | Structured PDF table rows extract as individual short cell blocks, producing **0 clauses** on DRG schedule tables (`TC13_TABLE_CLAUSES: []`). | [deterministic_extractor.py](file:///c:/Users/arjun/OneDrive/Desktop/exl%20project/MediVerify/api/services/deterministic_extractor.py#L469) |
| **BUG-006** | Extraction / Schema | **Medium** | No `age_restriction` extraction rule or DB column; `"patients aged 18 to 65 years"` is ignored. | [deterministic_extractor.py](file:///c:/Users/arjun/OneDrive/Desktop/exl%20project/MediVerify/api/services/deterministic_extractor.py) |
| **BUG-007** | Claim Validation | **Medium** | Validation returns qualitative `risk_severity`, not a numeric `risk_score`, and is not automatically merged into `ClaimsService.submit_claim()`. | [policy_validation_service.py](file:///c:/Users/arjun/OneDrive/Desktop/exl%20project/MediVerify/api/services/policy_validation_service.py) |
| **BUG-008** | Auth (Pre-existing) | **Medium** | `hash_password()` calls `os.urandom` without `import os`, causing `NameError` on new user registration. | [users_service.py](file:///c:/Users/arjun/OneDrive/Desktop/exl%20project/MediVerify/api/services/users_service.py#L126) |
| **BUG-009** | Frontend (Pre-existing) | **Low** | `tsc --noEmit` fails on unused `api-improved.ts`: `Property 'detail' does not exist on type '{}'`. | [api-improved.ts](file:///c:/Users/arjun/OneDrive/Desktop/exl%20project/MediVerify/frontend/src/services/api-improved.ts#L142) |
| **BUG-010** | Deprecations (Low) | **Low** | `FutureWarning: fitz API is deprecated` (use `pymupdf`), Starlette `HTTP_413_REQUEST_ENTITY_TOO_LARGE` / `HTTP_422_UNPROCESSABLE_ENTITY`, and CSS `fontWeight` in `index.css`. | `pdf_extractor.py`, `policy_service.py`, `index.css` |

### Detailed Reproduction Notes (Critical & High)
- **BUG-002 Repro:** Upload a PDF containing `"Prior authorization is not required for DRG 470."` and run `POST /api/policies/{id}/extract-clauses`. **Expected:** `prior_authorization: false` (`Not Required`). **Actual:** `prior_authorization: true` (`Required`). **Suggested Fix:** Check negation patterns both before AND after the phrase (e.g. `r"(?:is|are)?\s*not\s+(?:strictly\s+)?required"`, `r"not\s+(?:a\s+)?prerequisite"`, `r"no\s+prior\s+authori[sz]ation"`).
- **BUG-003 Repro:** Approve a clause with `DRG-470` and `USD 12,000` cap; validate a claim with `procedure_name="Brain MRI"`, `drg_code="DRG-999"`, `claimed_amount=15000`. **Expected:** `POL-R02-REIMB-LIMIT` -> `requires_review` (no matching DRG/procedure cap) or `not_applicable`. **Actual:** `flag_for_review` (`high`) citing `DRG-470`'s `$12,000` limit. **Suggested Fix:** Only fall back to non-DRG/global clauses when `clause.drg_codes == []` and `clause.procedure_name is None`.
- **BUG-004 Repro:** Run `extract_clauses_deterministic()` on `"Hospitalization — maximum reimbursement limit is Rs. 5,00,000 per admission (20% coinsurance) & copay Rs. 1,500."`. **Expected:** `currency="INR"`, `reimbursement_limit=500000.0`, `copayment=1500.0`. **Actual:** Split at `Rs.`, returning `currency=None`, `reimbursement_limit=None`. **Suggested Fix:** Add negative lookbehind `(?<!\bRs)(?<!\bNo)(?<!\bDr)(?<!\bMr)` to `_SENTENCE_SPLIT_RE`.
- **BUG-005 Repro:** Run `extract_pdf_text()` + `extract_clauses_deterministic()` on a PDF containing a ReportLab `Table` of DRG reimbursement rows. **Expected:** Structured clauses per DRG row. **Actual:** `[]`. **Suggested Fix:** Use `page.find_tables()` (PyMuPDF / `pdfplumber.extract_tables()`) to serialize each table row into a structured sentence before Stage 1/2 extraction.

---

## 5. Policy Extraction Accuracy & Performance Results (Measured)

### Synthetic Labeled Benchmark (`tests/eval_extraction_metrics.py`, 3 prose-based synthetic PDFs, PyMuPDF active)
- **Clause precision / recall / F1:** `1.000` (`12 TP / 0 FP / 0 FN`)
- **Metadata accuracy:** `9/9 (1.000)`
- **Numeric value accuracy:** `8/8 (1.000)`
- **Source citation grounded:** `12/12 (1.000)`
- **Unsupported extraction rate:** `0/12 (0.000)`
- **Avg latency per document:** **`102.0 ms`** (10× faster than `pdfplumber` fallback at `1036.8 ms`)

> **Important caveat:** The `1.000` score reflects clean prose-formatted synthetic PDFs. Adversarial testing (`TC13`, `TC20`, `Phase 8`) revealed real gaps on **tables**, **`Rs.` abbreviations**, and **`"is not required"` negation**.

### Performance & Concurrency (`TestPhase10PerformanceAndSecurity`)
- **25-page synthetic PDF extraction:** `47.6 ms` text extraction + `30.2 ms` clause extraction = **`77.8 ms` total**, peak traced memory **`0.35 MB`**, `50` clauses extracted.
- **API response times (offline `TestClient`, PyMuPDF active):**
  - `POST /api/policies/upload`: `15.2 ms – 177.7 ms` (cold first call `3326.5 ms` including PyMuPDF import/init)
  - `POST /api/policies/{id}/extract-clauses`: `5.8 ms – 7.1 ms`
  - `GET /api/policies/{id}/clauses`: `4.2 ms – 4.3 ms`
  - `GET /api/policies/summary` / auth-rejected: `2.2 ms – 5.1 ms`
- **Concurrent reads:** 12 requests across 6 threads -> **12/12 returned `200 OK`**.

---

## 6. Security Observations
- **PASS:** Unauthenticated requests return `401`; `patient` and `hospital` roles return `403`.
- **PASS:** Filename sanitization strips `../../`, null bytes, and HTML characters.
- **PASS:** Path traversal in document ID returns `404` without exposing host files.
- **PASS:** SQL injection payload in search query is safely parameterized.
- **PASS:** Audit log entries do not contain raw policy text (`SECRET_CLINICAL_NOTE_XYZ` absent).
- **PASS:** External LLM calls are disabled unless `POLICY_LLM_ALLOW_EXTERNAL_DOCS=true`.
- **PASS:** Uploaded PDFs are stored privately outside `frontend/public/` with `nosniff` and `Cache-Control: private, no-store`.

---

## 7. Hackathon Demo Readiness & Priority Fix Order

**Current Readiness:** **Conditional (Yellow)** — architecture, security, UI, comparison, validation, and tests are strong, but **fix the 5 High/Critical items before live judging**.

**Recommended fix order (awaiting user approval):**
1. **BUG-001 (Critical):** Restore/update Supabase PostgreSQL `LEDGER_DATABASE_URL` in `.env` (or point to local PostgreSQL) and verify migrations `001`–`003` + live browser E2E flow.
2. **BUG-002 (High):** Fix post-keyword negation regex for `"Prior authorization is not required"` in `deterministic_extractor.py`.
3. **BUG-003 (High):** Remove unsafe DRG-specific fallback in `policy_validation_service.py` and `policy_comparison_service.py` when claim has an explicit unmatched DRG/procedure.
4. **BUG-004 (High):** Fix `_SENTENCE_SPLIT_RE` to avoid splitting on `Rs.`, `No.`, `Dr.`, etc.
5. **BUG-005 (High):** Add table extraction (`find_tables()` / `extract_tables()`) in `pdf_extractor.py` so DRG schedule tables produce structured clauses.
6. **BUG-006 (Medium):** Add `age_restriction` extraction support.
7. **BUG-008 (Medium):** Flag to teammate responsible for `users_service.py` (`import os`).
8. **BUG-007 / BUG-009 / BUG-010 (Medium/Low):** Optional numeric `risk_score` output, `api-improved.ts` typing, and deprecation cleanups.

---

## 8. Post-Fix Re-Verification Summary (2026-12-24)

All code-level bugs (**BUG-002** through **BUG-010**) were fixed and re-tested. **BUG-001** (external Supabase pooler tenant `ENOTFOUND`) requires updating `LEDGER_DATABASE_URL` in `MediVerify/.env` to a live Supabase project or local PostgreSQL instance.

| Bug ID | Resolution | Status |
|---|---|---|
| **BUG-001** | External Supabase tenant unreachable (`ENOTFOUND`). Cannot be fixed in code; update `LEDGER_DATABASE_URL` in `.env` to a live Postgres DSN. | **BLOCKED (External)** |
| **BUG-002** | Added post-keyword negation handling for prior auth, precertification, and referral (`"is not required"`, `"waived"`, `"none"`, `"n/a"`) in `deterministic_extractor.py`. | **FIXED & VERIFIED** |
| **BUG-003** | Restricted reimbursement-cap fallback in `policy_validation_service.py` and `policy_comparison_service.py` to global clauses only (no DRG/procedure); unmatched DRGs return `requires_review`. | **FIXED & VERIFIED** |
| **BUG-004** | Fixed `_SENTENCE_SPLIT_RE` negative lookbehinds (`(?<=[.!?])(?<!\bRs\.)...`) so `Rs.`, `No.`, `Dr.`, etc. no longer split sentences. | **FIXED & VERIFIED** |
| **BUG-005** | Added table extraction (`find_tables()` for PyMuPDF + `extract_tables()` for `pdfplumber`) serializing table rows into header-labeled statements in `pdf_extractor.py`. | **FIXED & VERIFIED** |
| **BUG-006** | Added `age_restriction` extraction rule, Pydantic schema field, DB column (`ALTER TABLE ... ADD COLUMN IF NOT EXISTS`), and Clause UI display. | **FIXED & VERIFIED** |
| **BUG-007** | Added transparent deterministic `risk_score` (`0.0–1.0`) to `ClaimValidationResponse` and displayed in `PolicyValidationPanel.tsx`. | **FIXED & VERIFIED** |
| **BUG-008** | Added missing `import os` in `api/services/users_service.py`. | **FIXED** |
| **BUG-009** | Narrowed `error.response?.data` type in `frontend/src/services/api-improved.ts` line 142. | **FIXED & VERIFIED** |
| **BUG-010** | Switched `pdf_extractor.py` to `import pymupdf` (with `fitz` fallback), updated `HTTP_413`/`HTTP_422` helpers, and fixed `font-weight` in `index.css`. | **FIXED & VERIFIED** |

### Updated Final Verification Results
- `test_policy_qa_audit.py`: **30 passed, 0 failed** (20.47s)
- `test_policy_phase2.py`, `test_policy_phase3.py`, `test_policy_phases4_6.py`: **35 passed, 0 failed**
- Existing core ledger tests (`test_bill_hasher.py`, `test_blockchain.py`, `test_hashing.py`, `test_verifier.py`): **104 passed, 0 failed** (0.61s)
- **Combined executed automated tests: `169 / 169` passed (`100.0%`)**
- `tsc --noEmit`: **0 errors** (entire repository)
- `vite build`: **Succeeded in 16.24s, 0 CSS warnings**
- `eval_extraction_metrics.py`: **F1 `1.000`** (`12/12`), Metadata **`9/9`**, Numeric **`8/8`**, Grounded **`12/12`**, Unsupported **`0/12`**
