"""
scripts/run_local_demo.py — Localhost launcher when remote PostgreSQL/Supabase is unreachable.

Runs the REAL MediVerify FastAPI application (all routers, JWT auth, RBAC,
PDF extraction, clause extraction, grounding validation, evidence review,
cross-payer comparison, claim validation, and audit logging) using an
offline in-memory database adapter + real private PDF storage on disk
(storage/policies/).

Does NOT modify any production code in api/ or ledger/.
Once LEDGER_DATABASE_URL in .env points to a live PostgreSQL instance, run:
    .\\.venv\\Scripts\\uvicorn.exe api.main:app --reload --port 8000
"""
from __future__ import annotations

import hashlib
import os
import secrets
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")
if not os.getenv("JWT_SECRET_KEY") or "CHANGE_ME" in os.getenv("JWT_SECRET_KEY", ""):
    os.environ["JWT_SECRET_KEY"] = secrets.token_hex(32)

import uvicorn
from api.dependencies import (
    get_clause_extraction_service,
    get_policy_comparison_service,
    get_policy_review_service,
    get_policy_service,
    get_policy_validation_service,
)
from api.main import create_app
from api.services.clause_extraction_service import ClauseExtractionService
from api.services.policy_comparison_service import PolicyComparisonService
from api.services.policy_review_service import PolicyReviewService
from api.services.policy_service import PolicyService
from api.services.policy_validation_service import PolicyValidationService
from api.ws import ConnectionManager
from ledger.audit import AuditLogger
from ledger.blockchain import BlockchainLedger
from ledger.cache import HashCache
from ledger.config import configure_logging
from ledger.models import LedgerRecord
from ledger.settings import get_settings
from ledger.verifier import BillVerifier
from tests.test_policy_phases4_6 import InMemoryFullStore


class LocalDemoDB(InMemoryFullStore):
    """Offline in-memory adapter supporting core MediVerify + full Policy Intelligence."""

    def __init__(self) -> None:
        super().__init__()
        pw_hash = "sha256:" + hashlib.sha256(b"password").hexdigest()
        self.users: Dict[str, dict] = {
            "ADMIN-01": {"user_id": "ADMIN-01", "email": "admin@healthclaim.com", "password_hash": pw_hash, "user_type": "admin", "full_name": "System Admin", "is_verified": True},
            "INSURER-01": {"user_id": "INSURER-01", "email": "insurer@healthclaim.com", "password_hash": pw_hash, "user_type": "insurer", "full_name": "Shield Insurance Ltd", "is_verified": True},
            "HOSPITAL-01": {"user_id": "HOSPITAL-01", "email": "hospital@healthclaim.com", "password_hash": pw_hash, "user_type": "hospital", "full_name": "General City Hospital", "is_verified": True},
            "HOSPITAL-02": {"user_id": "HOSPITAL-02", "email": "stjude@healthclaim.com", "password_hash": pw_hash, "user_type": "hospital", "full_name": "St. Jude Medical Clinic", "is_verified": False},
            "PATIENT-01": {"user_id": "PATIENT-01", "email": "patient@healthclaim.com", "password_hash": pw_hash, "user_type": "patient", "full_name": "John Doe", "is_verified": True},
        }
        self._blocks: List[LedgerRecord] = []
        self._bill_index: Dict[str, LedgerRecord] = {}
        self._pricing: List[dict] = [
            {"id": 1, "bill_category": "Diagnostics", "bill_item_name": "MRI Scan", "standard_price": 1200.0},
            {"id": 2, "bill_category": "Procedure", "bill_item_name": "Joint Replacement", "standard_price": 18000.0},
            {"id": 3, "bill_category": "Procedure", "bill_item_name": "Knee Surgery", "standard_price": 8000.0},
            {"id": 4, "bill_category": "Procedure", "bill_item_name": "Cataract Surgery", "standard_price": 3000.0},
        ]
        self._claims: Dict[str, dict] = {
            "CLM-DEMO-001": {
                "claim_id": "CLM-DEMO-001",
                "claim_number": "CLM-DEMO-001",
                "patient_id": "PATIENT-01",
                "patient_name": "John Doe",
                "hospital_id": "HOSPITAL-01",
                "hospital_name": "General City Hospital",
                "total_amount": 24500.0,
                "claim_status": "pending",
                "fraud_score": 0.30,
                "fraud_risk_level": "medium",
                "ai_verification_result": "Demo claim awaiting policy review.",
                "blockchain_tx_hash": None,
                "blockchain_verified": False,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "items": [
                    {
                        "id": 1,
                        "claim_id": "CLM-DEMO-001",
                        "bill_category": "Procedure",
                        "bill_item_name": "Joint Replacement",
                        "quantity": 1,
                        "unit_price": 24500.0,
                        "total_price": 24500.0,
                        "price_deviation": 36.1,
                        "is_validated": False,
                        "xai_reason": "Exceeds reference rate by >30%",
                        "patient_evidence": None,
                        "is_overturned": False,
                    }
                ],
            }
        }

    # Users
    def insert_user(self, user: dict) -> bool:
        if any(u["email"] == user["email"] for u in self.users.values()):
            return False
        self.users[user["user_id"]] = dict(user)
        return True

    def fetch_user_by_email(self, email: str) -> Optional[dict]:
        norm = email.strip().lower()
        return next((dict(u) for u in self.users.values() if u["email"].strip().lower() == norm), None)

    def fetch_user_by_id(self, user_id: str) -> Optional[dict]:
        u = self.users.get(user_id)
        return dict(u) if u else None

    def fetch_all_users(self) -> List[dict]:
        return [
            {k: v for k, v in u.items() if k != "password_hash"}
            for u in self.users.values()
        ]

    def update_user_verification(self, user_id: str, is_verified: bool) -> bool:
        if user_id not in self.users:
            return False
        self.users[user_id]["is_verified"] = is_verified
        return True

    def update_user_role(self, user_id: str, user_type: str) -> bool:
        if user_id not in self.users:
            return False
        self.users[user_id]["user_type"] = user_type
        return True

    # Claims & pricing
    def insert_claim(self, claim: dict, items: List[dict]) -> bool:
        p = self.users.get(claim["patient_id"], {})
        h = self.users.get(claim["hospital_id"], {})
        rec = {
            **claim,
            "patient_name": p.get("full_name", claim["patient_id"]),
            "hospital_name": h.get("full_name", claim["hospital_id"]),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "items": [{**it, "id": idx + 1, "claim_id": claim["claim_id"]} for idx, it in enumerate(items)],
        }
        self._claims[claim["claim_id"]] = rec
        return True

    def fetch_claim_by_id(self, claim_id: str) -> Optional[dict]:
        c = self._claims.get(claim_id)
        return dict(c) if c else None

    def fetch_claims_by_user(self, user_id: str, user_type: str) -> List[dict]:
        if user_type == "patient":
            return [dict(c) for c in self._claims.values() if c["patient_id"] == user_id]
        if user_type == "hospital":
            return [dict(c) for c in self._claims.values() if c["hospital_id"] == user_id]
        return [dict(c) for c in self._claims.values()]

    def fetch_all_claims(self) -> List[dict]:
        return [dict(c) for c in self._claims.values()]

    def update_claim_status(self, claim_id: str, status: str, blockchain_tx_hash=None, blockchain_verified=None) -> bool:
        c = self._claims.get(claim_id)
        if not c:
            return False
        c["claim_status"] = status
        if blockchain_tx_hash is not None:
            c["blockchain_tx_hash"] = blockchain_tx_hash
        if blockchain_verified is not None:
            c["blockchain_verified"] = blockchain_verified
        return True

    def submit_evidence(self, claim_id: str, item_id: int, evidence: str) -> bool:
        return True

    def fetch_standard_pricing(self) -> List[dict]:
        return list(self._pricing)

    def update_standard_price(self, id: int, price: float) -> bool:
        for p in self._pricing:
            if p["id"] == id:
                p["standard_price"] = price
                return True
        return False

    def fetch_hospital_performance(self) -> List[dict]:
        out = []
        for u in self.users.values():
            if u["user_type"] == "hospital":
                cs = [c for c in self._claims.values() if c["hospital_id"] == u["user_id"]]
                out.append({
                    "hospital_id": u["user_id"],
                    "hospital_name": u["full_name"],
                    "total_claims": len(cs),
                    "approved_claims": sum(1 for c in cs if c["claim_status"] == "approved"),
                    "rejected_claims": sum(1 for c in cs if c["claim_status"] == "rejected"),
                    "fraud_claims": sum(1 for c in cs if c["claim_status"] == "fraud_detected"),
                    "avg_fraud_score": round(sum(c["fraud_score"] for c in cs) / len(cs), 3) if cs else 0.0,
                })
        return out

    # Ledger
    def insert_block(self, record: LedgerRecord) -> bool:
        if any(b.index == record.index for b in self._blocks):
            return False
        self._blocks.append(record)
        self._blocks.sort(key=lambda b: b.index)
        self._bill_index[record.bill_hash] = record
        return True

    def fetch_all_blocks(self) -> List[LedgerRecord]:
        return list(self._blocks)

    def fetch_latest_block(self) -> Optional[LedgerRecord]:
        return self._blocks[-1] if self._blocks else None

    def fetch_block_by_index(self, index: int) -> Optional[LedgerRecord]:
        return next((b for b in self._blocks if b.index == index), None)

    def bill_hash_exists(self, bill_hash: str) -> bool:
        return bill_hash in self._bill_index

    def fetch_block_by_bill_hash(self, bill_hash: str) -> Optional[LedgerRecord]:
        return self._bill_index.get(bill_hash)

    def chain_length(self) -> int:
        return len(self._blocks)

    # Audit log
    def fetch_audit_events(self, action: Optional[str] = None, limit: int = 100, offset: int = 0) -> list:
        ev = list(reversed(self.audit_events))
        if action:
            ev = [e for e in ev if e["action"] == action]
        return ev[offset : offset + limit]

    def count_audit_events(self) -> int:
        return len(self.audit_events)


def build_local_demo_app():
    settings = get_settings()
    configure_logging(settings.ledger_log_level, settings.ledger_log_format)

    db = LocalDemoDB()
    cache = HashCache(maxsize=4096)
    ledger = BlockchainLedger(db)
    verifier = BillVerifier(db, ledger, cache)
    audit_logger = AuditLogger(db)
    conn_mgr = ConnectionManager()

    policy_svc = PolicyService(db=db, audit_logger=audit_logger, settings=settings)
    policy_svc._repo = db  # type: ignore[assignment]
    clause_svc = ClauseExtractionService(db=db, audit_logger=audit_logger, settings=settings)
    clause_svc._repo = db  # type: ignore[assignment]
    review_svc = PolicyReviewService(db=db, audit_logger=audit_logger)
    review_svc._repo = db  # type: ignore[assignment]
    comp_svc = PolicyComparisonService(db=db, audit_logger=audit_logger)
    comp_svc._repo = db  # type: ignore[assignment]
    val_svc = PolicyValidationService(db=db, audit_logger=audit_logger)
    val_svc._repo = db  # type: ignore[assignment]

    @asynccontextmanager
    async def demo_lifespan(app):
        app.state.db = db
        app.state.ledger = ledger
        app.state.verifier = verifier
        app.state.audit_logger = audit_logger
        app.state.connection_manager = conn_mgr
        app.state.settings = settings
        print("MediVerify LOCAL OFFLINE DEMO API ready on http://localhost:8000")
        print("Seeded accounts (password: 'password'): insurer@healthclaim.com | admin@healthclaim.com")
        try:
            yield
        finally:
            await conn_mgr.disconnect_all()

    app = create_app()
    app.router.lifespan_context = demo_lifespan
    app.dependency_overrides[get_policy_service] = lambda: policy_svc
    app.dependency_overrides[get_clause_extraction_service] = lambda: clause_svc
    app.dependency_overrides[get_policy_review_service] = lambda: review_svc
    app.dependency_overrides[get_policy_comparison_service] = lambda: comp_svc
    app.dependency_overrides[get_policy_validation_service] = lambda: val_svc
    return app


app = build_local_demo_app()

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
