"""
tests/test_audit.py — Tests for the audit system (offline, no PostgreSQL).

Covers:
  - AuditLogger (fire-and-forget, error resilience)
  - AuditAnalyzer (all 4 checks + integrity classification)
  - AuditReport (to_dict, severity counts, summary)
  - API endpoints GET /audit/report and GET /audit/log
"""
from __future__ import annotations

import pytest
from datetime import datetime, timezone
from typing import Dict, List, Optional
from unittest.mock import MagicMock, patch as _patch

from fastapi.testclient import TestClient

from ledger.audit import (
    AuditAction,
    AuditAnalyzer,
    AuditEvent,
    AuditLogger,
    AuditReport,
    AuditStatus,
    IntegrityIssue,
    IntegrityStatus,
    Severity,
    _classify_integrity,
)
from ledger.bill_hasher import BillHasher
from ledger.blockchain import BlockchainLedger
from ledger.hashing import GENESIS_HASH, compute_block_hash
from ledger.models import LedgerRecord
from ledger.verifier import BillVerifier


# ─────────────────────────────────────────────────────────────────────────────
# In-memory fakes
# ─────────────────────────────────────────────────────────────────────────────

class FakeDB:
    def __init__(self):
        self._blocks: List[LedgerRecord] = []
        self._bill_index: Dict[str, LedgerRecord] = {}
        self._audit_events: list = []

    # Ledger ops
    def bill_hash_exists(self, h): return h in self._bill_index
    def fetch_block_by_bill_hash(self, h): return self._bill_index.get(h)
    def fetch_all_blocks(self): return list(self._blocks)
    def fetch_latest_block(self): return self._blocks[-1] if self._blocks else None
    def fetch_block_by_index(self, i): return next((b for b in self._blocks if b.index == i), None)

    def insert_block(self, record: LedgerRecord) -> bool:
        if any(b.index == record.index for b in self._blocks):
            return False
        self._blocks.append(record)
        self._blocks.sort(key=lambda b: b.index)
        self._bill_index[record.bill_hash] = record
        return True

    # Audit ops
    def insert_audit_event(self, action, status, bill_hash=None,
                           block_index=None, actor=None, detail=None):
        self._audit_events.append({
            "id": len(self._audit_events) + 1,
            "action": action, "status": status,
            "bill_hash": bill_hash, "block_index": block_index,
            "actor": actor, "detail": detail,
            "created_at": datetime.now(tz=timezone.utc),
        })

    def fetch_audit_events(self, action=None, limit=100, offset=0):
        rows = self._audit_events
        if action:
            rows = [r for r in rows if r["action"] == action]
        return list(reversed(rows))[offset:offset + limit]

    def count_audit_events(self, action=None):
        return sum(action in (None, r["action"]) for r in self._audit_events)

    # Tamper helper
    def _tamper_block(self, list_index: int, block: LedgerRecord):
        old = self._blocks[list_index]
        self._bill_index.pop(old.bill_hash, None)
        self._blocks[list_index] = block
        self._bill_index[block.bill_hash] = block


SAMPLE_BILL = {"patient_id": "P001", "amount": 1500.0, "service": "MRI"}


@pytest.fixture
def env():
    db       = FakeDB()
    ledger   = BlockchainLedger(db)
    verifier = BillVerifier(db, ledger)
    audit_lg = AuditLogger(db)
    return db, ledger, verifier, audit_lg


@pytest.fixture
def env_with_bill(env):
    db, ledger, verifier, audit_lg = env
    ledger.add_record(SAMPLE_BILL)
    return db, ledger, verifier, audit_lg


# ─────────────────────────────────────────────────────────────────────────────
# AuditLogger
# ─────────────────────────────────────────────────────────────────────────────

class TestAuditLogger:
    def test_log_writes_to_db(self, env):
        db, _, _, lg = env
        lg.log(AuditAction.UPLOAD, status=AuditStatus.SUCCESS,
               bill_hash="a" * 64, block_index=0, detail="ok")
        assert db.count_audit_events() == 1

    def test_log_records_action(self, env):
        db, _, _, lg = env
        lg.log(AuditAction.VERIFICATION, status=AuditStatus.FAILURE)
        event = db.fetch_audit_events()[0]
        assert event["action"] == "verification"

    def test_log_records_status(self, env):
        db, _, _, lg = env
        lg.log(AuditAction.UPLOAD, status=AuditStatus.TAMPERED)
        event = db.fetch_audit_events()[0]
        assert event["status"] == "tampered"

    def test_log_never_raises_on_db_error(self):
        """Audit failures must never crash the calling code."""
        bad_db = MagicMock()
        bad_db.insert_audit_event.side_effect = RuntimeError("db dead")
        lg = AuditLogger(bad_db)
        lg.log(AuditAction.UPLOAD, status=AuditStatus.SUCCESS)  # must not raise

    def test_log_optional_fields_can_be_none(self, env):
        db, _, _, lg = env
        lg.log(AuditAction.VALIDATION, status=AuditStatus.SUCCESS)
        event = db.fetch_audit_events()[0]
        assert event["bill_hash"]   is None
        assert event["block_index"] is None
        assert event["actor"]       is None

    def test_multiple_events_accumulate(self, env):
        db, _, _, lg = env
        for _ in range(5):
            lg.log(AuditAction.UPLOAD, status=AuditStatus.SUCCESS)
        assert db.count_audit_events() == 5


# ─────────────────────────────────────────────────────────────────────────────
# AuditAnalyzer — clean chain
# ─────────────────────────────────────────────────────────────────────────────

class TestAuditAnalyzerCleanChain:
    def test_empty_chain_is_safe(self, env):
        db, ledger, _, _ = env
        report = AuditAnalyzer(db, ledger).run()
        assert report.integrity == IntegrityStatus.SAFE
        assert report.issues == []
        assert report.total_blocks == 0

    def test_single_block_safe(self, env_with_bill):
        db, ledger, _, _ = env_with_bill
        report = AuditAnalyzer(db, ledger).run()
        assert report.integrity == IntegrityStatus.SAFE
        assert report.total_blocks == 1
        assert report.issues == []

    def test_multi_block_safe(self, env):
        db, ledger, _, _ = env
        for i in range(5):
            ledger.add_record({f"bill": i})
        report = AuditAnalyzer(db, ledger).run()
        assert report.integrity == IntegrityStatus.SAFE
        assert report.total_blocks == 5
        assert len(report.issues) == 0

    def test_report_to_dict_safe(self, env):
        db, ledger, _, _ = env
        ledger.add_record(SAMPLE_BILL)
        d = AuditAnalyzer(db, ledger).run().to_dict()
        assert d["integrity"] == "SAFE"
        assert d["issues"] == []
        assert "total_blocks" in d
        assert "checked_at" in d


# ─────────────────────────────────────────────────────────────────────────────
# AuditAnalyzer — MODIFIED_RECORD (CRITICAL)
# ─────────────────────────────────────────────────────────────────────────────

class TestAuditAnalyzerModifiedRecord:
    def test_bill_hash_modification_detected(self, env_with_bill):
        db, ledger, _, _ = env_with_bill
        original = db._blocks[0]
        tampered = LedgerRecord(
            index=original.index,
            timestamp=original.timestamp,
            bill_hash="ff" * 32,             # modified
            previous_hash=original.previous_hash,
            current_hash=original.current_hash,   # stored unchanged
        )
        db._tamper_block(0, tampered)

        report = AuditAnalyzer(db, ledger).run()
        assert report.integrity == IntegrityStatus.COMPROMISED
        types = {i.type for i in report.issues}
        assert "MODIFIED_RECORD" in types

    def test_modified_record_severity_critical(self, env_with_bill):
        db, ledger, _, _ = env_with_bill
        original = db._blocks[0]
        tampered = LedgerRecord(
            index=original.index, timestamp=original.timestamp,
            bill_hash="aa" * 32, previous_hash=original.previous_hash,
            current_hash=original.current_hash,
        )
        db._tamper_block(0, tampered)
        report = AuditAnalyzer(db, ledger).run()
        critical = [i for i in report.issues if i.type == "MODIFIED_RECORD"]
        assert all(i.severity == Severity.CRITICAL for i in critical)

    def test_modified_record_includes_block_index(self, env_with_bill):
        db, ledger, _, _ = env_with_bill
        original = db._blocks[0]
        tampered = LedgerRecord(
            index=original.index, timestamp=original.timestamp,
            bill_hash="bb" * 32, previous_hash=original.previous_hash,
            current_hash=original.current_hash,
        )
        db._tamper_block(0, tampered)
        report = AuditAnalyzer(db, ledger).run()
        issue = next(i for i in report.issues if i.type == "MODIFIED_RECORD")
        assert issue.block_index == 0

    def test_modified_record_reason_contains_hash_info(self, env_with_bill):
        db, ledger, _, _ = env_with_bill
        original = db._blocks[0]
        tampered = LedgerRecord(
            index=original.index, timestamp=original.timestamp,
            bill_hash="cc" * 32, previous_hash=original.previous_hash,
            current_hash=original.current_hash,
        )
        db._tamper_block(0, tampered)
        report = AuditAnalyzer(db, ledger).run()
        issue = next(i for i in report.issues if i.type == "MODIFIED_RECORD")
        assert "stored" in issue.reason.lower() or "recomputed" in issue.reason.lower()


# ─────────────────────────────────────────────────────────────────────────────
# AuditAnalyzer — MISSING_LINK (HIGH)
# ─────────────────────────────────────────────────────────────────────────────

class TestAuditAnalyzerMissingLink:
    def _add_two_bills(self, env):
        db, ledger, _, _ = env
        ledger.add_record(SAMPLE_BILL)
        ledger.add_record({"x": 2})
        return db, ledger

    def test_broken_chain_link_detected(self, env):
        db, ledger = self._add_two_bills(env)
        b1 = db._blocks[1]
        tampered = LedgerRecord(
            index=b1.index, timestamp=b1.timestamp,
            bill_hash=b1.bill_hash, previous_hash="0" * 64,  # wrong
            current_hash=b1.current_hash,
        )
        db._tamper_block(1, tampered)
        report = AuditAnalyzer(db, ledger).run()
        types = {i.type for i in report.issues}
        assert "MISSING_LINK" in types

    def test_missing_link_severity_high(self, env):
        db, ledger = self._add_two_bills(env)
        b1 = db._blocks[1]
        tampered = LedgerRecord(
            index=b1.index, timestamp=b1.timestamp,
            bill_hash=b1.bill_hash, previous_hash="1" * 64,
            current_hash=b1.current_hash,
        )
        db._tamper_block(1, tampered)
        report = AuditAnalyzer(db, ledger).run()
        links = [i for i in report.issues if i.type == "MISSING_LINK"]
        assert all(i.severity == Severity.HIGH for i in links)

    def test_missing_link_integrity_compromised(self, env):
        db, ledger = self._add_two_bills(env)
        b1 = db._blocks[1]
        tampered = LedgerRecord(
            index=b1.index, timestamp=b1.timestamp,
            bill_hash=b1.bill_hash, previous_hash="2" * 64,
            current_hash=b1.current_hash,
        )
        db._tamper_block(1, tampered)
        report = AuditAnalyzer(db, ledger).run()
        assert report.integrity == IntegrityStatus.COMPROMISED


# ─────────────────────────────────────────────────────────────────────────────
# AuditAnalyzer — GENESIS_MISMATCH (HIGH)
# ─────────────────────────────────────────────────────────────────────────────

class TestAuditAnalyzerGenesisMismatch:
    def test_wrong_genesis_hash_detected(self, env_with_bill):
        db, ledger, _, _ = env_with_bill
        original = db._blocks[0]
        tampered = LedgerRecord(
            index=original.index, timestamp=original.timestamp,
            bill_hash=original.bill_hash, previous_hash="dead" * 16,
            current_hash=original.current_hash,
        )
        db._tamper_block(0, tampered)
        report = AuditAnalyzer(db, ledger).run()
        types = {i.type for i in report.issues}
        assert "GENESIS_MISMATCH" in types


# ─────────────────────────────────────────────────────────────────────────────
# IntegrityStatus classification
# ─────────────────────────────────────────────────────────────────────────────

class TestClassifyIntegrity:
    def test_no_issues_safe(self):
        assert _classify_integrity([]) == IntegrityStatus.SAFE

    def test_critical_issue_compromised(self):
        issue = IntegrityIssue("MODIFIED_RECORD", Severity.CRITICAL, 0, None, "x")
        assert _classify_integrity([issue]) == IntegrityStatus.COMPROMISED

    def test_high_issue_compromised(self):
        issue = IntegrityIssue("MISSING_LINK", Severity.HIGH, 1, None, "x")
        assert _classify_integrity([issue]) == IntegrityStatus.COMPROMISED

    def test_medium_issue_warning(self):
        issue = IntegrityIssue("INDEX_GAP", Severity.MEDIUM, 2, None, "x")
        assert _classify_integrity([issue]) == IntegrityStatus.WARNING


# ─────────────────────────────────────────────────────────────────────────────
# AuditReport
# ─────────────────────────────────────────────────────────────────────────────

class TestAuditReport:
    def _make_report(self, issues=None):
        return AuditReport(
            integrity=IntegrityStatus.COMPROMISED if issues else IntegrityStatus.SAFE,
            issues=issues or [],
            total_blocks=5,
            events_logged=10,
        )

    def test_to_dict_has_required_keys(self):
        d = self._make_report().to_dict()
        for key in ("integrity", "issues", "total_blocks", "events_logged",
                    "checked_at", "summary"):
            assert key in d

    def test_safe_dict(self):
        d = self._make_report().to_dict()
        assert d["integrity"] == "SAFE"
        assert d["issues"]    == []

    def test_compromised_dict(self):
        issue = IntegrityIssue("MODIFIED_RECORD", Severity.CRITICAL, 0, "a"*64, "bad")
        d = self._make_report(issues=[issue]).to_dict()
        assert d["integrity"] == "COMPROMISED"
        assert len(d["issues"]) == 1
        assert d["issues"][0]["type"] == "MODIFIED_RECORD"
        assert d["issues"][0]["severity"] == "CRITICAL"
        assert d["issues"][0]["block_index"] == 0

    def test_critical_count(self):
        issues = [
            IntegrityIssue("MODIFIED_RECORD", Severity.CRITICAL, 0, None, "x"),
            IntegrityIssue("MISSING_LINK",    Severity.HIGH,     1, None, "x"),
        ]
        report = self._make_report(issues=issues)
        assert report.critical_count == 1
        assert report.high_count == 1

    def test_summary_safe(self):
        report = self._make_report()
        report.integrity = IntegrityStatus.SAFE
        assert "SAFE" in report.summary

    def test_summary_compromised(self):
        issue = IntegrityIssue("MODIFIED_RECORD", Severity.CRITICAL, 0, None, "x")
        report = self._make_report(issues=[issue])
        assert "COMPROMISED" in report.summary


# ─────────────────────────────────────────────────────────────────────────────
# API — GET /audit/report  and  GET /audit/log
# ─────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def api_client():
    from api.main import create_app
    from ledger.db import Database as _Database
    from ledger.blockchain import BlockchainLedger as _Ledger

    fake_db       = FakeDB()
    fake_ledger   = BlockchainLedger(fake_db)
    fake_verifier = BillVerifier(fake_db, fake_ledger)
    fake_audit_lg = AuditLogger(fake_db)

    app = create_app()

    with (
        _patch.object(_Database, "connect",      lambda self: None),
        _patch.object(_Database, "close",        lambda self: None),
        _patch.object(_Ledger,   "chain_length", lambda self: 0),
    ):
        with TestClient(app, raise_server_exceptions=True) as c:
            c.app.state.db           = fake_db
            c.app.state.ledger       = fake_ledger
            c.app.state.verifier     = fake_verifier
            c.app.state.audit_logger = fake_audit_lg
            yield c


class TestAuditReportEndpoint:
    def test_report_200(self, api_client):
        assert api_client.get("/audit/report").status_code == 200

    def test_report_empty_chain_safe(self, api_client):
        body = api_client.get("/audit/report").json()
        assert body["integrity"]    == "SAFE"
        assert body["issues"]       == []
        assert body["total_blocks"] == 0

    def test_report_after_add_safe(self, api_client):
        api_client.post("/ledger/add", json={"bill": SAMPLE_BILL})
        body = api_client.get("/audit/report").json()
        assert body["integrity"]    == "SAFE"
        assert body["total_blocks"] == 1

    def test_report_has_required_fields(self, api_client):
        body = api_client.get("/audit/report").json()
        for key in ("integrity", "issues", "total_blocks",
                    "events_logged", "checked_at", "summary"):
            assert key in body

    def test_report_summary_is_string(self, api_client):
        body = api_client.get("/audit/report").json()
        assert isinstance(body["summary"], str)
        assert len(body["summary"]) > 0


class TestAuditLogEndpoint:
    def test_log_200(self, api_client):
        assert api_client.get("/audit/log").status_code == 200

    def test_log_empty_initially(self, api_client):
        body = api_client.get("/audit/log").json()
        assert body["total"]  == 0
        assert body["events"] == []

    def test_log_records_upload(self, api_client):
        api_client.post("/ledger/add", json={"bill": SAMPLE_BILL})
        body = api_client.get("/audit/log").json()
        assert body["total"] >= 1
        actions = [e["action"] for e in body["events"]]
        assert "upload" in actions

    def test_log_records_verification(self, api_client):
        res = api_client.post("/ledger/add", json={"bill": SAMPLE_BILL})
        h = res.json()["hash"]
        api_client.get(f"/ledger/verify/{h}")
        body = api_client.get("/audit/log").json()
        actions = [e["action"] for e in body["events"]]
        assert "verification" in actions

    def test_log_filter_by_action(self, api_client):
        api_client.post("/ledger/add", json={"bill": SAMPLE_BILL})
        body = api_client.get("/audit/log?action=upload").json()
        assert all(e["action"] == "upload" for e in body["events"])

    def test_log_invalid_action_422(self, api_client):
        res = api_client.get("/audit/log?action=INVALID")
        assert res.status_code == 422

    def test_log_pagination_limit(self, api_client):
        for i in range(5):
            api_client.post("/ledger/add", json={"bill": {f"i": i}})
        body = api_client.get("/audit/log?limit=2").json()
        assert len(body["events"]) <= 2
        assert body["limit"] == 2

    def test_log_has_required_fields(self, api_client):
        body = api_client.get("/audit/log").json()
        for key in ("total", "limit", "offset", "events"):
            assert key in body
