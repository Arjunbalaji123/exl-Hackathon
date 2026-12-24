"""
api/services/policy_validation_service.py — Phase 6 Policy-Based Claim Validation Engine.

Evaluates claims against VERIFIED (review_status='approved') policy clauses ONLY.
Implements all 6 rules from the MediVerify master specification:
  - POL-R01-PRIOR-AUTH          : Prior authorization required and missing
  - POL-R02-REIMB-LIMIT         : Claimed amount exceeds applicable reimbursement limit
  - POL-R03-EXCLUSION           : Procedure explicitly excluded
  - POL-R04-REQUIRED-DOCS       : Required supporting documentation missing
  - POL-R05-SUBMISSION-DEADLINE : Claim submission deadline exceeded
  - POL-R06-POLICY-APPLICABILITY: Policy date range / payer applicability check

Safety principles:
  - NEVER automatically denies a claim (returns pass / flag_for_review / requires_review / not_applicable).
  - Unverified / pending / rejected clauses are SKIPPED from automated rule evaluation.
  - When information is insufficient, returns 'requires_review' rather than guessing.
  - Records validation runs in policy_validation_results + existing tamper-evident AuditLogger.
"""
from __future__ import annotations

import logging
import re
import uuid
from datetime import date, datetime, timezone
from typing import Any, List, Optional

from fastapi import HTTPException, status

from api.schemas.policy_workflow import ClaimValidationRequest, RuleResultEnum
from ledger.audit import AuditAction, AuditStatus
from ledger.policy_db import PolicyRepository

logger = logging.getLogger(__name__)


def _parse_date(val: Optional[str]) -> Optional[date]:
    if not val:
        return None
    try:
        return date.fromisoformat(str(val)[:10])
    except ValueError:
        return None


def _matches_claim(clause: dict, procedure: Optional[str], drg_code: Optional[str]) -> bool:
    if drg_code:
        norm = drg_code.strip().upper()
        if not norm.startswith("DRG-"):
            digits = re.sub(r"\D", "", norm)
            if digits:
                norm = f"DRG-{digits}"
        if norm in [d.upper() for d in (clause.get("drg_codes") or [])]:
            return True
    if procedure:
        p_low = procedure.strip().lower()
        c_proc = (clause.get("procedure_name") or "").lower()
        if c_proc and (p_low in c_proc or c_proc in p_low):
            return True
        if p_low in (clause.get("source_text") or "").lower():
            return True
    return False


def _mk_result(
    *,
    claim_id: str,
    policy: Optional[dict],
    rule_id: str,
    rule_result: RuleResultEnum,
    risk_severity: str,
    explanation: str,
    clause: Optional[dict],
    recommended_action: str,
    actor_id: str,
) -> dict:
    return {
        "validation_id": f"VAL-{uuid.uuid4().hex[:8].upper()}",
        "claim_id": claim_id,
        "policy_id": policy["document_id"] if policy else None,
        "policy_version": policy["current_version"] if policy else None,
        "rule_id": rule_id,
        "rule_result": rule_result.value,
        "risk_severity": risk_severity,
        "explanation": explanation,
        "clause_id": clause["clause_id"] if clause else None,
        "source_page": clause.get("source_page") if clause else None,
        "source_evidence": clause.get("source_text") if clause else None,
        "recommended_action": recommended_action,
        "actor_id": actor_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def _compute_risk_score(results: List[dict]) -> float:
    """Deterministic transparent risk score in [0.0, 1.0] derived from rule outcomes."""
    weights = {
        "critical": 0.90,
        "high": 0.65,
        "medium": 0.40,
        "low": 0.05,
    }
    score = 0.0
    for r in results:
        rr = r.get("rule_result")
        sev = str(r.get("risk_severity") or "low").lower()
        if rr == RuleResultEnum.FLAG_FOR_REVIEW.value:
            score = max(score, weights.get(sev, 0.50))
            if sev in ("high", "critical"):
                score = min(1.0, score + 0.05)
        elif rr == RuleResultEnum.REQUIRES_REVIEW.value:
            score = max(score, 0.35)
        elif rr == RuleResultEnum.PASS.value:
            score = max(score, 0.05)
    return round(min(1.0, max(0.0, score)), 2)


class PolicyValidationService:
    def __init__(self, db: Any, audit_logger: Any) -> None:
        self._db = db
        self._repo = PolicyRepository(db)
        self._audit_logger = audit_logger

    def _try_fetch_claim(self, claim_id: str) -> Optional[dict]:
        if hasattr(self._db, "fetch_claim_by_id"):
            try:
                return self._db.fetch_claim_by_id(claim_id)
            except Exception as exc:
                logger.debug("Could not fetch claim %s from DB: %s", claim_id, exc)
        return None

    def validate_claim(self, req: ClaimValidationRequest, *, actor_id: str) -> dict:
        claim_record = self._try_fetch_claim(req.claim_id)

        # Pull amount / procedure fallback from existing MediVerify claim if present
        claimed_amount = req.claimed_amount
        procedure = req.procedure_name
        if claim_record:
            if claimed_amount is None and claim_record.get("total_amount") is not None:
                claimed_amount = float(claim_record["total_amount"])
            if not procedure and claim_record.get("items"):
                procedure = claim_record["items"][0].get("bill_item_name")

        # Locate policy
        policy: Optional[dict] = None
        if req.policy_id:
            policy = self._repo.fetch_policy_by_id(req.policy_id)
            if not policy:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Policy '{req.policy_id}' not found.",
                )
        elif req.payer_name:
            matches, _ = self._repo.list_policies(payer_name=req.payer_name, limit=5, offset=0)
            policy = matches[0] if matches else None

        if policy is None:
            res = [
                _mk_result(
                    claim_id=req.claim_id,
                    policy=None,
                    rule_id="POL-R06-POLICY-APPLICABILITY",
                    rule_result=RuleResultEnum.REQUIRES_REVIEW,
                    risk_severity="medium",
                    explanation="No matching payer policy was found in the repository.",
                    clause=None,
                    recommended_action="Select or upload the applicable payer policy before completing validation.",
                    actor_id=actor_id,
                )
            ]
            self._persist_and_audit(req.claim_id, None, res, actor_id)
            return {
                "claim_id": req.claim_id,
                "policy_id": None,
                "policy_name": None,
                "policy_version": None,
                "overall_status": RuleResultEnum.REQUIRES_REVIEW,
                "risk_score": _compute_risk_score(res),
                "verified_clauses_evaluated": 0,
                "unverified_clauses_skipped": 0,
                "results": res,
            }

        results: List[dict] = []

        # ── Rule 6: Policy Applicability (payer & date range) ────────────────
        service_dt = _parse_date(req.service_date)
        eff_dt = _parse_date(policy.get("effective_date"))
        exp_dt = _parse_date(policy.get("expiration_date"))

        if req.payer_name and req.payer_name.strip().lower() != policy["payer_name"].strip().lower():
            results.append(
                _mk_result(
                    claim_id=req.claim_id,
                    policy=policy,
                    rule_id="POL-R06-POLICY-APPLICABILITY",
                    rule_result=RuleResultEnum.NOT_APPLICABLE,
                    risk_severity="medium",
                    explanation=(
                        f"Claim payer '{req.payer_name}' does not match policy payer "
                        f"'{policy['payer_name']}'. Policy clauses were not applied."
                    ),
                    clause=None,
                    recommended_action="Assign the claim to the correct payer policy.",
                    actor_id=actor_id,
                )
            )
            self._persist_and_audit(req.claim_id, policy, results, actor_id)
            return {
                "claim_id": req.claim_id,
                "policy_id": policy["document_id"],
                "policy_name": policy["policy_name"],
                "policy_version": policy["current_version"],
                "overall_status": RuleResultEnum.NOT_APPLICABLE,
                "risk_score": 0.0,
                "verified_clauses_evaluated": 0,
                "unverified_clauses_skipped": 0,
                "results": results,
            }

        if service_dt and ((eff_dt and service_dt < eff_dt) or (exp_dt and service_dt > exp_dt)):
            results.append(
                _mk_result(
                    claim_id=req.claim_id,
                    policy=policy,
                    rule_id="POL-R06-POLICY-APPLICABILITY",
                    rule_result=RuleResultEnum.NOT_APPLICABLE,
                    risk_severity="high",
                    explanation=(
                        f"Service date {service_dt.isoformat()} falls outside policy effective window "
                        f"({policy.get('effective_date') or 'unspecified'} to "
                        f"{policy.get('expiration_date') or 'open'}). Policy clauses were not applied."
                    ),
                    clause=None,
                    recommended_action="Verify the active policy version covering the claim service date.",
                    actor_id=actor_id,
                )
            )
            self._persist_and_audit(req.claim_id, policy, results, actor_id)
            return {
                "claim_id": req.claim_id,
                "policy_id": policy["document_id"],
                "policy_name": policy["policy_name"],
                "policy_version": policy["current_version"],
                "overall_status": RuleResultEnum.NOT_APPLICABLE,
                "risk_score": 0.0,
                "verified_clauses_evaluated": 0,
                "unverified_clauses_skipped": 0,
                "results": results,
            }

        results.append(
            _mk_result(
                claim_id=req.claim_id,
                policy=policy,
                rule_id="POL-R06-POLICY-APPLICABILITY",
                rule_result=RuleResultEnum.PASS,
                risk_severity="low",
                explanation=(
                    f"Policy {policy['document_id']} v{policy['current_version']} "
                    f"({policy['payer_name']}) is applicable to this claim."
                ),
                clause=None,
                recommended_action="No action required.",
                actor_id=actor_id,
            )
        )

        # Load clauses — ONLY approved/verified clauses may be evaluated automatically!
        all_clauses, _ = self._repo.fetch_clauses(document_id=policy["document_id"], limit=500, offset=0)
        verified_clauses = [c for c in all_clauses if c.get("review_status") == "approved"]
        skipped_count = len(all_clauses) - len(verified_clauses)

        if not verified_clauses:
            results.append(
                _mk_result(
                    claim_id=req.claim_id,
                    policy=policy,
                    rule_id="POL-R00-VERIFIED-CLAUSES",
                    rule_result=RuleResultEnum.REQUIRES_REVIEW,
                    risk_severity="medium",
                    explanation=(
                        f"Policy {policy['document_id']} has 0 analyst-verified clauses "
                        f"({skipped_count} unverified/pending skipped). Automated rules cannot run safely."
                    ),
                    clause=None,
                    recommended_action="Approve extracted policy clauses in the Evidence Viewer first.",
                    actor_id=actor_id,
                )
            )
            self._persist_and_audit(req.claim_id, policy, results, actor_id)
            return {
                "claim_id": req.claim_id,
                "policy_id": policy["document_id"],
                "policy_name": policy["policy_name"],
                "policy_version": policy["current_version"],
                "overall_status": RuleResultEnum.REQUIRES_REVIEW,
                "risk_score": _compute_risk_score(results),
                "verified_clauses_evaluated": 0,
                "unverified_clauses_skipped": skipped_count,
                "results": results,
            }

        matching_clauses = [
            c for c in verified_clauses if _matches_claim(c, procedure, req.drg_code)
        ]

        # ── Rule 3: Explicit Exclusion ───────────────────────────────────────
        excl = next((c for c in matching_clauses if c.get("coverage_status") == "excluded"), None)
        if excl:
            results.append(
                _mk_result(
                    claim_id=req.claim_id,
                    policy=policy,
                    rule_id="POL-R03-EXCLUSION",
                    rule_result=RuleResultEnum.FLAG_FOR_REVIEW,
                    risk_severity="critical",
                    explanation=(
                        f"Procedure '{procedure or excl.get('procedure_name')}' matches an explicitly "
                        f"excluded clause ({excl['clause_id']}) on page {excl.get('source_page')}."
                    ),
                    clause=excl,
                    recommended_action="Hold for senior analyst review; confirm procedure coding and any policy exceptions.",
                    actor_id=actor_id,
                )
            )

        # ── Rule 1: Prior Authorization ──────────────────────────────────────
        auth_clause = next(
            (c for c in matching_clauses if c.get("prior_authorization") is True),
            None,
        )
        if auth_clause:
            if req.is_emergency and auth_clause.get("emergency_exception"):
                results.append(
                    _mk_result(
                        claim_id=req.claim_id,
                        policy=policy,
                        rule_id="POL-R01-PRIOR-AUTH",
                        rule_result=RuleResultEnum.PASS,
                        risk_severity="low",
                        explanation="Emergency exception applies to prior authorization requirement.",
                        clause=auth_clause,
                        recommended_action="Verify emergency documentation is attached.",
                        actor_id=actor_id,
                    )
                )
            elif req.prior_authorization_provided is None:
                results.append(
                    _mk_result(
                        claim_id=req.claim_id,
                        policy=policy,
                        rule_id="POL-R01-PRIOR-AUTH",
                        rule_result=RuleResultEnum.REQUIRES_REVIEW,
                        risk_severity="medium",
                        explanation="Prior authorization is required, but claim authorization status was not provided.",
                        clause=auth_clause,
                        recommended_action="Request prior authorization confirmation before adjudicating.",
                        actor_id=actor_id,
                    )
                )
            elif req.prior_authorization_provided is False:
                results.append(
                    _mk_result(
                        claim_id=req.claim_id,
                        policy=policy,
                        rule_id="POL-R01-PRIOR-AUTH",
                        rule_result=RuleResultEnum.FLAG_FOR_REVIEW,
                        risk_severity="high",
                        explanation=(
                            f"Prior authorization is required under clause {auth_clause['clause_id']} "
                            f"(p.{auth_clause.get('source_page')}) but is missing on this claim."
                        ),
                        clause=auth_clause,
                        recommended_action="Flag for analyst review and request retroactive authorization or clinical justification.",
                        actor_id=actor_id,
                    )
                )
            else:
                results.append(
                    _mk_result(
                        claim_id=req.claim_id,
                        policy=policy,
                        rule_id="POL-R01-PRIOR-AUTH",
                        rule_result=RuleResultEnum.PASS,
                        risk_severity="low",
                        explanation="Prior authorization requirement is satisfied.",
                        clause=auth_clause,
                        recommended_action="No action required.",
                        actor_id=actor_id,
                    )
                )

        # ── Rule 2: Reimbursement Limit (never apply another DRG's cap!) ────
        limit_clause = next(
            (c for c in matching_clauses if c.get("reimbursement_limit") is not None),
            None,
        )
        if not limit_clause:
            # Only fall back to general policy-wide caps (no DRG codes and no specific procedure)
            limit_clause = next(
                (
                    c for c in verified_clauses
                    if c.get("reimbursement_limit") is not None
                    and not (c.get("drg_codes") or [])
                    and not c.get("procedure_name")
                ),
                None,
            )
        if not limit_clause and (req.drg_code or procedure):
            results.append(
                _mk_result(
                    claim_id=req.claim_id,
                    policy=policy,
                    rule_id="POL-R02-REIMB-LIMIT",
                    rule_result=RuleResultEnum.REQUIRES_REVIEW,
                    risk_severity="medium",
                    explanation=(
                        f"No verified reimbursement limit clause matched claim "
                        f"({req.drg_code or procedure}). Other DRG/procedure caps were NOT applied."
                    ),
                    clause=None,
                    recommended_action="Review manually or verify policy schedule for this DRG/procedure.",
                    actor_id=actor_id,
                )
            )
        elif limit_clause:
            limit_val = float(limit_clause["reimbursement_limit"])
            policy_curr = (limit_clause.get("currency") or "USD").upper()
            claim_curr = (req.currency or "USD").upper()
            if claimed_amount is None:
                results.append(
                    _mk_result(
                        claim_id=req.claim_id,
                        policy=policy,
                        rule_id="POL-R02-REIMB-LIMIT",
                        rule_result=RuleResultEnum.REQUIRES_REVIEW,
                        risk_severity="medium",
                        explanation="Claim amount was not provided for reimbursement limit comparison.",
                        clause=limit_clause,
                        recommended_action="Provide claimed amount to verify against policy cap.",
                        actor_id=actor_id,
                    )
                )
            elif policy_curr != claim_curr:
                results.append(
                    _mk_result(
                        claim_id=req.claim_id,
                        policy=policy,
                        rule_id="POL-R02-REIMB-LIMIT",
                        rule_result=RuleResultEnum.REQUIRES_REVIEW,
                        risk_severity="medium",
                        explanation=(
                            f"Currency mismatch between claim ({claim_curr}) and policy limit "
                            f"({policy_curr} {limit_val:,.2f})."
                        ),
                        clause=limit_clause,
                        recommended_action="Manually review currency conversion before comparing limits.",
                        actor_id=actor_id,
                    )
                )
            elif claimed_amount > limit_val:
                diff = claimed_amount - limit_val
                results.append(
                    _mk_result(
                        claim_id=req.claim_id,
                        policy=policy,
                        rule_id="POL-R02-REIMB-LIMIT",
                        rule_result=RuleResultEnum.FLAG_FOR_REVIEW,
                        risk_severity="high",
                        explanation=(
                            f"Claimed amount {claim_curr} {claimed_amount:,.2f} exceeds policy limit "
                            f"{policy_curr} {limit_val:,.2f} by {policy_curr} {diff:,.2f}."
                        ),
                        clause=limit_clause,
                        recommended_action="Review excess amount against sub-limits, co-pay rules, or negotiated hospital rates.",
                        actor_id=actor_id,
                    )
                )
            else:
                results.append(
                    _mk_result(
                        claim_id=req.claim_id,
                        policy=policy,
                        rule_id="POL-R02-REIMB-LIMIT",
                        rule_result=RuleResultEnum.PASS,
                        risk_severity="low",
                        explanation=(
                            f"Claimed amount {claim_curr} {claimed_amount:,.2f} is within policy limit "
                            f"{policy_curr} {limit_val:,.2f}."
                        ),
                        clause=limit_clause,
                        recommended_action="No action required.",
                        actor_id=actor_id,
                    )
                )

        # ── Rule 4: Required Documentation ───────────────────────────────────
        doc_clause = next(
            (c for c in verified_clauses if c.get("required_documentation")),
            None,
        )
        if doc_clause:
            required = doc_clause.get("required_documentation") or []
            if req.submitted_documents is None:
                results.append(
                    _mk_result(
                        claim_id=req.claim_id,
                        policy=policy,
                        rule_id="POL-R04-REQUIRED-DOCS",
                        rule_result=RuleResultEnum.REQUIRES_REVIEW,
                        risk_severity="medium",
                        explanation=(
                            f"Policy requires {', '.join(required)}, but submitted document list was not supplied."
                        ),
                        clause=doc_clause,
                        recommended_action="Confirm required claim attachments are present.",
                        actor_id=actor_id,
                    )
                )
            else:
                submitted_low = {d.strip().lower() for d in req.submitted_documents if d.strip()}
                missing = [r for r in required if r.strip().lower() not in submitted_low]
                if missing:
                    results.append(
                        _mk_result(
                            claim_id=req.claim_id,
                            policy=policy,
                            rule_id="POL-R04-REQUIRED-DOCS",
                            rule_result=RuleResultEnum.FLAG_FOR_REVIEW,
                            risk_severity="medium",
                            explanation=f"Missing required supporting document(s): {', '.join(missing)}.",
                            clause=doc_clause,
                            recommended_action="Request missing supporting documents from provider before settlement.",
                            actor_id=actor_id,
                        )
                    )
                else:
                    results.append(
                        _mk_result(
                            claim_id=req.claim_id,
                            policy=policy,
                            rule_id="POL-R04-REQUIRED-DOCS",
                            rule_result=RuleResultEnum.PASS,
                            risk_severity="low",
                            explanation="All required supporting documents are listed as submitted.",
                            clause=doc_clause,
                            recommended_action="No action required.",
                            actor_id=actor_id,
                        )
                    )

        # ── Rule 5: Claim Submission Deadline ────────────────────────────────
        dl_clause = next(
            (c for c in verified_clauses if c.get("submission_deadline_days") is not None),
            None,
        )
        if dl_clause:
            limit_days = int(dl_clause["submission_deadline_days"])
            sub_dt = _parse_date(req.submission_date) or datetime.now(timezone.utc).date()
            if service_dt is None:
                results.append(
                    _mk_result(
                        claim_id=req.claim_id,
                        policy=policy,
                        rule_id="POL-R05-SUBMISSION-DEADLINE",
                        rule_result=RuleResultEnum.REQUIRES_REVIEW,
                        risk_severity="medium",
                        explanation=f"Policy specifies a {limit_days}-day filing deadline, but claim service date was not supplied.",
                        clause=dl_clause,
                        recommended_action="Enter the discharge/service date to verify timely filing.",
                        actor_id=actor_id,
                    )
                )
            else:
                elapsed = (sub_dt - service_dt).days
                if elapsed > limit_days:
                    results.append(
                        _mk_result(
                            claim_id=req.claim_id,
                            policy=policy,
                            rule_id="POL-R05-SUBMISSION-DEADLINE",
                            rule_result=RuleResultEnum.FLAG_FOR_REVIEW,
                            risk_severity="medium",
                            explanation=(
                                f"Claim submitted {elapsed} day(s) after service date, exceeding "
                                f"the {limit_days}-day deadline by {elapsed - limit_days} day(s)."
                            ),
                            clause=dl_clause,
                            recommended_action="Check for timely-filing exception or request provider justification.",
                            actor_id=actor_id,
                        )
                    )
                else:
                    results.append(
                        _mk_result(
                            claim_id=req.claim_id,
                            policy=policy,
                            rule_id="POL-R05-SUBMISSION-DEADLINE",
                            rule_result=RuleResultEnum.PASS,
                            risk_severity="low",
                            explanation=f"Claim submitted within {elapsed} day(s) (limit: {limit_days} days).",
                            clause=dl_clause,
                            recommended_action="No action required.",
                            actor_id=actor_id,
                        )
                    )

        # Overall status rollup (never auto-deny)
        res_values = {r["rule_result"] for r in results}
        if RuleResultEnum.FLAG_FOR_REVIEW.value in res_values:
            overall = RuleResultEnum.FLAG_FOR_REVIEW
        elif RuleResultEnum.REQUIRES_REVIEW.value in res_values:
            overall = RuleResultEnum.REQUIRES_REVIEW
        else:
            overall = RuleResultEnum.PASS

        self._persist_and_audit(req.claim_id, policy, results, actor_id)

        return {
            "claim_id": req.claim_id,
            "policy_id": policy["document_id"],
            "policy_name": policy["policy_name"],
            "policy_version": policy["current_version"],
            "overall_status": overall,
            "risk_score": _compute_risk_score(results),
            "verified_clauses_evaluated": len(verified_clauses),
            "unverified_clauses_skipped": skipped_count,
            "results": results,
        }

    def _persist_and_audit(
        self,
        claim_id: str,
        policy: Optional[dict],
        results: List[dict],
        actor_id: str,
    ) -> None:
        try:
            self._repo.insert_validation_results(results)
        except Exception as exc:
            logger.warning("Failed to persist policy validation results: %s", exc)

        if self._audit_logger:
            try:
                flagged = sum(1 for r in results if r["rule_result"] == "flag_for_review")
                pol_tag = f"[{policy['document_id']}] " if policy else ""
                self._audit_logger.log(
                    AuditAction.VERIFICATION,
                    status=AuditStatus.WARNING if flagged > 0 else AuditStatus.SUCCESS,
                    bill_hash=policy.get("file_hash") if policy else None,
                    actor=actor_id,
                    detail=(
                        f"[POLICY] {pol_tag}Validated claim {claim_id}: "
                        f"{len(results)} rule(s) evaluated, {flagged} flagged for review."
                    ),
                )
            except Exception:
                pass

    def get_claim_validations(self, claim_id: str) -> List[dict]:
        return self._repo.fetch_validation_results_for_claim(claim_id)
