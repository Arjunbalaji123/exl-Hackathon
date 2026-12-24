# Cross-Payer Policy Comparison --- Progress Report

**Branch:** `Cross-payer`\
**Status:** Implementation and local verification completed

- Used local postgres using docker .
- Changed the env file for the backend connection to my local
- Passed - 40

### Write permissions

- **Admin:** can create policies, edit any policy and its rules, and
  assign/change policy ownership.
- **Insurer:** can create policies assigned to their own user account
  and edit only their own policies and rules.
- **Patient/Hospital:** cannot create or edit policies.
- Insurers cannot edit unowned policies or policies belonging to
  another insurer.

## Useful local commands

Start backend:

```bash
uv run uvicorn api.main:app --reload
```

Start frontend in another terminal:

```bash
cd frontend
npm run dev
```

Run relevant tests:

```bash
uv run pytest tests/test_policy_comparison.py tests/test_mrf_ingestion.py tests/test_provider_api.py -q
```

Build frontend:

```bash
cd frontend
npm run build
```
