"""
tests/test_policy_comparison.py — Offline unit & API tests for Cross-Payer Policy Comparison.

Uses an in-memory FakeDB stub (same pattern as tests/test_provider_api.py) so
no PostgreSQL instance is required.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional
from unittest.mock import patch as _patch

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from api.schemas.policy_comparison import (
    PolicyCoverageRuleInput,
    PolicyCreateRequest,
    PolicyMatrixRequest,
    PolicyRulesUpsertRequest,
    PolicyUpdateRequest,
)
from api.services.policy_comparison_service import PolicyComparisonService
from api.services.users_service import encode_jwt
from ledger.blockchain import BlockchainLedger
from ledger.verifier import BillVerifier


class FakePolicyDB:
    """Minimal in-memory DB stub implementing policy & MRF comparison methods."""

    def __init__(self) -> None:
        self._users: Dict[str, dict] = {}
        self._policies: Dict[str, dict] = {}
        self._rules: Dict[str, List[dict]] = {}
        self._next_rule_id = 1
        self._mrf_rows: List[dict] = []
        self._audit_events: List[dict] = []

    # ── Users ────────────────────────────────────────────────────────────────
    def fetch_user_by_id(self, user_id: str) -> Optional[dict]:
        return self._users.get(user_id)

    def seed_user(self, user: dict) -> None:
        self._users[user["user_id"]] = user

    # ── Audit ────────────────────────────────────────────────────────────────
    def insert_audit_event(self, **kwargs: Any) -> None:
        self._audit_events.append(kwargs)

    # ── MRF seed & queries ───────────────────────────────────────────────────
    def seed_mrf_row(self, row: dict) -> None:
        self._mrf_rows.append(dict(row))

    def fetch_mrf_prices_for_comparison(
        self,
        billing_code: Optional[str] = None,
        drg_code: Optional[str] = None,
        hospital_name: Optional[str] = None,
        payer_names: Optional[List[str]] = None,
        setting: Optional[str] = None,
        benchmark_only: bool = True,
        include_non_dollar: bool = False,
    ) -> List[dict]:
        rows = list(self._mrf_rows)
        if billing_code and drg_code:
            rows = [
                r for r in rows
                if (r.get("billing_code") or "").lower() == billing_code.lower()
                or (r.get("drg_code") or "").lower() == drg_code.lower()
            ]
        elif billing_code:
            rows = [r for r in rows if (r.get("billing_code") or "").lower() == billing_code.lower()]
        elif drg_code:
            rows = [r for r in rows if (r.get("drg_code") or "").lower() == drg_code.lower()]

        if hospital_name:
            rows = [r for r in rows if (r.get("hospital_name") or "").lower() == hospital_name.lower()]
        if payer_names:
            allowed = {p.lower() for p in payer_names}
            rows = [r for r in rows if (r.get("payer_name") or "").lower() in allowed]
        if setting and setting != "BOTH":
            rows = [r for r in rows if r.get("setting") == setting]
        if benchmark_only:
            rows = [r for r in rows if r.get("validation_status") != "REJECTED"]
            if not include_non_dollar:
                rows = [r for r in rows if r.get("is_benchmark_eligible") is True]
        if not include_non_dollar:
            rows = [
                r for r in rows
                if r.get("price_representation") == "dollar" and r.get("price_amount") is not None
            ]
        return rows

    def fetch_distinct_mrf_payers(self) -> List[str]:
        return sorted({r["payer_name"] for r in self._mrf_rows if r.get("payer_name")})

    def fetch_distinct_mrf_hospitals(self) -> List[str]:
        return sorted({r["hospital_name"] for r in self._mrf_rows if r.get("hospital_name")})

    def fetch_distinct_mrf_settings(self) -> List[str]:
        return sorted({r["setting"] for r in self._mrf_rows if r.get("setting")})

    def fetch_distinct_mrf_codes(self, limit: int = 200) -> List[dict]:
        grouped: Dict[tuple, dict] = {}
        for r in self._mrf_rows:
            if not r.get("billing_code") and not r.get("drg_code"):
                continue
            key = (r.get("billing_code"), r.get("drg_code"), r.get("billing_code_type"))
            if key not in grouped:
                grouped[key] = {
                    "billing_code": key[0],
                    "drg_code": key[1],
                    "billing_code_type": key[2],
                    "service_description": r.get("service_description"),
                    "record_count": 0,
                }
            grouped[key]["record_count"] += 1
        return list(grouped.values())[:limit]

    # ── Policy CRUD ──────────────────────────────────────────────────────────
    def insert_policy(self, policy: dict) -> dict:
        for existing in self._policies.values():
            if (
                existing["payer_name"] == policy["payer_name"]
                and existing["plan_name"] == policy["plan_name"]
            ):
                raise ValueError("duplicate key value violates unique constraint")
        stored = {**policy, "created_at": "2026-01-01T00:00:00+00:00", "updated_at": "2026-01-01T00:00:00+00:00"}
        self._policies[policy["policy_id"]] = stored
        return dict(stored)

    def fetch_policy_by_id(self, policy_id: str) -> Optional[dict]:
        pol = self._policies.get(policy_id)
        return dict(pol) if pol else None

    def list_policies(
        self,
        payer_name: Optional[str] = None,
        plan_type: Optional[str] = None,
        is_active: Optional[bool] = None,
        insurer_user_id: Optional[str] = None,
    ) -> List[dict]:
        rows = list(self._policies.values())
        if payer_name is not None:
            rows = [r for r in rows if r["payer_name"].lower() == payer_name.lower()]
        if plan_type is not None:
            rows = [r for r in rows if (r.get("plan_type") or "").lower() == plan_type.lower()]
        if is_active is not None:
            rows = [r for r in rows if r.get("is_active") is is_active]
        if insurer_user_id is not None:
            rows = [r for r in rows if r.get("insurer_user_id") == insurer_user_id]
        rows.sort(key=lambda r: (r["payer_name"], r["plan_name"]))
        return [dict(r) for r in rows]

    def update_policy(self, policy_id: str, updates: dict) -> Optional[dict]:
        if policy_id not in self._policies:
            return None
        candidate = {**self._policies[policy_id], **updates}
        for pid, existing in self._policies.items():
            if pid != policy_id and existing["payer_name"] == candidate["payer_name"] and existing["plan_name"] == candidate["plan_name"]:
                raise ValueError("duplicate key value violates unique constraint")
        self._policies[policy_id] = candidate
        return dict(candidate)

    def upsert_policy_coverage_rules(self, policy_id: str, rules: List[dict]) -> List[dict]:
        existing = self._rules.setdefault(policy_id, [])
        saved: List[dict] = []
        for rule in rules:
            match = next(
                (
                    r for r in existing
                    if r["billing_code"] == rule["billing_code"] and r["setting"] == rule["setting"]
                ),
                None,
            )
            if match:
                match.update(rule)
                saved.append(dict(match))
            else:
                new_row = {"id": self._next_rule_id, "policy_id": policy_id, **rule}
                self._next_rule_id += 1
                existing.append(new_row)
                saved.append(dict(new_row))
        return saved

    def fetch_policy_coverage_rules(self, policy_id: str, billing_code: Optional[str] = None) -> List[dict]:
        rules = list(self._rules.get(policy_id, []))
        if billing_code:
            rules = [r for r in rules if r["billing_code"].lower() == billing_code.lower()]
        return [dict(r) for r in rules]

    def fetch_coverage_rules_for_policies(
        self,
        policy_ids: List[str],
        billing_codes: Optional[List[str]] = None,
    ) -> List[dict]:
        out: List[dict] = []
        code_set = {c.lower() for c in billing_codes} if billing_codes else None
        for pid in policy_ids:
            for r in self._rules.get(pid, []):
                if code_set and r["billing_code"].lower() not in code_set:
                    continue
                out.append(dict(r))
        return out


# ─────────────────────────────────────────────────────────────────────────────
# Users & Fixtures
# ─────────────────────────────────────────────────────────────────────────────

ADMIN = {"user_id": "ADMIN-01", "email": "admin@test.com", "user_type": "admin", "full_name": "Admin", "is_verified": True}
INSURER_A = {"user_id": "INSURER-A", "email": "a@test.com", "user_type": "insurer", "full_name": "Insurer A", "is_verified": True}
INSURER_B = {"user_id": "INSURER-B", "email": "b@test.com", "user_type": "insurer", "full_name": "Insurer B", "is_verified": True}
PATIENT = {"user_id": "PATIENT-01", "email": "p@test.com", "user_type": "patient", "full_name": "Patient", "is_verified": True}
HOSPITAL = {"user_id": "HOSPITAL-01", "email": "h@test.com", "user_type": "hospital", "full_name": "Hospital", "is_verified": True}


@pytest.fixture
def db() -> FakePolicyDB:
    fake = FakePolicyDB()
    for user in (ADMIN, INSURER_A, INSURER_B, PATIENT, HOSPITAL):
        fake.seed_user(user)
    return fake


@pytest.fixture
def svc(db: FakePolicyDB) -> PolicyComparisonService:
    return PolicyComparisonService(db=db)


@pytest.fixture
def client(db: FakePolicyDB, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    from ledger.db import Database as _Database
    from ledger.blockchain import BlockchainLedger as _Ledger

    monkeypatch.setenv("JWT_SECRET_KEY", "test_secret_key_for_policy_comparison_tests_123456")
    from ledger.settings import get_settings
    get_settings.cache_clear()

    fake_ledger = BlockchainLedger(db)
    fake_verifier = BillVerifier(db, fake_ledger)
    app = create_app()

    def _noop(self):
        pass

    def _zero(self):
        return 0

    with (
        _patch.object(_Database, "connect", _noop),
        _patch.object(_Database, "close", _noop),
        _patch.object(_Ledger, "chain_length", _zero),
    ):
        with TestClient(app, raise_server_exceptions=True) as c:
            c.app.state.db = db
            c.app.state.ledger = fake_ledger
            c.app.state.verifier = fake_verifier
            c.app.state.audit_logger = None
            yield c

    get_settings.cache_clear()


def _auth_header(user: dict) -> dict:
    token = encode_jwt({"user_id": user["user_id"], "email": user["email"], "user_type": user["user_type"]})
    return {"Authorization": f"Bearer {token}"}


# ─────────────────────────────────────────────────────────────────────────────
# Comparison & Matching Unit Tests
# ─────────────────────────────────────────────────────────────────────────────

class TestCrossPayerComparison:

    def test_dollar_stats_deltas_ranks_and_policy_join(self, db: FakePolicyDB, svc: PolicyComparisonService) -> None:
        db.seed_mrf_row({
            "id": "MRF-1", "hospital_name": "ABC General Hospital", "payer_name": "United Health",
            "plan_name": "PPO", "billing_code": "470", "billing_code_type": "MS-DRG",
            "drg_code": "470", "service_description": "Major joint replacement", "setting": "INPATIENT",
            "price_type": "payer_negotiated", "price_representation": "dollar", "price_amount": 18500.0,
            "price_percentage": None, "price_algorithm": None, "currency": "USD",
            "validation_status": "VALID", "quality_score": 100, "is_benchmark_eligible": True, "warnings": [],
        })
        db.seed_mrf_row({
            "id": "MRF-2", "hospital_name": "ABC General Hospital", "payer_name": "Cigna",
            "plan_name": "Choice", "billing_code": "470", "billing_code_type": "MS-DRG",
            "drg_code": "470", "service_description": "Major joint replacement", "setting": "INPATIENT",
            "price_type": "payer_negotiated", "price_representation": "dollar", "price_amount": 19000.0,
            "price_percentage": None, "price_algorithm": None, "currency": "USD",
            "validation_status": "VALID", "quality_score": 100, "is_benchmark_eligible": True, "warnings": [],
        })
        db.seed_mrf_row({
            "id": "MRF-3", "hospital_name": "ABC General Hospital", "payer_name": "Aetna",
            "plan_name": "PPO", "billing_code": "470", "billing_code_type": "MS-DRG",
            "drg_code": "470", "service_description": "Major joint replacement", "setting": "INPATIENT",
            "price_type": "unknown", "price_representation": "unknown", "price_amount": None,
            "price_percentage": None, "price_algorithm": None, "currency": None,
            "validation_status": "WARNING", "quality_score": 67, "is_benchmark_eligible": False,
            "warnings": ["UNKNOWN_PRICING_REPRESENTATION"],
        })

        svc.create_policy(
            PolicyCreateRequest(
                payer_name="uhc",
                plan_name="ppo",
                plan_type="PPO",
                annual_deductible=1500.0,
                oop_max=6000.0,
                default_copay=250.0,
                default_coinsurance_pct=20.0,
                requires_pre_auth=True,
                coverage_rules=[
                    PolicyCoverageRuleInput(
                        billing_code="470", billing_code_type="MS-DRG", setting="INPATIENT",
                        is_covered=True, requires_pre_auth=True, copay_amount=250.0, coinsurance_pct=20.0,
                    )
                ],
            ),
            ADMIN,
        )

        res = svc.compare_cross_payer(drg_code="470", setting="INPATIENT", include_non_dollar=True)
        assert res.summary.dollar_offer_count == 2
        assert res.summary.non_dollar_offer_count == 1
        assert res.summary.min_price == 18500.0
        assert res.summary.max_price == 19000.0
        assert res.summary.median_price == 18750.0
        assert res.summary.price_spread == 500.0
        assert res.summary.lowest_payer == "UnitedHealthcare"
        assert res.summary.highest_payer == "Cigna"

        uhc_row = res.rows[0]
        assert uhc_row.source == "mrf_and_policy"
        assert uhc_row.match_type == "exact_plan"
        assert uhc_row.policy_status == "complete"
        assert uhc_row.rank == 1
        assert uhc_row.estimated_patient_oop == 3900.0  # 250 + (18500 - 250) * 0.20

        cigna_row = res.rows[1]
        assert cigna_row.source == "mrf_only"
        assert cigna_row.policy_status == "missing"
        assert cigna_row.is_covered is None
        assert cigna_row.annual_deductible is None
        assert cigna_row.rank == 2
        assert cigna_row.delta_from_min == 500.0

        aetna_row = res.rows[2]
        assert aetna_row.price_amount is None
        assert aetna_row.rank is None
        assert any("non-dollar" in w.lower() for w in res.warnings)

    def test_payer_fallback_and_policy_only_rows(self, db: FakePolicyDB, svc: PolicyComparisonService) -> None:
        db.seed_mrf_row({
            "id": "MRF-FB", "hospital_name": "City Hospital", "payer_name": "Cigna",
            "plan_name": "Legacy Plan", "billing_code": "99213", "billing_code_type": "CPT",
            "drg_code": None, "service_description": "Office visit", "setting": "OUTPATIENT",
            "price_type": "payer_negotiated", "price_representation": "dollar", "price_amount": 140.0,
            "price_percentage": None, "price_algorithm": None, "currency": "USD",
            "validation_status": "VALID", "quality_score": 100, "is_benchmark_eligible": False, "warnings": [],
        })
        svc.create_policy(
            PolicyCreateRequest(
                payer_name="Cigna", plan_name="Choice", is_default_for_payer=True,
                default_copay=30.0, default_coinsurance_pct=10.0,
            ),
            ADMIN,
        )
        svc.create_policy(
            PolicyCreateRequest(
                payer_name="Humana", plan_name="Gold",
                coverage_rules=[
                    PolicyCoverageRuleInput(billing_code="99213", setting="OUTPATIENT", is_covered=True)
                ],
            ),
            ADMIN,
        )

        res = svc.compare_cross_payer(billing_code="99213", setting="OUTPATIENT", benchmark_only=False)
        sources = {r.payer_name: (r.source, r.match_type) for r in res.rows}
        assert sources["Cigna"] == ("mrf_and_policy", "payer_fallback")
        assert sources["Humana"] == ("policy_only", "exact_plan")
        assert any("fallback" in w.lower() for w in res.warnings)

    def test_ties_and_single_row_no_division_error(self, db: FakePolicyDB, svc: PolicyComparisonService) -> None:
        for idx in (1, 2):
            db.seed_mrf_row({
                "id": f"MRF-T{idx}", "hospital_name": "Hospital", "payer_name": f"Payer {idx}",
                "plan_name": "Basic", "billing_code": "70553", "billing_code_type": "CPT",
                "drg_code": None, "service_description": "MRI Brain", "setting": "OUTPATIENT",
                "price_type": "payer_negotiated", "price_representation": "dollar", "price_amount": 900.0,
                "price_percentage": None, "price_algorithm": None, "currency": "USD",
                "validation_status": "VALID", "quality_score": 100, "is_benchmark_eligible": False, "warnings": [],
            })

        res = svc.compare_cross_payer(billing_code="70553", benchmark_only=False)
        assert res.summary.price_spread == 0.0
        assert [r.rank for r in res.rows] == [1, 1]

    def test_oop_cap_and_not_covered(self, svc: PolicyComparisonService) -> None:
        oop_capped, _ = svc._estimate_patient_oop(50000.0, {"is_covered": True, "copay_amount": 500.0, "coinsurance_pct": 20.0, "oop_max": 6000.0})
        assert oop_capped == 6000.0

        oop_uncovered, note = svc._estimate_patient_oop(5000.0, {"is_covered": False, "copay_amount": 100.0, "coinsurance_pct": 10.0, "oop_max": 6000.0})
        assert oop_uncovered is None
        assert note is not None

        oop_missing, _ = svc._estimate_patient_oop(5000.0, {"is_covered": True, "copay_amount": None, "coinsurance_pct": 20.0, "oop_max": 6000.0})
        assert oop_missing is None

    def test_policy_matrix_diffs(self, svc: PolicyComparisonService) -> None:
        p1 = svc.create_policy(
            PolicyCreateRequest(
                payer_name="UnitedHealthcare", plan_name="PPO", plan_type="PPO",
                annual_deductible=1500.0, oop_max=6000.0, default_copay=250.0,
                default_coinsurance_pct=20.0, requires_pre_auth=True,
                coverage_rules=[
                    PolicyCoverageRuleInput(billing_code="470", setting="INPATIENT", is_covered=True, requires_pre_auth=True)
                ],
            ),
            ADMIN,
        )
        p2 = svc.create_policy(
            PolicyCreateRequest(
                payer_name="Cigna", plan_name="Choice", plan_type="HMO",
                annual_deductible=750.0, oop_max=4500.0, default_copay=150.0,
                default_coinsurance_pct=15.0, requires_pre_auth=False,
                coverage_rules=[
                    PolicyCoverageRuleInput(billing_code="470", setting="INPATIENT", is_covered=True, requires_pre_auth=False)
                ],
            ),
            ADMIN,
        )

        matrix = svc.compare_policy_matrix(PolicyMatrixRequest(policy_ids=[p1.policy_id, p2.policy_id]))
        assert matrix.summary.total_codes_compared == 1
        assert matrix.summary.covered_by_all == 1
        assert matrix.summary.pre_auth_differences == 1
        assert matrix.summary.cost_sharing_differences == 1
        assert matrix.plan_differences["annual_deductible"]["lowest_policy_id"] == p2.policy_id
        assert matrix.coverage_rows[0].comparison_status == "multiple_differences"


# ─────────────────────────────────────────────────────────────────────────────
# API & Owner-Scoped RBAC Tests
# ─────────────────────────────────────────────────────────────────────────────

class TestPolicyComparisonAPI:

    def test_all_authenticated_roles_can_read(self, client: TestClient) -> None:
        for user in (PATIENT, HOSPITAL, INSURER_A, ADMIN):
            assert client.get("/api/policies", headers=_auth_header(user)).status_code == 200
            assert client.get("/api/policies/filters", headers=_auth_header(user)).status_code == 200

    def test_unauthenticated_rejected(self, client: TestClient) -> None:
        assert client.get("/api/policies").status_code in (401, 403)
        assert client.get("/api/policies/compare?drg_code=470").status_code in (401, 403)

    def test_patient_and_hospital_cannot_write(self, client: TestClient) -> None:
        payload = {"payer_name": "Aetna", "plan_name": "Silver"}
        for user in (PATIENT, HOSPITAL):
            assert client.post("/api/policies", json=payload, headers=_auth_header(user)).status_code == 403

    def test_owner_scoped_insurer_permissions(self, client: TestClient) -> None:
        # Insurer A creates own policy (auto-assigned to INSURER-A)
        r_create = client.post(
            "/api/policies",
            json={"payer_name": "Aetna", "plan_name": "PPO", "default_copay": 40.0},
            headers=_auth_header(INSURER_A),
        )
        assert r_create.status_code == 201
        pol_a_id = r_create.json()["policy_id"]
        assert r_create.json()["insurer_user_id"] == "INSURER-A"

        # Insurer A cannot create on behalf of Insurer B
        r_spoof = client.post(
            "/api/policies",
            json={"payer_name": "Cigna", "plan_name": "Open", "insurer_user_id": "INSURER-B"},
            headers=_auth_header(INSURER_A),
        )
        assert r_spoof.status_code == 403

        # Insurer A CAN edit own policy and rules
        assert client.put(
            f"/api/policies/{pol_a_id}",
            json={"default_copay": 50.0},
            headers=_auth_header(INSURER_A),
        ).status_code == 200
        assert client.put(
            f"/api/policies/{pol_a_id}/rules",
            json={"rules": [{"billing_code": "470", "setting": "INPATIENT", "is_covered": True}]},
            headers=_auth_header(INSURER_A),
        ).status_code == 200

        # Insurer A CANNOT reassign ownership
        assert client.put(
            f"/api/policies/{pol_a_id}",
            json={"insurer_user_id": "INSURER-B"},
            headers=_auth_header(INSURER_A),
        ).status_code == 403

        # Insurer B CANNOT edit Insurer A's policy or rules
        assert client.put(
            f"/api/policies/{pol_a_id}",
            json={"default_copay": 99.0},
            headers=_auth_header(INSURER_B),
        ).status_code == 403
        assert client.put(
            f"/api/policies/{pol_a_id}/rules",
            json={"rules": [{"billing_code": "470", "setting": "INPATIENT", "is_covered": False}]},
            headers=_auth_header(INSURER_B),
        ).status_code == 403

        # Admin creates unowned policy (insurer_user_id = None)
        r_unowned = client.post(
            "/api/policies",
            json={"payer_name": "Humana", "plan_name": "Base"},
            headers=_auth_header(ADMIN),
        )
        assert r_unowned.status_code == 201
        unowned_id = r_unowned.json()["policy_id"]
        assert r_unowned.json()["insurer_user_id"] is None

        # Insurers CANNOT edit unowned policy; admin CAN
        assert client.put(
            f"/api/policies/{unowned_id}",
            json={"default_copay": 25.0},
            headers=_auth_header(INSURER_A),
        ).status_code == 403
        assert client.put(
            f"/api/policies/{unowned_id}",
            json={"default_copay": 25.0},
            headers=_auth_header(ADMIN),
        ).status_code == 200
        # Admin CAN edit Insurer A's policy too
        assert client.put(
            f"/api/policies/{pol_a_id}",
            json={"notes": "Reviewed by admin"},
            headers=_auth_header(ADMIN),
        ).status_code == 200

    def test_compare_validation_and_export(self, client: TestClient, db: FakePolicyDB) -> None:
        # Missing both billing_code and drg_code -> 422
        assert client.get("/api/policies/compare", headers=_auth_header(PATIENT)).status_code == 422
        # Fewer than 2 policy_ids -> 422
        assert client.post("/api/policies/compare-matrix", json={"policy_ids": ["ONLY-1"]}, headers=_auth_header(PATIENT)).status_code == 422

        db.seed_mrf_row({
            "id": "MRF-EXP", "hospital_name": "General Hospital", "payer_name": "Aetna",
            "plan_name": "PPO", "billing_code": "470", "billing_code_type": "MS-DRG",
            "drg_code": "470", "service_description": "Joint Replacement", "setting": "INPATIENT",
            "price_type": "payer_negotiated", "price_representation": "dollar", "price_amount": 17500.0,
            "price_percentage": None, "price_algorithm": None, "currency": "USD",
            "validation_status": "VALID", "quality_score": 100, "is_benchmark_eligible": True, "warnings": [],
        })
        r_csv = client.get("/api/policies/compare/export?drg_code=470&format=csv", headers=_auth_header(PATIENT))
        assert r_csv.status_code == 200
        assert "text/csv" in r_csv.headers["content-type"]
        assert "Aetna" in r_csv.text

    def test_openapi_routes_registered(self, client: TestClient) -> None:
        paths = client.get("/openapi.json").json().get("paths", {})
        for expected in (
            "/api/policies",
            "/api/policies/filters",
            "/api/policies/compare",
            "/api/policies/compare-matrix",
            "/api/policies/compare/export",
            "/api/policies/{policy_id}",
            "/api/policies/{policy_id}/rules",
        ):
            assert expected in paths
