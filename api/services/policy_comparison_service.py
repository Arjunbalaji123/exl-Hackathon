"""
api/services/policy_comparison_service.py — Phase 5 Cross-Payer Policy Comparison Engine.

Compares 2 or more insurance policies across structured policy requirements:
  - Coverage, Exclusions, Reimbursement limits, Deductibles, Copayments,
    Coinsurance, Prior authorization, Medical necessity, Submission deadlines,
    Required documentation, DRG-specific conditions, Length-of-stay / restrictions.

Strict safety & fairness rules:
  - NEVER classifies missing information as an exclusion ("not_specified").
  - NEVER treats differing payer terms as errors ("different").
  - Explicitly warns on incompatible currencies, limit types, or non-overlapping effective periods.
  - Provides source clause ID, page number, and verbatim quote for every cell.
"""
from __future__ import annotations

import csv
import io
import logging
import re
import time
import uuid
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException, status

from api.schemas.policy_workflow import (
    ComparisonMatrixRow,
    ComparisonPayerCell,
    ComparisonStatus,
)
from ledger.audit import AuditAction, AuditStatus
from ledger.policy_db import PolicyRepository

logger = logging.getLogger(__name__)


def _norm_tokens(text: str) -> set[str]:
    return {t for t in re.sub(r"[^a-z0-9\s]", " ", (text or "").lower()).split() if len(t) >= 3}


def _clause_matches_filter(
    clause: dict,
    procedure: Optional[str],
    drg_code: Optional[str],
) -> bool:
    if not procedure and not drg_code:
        return True
    if drg_code:
        norm_drg = drg_code.strip().upper()
        if not norm_drg.startswith("DRG-"):
            digits = re.sub(r"\D", "", norm_drg)
            if digits:
                norm_drg = f"DRG-{digits}"
        if norm_drg in [d.upper() for d in (clause.get("drg_codes") or [])]:
            return True
    if procedure:
        proc_tokens = _norm_tokens(procedure)
        clause_text = f"{clause.get('procedure_name') or ''} {clause.get('source_text') or ''}"
        c_tokens = _norm_tokens(clause_text)
        if proc_tokens and (
            procedure.strip().lower() in clause_text.lower()
            or len(proc_tokens & c_tokens) / len(proc_tokens) >= 0.6
        ):
            return True
        return False
    return False


def _dates_overlap(doc_a: dict, doc_b: dict) -> Optional[bool]:
    """Return True if effective windows overlap, False if disjoint, None if unspecified."""
    eff_a, exp_a = doc_a.get("effective_date"), doc_a.get("expiration_date")
    eff_b, exp_b = doc_b.get("effective_date"), doc_b.get("expiration_date")
    if not eff_a or not eff_b:
        return None
    try:
        da_start = date.fromisoformat(str(eff_a))
        da_end = date.fromisoformat(str(exp_a)) if exp_a else date.max
        db_start = date.fromisoformat(str(eff_b))
        db_end = date.fromisoformat(str(exp_b)) if exp_b else date.max
        return da_start <= db_end and db_start <= da_end
    except ValueError:
        return None


def _build_cell(doc: dict, display_value: str, raw_value: Any, clause: Optional[dict]) -> ComparisonPayerCell:
    return ComparisonPayerCell(
        document_id=doc["document_id"],
        payer_name=doc["payer_name"],
        policy_name=doc["policy_name"],
        policy_version=doc["current_version"],
        display_value=display_value,
        raw_value=raw_value,
        clause_id=clause["clause_id"] if clause else None,
        source_page=clause.get("source_page") if clause else None,
        source_text=clause.get("source_text") if clause else None,
        review_status=clause.get("review_status") if clause else None,
        currency=clause.get("currency") if clause else None,
        limit_type=clause.get("limit_type") if clause else None,
    )


def _classify_row_status(cells: Dict[str, ComparisonPayerCell], *, has_conditional: bool = False) -> ComparisonStatus:
    non_missing = [c for c in cells.values() if c.raw_value is not None and c.display_value != "Not specified"]
    if not non_missing:
        return ComparisonStatus.NOT_SPECIFIED
    if len(non_missing) < len(cells):
        return ComparisonStatus.REQUIRES_REVIEW
    if has_conditional:
        return ComparisonStatus.CONDITIONAL
    unique_norm = {str(c.raw_value).strip().lower() for c in non_missing}
    if len(unique_norm) == 1:
        return ComparisonStatus.SAME
    return ComparisonStatus.DIFFERENT


class PolicyComparisonService:
    def __init__(self, db: Any, audit_logger: Any) -> None:
        self._db = db
        self._repo = PolicyRepository(db)
        self._audit_logger = audit_logger

    def compare_policies(
        self,
        *,
        policy_ids: List[str],
        procedure: Optional[str] = None,
        drg_code: Optional[str] = None,
        categories: Optional[List[str]] = None,
        actor_id: str,
    ) -> dict:
        t0 = time.perf_counter()
        unique_ids = list(dict.fromkeys(pid.strip() for pid in policy_ids if pid.strip()))
        if len(unique_ids) < 2:
            raise HTTPException(
                status_code=getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", status.HTTP_422_UNPROCESSABLE_ENTITY),
                detail="Please select at least two distinct policies to compare.",
            )

        docs: List[dict] = []
        clauses_by_doc: Dict[str, List[dict]] = {}
        for pid in unique_ids:
            doc = self._repo.fetch_policy_by_id(pid)
            if not doc:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Policy document '{pid}' not found.",
                )
            docs.append(doc)
            all_clauses, _ = self._repo.fetch_clauses(document_id=pid, limit=500, offset=0)
            clauses_by_doc[pid] = all_clauses

        # Compatibility checks (effective periods)
        warnings: List[str] = []
        for i in range(len(docs)):
            for j in range(i + 1, len(docs)):
                overlap = _dates_overlap(docs[i], docs[j])
                if overlap is False:
                    warnings.append(
                        f"Effective periods do not overlap between {docs[i]['payer_name']} "
                        f"({docs[i]['document_id']}) and {docs[j]['payer_name']} ({docs[j]['document_id']})."
                    )

        # Build comparison rows
        matrix: List[ComparisonMatrixRow] = []
        allowed_cats = {c.lower() for c in categories} if categories else None

        def _include_cat(cat: str) -> bool:
            return allowed_cats is None or cat in allowed_cats

        proc_label = procedure.strip() if procedure and procedure.strip() else (drg_code.strip() if drg_code else "Selected Scope")

        # 1. Coverage status for procedure/DRG
        if _include_cat("coverage"):
            cells: Dict[str, ComparisonPayerCell] = {}
            any_cond = False
            for doc in docs:
                pid = doc["document_id"]
                matched = [
                    c for c in clauses_by_doc[pid]
                    if _clause_matches_filter(c, procedure, drg_code)
                    and c.get("coverage_status") in ("covered", "conditional", "excluded", "requires_review")
                ]
                chosen = matched[0] if matched else None
                if chosen:
                    cs = chosen["coverage_status"]
                    if cs == "conditional":
                        any_cond = True
                    disp = cs.replace("_", " ").title()
                    cells[pid] = _build_cell(doc, disp, cs, chosen)
                else:
                    cells[pid] = _build_cell(doc, "Not specified", None, None)
            matrix.append(
                ComparisonMatrixRow(
                    requirement_key="coverage_status",
                    requirement_label=f"Coverage — {proc_label}",
                    category="coverage",
                    status=_classify_row_status(cells, has_conditional=any_cond),
                    note="Missing information is reported as 'Not specified' and never treated as an exclusion.",
                    values=cells,
                )
            )

        # 2. Prior Authorization
        if _include_cat("authorization"):
            cells = {}
            for doc in docs:
                pid = doc["document_id"]
                matched = [
                    c for c in clauses_by_doc[pid]
                    if c.get("prior_authorization") is not None
                    and (_clause_matches_filter(c, procedure, drg_code) or not (procedure or drg_code))
                ]
                chosen = matched[0] if matched else None
                if chosen:
                    val = bool(chosen["prior_authorization"])
                    disp = "Required" if val else "Not Required"
                    if chosen.get("emergency_exception"):
                        disp += " (Emergency Exempt)"
                    cells[pid] = _build_cell(doc, disp, disp, chosen)
                else:
                    cells[pid] = _build_cell(doc, "Not specified", None, None)
            matrix.append(
                ComparisonMatrixRow(
                    requirement_key="prior_authorization",
                    requirement_label="Prior Authorization",
                    category="authorization",
                    status=_classify_row_status(cells),
                    values=cells,
                )
            )

        # 3. Reimbursement Limit (with currency & limit_type compatibility check)
        if _include_cat("financial"):
            cells = {}
            currencies: set[str] = set()
            limit_types: set[str] = set()
            for doc in docs:
                pid = doc["document_id"]
                matched = [
                    c for c in clauses_by_doc[pid]
                    if c.get("reimbursement_limit") is not None
                    and _clause_matches_filter(c, procedure, drg_code)
                ]
                if not matched and not (procedure or drg_code):
                    matched = [c for c in clauses_by_doc[pid] if c.get("reimbursement_limit") is not None]
                elif not matched:
                    # Only fall back to global caps (no specific DRG/procedure)
                    matched = [
                        c for c in clauses_by_doc[pid]
                        if c.get("reimbursement_limit") is not None
                        and not (c.get("drg_codes") or [])
                        and not c.get("procedure_name")
                    ]
                chosen = matched[0] if matched else None
                if chosen:
                    curr = (chosen.get("currency") or "").upper()
                    lt = chosen.get("limit_type") or ""
                    amt = float(chosen["reimbursement_limit"])
                    if curr:
                        currencies.add(curr)
                    if lt:
                        limit_types.add(lt)
                    disp = f"{curr} {amt:,.2f}".strip()
                    if lt:
                        disp += f" ({lt.replace('_', ' ')})"
                    cells[pid] = _build_cell(doc, disp, f"{curr}:{amt}:{lt}", chosen)
                else:
                    cells[pid] = _build_cell(doc, "Not specified", None, None)

            row_note = None
            if len(currencies) > 1:
                msg = f"Incompatible currencies detected for reimbursement limits: {', '.join(sorted(currencies))}."
                warnings.append(msg)
                row_note = msg
            if len(limit_types) > 1:
                msg = f"Different limit units detected: {', '.join(sorted(limit_types))}."
                warnings.append(msg)
                row_note = f"{row_note} {msg}".strip() if row_note else msg

            status_val = (
                ComparisonStatus.REQUIRES_REVIEW
                if (len(currencies) > 1 or len(limit_types) > 1)
                else _classify_row_status(cells)
            )
            matrix.append(
                ComparisonMatrixRow(
                    requirement_key="reimbursement_limit",
                    requirement_label="Maximum Reimbursement Limit",
                    category="financial",
                    status=status_val,
                    note=row_note,
                    values=cells,
                )
            )

            # Deductible, Copayment, Coinsurance
            for key, label, is_pct in (
                ("deductible", "Deductible", False),
                ("copayment", "Copayment", False),
                ("coinsurance_pct", "Coinsurance (%)", True),
            ):
                f_cells: Dict[str, ComparisonPayerCell] = {}
                for doc in docs:
                    pid = doc["document_id"]
                    chosen = next((c for c in clauses_by_doc[pid] if c.get(key) is not None), None)
                    if chosen:
                        val = float(chosen[key])
                        if is_pct:
                            disp = f"{val:g}%"
                            raw = f"{val:g}%"
                        else:
                            curr = (chosen.get("currency") or "").upper()
                            disp = f"{curr} {val:,.2f}".strip()
                            raw = f"{curr}:{val}"
                        f_cells[pid] = _build_cell(doc, disp, raw, chosen)
                    else:
                        f_cells[pid] = _build_cell(doc, "Not specified", None, None)
                matrix.append(
                    ComparisonMatrixRow(
                        requirement_key=key,
                        requirement_label=label,
                        category="financial",
                        status=_classify_row_status(f_cells),
                        values=f_cells,
                    )
                )

        # 4. Claim Submission Deadline
        if _include_cat("claim_submission"):
            cells = {}
            for doc in docs:
                pid = doc["document_id"]
                chosen = next((c for c in clauses_by_doc[pid] if c.get("submission_deadline_days") is not None), None)
                if chosen:
                    days = int(chosen["submission_deadline_days"])
                    cells[pid] = _build_cell(doc, f"{days} days", days, chosen)
                else:
                    cells[pid] = _build_cell(doc, "Not specified", None, None)
            matrix.append(
                ComparisonMatrixRow(
                    requirement_key="submission_deadline_days",
                    requirement_label="Claim Submission Deadline",
                    category="claim_submission",
                    status=_classify_row_status(cells),
                    values=cells,
                )
            )

            # Required documentation
            doc_cells: Dict[str, ComparisonPayerCell] = {}
            for doc in docs:
                pid = doc["document_id"]
                all_docs_set: List[str] = []
                first_clause = None
                for c in clauses_by_doc[pid]:
                    req = c.get("required_documentation") or []
                    if req:
                        if first_clause is None:
                            first_clause = c
                        all_docs_set.extend(req)
                deduped = sorted(dict.fromkeys(all_docs_set))
                if deduped:
                    disp = ", ".join(deduped)
                    doc_cells[pid] = _build_cell(doc, disp, disp, first_clause)
                else:
                    doc_cells[pid] = _build_cell(doc, "Not specified", None, None)
            matrix.append(
                ComparisonMatrixRow(
                    requirement_key="required_documentation",
                    requirement_label="Required Claim Documentation",
                    category="claim_submission",
                    status=_classify_row_status(doc_cells),
                    values=doc_cells,
                )
            )

        # 5. Medical Necessity / Length of Stay
        if _include_cat("medical_necessity"):
            los_cells: Dict[str, ComparisonPayerCell] = {}
            for doc in docs:
                pid = doc["document_id"]
                chosen = next((c for c in clauses_by_doc[pid] if c.get("length_of_stay_days") is not None), None)
                if chosen:
                    days = int(chosen["length_of_stay_days"])
                    los_cells[pid] = _build_cell(doc, f"Max {days} days", days, chosen)
                else:
                    los_cells[pid] = _build_cell(doc, "Not specified", None, None)
            matrix.append(
                ComparisonMatrixRow(
                    requirement_key="length_of_stay_days",
                    requirement_label="Length-of-Stay Restriction",
                    category="medical_necessity",
                    status=_classify_row_status(los_cells),
                    values=los_cells,
                )
            )

        # 6. Explicit Exclusions summary
        if _include_cat("exclusion"):
            ex_cells: Dict[str, ComparisonPayerCell] = {}
            for doc in docs:
                pid = doc["document_id"]
                excl_clauses = [c for c in clauses_by_doc[pid] if c.get("coverage_status") == "excluded"]
                if excl_clauses:
                    labels = []
                    for ec in excl_clauses:
                        lbl = ec.get("procedure_name") or ec.get("source_text", "")[:60]
                        if lbl:
                            labels.append(lbl)
                    disp = ", ".join(dict.fromkeys(labels))
                    ex_cells[pid] = _build_cell(doc, disp, disp, excl_clauses[0])
                else:
                    ex_cells[pid] = _build_cell(doc, "Not specified", None, None)
            matrix.append(
                ComparisonMatrixRow(
                    requirement_key="exclusions",
                    requirement_label="Explicit Exclusions",
                    category="exclusion",
                    status=_classify_row_status(ex_cells),
                    values=ex_cells,
                )
            )

        # Build concise factual summary
        same_n = sum(1 for r in matrix if r.status == ComparisonStatus.SAME)
        diff_n = sum(1 for r in matrix if r.status == ComparisonStatus.DIFFERENT)
        rev_n = sum(1 for r in matrix if r.status == ComparisonStatus.REQUIRES_REVIEW)
        miss_n = sum(1 for r in matrix if r.status == ComparisonStatus.NOT_SPECIFIED)
        payer_names = ", ".join(d["payer_name"] for d in docs)
        summary = (
            f"Compared {len(docs)} policies ({payer_names}) across {len(matrix)} requirement(s): "
            f"{same_n} identical, {diff_n} different, {rev_n} requiring review, {miss_n} not specified."
        )
        if warnings:
            summary += f" {len(warnings)} compatibility warning(s) noted."

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        comparison_id = f"CMP-{uuid.uuid4().hex[:8].upper()}"
        created_at = datetime.now(timezone.utc).isoformat()

        record = {
            "comparison_id": comparison_id,
            "policy_ids": unique_ids,
            "policies": [
                {
                    "document_id": d["document_id"],
                    "payer_name": d["payer_name"],
                    "policy_name": d["policy_name"],
                    "policy_version": d["current_version"],
                    "effective_date": d.get("effective_date"),
                    "expiration_date": d.get("expiration_date"),
                }
                for d in docs
            ],
            "procedure": procedure,
            "drg_code": drg_code,
            "matrix": [m.model_dump(mode="json") for m in matrix],
            "compatibility_warnings": list(dict.fromkeys(warnings)),
            "summary": summary,
            "latency_ms": latency_ms,
            "created_by": actor_id,
            "created_at": created_at,
        }

        try:
            self._repo.insert_policy_comparison(record)
        except Exception as exc:
            logger.warning("Failed to persist comparison %s: %s", comparison_id, exc)

        if self._audit_logger:
            try:
                self._audit_logger.log(
                    AuditAction.VALIDATION,
                    status=AuditStatus.WARNING if warnings else AuditStatus.SUCCESS,
                    actor=actor_id,
                    detail=f"[POLICY] Comparison {comparison_id} executed across {len(unique_ids)} policies ({', '.join(unique_ids)}).",
                )
            except Exception:
                pass

        return record

    def list_comparisons(self, limit: int = 30) -> List[dict]:
        return self._repo.fetch_policy_comparisons(limit=limit)

    def export_comparison_csv(self, comparison_id: str) -> Tuple[str, str]:
        comp = self._repo.fetch_policy_comparison_by_id(comparison_id)
        if not comp:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Comparison report not found.",
            )
        policy_ids = comp.get("policy_ids") or []
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["Requirement", "Category", "Status"] + policy_ids + ["Note"])
        for row in comp.get("matrix") or []:
            vals = row.get("values") or {}
            line = [
                row.get("requirement_label", ""),
                row.get("category", ""),
                row.get("status", ""),
            ]
            for pid in policy_ids:
                cell = vals.get(pid) or {}
                txt = cell.get("display_value", "Not specified")
                if cell.get("source_page"):
                    txt += f" (p.{cell['source_page']})"
                line.append(txt)
            line.append(row.get("note") or "")
            writer.writerow(line)
        return buf.getvalue(), f"{comparison_id}_comparison.csv"
