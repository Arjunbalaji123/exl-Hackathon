# MediVerify

**Medical Claim Blockchain Ledger** — a full-stack medical insurance claim verification platform combining an append-only, SHA-256 hash-linked blockchain ledger, AI-assisted fraud detection, real-time WebSocket notifications, and a multi-role React dashboard.

[![Tests](https://img.shields.io/badge/tests-145%20passing-brightgreen)]()
[![Python](https://img.shields.io/badge/python-3.11%2B-blue)]()
[![Node](https://img.shields.io/badge/node-18%2B-blue)]()
[![License](https://img.shields.io/badge/license-MIT-lightgrey)]()

---

## Table of Contents

- [Overview](#overview)
- [Features](#features)
- [UI/UX Design System](#uiux-design-system)
- [Tech Stack](#tech-stack)
- [Project Structure](#project-structure)
- [Getting Started](#getting-started)
- [Environment Variables](#environment-variables)
- [Default Accounts](#default-accounts)
- [API Reference](#api-reference)
- [Security](#security)
- [Performance](#performance)
- [Database Schema](#database-schema)
- [Testing](#testing)
- [Deployment](#deployment)
- [Contributing](#contributing)
- [License](#license)

---

## Overview

MediVerify lets hospitals submit medical claims, insurers review and approve them against an immutable blockchain ledger, and patients track claim status in real time. Every approved claim is hashed and chained (SHA-256) to create a tamper-evident audit trail, while a rules-based fraud engine flags anomalous billing for human review — with an explainable-AI layer that lets patients contest flags with supporting evidence.

## Features

| Layer | Highlights |
|-------|-----------|
| **Blockchain Ledger** | Append-only, SHA-256 hash-linked blocks · tamper-evident audit trail · O(1) incremental verification |
| **Fraud Detection** | Per-claim fraud scoring with configurable rules · price deviation analysis · risk tiering (low / medium / high / critical) |
| **Explainable AI (XAI)** | Human-readable fraud-flag explanations · patients can submit evidence to dynamically overturn flags |
| **Role-Based Access** | Patient · Hospital · Insurer · Admin — each with scoped dashboards and permissions |
| **Real-Time Updates** | Native WebSocket push (`/ws/claims`) — instant status changes on approval/rejection |
| **REST API** | FastAPI with auto-generated OpenAPI docs (`/docs`, `/redoc`) · Pydantic-validated schemas |
| **Rate Limiting** | Token-bucket per-IP limiter · stricter sub-limit on auth endpoints |
| **Health Probes** | `/health`, `/health/db`, `/health/chain` — ready for Docker / Kubernetes / load balancers |
| **Structured Logging** | Text or JSON-lines mode for log aggregators (Loki / Datadog / CloudWatch) |
| **Background Audits** | Chain integrity scans run in a background thread without blocking HTTP responses |
| **Typed Config** | Pydantic `Settings` validates all environment variables at startup — fails fast |

### DRG price benchmark

Compares negotiated inpatient prices across hospitals and payers from public price files, with outlier
detection and plain-English explanations. Open `/benchmark`. See [pricing/README.md](pricing/README.md).

## UI/UX Design System

The frontend follows a high-trust, institutional design language suited to fintech/healthtech contexts.

**Visual language**
- **Palette:** Deep Teal `#0E4B43` (key accents) · Near-Navy Ink `#12232B` (typography, dark components) · Amber `#E2A33B` (primary CTAs only) · Canvas `#F7F9F8` (neutral backgrounds)
- **Typography:** `Space Grotesk` for headings, `Inter` for body/data-entry text, `JetBrains Mono` for hashes, claim IDs, and system parameters

**Key surfaces**
- **Landing page** — responsive marketing page with role-specific workflow breakdowns, an animated SVG blockchain illustration, and a validated "Request a Demo" lead-capture form
- **Dashboard shell** — shared `.dash-shell` layout across Hospital, Patient, Insurer, and Admin views, with a `.sidebar` navigation rail (active-state highlighting, live monospace block-verifier feed) and a `.dash-content` viewport (stat grids, risk badges, `.pro-table` listings); sign-out and branding centralized in a sticky global `Navbar`
- **Login portal** — centered card (max-width 540px) over a dot-grid deep-teal canvas with a radial glow, a "Back to Home" link, and a monospace footer noting the integrity algorithm in use

## Tech Stack

**Backend**
- Python 3.11+, FastAPI, Pydantic v2
- PostgreSQL with `psycopg2` (parameterized queries, `ThreadedConnectionPool`)
- PBKDF2-HMAC-SHA256 password hashing, HMAC-SHA256 JWTs
- Native WebSockets

**Frontend**

| Technology | Version | Purpose |
|-----------|---------|---------|
| React | 18.3 | UI framework |
| TypeScript | 6.x | Type safety |
| Vite | 5.x | Dev server & bundler |
| TailwindCSS | 4.x | Utility-first styling |
| TanStack Query | 5.x | Server state management & caching |
| React Router | 7.x | Client-side routing |
| Axios | 1.x | HTTP API client |
| Zod | 4.x | Runtime schema validation |
| Lucide React | 1.x | Icon library |
| React Toastify | 11.x | Toast notifications |
| Socket.IO Client | 4.x | WebSocket connection |

## Project Structure

```
mediverify/
├── backend/
│   ├── app/
│   │   ├── api/               # Route handlers (auth, claims, ledger, audit, provider)
│   │   ├── core/               # Settings, security, rate limiting
│   │   ├── db/                  # Connection pool, schema, migrations
│   │   ├── ledger/             # Blockchain, hashing, verification, cache
│   │   ├── fraud/               # Fraud scoring & rules engine
│   │   ├── models/              # Pydantic schemas
│   │   └── main.py             # FastAPI app entrypoint
│   ├── tests/                     # 145 tests (see Testing)
│   ├── .env.example
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── api/                 # api.ts — Axios client
│   │   ├── components/         # Shared UI components
│   │   ├── dashboards/         # Hospital / Patient / Insurer / Admin
│   │   ├── pages/                # Landing, Login
│   │   └── styles/              # Design tokens, .dash-shell, .pro-table
│   ├── package.json
│   └── vite.config.ts
└── README.md
```

## Getting Started

### Prerequisites

- Python **3.11+**
- Node.js **18+**
- PostgreSQL database (local or [Supabase](https://supabase.com))

### 1. Clone the repository

```bash
git clone https://github.com/<your-org>/mediverify.git
cd mediverify
```

### 2. Backend setup

```bash
cd backend
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env           # then fill in the values below
```

### 3. Run the backend API

```bash
uvicorn app.main:app --reload --port 8000
```

| URL | Description |
|-----|-------------|
| `http://localhost:8000/docs` | Interactive Swagger UI |
| `http://localhost:8000/redoc` | ReDoc API reference |
| `http://localhost:8000/health` | Liveness probe |
| `http://localhost:8000/health/db` | Database readiness probe |
| `http://localhost:8000/health/chain` | Chain length & tip block |

### 4. Frontend setup

```bash
cd frontend
npm install
npm run dev
```

Frontend available at **`http://localhost:5173`**

> **PowerShell tip:** if script execution is blocked, run:
> `powershell -ExecutionPolicy Bypass -Command "npm run dev"`

### 5. Run tests

```bash
cd backend
pytest
```

All **145 tests** run fully offline — no PostgreSQL required.

> **Note:** `test_api.py` requires `httpx2` (`pip install httpx2`) due to a deprecation in the current `httpx` + Starlette `TestClient` pairing.

## Environment Variables

Configured in `backend/.env` (copy from `.env.example`):

| Variable | Required | Description |
|----------|----------|-------------|
| `LEDGER_DATABASE_URL` | ✅ | Full PostgreSQL DSN |
| `JWT_SECRET_KEY` | ✅ | Random 32-byte hex string |
| `FRONTEND_ORIGINS` | | Comma-separated CORS origins (default: `localhost`) |
| `LEDGER_LOG_FORMAT` | | `text` (default) or `json` |
| `RATE_LIMIT_PER_MINUTE` | | Global per-IP limit (default: `120`) |
| `AUTH_RATE_LIMIT_PER_MINUTE` | | Auth endpoint limit (default: `30`) |
| `DB_POOL_MIN` | | Min DB pool connections (default: `1`) |
| `DB_POOL_MAX` | | Max DB pool connections (default: `10`) |
| `AUDIT_CACHE_TTL_SECONDS` | | Background audit result cache TTL, seconds (default: `300`) |

> All variables are validated at startup via a typed Pydantic `Settings` object — the app fails fast with a descriptive error if anything is missing or malformed.

## Default Accounts

Seeded automatically on first database connection. **Change these credentials before deploying to any shared or production environment.**

| Role | Email | Password |
|------|-------|----------|
| Admin | `admin@healthclaim.com` | `password` |
| Insurer | `insurer@healthclaim.com` | `password` |
| Hospital (verified) | `hospital@healthclaim.com` | `password` |
| Hospital (unverified) | `stjude@healthclaim.com` | `password` |
| Patient | `patient@healthclaim.com` | `password` |

## API Reference

### Authentication & Users

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| `POST` | `/api/auth/register` | None | Register a new user account |
| `POST` | `/api/auth/login` | None | Login and receive JWT token |
| `GET` | `/api/users` | Admin | List all users |
| `GET` | `/api/hospitals` | Any | List hospital providers |
| `POST` | `/api/hospitals/verify` | Admin | Verify / unverify a hospital |
| `POST` | `/api/users/role` | Admin | Update a user's role |

### Claims Management

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| `POST` | `/api/claims/submit` | Hospital / Patient | Submit a new medical claim |
| `GET` | `/api/claims/user` | Any | Get claims for the logged-in user |
| `GET` | `/api/claims/{id}` | Any | Get a single claim with bill items |
| `POST` | `/api/claims/{id}/evidence` | Patient / Admin | Submit evidence to overturn a flagged item |
| `POST` | `/api/claims/approve` | Insurer | Approve claim & write to blockchain |
| `POST` | `/api/claims/reject` | Insurer | Reject claim with reason |
| `GET` | `/api/claims/pricing` | Any | Get standard pricing reference list |
| `POST` | `/api/claims/pricing/update` | Admin | Update a standard price entry |
| `GET` | `/api/claims/analytics/hospital-performance` | Insurer / Admin | Hospital fraud & approval metrics |

### Provider API (Third-Party)

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| `POST` | `/api/provider/token` | None | Obtain client-credentials JWT for external providers |
| `POST` | `/api/provider/records` | Bearer (provider token) | Push a medical record (validated against `ProviderRecordCreate`) |
| `GET` | `/api/provider/records/{claim_id}` | Bearer (provider token) | Retrieve stored record & on-chain transaction hash |

Rate limit: 100 requests/minute per client, enforced by `RateLimitMiddleware`.

### Blockchain Ledger

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| `POST` | `/ledger/add` | Any | Hash and append a bill to the chain |
| `GET` | `/ledger/verify/{hash}` | Any | Verify bill authenticity (O(1)) |
| `GET` | `/ledger/audit` | Any | Full chain integrity audit |
| `GET` | `/ledger/blocks` | Any | Paginated block list |
| `GET` | `/ledger/block/{index}` | Any | Fetch a single block by index |

### Audit Log

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| `GET` | `/audit/report` | Any | Run synchronous deep-scan integrity report |
| `POST` | `/audit/report/trigger` | Any | Trigger background scan (non-blocking, returns `202`) |
| `GET` | `/audit/report/cached` | Any | Return last cached audit result instantly |
| `GET` | `/audit/log` | Any | Paginated audit event log with optional action filter |

### Health Probes

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| `GET` | `/health` | None | Liveness probe — always `200 OK` |
| `GET` | `/health/db` | None | Readiness probe — checks DB pool |
| `GET` | `/health/chain` | None | Chain length and tip block preview |

### Real-Time WebSocket

| Endpoint | Auth | Description |
|----------|------|-------------|
| `WS /ws/claims?token=<jwt>` | JWT (query param) | Subscribe to real-time claim status updates |

**Push event format (server → client):**

```json
{
  "event": "claim_status_update",
  "claim_id": "c_8f21ab",
  "status": "approved",
  "timestamp": "2026-08-16T09:12:00Z"
}
```

## Security

| Component | Implementation |
|-----------|----------------|
| Password hashing | PBKDF2-HMAC-SHA256, 260,000 iterations, per-user random salt |
| JWT tokens | HMAC-SHA256 signed, configurable expiry via `JWT_SECRET_KEY` |
| Rate limiting | Token-bucket per IP — 120 req/min global, 30 req/min on `/api/auth/*` |
| CORS | Explicit allow-list via `FRONTEND_ORIGINS` (wildcard + credentials disallowed) |
| Input validation | Pydantic v2 schemas on all request bodies with field-level constraints |
| SQL injection | Parameterized queries throughout (`psycopg2` `%s` / `%(name)s`) |
| Tamper evidence | Cryptographic hash chain — any modification breaks all subsequent `current_hash` values |

## Performance

| Mechanism | Benefit |
|-----------|---------|
| Incremental chain verification | O(1) check on tip hash — no full re-scan per request |
| LRU hash cache (`HashCache`, maxsize=4096) | In-memory hit avoids DB round-trip; >400× speedup (~0.005 ms) for repeat lookups |
| `ThreadedConnectionPool` | Up to 10 concurrent DB connections shared across request threads |
| Background audit scan | `POST /audit/report/trigger` runs O(N) scan in a thread pool — zero HTTP blocking |
| DB indices | `bill_hash` (unique), `index DESC` (tip lookup), `claim_status`, `patient_id`, `hospital_id` |
| Thread-safe write lock | `BlockchainLedger._write_lock` prevents TOCTOU races on concurrent inserts |
| Streaming cursor | `fetch_blocks_streaming()` uses a server-side cursor for constant-memory iteration over large chains |
| Bulk insert | `bulk_insert_blocks()` uses `execute_values` with `page_size=500` for batch imports |

## Database Schema

All tables are auto-created on first connection. Core tables: `users`, `hospitals`, `claims`, `bill_items`, `ledger_blocks`, `audit_log`, `pricing`.

### Seeded Pricing Data

15 standard pricing entries are seeded on first startup across four categories:

- **Diagnostics:** MRI Scan, X-Ray, CT Scan, Ultrasound, Blood Panel
- **Consultation:** General Physician Visit, Specialist Consultation, Emergency Room Visit
- **Procedure:** Knee Surgery, Appendectomy, Cataract Surgery, Dental Filling
- **Pharmacy:** Antibiotics Course, Pain Relievers, Insulin Supply

## Testing

```bash
cd backend
pytest -v
```

| File | Coverage |
|------|---------|
| `test_hashing.py` | SHA-256 payload hashing, block hash determinism |
| `test_blockchain.py` | Chain integrity, incremental vs. full scan, tamper detection |
| `test_bill_hasher.py` | Canonical JSON, float normalization, duplicate detection |
| `test_verifier.py` | 3-stage bill verification pipeline, cache hits, tamper responses |
| `test_api.py` | FastAPI endpoint contracts (add / verify / audit) |
| `test_audit.py` | Audit log ingestion, deep-scan report, paginated event queries |

**Result: 145 tests collected · 0 failures.** The full suite runs offline with no PostgreSQL dependency.

## Deployment

The API exposes `/health`, `/health/db`, and `/health/chain` for liveness/readiness probes, making it compatible with:

- **Docker** — build the backend into a container and run behind a reverse proxy (e.g. Nginx/Caddy) with TLS termination
- **Kubernetes** — wire `/health` to a liveness probe and `/health/db` to a readiness probe
- **Load balancers** — any target group health check can point at `/health`

Set `LEDGER_LOG_FORMAT=json` in production to emit JSON-lines logs for aggregators such as Loki, Datadog, or CloudWatch.

## Contributing

1. Fork the repository and create a feature branch
2. Write or update tests for any behavioral change
3. Ensure `pytest` passes locally (145/145)
4. Open a pull request with a clear description of the change and its motivation
