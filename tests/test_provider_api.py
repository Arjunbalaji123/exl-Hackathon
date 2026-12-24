"""
tests/test_provider_api.py — Integration tests for the Third-Party Provider API.

Strategy
────────
• No real PostgreSQL required — uses the same FakeDB approach as test_api.py.
• PROVIDER_CLIENTS env-var is set to a known value via monkeypatch so tests
  are hermetic and run in any CI environment.
• The test client bypasses the rate-limit middleware by default (the token-
  bucket fills instantly for the first request from a fresh FakeDB client).
• ClaimsService.submit_claim is the production code path exercised here —
  we only stub out the DB layer.

Run with:
    pytest tests/test_provider_api.py -v
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional
from unittest.mock import patch as _patch

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from ledger.blockchain import BlockchainLedger
from ledger.models import LedgerRecord
from ledger.verifier import BillVerifier


# ─────────────────────────────────────────────────────────────────────────────
# Minimal in-memory stubs (same pattern as test_api.py)
# ─────────────────────────────────────────────────────────────────────────────

class FakeDB:
    """In-memory DB stub with just enough surface to satisfy ClaimsService."""

    def __init__(self) -> None:
        self._blocks: List[LedgerRecord]        = []
        self._bill_index: Dict[str, LedgerRecord] = {}
        self._users: Dict[str, dict]            = {}
        self._claims: Dict[str, dict]           = {}
        self._pricing: List[dict]               = []
        self._audit_events: List[dict]          = []

    # ── Ledger ───────────────────────────────────────────────────────────────
    def bill_hash_exists(self, bill_hash: str) -> bool:
        return bill_hash in self._bill_index

    def fetch_block_by_bill_hash(self, bill_hash: str) -> Optional[LedgerRecord]:
        return self._bill_index.get(bill_hash)

    def fetch_all_blocks(self) -> List[LedgerRecord]:
        return list(self._blocks)

    def fetch_latest_block(self) -> Optional[LedgerRecord]:
        return self._blocks[-1] if self._blocks else None

    def fetch_block_by_index(self, index: int) -> Optional[LedgerRecord]:
        return next((b for b in self._blocks if b.index == index), None)

    def insert_block(self, record: LedgerRecord) -> bool:
        if any(b.index == record.index for b in self._blocks):
            return False
        self._blocks.append(record)
        self._blocks.sort(key=lambda b: b.index)
        self._bill_index[record.bill_hash] = record
        return True

    # ── Users ─────────────────────────────────────────────────────────────────
    def fetch_user_by_id(self, user_id: str) -> Optional[dict]:
        return self._users.get(user_id)

    def fetch_user_by_email(self, email: str) -> Optional[dict]:
        return next((u for u in self._users.values() if u["email"] == email), None)

    def insert_user(self, record: dict) -> bool:
        if record["user_id"] in self._users:
            return False
        self._users[record["user_id"]] = dict(record)
        return True

    def fetch_all_users(self) -> List[dict]:
        return list(self._users.values())

    def update_user_verification(self, user_id: str, is_verified: bool) -> bool:
        if user_id not in self._users:
            return False
        self._users[user_id]["is_verified"] = is_verified
        return True

    def update_user_role(self, user_id: str, new_role: str) -> bool:
        if user_id not in self._users:
            return False
        self._users[user_id]["user_type"] = new_role
        return True

    # ── Claims ────────────────────────────────────────────────────────────────
    def fetch_standard_pricing(self) -> List[dict]:
        return list(self._pricing)

    def insert_claim(self, claim: dict, items: list) -> bool:
        self._claims[claim["claim_id"]] = {**claim, "items": items}
        return True

    def fetch_claim_by_id(self, claim_id: str) -> Optional[dict]:
        return self._claims.get(claim_id)

    def fetch_claims_by_user(self, user_id: str, user_type: str) -> List[dict]:
        return [c for c in self._claims.values()
                if c.get("patient_id") == user_id or c.get("hospital_id") == user_id]

    def update_claim_status(self, claim_id: str, status: str, **kwargs: Any) -> bool:
        if claim_id not in self._claims:
            return False
        self._claims[claim_id]["claim_status"] = status
        self._claims[claim_id].update(kwargs)
        return True

    def fetch_hospital_performance(self) -> List[dict]:
        return []

    def update_standard_price(self, pricing_id: int, price: float) -> bool:
        return False

    # ── Audit ────────────────────────────────────────────────────────────────
    def insert_audit_event(self, **kwargs: Any) -> None:
        self._audit_events.append(kwargs)

    def count_audit_events(self) -> int:
        return len(self._audit_events)


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

_TEST_CLIENT_ID     = "HOSPITAL-test01"
_TEST_CLIENT_SECRET = "test_secret_abc"

# Valid hospital seed that matches the client_id
_SEED_HOSPITAL = {
    "user_id":       _TEST_CLIENT_ID,
    "email":         "hospital@test.com",
    "password_hash": "sha256:ignored",
    "user_type":     "hospital",
    "full_name":     "Test Hospital",
    "is_verified":   True,
}

_VALID_RECORD_BODY = {
    "patient_id":    "PATIENT-abc123",
    "hospital_id":   _TEST_CLIENT_ID,
    "total_amount":  1500.00,
    "bill_items": [
        {
            "bill_category":  "Radiology",
            "bill_item_name": "MRI Scan",
            "quantity":       1,
            "unit_price":     1500.00,
            "total_price":    1500.00,
        }
    ],
}


# ─────────────────────────────────────────────────────────────────────────────
# Fixtures
# ─────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def fake_db() -> FakeDB:
    """Fresh in-memory DB with one verified hospital seeded."""
    db = FakeDB()
    db.insert_user(dict(_SEED_HOSPITAL))  # a copy, so no test can change it for the others
    return db


@pytest.fixture
def client(fake_db: FakeDB, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """TestClient with mocked DB and a known PROVIDER_CLIENTS registry."""
    from ledger.db import Database as _Database
    from ledger.blockchain import BlockchainLedger as _Ledger

    # Inject our test client credentials into the auth module
    monkeypatch.setenv(
        "PROVIDER_CLIENTS",
        f"{_TEST_CLIENT_ID}:{_TEST_CLIENT_SECRET}",
    )
    # Patch the registry in the auth module directly
    import api.provider_auth as _auth_mod
    monkeypatch.setattr(
        _auth_mod,
        "_CLIENT_DB",
        {_TEST_CLIENT_ID: _TEST_CLIENT_SECRET},
    )

    fake_ledger   = BlockchainLedger(fake_db)
    fake_verifier = BillVerifier(fake_db, fake_ledger)
    app           = create_app()

    def _noop(self):
        pass

    def _zero(self):
        return 0

    with (
        _patch.object(_Database, "connect",      _noop),
        _patch.object(_Database, "close",        _noop),
        _patch.object(_Ledger,   "chain_length", _zero),
    ):
        with TestClient(app, raise_server_exceptions=True) as c:
            c.app.state.db       = fake_db
            c.app.state.ledger   = fake_ledger
            c.app.state.verifier = fake_verifier
            yield c


def _get_token(client: TestClient) -> str:
    """Helper: obtain a valid provider JWT from the token endpoint."""
    resp = client.post("/api/provider/token", json={
        "grant_type":    "client_credentials",
        "client_id":     _TEST_CLIENT_ID,
        "client_secret": _TEST_CLIENT_SECRET,
    })
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def _auth(token: str) -> dict:
    """Return Authorization header dict."""
    return {"Authorization": f"Bearer {token}"}


# ─────────────────────────────────────────────────────────────────────────────
# POST /api/provider/token
# ─────────────────────────────────────────────────────────────────────────────

class TestTokenEndpoint:

    def test_valid_credentials_returns_200(self, client: TestClient) -> None:
        resp = client.post("/api/provider/token", json={
            "grant_type":    "client_credentials",
            "client_id":     _TEST_CLIENT_ID,
            "client_secret": _TEST_CLIENT_SECRET,
        })
        assert resp.status_code == 200

    def test_response_has_access_token(self, client: TestClient) -> None:
        resp = client.post("/api/provider/token", json={
            "grant_type":    "client_credentials",
            "client_id":     _TEST_CLIENT_ID,
            "client_secret": _TEST_CLIENT_SECRET,
        })
        body = resp.json()
        assert "access_token" in body
        assert body["token_type"] == "bearer"
        assert body["expires_in"] == 3600

    def test_wrong_secret_returns_401(self, client: TestClient) -> None:
        resp = client.post("/api/provider/token", json={
            "grant_type":    "client_credentials",
            "client_id":     _TEST_CLIENT_ID,
            "client_secret": "WRONG_SECRET",
        })
        assert resp.status_code == 401

    def test_unknown_client_returns_401(self, client: TestClient) -> None:
        resp = client.post("/api/provider/token", json={
            "grant_type":    "client_credentials",
            "client_id":     "unknown_client",
            "client_secret": "any_secret",
        })
        assert resp.status_code == 401

    def test_wrong_grant_type_returns_400(self, client: TestClient) -> None:
        resp = client.post("/api/provider/token", json={
            "grant_type":    "password",          # not supported
            "client_id":     _TEST_CLIENT_ID,
            "client_secret": _TEST_CLIENT_SECRET,
        })
        assert resp.status_code == 400

    def test_missing_fields_returns_422(self, client: TestClient) -> None:
        resp = client.post("/api/provider/token", json={"grant_type": "client_credentials"})
        assert resp.status_code == 422

    def test_optional_scope_returned(self, client: TestClient) -> None:
        resp = client.post("/api/provider/token", json={
            "grant_type":    "client_credentials",
            "client_id":     _TEST_CLIENT_ID,
            "client_secret": _TEST_CLIENT_SECRET,
            "scope":         "records:write",
        })
        assert resp.status_code == 200
        assert resp.json().get("scope") == "records:write"


# ─────────────────────────────────────────────────────────────────────────────
# POST /api/provider/records
# ─────────────────────────────────────────────────────────────────────────────

class TestPushRecord:

    def test_valid_push_returns_202(self, client: TestClient) -> None:
        token = _get_token(client)
        resp = client.post("/api/provider/records", json=_VALID_RECORD_BODY, headers=_auth(token))
        assert resp.status_code == 202

    def test_valid_push_response_shape(self, client: TestClient) -> None:
        token = _get_token(client)
        resp = client.post("/api/provider/records", json=_VALID_RECORD_BODY, headers=_auth(token))
        body = resp.json()
        assert body["success"] is True
        assert "claim_id"          in body
        assert "claim_number"      in body
        assert "fraud_score"       in body
        assert "fraud_risk_level"  in body
        assert "status"            in body
        assert body["provider_client_id"] == _TEST_CLIENT_ID

    def test_claim_id_persisted_in_db(self, client: TestClient, fake_db: FakeDB) -> None:
        token = _get_token(client)
        resp  = client.post("/api/provider/records", json=_VALID_RECORD_BODY, headers=_auth(token))
        claim_id = resp.json()["claim_id"]
        assert fake_db.fetch_claim_by_id(claim_id) is not None

    def test_audit_event_logged(self, client: TestClient, fake_db: FakeDB) -> None:
        token = _get_token(client)
        client.post("/api/provider/records", json=_VALID_RECORD_BODY, headers=_auth(token))
        assert len(fake_db._audit_events) >= 1

    def test_no_token_returns_403(self, client: TestClient) -> None:
        resp = client.post("/api/provider/records", json=_VALID_RECORD_BODY)
        # FastAPI returns 403 when no bearer scheme is provided (HTTPBearer auto-rejects)
        assert resp.status_code in (401, 403)

    def test_invalid_token_returns_401(self, client: TestClient) -> None:
        resp = client.post(
            "/api/provider/records",
            json=_VALID_RECORD_BODY,
            headers={"Authorization": "Bearer totally.invalid.token"},
        )
        assert resp.status_code == 401

    def test_hospital_id_mismatch_returns_403(self, client: TestClient, fake_db: FakeDB) -> None:
        """Client must not be able to push on behalf of a different hospital."""
        # Seed a second hospital so ClaimsService doesn't fail on missing hospital
        fake_db.insert_user({
            "user_id":     "HOSPITAL-other",
            "email":       "other@hospital.com",
            "password_hash": "sha256:x",
            "user_type":   "hospital",
            "full_name":   "Other Hospital",
            "is_verified": True,
        })
        token = _get_token(client)
        mismatched_body = {**_VALID_RECORD_BODY, "hospital_id": "HOSPITAL-other"}
        resp = client.post("/api/provider/records", json=mismatched_body, headers=_auth(token))
        assert resp.status_code == 403

    def test_empty_bill_items_returns_422(self, client: TestClient) -> None:
        token = _get_token(client)
        bad_body = {**_VALID_RECORD_BODY, "bill_items": []}
        resp = client.post("/api/provider/records", json=bad_body, headers=_auth(token))
        assert resp.status_code == 422

    def test_missing_required_field_returns_422(self, client: TestClient) -> None:
        token = _get_token(client)
        bad_body = {k: v for k, v in _VALID_RECORD_BODY.items() if k != "patient_id"}
        resp = client.post("/api/provider/records", json=bad_body, headers=_auth(token))
        assert resp.status_code == 422

    def test_unverified_hospital_returns_403(self, client: TestClient, fake_db: FakeDB) -> None:
        """ClaimsService should reject claims from unverified hospitals."""
        fake_db.update_user_verification(_TEST_CLIENT_ID, False)
        token = _get_token(client)
        resp = client.post("/api/provider/records", json=_VALID_RECORD_BODY, headers=_auth(token))
        assert resp.status_code == 403

    def test_fraud_score_in_range(self, client: TestClient) -> None:
        token = _get_token(client)
        resp  = client.post("/api/provider/records", json=_VALID_RECORD_BODY, headers=_auth(token))
        score = resp.json()["fraud_score"]
        assert 0.0 <= score <= 1.0

    def test_multiple_pushes_generate_distinct_claim_ids(self, client: TestClient) -> None:
        token = _get_token(client)
        ids = set()
        for _ in range(3):
            resp = client.post("/api/provider/records", json=_VALID_RECORD_BODY, headers=_auth(token))
            assert resp.status_code == 202
            ids.add(resp.json()["claim_id"])
        assert len(ids) == 3  # all unique


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/provider/records/{claim_id}
# ─────────────────────────────────────────────────────────────────────────────

class TestGetRecord:

    def _push_and_get_claim_id(self, client: TestClient, token: str) -> str:
        resp = client.post("/api/provider/records", json=_VALID_RECORD_BODY, headers=_auth(token))
        assert resp.status_code == 202
        return resp.json()["claim_id"]

    def test_get_own_record_returns_200(self, client: TestClient) -> None:
        token    = _get_token(client)
        claim_id = self._push_and_get_claim_id(client, token)
        resp     = client.get(f"/api/provider/records/{claim_id}", headers=_auth(token))
        assert resp.status_code == 200

    def test_get_record_has_claim_id(self, client: TestClient) -> None:
        token    = _get_token(client)
        claim_id = self._push_and_get_claim_id(client, token)
        body     = client.get(f"/api/provider/records/{claim_id}", headers=_auth(token)).json()
        assert body["claim_id"] == claim_id

    def test_get_nonexistent_record_returns_404(self, client: TestClient) -> None:
        token = _get_token(client)
        resp  = client.get("/api/provider/records/CLAIM-nonexistent", headers=_auth(token))
        assert resp.status_code == 404

    def test_get_without_token_returns_403_or_401(self, client: TestClient) -> None:
        resp = client.get("/api/provider/records/CLAIM-abc")
        assert resp.status_code in (401, 403)


# ─────────────────────────────────────────────────────────────────────────────
# OpenAPI / docs
# ─────────────────────────────────────────────────────────────────────────────

class TestOpenAPISchema:

    def test_provider_token_in_schema(self, client: TestClient) -> None:
        schema = client.get("/openapi.json").json()
        paths  = schema.get("paths", {})
        assert "/api/provider/token" in paths

    def test_provider_records_post_in_schema(self, client: TestClient) -> None:
        schema = client.get("/openapi.json").json()
        paths  = schema.get("paths", {})
        assert "/api/provider/records" in paths
        assert "post" in paths["/api/provider/records"]

    def test_provider_records_get_in_schema(self, client: TestClient) -> None:
        schema = client.get("/openapi.json").json()
        paths  = schema.get("paths", {})
        assert "/api/provider/records/{claim_id}" in paths
        assert "get" in paths["/api/provider/records/{claim_id}"]
