"""
tests/test_auth_strict_rbac.py — Strict Role-Based Authentication & Authorization tests (TC01–TC20).

Tests every actual MediVerify role ('patient', 'hospital', 'insurer', 'admin')
against every login portal (full 4×4 = 16 matrix) plus JWT tampering, expiry,
revocation/logout, disabled accounts, duplicate case-insensitive emails, and
cross-role API isolation.

Uses synthetic test accounts only — zero hardcoded production credentials.
"""
from __future__ import annotations

import base64
import json
import os
import secrets
import time
from typing import Dict, List, Optional
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from api.dependencies import get_db
from api.main import create_app
from api.services.users_service import (
    GENERIC_AUTH_ERROR,
    encode_jwt,
    hash_password,
)
from ledger.settings import get_settings

ALL_ROLES = ("patient", "hospital", "insurer", "admin")


class FakeAuthDB:
    def __init__(self) -> None:
        self.users: Dict[str, dict] = {}
        self.claims: Dict[str, dict] = {}

    def insert_user(self, user: dict) -> bool:
        norm = user["email"].strip().lower()
        if any(u["email"].strip().lower() == norm for u in self.users.values()):
            return False
        self.users[user["user_id"]] = dict(user)
        return True

    def fetch_user_by_email(self, email: str) -> Optional[dict]:
        norm = email.strip().lower()
        return next(
            (dict(u) for u in self.users.values() if u["email"].strip().lower() == norm),
            None,
        )

    def fetch_user_by_id(self, user_id: str) -> Optional[dict]:
        u = self.users.get(user_id)
        return dict(u) if u else None

    def fetch_all_users(self) -> List[dict]:
        return [
            {k: v for k, v in u.items() if k != "password_hash"}
            for u in self.users.values()
        ]

    def update_user_role(self, user_id: str, user_type: str) -> bool:
        if user_id not in self.users:
            return False
        self.users[user_id]["user_type"] = user_type
        return True

    def fetch_claim_by_id(self, claim_id: str) -> Optional[dict]:
        c = self.claims.get(claim_id)
        return dict(c) if c else None

    def insert_audit_event(self, **kwargs) -> None:
        pass


@pytest.fixture
def auth_env():
    # Ensure a strong ephemeral JWT secret is set for tests
    old_secret = os.environ.get("JWT_SECRET_KEY")
    os.environ["JWT_SECRET_KEY"] = secrets.token_hex(32)
    get_settings.cache_clear()

    db = FakeAuthDB()
    pw = "StrongTestPass9"
    pw_hash = hash_password(pw)

    accounts = {}
    for role in ALL_ROLES:
        uid = f"SYNTH-{role.upper()}-01"
        email = f"{role}@synth-test.local"
        db.users[uid] = {
            "user_id": uid,
            "email": email,
            "password_hash": pw_hash,
            "user_type": role,
            "full_name": f"Synth {role.title()}",
            "is_verified": True,
            "is_active": True,
        }
        accounts[role] = {"user_id": uid, "email": email, "password": pw}

    # Additional synthetic accounts for edge cases
    db.users["SYNTH-DISABLED-01"] = {
        "user_id": "SYNTH-DISABLED-01",
        "email": "disabled@synth-test.local",
        "password_hash": pw_hash,
        "user_type": "patient",
        "full_name": "Disabled Patient",
        "is_verified": True,
        "is_active": False,
    }
    db.users["SYNTH-PATIENT-02"] = {
        "user_id": "SYNTH-PATIENT-02",
        "email": "patient2@synth-test.local",
        "password_hash": pw_hash,
        "user_type": "patient",
        "full_name": "Second Patient",
        "is_verified": True,
        "is_active": True,
    }
    db.claims["CLAIM-P1"] = {
        "claim_id": "CLAIM-P1",
        "claim_number": "CLM-P1",
        "patient_id": "SYNTH-PATIENT-01",
        "patient_name": "Synth Patient",
        "hospital_id": "SYNTH-HOSPITAL-01",
        "hospital_name": "Synth Hospital",
        "total_amount": 500.0,
        "claim_status": "pending",
        "fraud_score": 0.05,
        "fraud_risk_level": "low",
        "ai_verification_result": "OK",
        "blockchain_tx_hash": None,
        "blockchain_verified": False,
        "created_at": "2026-01-01T00:00:00+00:00",
        "items": [],
    }

    from ledger.blockchain import BlockchainLedger
    from ledger.db import Database

    with (
        patch.object(Database, "connect", lambda self: None),
        patch.object(Database, "close", lambda self: None),
        patch.object(BlockchainLedger, "chain_length", lambda self: 0),
    ):
        app = create_app()
        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app) as client:
            client.app.state.db = db
            yield client, db, accounts, pw

    if old_secret is None:
        os.environ.pop("JWT_SECRET_KEY", None)
    else:
        os.environ["JWT_SECRET_KEY"] = old_secret
    get_settings.cache_clear()


class TestStrictRoleBasedAuth:
    @pytest.mark.parametrize("role", ALL_ROLES)
    def test_tc01_correct_credentials_with_matching_role(self, auth_env, role):
        client, _, accounts, _ = auth_env
        acc = accounts[role]
        r = client.post(
            "/api/auth/login",
            json={"email": acc["email"], "password": acc["password"], "user_type": role},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["success"] is True
        assert body["user_type"] == role
        assert body["user_id"] == acc["user_id"]
        assert body["token"]

    @pytest.mark.parametrize(
        "cred_role,portal_role",
        [(c, p) for c in ALL_ROLES for p in ALL_ROLES if c != p],
    )
    def test_tc02_cross_role_login_matrix_denied(self, auth_env, cred_role, portal_role):
        client, _, accounts, _ = auth_env
        acc = accounts[cred_role]
        r = client.post(
            "/api/auth/login",
            json={"email": acc["email"], "password": acc["password"], "user_type": portal_role},
        )
        assert r.status_code == 403
        assert r.json()["detail"] == GENERIC_AUTH_ERROR
        assert "token" not in r.json()

    def test_tc03_incorrect_password(self, auth_env):
        client, _, accounts, _ = auth_env
        r = client.post(
            "/api/auth/login",
            json={"email": accounts["patient"]["email"], "password": "WrongPassword1", "user_type": "patient"},
        )
        assert r.status_code == 401
        assert r.json()["detail"] == GENERIC_AUTH_ERROR

    def test_tc04_invalid_user(self, auth_env):
        client, _, _, pw = auth_env
        r = client.post(
            "/api/auth/login",
            json={"email": "nobody@synth-test.local", "password": pw, "user_type": "patient"},
        )
        assert r.status_code == 401
        assert r.json()["detail"] == GENERIC_AUTH_ERROR

    def test_tc05_empty_credentials(self, auth_env):
        client, _, _, _ = auth_env
        r = client.post("/api/auth/login", json={"email": "", "password": "", "user_type": "patient"})
        assert r.status_code == 422

    def test_tc06_disabled_account_denied(self, auth_env):
        client, _, _, pw = auth_env
        r = client.post(
            "/api/auth/login",
            json={"email": "disabled@synth-test.local", "password": pw, "user_type": "patient"},
        )
        assert r.status_code == 403
        assert r.json()["detail"] == GENERIC_AUTH_ERROR

    def test_tc07_missing_role_denied(self, auth_env):
        client, _, accounts, _ = auth_env
        r = client.post(
            "/api/auth/login",
            json={"email": accounts["patient"]["email"], "password": accounts["patient"]["password"]},
        )
        assert r.status_code == 422

    def test_tc08_invalid_role_denied(self, auth_env):
        client, _, accounts, _ = auth_env
        for bad_role in ("doctor", "superadmin", "root"):
            r = client.post(
                "/api/auth/login",
                json={"email": accounts["patient"]["email"], "password": accounts["patient"]["password"], "user_type": bad_role},
            )
            assert r.status_code == 403
            assert r.json()["detail"] == GENERIC_AUTH_ERROR

    def test_tc09_modified_frontend_role_rejected(self, auth_env):
        client, _, accounts, _ = auth_env
        r = client.post(
            "/api/auth/login",
            json={"email": accounts["patient"]["email"], "password": accounts["patient"]["password"], "user_type": "admin"},
        )
        assert r.status_code == 403
        assert "token" not in r.json()

    def test_tc10_tampered_and_stale_jwt_role_rejected(self, auth_env):
        client, db, accounts, _ = auth_env
        # Part A: tamper payload base64 role claim -> signature mismatch -> 401
        login = client.post(
            "/api/auth/login",
            json={"email": accounts["patient"]["email"], "password": accounts["patient"]["password"], "user_type": "patient"},
        )
        token = login.json()["token"]
        h, p, s = token.split(".")
        pad = p + "=" * ((4 - len(p) % 4) % 4)
        data = json.loads(base64.urlsafe_b64decode(pad))
        data["user_type"] = "admin"
        tampered_p = base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).decode().rstrip("=")
        tampered_token = f"{h}.{tampered_p}.{s}"
        assert client.get("/api/users", headers={"Authorization": f"Bearer {tampered_token}"}).status_code == 401

        # Part B: validly signed JWT whose role differs from DB role -> 401
        stale_token = encode_jwt({
            "user_id": accounts["patient"]["user_id"],
            "email": accounts["patient"]["email"],
            "user_type": "admin",
        })
        assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {stale_token}"}).status_code == 401

    def test_tc11_expired_token_rejected(self, auth_env):
        client, _, accounts, _ = auth_env
        with patch("api.services.users_service.JWT_EXPIRY_SECONDS", -10):
            expired_token = encode_jwt({
                "user_id": accounts["patient"]["user_id"],
                "email": accounts["patient"]["email"],
                "user_type": "patient",
            })
        assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {expired_token}"}).status_code == 401

    def test_tc12_and_tc13_missing_token_protected_apis(self, auth_env):
        client, _, _, _ = auth_env
        assert client.get("/api/auth/me").status_code in (401, 403)
        assert client.get("/api/users").status_code in (401, 403)
        assert client.get("/api/claims/user").status_code in (401, 403)
        assert client.get("/api/policies").status_code in (401, 403)

    def test_tc14_and_tc19_cross_role_api_and_claim_ownership(self, auth_env):
        client, _, accounts, pw = auth_env
        p1_tok = client.post("/api/auth/login", json={"email": accounts["patient"]["email"], "password": pw, "user_type": "patient"}).json()["token"]
        p2_tok = client.post("/api/auth/login", json={"email": "patient2@synth-test.local", "password": pw, "user_type": "patient"}).json()["token"]
        ins_tok = client.post("/api/auth/login", json={"email": accounts["insurer"]["email"], "password": pw, "user_type": "insurer"}).json()["token"]
        adm_tok = client.post("/api/auth/login", json={"email": accounts["admin"]["email"], "password": pw, "user_type": "admin"}).json()["token"]

        # Patient cannot access admin users list or insurer policy endpoints
        assert client.get("/api/users", headers={"Authorization": f"Bearer {p1_tok}"}).status_code == 403
        assert client.get("/api/policies", headers={"Authorization": f"Bearer {p1_tok}"}).status_code == 403
        assert client.post("/api/claims/approve", json={"claim_id": "CLAIM-P1"}, headers={"Authorization": f"Bearer {p1_tok}"}).status_code == 403

        # Patient 1 can read own claim, Patient 2 CANNOT
        assert client.get("/api/claims/CLAIM-P1", headers={"Authorization": f"Bearer {p1_tok}"}).status_code == 200
        assert client.get("/api/claims/CLAIM-P1", headers={"Authorization": f"Bearer {p2_tok}"}).status_code == 403

        # Insurer cannot access admin-only /api/users; Admin can
        assert client.get("/api/users", headers={"Authorization": f"Bearer {ins_tok}"}).status_code == 403
        assert client.get("/api/users", headers={"Authorization": f"Bearer {adm_tok}"}).status_code == 200

    def test_tc15_tc16_tc18_logout_revokes_token_and_relogin_different_role(self, auth_env):
        client, _, accounts, pw = auth_env
        tok1 = client.post(
            "/api/auth/login",
            json={"email": accounts["patient"]["email"], "password": pw, "user_type": "patient"},
        ).json()["token"]

        # TC18: refresh /auth/me returns authoritative patient profile
        me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok1}"})
        assert me.status_code == 200
        assert me.json()["user_type"] == "patient"

        # TC15: logout revokes JWT server-side
        lo = client.post("/api/auth/logout", headers={"Authorization": f"Bearer {tok1}"})
        assert lo.status_code == 200
        assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok1}"}).status_code == 401

        # TC16: login after logout with a different role account works cleanly
        tok2 = client.post(
            "/api/auth/login",
            json={"email": accounts["admin"]["email"], "password": pw, "user_type": "admin"},
        ).json()["token"]
        me2 = client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok2}"})
        assert me2.status_code == 200
        assert me2.json()["user_type"] == "admin"

    def test_tc17_duplicate_email_case_insensitive_rejected(self, auth_env):
        client, _, accounts, pw = auth_env
        r = client.post(
            "/api/auth/register",
            json={
                "email": accounts["patient"]["email"].upper(),
                "password": pw,
                "user_type": "admin",
                "full_name": "Duplicate Attempt",
            },
        )
        assert r.status_code == 409

    def test_tc20_multiple_sequential_login_attempts(self, auth_env):
        client, _, accounts, pw = auth_env
        for _ in range(3):
            bad = client.post(
                "/api/auth/login",
                json={"email": accounts["patient"]["email"], "password": pw, "user_type": "admin"},
            )
            assert bad.status_code == 403
        good = client.post(
            "/api/auth/login",
            json={"email": accounts["patient"]["email"], "password": pw, "user_type": "patient"},
        )
        assert good.status_code == 200
