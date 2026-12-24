# MediVerify — Authentication & Role-Based Login Test Report

**Branch:** `Arjun` (verified; no branch switch, no commits/pushes)  
**Date:** 2026-12-24  
**Actual Roles in MediVerify:** `patient`, `hospital`, `insurer`, `admin` *(Note: there is no `doctor` role in this repository.)*

---

## 1. Root Cause of the Login Issue

1. **Backend ignored portal role on login:** `UserLoginRequest` (`api/schemas/users.py`) only accepted `email` and `password`. `UsersService.login()` (`api/services/users_service.py`) issued a valid JWT for ANY matching email/password regardless of which role tab the user selected.
2. **Frontend omitted selected role on login:** `Login.tsx` called `authService.login(email, password)` without passing `userType`, allowing e.g. patient credentials entered on the Admin tab to log in successfully.
3. **No DB-vs-JWT role check or account active check:** `get_current_user()` (`api/dependencies.py`) did not verify `payload["user_type"] == user["user_type"]` or `user.is_active`.
4. **No server-side logout revocation:** `authService.logout()` only cleared `localStorage`, leaving issued JWTs valid until 24-hour expiry.
5. **Frontend trusted `localStorage.user` directly:** `ProtectedRoute` (`AppRouter.tsx`) never re-verified the token/role with the backend (`GET /api/auth/me`). Tampering with `localStorage.user.user_type` tricked client-side routing.
6. **Missing claim ownership check:** `GET /api/claims/{claim_id}` did not restrict `patient` / `hospital` callers to their own claims.
7. **Case-sensitive email lookup:** `fetch_user_by_email` used exact match instead of `LOWER(email)`.

---

## 2. Files Created & Modified

### Created
- `ledger/migrations/004_auth_strict_rbac.sql` — idempotent migration adding `is_active BOOLEAN NOT NULL DEFAULT TRUE`, `chk_users_user_type` constraint, and `idx_users_email_lower` unique index.
- `tests/test_auth_strict_rbac.py` — automated test suite covering TC01–TC20 and all 16 role × portal combinations.
- `docs/AUTHENTICATION_TEST_REPORT.md` — this report.

### Modified
- `api/schemas/users.py` — required `user_type` on `UserLoginRequest`, `min_length=1` on password, `is_active` on `UserInfo`.
- `api/services/users_service.py` — strict portal-role check, `is_active` check, case-insensitive email normalization, generic error message (`"Invalid credentials or access not permitted for this login portal."`), `jti` JWT claim, thread-safe server-side revocation (`revoke_jwt`, `is_jti_revoked`).
- `api/dependencies.py` — `get_current_user()` verifies `user_id` & `user_type` claims, DB existence, `is_active`, and exact match between JWT role claim and authoritative DB role.
- `api/routers/users.py` — added `GET /api/auth/me` and `POST /api/auth/logout`.
- `api/routers/claims.py` — added `patient_id`/`hospital_id` ownership check on `GET /api/claims/{claim_id}`.
- `ledger/db.py` — added `is_active` column to `users` DDL + idempotent `ALTER TABLE` / unique lower-email index in `_init_schema()`, case-insensitive `fetch_user_by_email()`.
- `scripts/run_local_demo.py` — matched case-insensitive email lookup in `LocalDemoDB`.
- `frontend/src/services/api.ts` — `login(email, password, userType)`, `verifySession()` via `GET /api/auth/me`, server-side `logout()`, global `401` interceptor clearing session and dispatching `auth-expired`.
- `frontend/src/pages/Login.tsx` — sends selected `userType`, clears form/error state when switching role tabs, inline error banner, never redirects before backend verification, role-neutral placeholder.
- `frontend/src/router/AppRouter.tsx` — `ProtectedRoute` uses backend-verified `currentUser` + token presence (removed unused `authService` import).
- `frontend/src/App.tsx` — calls `authService.verifySession()` on mount, listens for `auth-expired`, clears React Query cache on login/logout.
- `frontend/src/components/navigation/Navbar.tsx` — awaits server-side `authService.logout()`, navigates to `/login` with `replace: true`.

---

## 3. Authentication Logic Before vs. After

- **Before:** `email + password` → lookup → verify password → mint JWT with DB role (portal ignored; no `is_active` check; no `jti`/revocation; frontend trusted `localStorage`).
- **After:**
  1. Require `user_type` matching `ALLOWED_ROLES = {"patient", "hospital", "insurer", "admin"}` (else `403` generic message; missing field → `422`).
  2. Normalize email (`strip().lower()`) and fetch authoritative DB record.
  3. Verify password via PBKDF2-HMAC-SHA256 / legacy SHA-256 constant-time check (else `401` generic message — prevents account enumeration).
  4. Verify `is_active` is not `False` (else `403` generic message).
  5. Verify stored DB `user_type == requested portal_role` (else `403` generic message — **no token issued**).
  6. Mint HS256 JWT with `jti`, `user_id`, `email`, verified DB `user_type`, `iat`, `exp`.
  7. Every protected request verifies signature, expiry, `jti` not revoked, DB existence, `is_active`, and `payload.user_type == db.user_type`.

---

## 4. Role-Based Authentication Matrix (Verified Live & Automated)

| Credentials Role | Patient Portal | Hospital Portal | Insurer Portal | Admin Portal |
|---|---|---|---|---|
| **Patient** | **200 SUCCESS** | 403 DENIED | 403 DENIED | 403 DENIED |
| **Hospital** | 403 DENIED | **200 SUCCESS** | 403 DENIED | 403 DENIED |
| **Insurer** | 403 DENIED | 403 DENIED | **200 SUCCESS** | 403 DENIED |
| **Admin** | 403 DENIED | 403 DENIED | 403 DENIED | **200 SUCCESS** |

*(16 / 16 combinations verified both in `pytest` and live against `http://localhost:5173/api/auth/login`.)*

---

## 5. Database Changes (Migration `004_auth_strict_rbac.sql`)

Non-destructive, idempotent migration preserving all existing user records:
- Adds `is_active BOOLEAN NOT NULL DEFAULT TRUE` to `users`.
- Adds `CHECK (user_type IN ('patient', 'hospital', 'insurer', 'admin'))` constraint.
- Adds unique index on `LOWER(email)` to prevent duplicate-case collisions.

*Note:* Applying this migration to the live remote Supabase database is **BLOCKED** because the configured Supabase tenant returns `ENOTFOUND`.

---

## 6. Automated Test Results (`tests/test_auth_strict_rbac.py` — 30/30 PASSED)

| Test ID | Description | Expected | Actual | Status |
|---|---|---|---|---|
| TC01 | Correct credentials with matching role (all 4 roles) | 200 + JWT matching role | 200 + JWT matching role (4/4) | **PASS** |
| TC02 | Correct credentials with incorrect role (all 12 pairs) | 403 generic error, no token | 403 generic error, no token (12/12) | **PASS** |
| TC03 | Incorrect password | 401 generic error | 401 generic error | **PASS** |
| TC04 | Invalid user email | 401 generic error | 401 generic error | **PASS** |
| TC05 | Empty credentials | 422 | 422 | **PASS** |
| TC06 | Disabled account (`is_active=False`) | 403 generic error | 403 generic error | **PASS** |
| TC07 | Missing role field | 422 | 422 | **PASS** |
| TC08 | Invalid role (`doctor`, `superadmin`, `root`) | 403 generic error | 403 generic error | **PASS** |
| TC09 | Modified frontend role (`patient` creds + `admin` role) | 403, no token | 403, no token | **PASS** |
| TC10 | Modified JWT role claim (tampered signature & DB mismatch) | 401 | 401 (both cases) | **PASS** |
| TC11 | Expired JWT token | 401 | 401 | **PASS** |
| TC12 | Missing token | 401 / 403 | 401 / 403 | **PASS** |
| TC13 | Direct protected API access without auth | 401 / 403 | 401 / 403 | **PASS** |
| TC14 | Cross-patient claim access (`GET /api/claims/{id}`) | 403 | 403 | **PASS** |
| TC15 | Logout invalidates JWT server-side | 200 logout, 401 reuse | 200 logout, 401 reuse | **PASS** |
| TC16 | Login after logout with different role | 200 + new role | 200 + new role | **PASS** |
| TC17 | Duplicate email (case-insensitive) on registration | 409 Conflict | 409 Conflict | **PASS** |
| TC18 | Session refresh (`GET /api/auth/me`) | 200 authoritative DB user | 200 authoritative DB user | **PASS** |
| TC19 | Cross-role API access (`patient`/`insurer` vs admin/policy APIs) | 403 | 403 | **PASS** |
| TC20 | Sequential failed cross-role attempts then valid login | 403×3 then 200 | 403×3 then 200 | **PASS** |

- **TypeScript (`tsc --noEmit`):** Exit **0** — 0 errors.
- **Production build (`vite build`):** Succeeded cleanly.

---

## 7. Live End-to-End Results (localhost:5173 → localhost:8000)

Executed via Python `httpx` through the Vite dev proxy against the running servers:
- **16/16** login role × portal matrix checks passed (`200` on matching role, `403` on all 12 mismatches).
- All 4 roles passed full `login → GET /api/auth/me (200) → POST /api/auth/logout (200) → GET /api/auth/me with revoked token (401)`.
- Manual interactive browser back-button navigation was not automated via Playwright in this session (recommended quick visual check in browser).

---

## 8. Remaining Issues / Recommendations

1. **Supabase DB Connectivity (`ENOTFOUND`):** Update `LEDGER_DATABASE_URL` in `.env` and run `004_auth_strict_rbac.sql` (also auto-applied on server startup via `Database._init_schema()`).
2. **In-memory JWT revocation list:** Resets on server restart and isn't shared across multiple API worker processes. Move revoked `jti` entries to PostgreSQL or Redis for multi-instance production deployments.
3. **Self-registration role restriction:** Currently `POST /api/auth/register` still allows selecting any of the 4 roles (`patient`, `hospital`, `insurer`, `admin`) to match existing UI behavior; consider restricting public self-registration to `patient`/`hospital` and requiring admin provisioning for `insurer`/`admin` before production launch.
