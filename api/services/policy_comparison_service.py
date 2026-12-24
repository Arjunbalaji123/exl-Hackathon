"""
api/services/policy_comparison_service.py — Cross-Payer Policy Comparison service.

Independent of claims, bill_items, and fraud detection. Reuses normalization
helpers from api.services.mrf_service read-only without modifying MRF ingestion.
"""

from __future__ import annotations

import csv
import io
import logging
import re
import statistics
import uuid
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException, status

from api.schemas.policy_comparison import (
    CodeFacet,
    ComparisonFiltersResponse,
    ComparisonSummaryStats,
    CrossPayerComparisonResponse,
    PayerOfferRow,
    PolicyCoverageCell,
    PolicyCoverageMatrixRow,
    PolicyCreateRequest,
    PolicyDetailResponse,
    PolicyMatrixRequest,
    PolicyMatrixResponse,
    PolicyMatrixSummary,
    PolicyRulesUpsertRequest,
    PolicySummary,
    PolicyUpdateRequest,
)
from api.services.mrf_service import (
    clean_text,
    normalize_hospital,
    normalize_payer,
    normalize_setting,
)
from ledger.audit import AuditAction, AuditStatus

logger = logging.getLogger(__name__)

_REQUIRED_POLICY_FIELDS = (
    "is_covered",
    "requires_pre_auth",
    "annual_deductible",
    "oop_max",
    "copay_amount",
    "coinsurance_pct",
)


def normalize_match_key(value: Optional[str]) -> str:
    """Return a canonical lowercase alphanumeric key for payer/plan matching."""
    text = clean_text(value)
    if not text:
        return ""
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _payer_key(value: Optional[str]) -> str:
    normalized = normalize_payer(value)
    return normalize_match_key(normalized)


def _plan_key(value: Optional[str]) -> str:
    return normalize_match_key(value)


def _is_unique_violation(exc: Exception) -> bool:
    code = getattr(exc, "pgcode", None)
    if code == "23505":
        return True
    msg = str(exc).lower()
    return "unique constraint" in msg or "duplicate key" in msg


class PolicyComparisonService:
    """Service managing payer policies, coverage rules, and cross-payer comparisons."""

    def __init__(self, db: Any, audit_logger: Any = None) -> None:
        self._db = db
        self._audit_logger = audit_logger

    # ── RBAC helpers (Option A: owner-scoped insurers, backend-enforced) ─────

    def _require_write_role(self, current_user: dict) -> None:
        if current_user.get("user_type") not in ("admin", "insurer"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only administrators and insurers may create or modify payer policies.",
            )

    def _check_policy_edit_permission(self, policy: dict, current_user: dict) -> None:
        self._require_write_role(current_user)
        user_type = current_user.get("user_type")
        if user_type == "admin":
            return
        owner_id = policy.get("insurer_user_id")
        if owner_id is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Unowned policies are managed exclusively by administrators.",
            )
        if owner_id != current_user.get("user_id"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insurers may only modify policies assigned to their own account.",
            )

    def _log_audit(self, actor: str, status_val: AuditStatus, detail: str) -> None:
        if self._audit_logger is None:
            return
        try:
            self._audit_logger.log(
                AuditAction.UPLOAD,
                status=status_val,
                bill_hash=None,
                block_index=None,
                actor=actor,
                detail=detail,
            )
        except Exception as exc:
            logger.warning("Policy audit log failed: %s", exc)

    # ── Policy CRUD ──────────────────────────────────────────────────────────

    def list_policies(
        self,
        payer_name: Optional[str] = None,
        plan_type: Optional[str] = None,
        is_active: Optional[bool] = None,
    ) -> List[PolicySummary]:
        norm_payer = normalize_payer(payer_name) if payer_name else None
        rows = self._db.list_policies(
            payer_name=norm_payer,
            plan_type=clean_text(plan_type),
            is_active=is_active,
        )
        return [PolicySummary(**r) for r in rows]

    def get_policy(self, policy_id: str) -> PolicyDetailResponse:
        policy = self._db.fetch_policy_by_id(policy_id)
        if not policy:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Policy not found.",
            )
        rules = self._db.fetch_policy_coverage_rules(policy_id)
        return PolicyDetailResponse(**policy, coverage_rules=rules)

    def create_policy(
        self, req: PolicyCreateRequest, current_user: dict
    ) -> PolicyDetailResponse:
        self._require_write_role(current_user)
        user_type = current_user.get("user_type")
        user_id = current_user.get("user_id")

        if user_type == "insurer":
            if req.insurer_user_id is not None and req.insurer_user_id != user_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Insurers may only create policies assigned to their own user_id.",
                )
            assigned_owner = user_id
        else:
            assigned_owner = req.insurer_user_id

        norm_payer = normalize_payer(req.payer_name)
        norm_plan = clean_text(req.plan_name)
        if not norm_payer or not norm_plan:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="payer_name and plan_name must not be empty.",
            )

        policy_id = f"POL-{uuid.uuid4().hex[:12].upper()}"
        record = {
            "policy_id": policy_id,
            "payer_name": norm_payer,
            "plan_name": norm_plan,
            "plan_type": clean_text(req.plan_type),
            "insurer_user_id": assigned_owner,
            "effective_date": req.effective_date.isoformat()
            if req.effective_date
            else None,
            "expiry_date": req.expiry_date.isoformat() if req.expiry_date else None,
            "annual_deductible": req.annual_deductible,
            "oop_max": req.oop_max,
            "default_coinsurance_pct": req.default_coinsurance_pct,
            "default_copay": req.default_copay,
            "requires_pre_auth": req.requires_pre_auth,
            "is_default_for_payer": req.is_default_for_payer,
            "is_active": req.is_active,
            "notes": clean_text(req.notes),
        }

        try:
            created = self._db.insert_policy(record)
        except Exception as exc:
            if _is_unique_violation(exc):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"A policy already exists for {norm_payer} / {norm_plan}.",
                ) from exc
            raise

        saved_rules: List[dict] = []
        if req.coverage_rules:
            saved_rules = self._db.upsert_policy_coverage_rules(
                policy_id,
                [self._normalize_rule_input(r) for r in req.coverage_rules],
            )

        self._log_audit(
            actor=str(user_id),
            status_val=AuditStatus.SUCCESS,
            detail=f"Created policy {policy_id} ({norm_payer} / {norm_plan}).",
        )
        return PolicyDetailResponse(**created, coverage_rules=saved_rules)

    def update_policy(
        self,
        policy_id: str,
        req: PolicyUpdateRequest,
        current_user: dict,
    ) -> PolicyDetailResponse:
        existing = self._db.fetch_policy_by_id(policy_id)
        if not existing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Policy not found.",
            )
        self._check_policy_edit_permission(existing, current_user)

        fields_set = req.model_fields_set
        updates: Dict[str, Any] = {}

        if (
            "insurer_user_id" in fields_set
            and current_user.get("user_type") == "insurer"
        ):
            if req.insurer_user_id != current_user.get("user_id"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Insurers cannot reassign policy ownership.",
                )

        for field_name in fields_set:
            val = getattr(req, field_name)
            if field_name == "payer_name":
                if not val or not normalize_payer(val):
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail="payer_name must not be empty.",
                    )
                updates[field_name] = normalize_payer(val)
            elif field_name == "plan_name":
                if not val or not clean_text(val):
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail="plan_name must not be empty.",
                    )
                updates[field_name] = clean_text(val)
            elif field_name in ("plan_type", "notes"):
                updates[field_name] = clean_text(val)
            elif field_name in ("effective_date", "expiry_date"):
                updates[field_name] = val.isoformat() if val else None
            else:
                updates[field_name] = val

        eff = updates.get("effective_date", existing.get("effective_date"))
        exp = updates.get("expiry_date", existing.get("expiry_date"))
        if eff and exp and str(exp) < str(eff):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="expiry_date must be on or after effective_date.",
            )

        try:
            updated = self._db.update_policy(policy_id, updates)
        except Exception as exc:
            if _is_unique_violation(exc):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Another policy already exists with that payer_name and plan_name.",
                ) from exc
            raise

        rules = self._db.fetch_policy_coverage_rules(policy_id)
        self._log_audit(
            actor=str(current_user.get("user_id")),
            status_val=AuditStatus.SUCCESS,
            detail=f"Updated policy {policy_id}.",
        )
        return PolicyDetailResponse(**updated, coverage_rules=rules)

    def upsert_policy_rules(
        self,
        policy_id: str,
        req: PolicyRulesUpsertRequest,
        current_user: dict,
    ) -> PolicyDetailResponse:
        existing = self._db.fetch_policy_by_id(policy_id)
        if not existing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Policy not found.",
            )
        self._check_policy_edit_permission(existing, current_user)

        normalized_rules = [self._normalize_rule_input(r) for r in req.rules]
        self._db.upsert_policy_coverage_rules(policy_id, normalized_rules)
        all_rules = self._db.fetch_policy_coverage_rules(policy_id)

        self._log_audit(
            actor=str(current_user.get("user_id")),
            status_val=AuditStatus.SUCCESS,
            detail=f"Upserted {len(normalized_rules)} coverage rule(s) on policy {policy_id}.",
        )
        return PolicyDetailResponse(**existing, coverage_rules=all_rules)

    # ── Filter Facets ────────────────────────────────────────────────────────

    def get_filters(self) -> ComparisonFiltersResponse:
        mrf_payers = self._db.fetch_distinct_mrf_payers()
        policies = self._db.list_policies(is_active=True)
        payer_set = {normalize_payer(p) or p for p in mrf_payers if p}
        for pol in policies:
            if pol.get("payer_name"):
                payer_set.add(normalize_payer(pol["payer_name"]) or pol["payer_name"])

        hospitals = self._db.fetch_distinct_mrf_hospitals()
        settings = self._db.fetch_distinct_mrf_settings()
        codes_raw = self._db.fetch_distinct_mrf_codes(limit=200)
        codes = [CodeFacet(**c) for c in codes_raw]

        return ComparisonFiltersResponse(
            payers=sorted(payer_set),
            hospitals=hospitals,
            settings=settings,
            codes=codes,
        )

    # ── Cross-Payer Rate + Policy Comparison ─────────────────────────────────

    def compare_cross_payer(
        self,
        billing_code: Optional[str] = None,
        drg_code: Optional[str] = None,
        hospital_name: Optional[str] = None,
        payers: Optional[List[str]] = None,
        setting: Optional[str] = None,
        benchmark_only: bool = True,
        include_non_dollar: bool = False,
    ) -> CrossPayerComparisonResponse:
        clean_billing = clean_text(billing_code)
        clean_drg = clean_text(drg_code)
        if not clean_billing and not clean_drg:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Provide at least one of billing_code or drg_code.",
            )

        norm_hospital = normalize_hospital(hospital_name) if hospital_name else None
        norm_setting = normalize_setting(setting) if setting else None
        norm_payers = [normalize_payer(p) or p for p in (payers or []) if clean_text(p)]
        payer_filter_keys = {_payer_key(p) for p in norm_payers}

        warnings: List[str] = []

        # 1. Fetch MRF rows from DB (SQL-filtered, no 5000-row cap)
        mrf_rows = self._db.fetch_mrf_prices_for_comparison(
            billing_code=clean_billing,
            drg_code=clean_drg,
            hospital_name=norm_hospital,
            payer_names=norm_payers or None,
            setting=norm_setting,
            benchmark_only=benchmark_only,
            include_non_dollar=include_non_dollar,
        )

        # 2. Fetch active policies and their coverage rules
        all_policies = self._db.list_policies(is_active=True)
        policy_ids = [p["policy_id"] for p in all_policies]
        all_rules = (
            self._db.fetch_coverage_rules_for_policies(policy_ids) if policy_ids else []
        )

        # Build lookup maps for deterministic matching
        exact_map: Dict[Tuple[str, str], dict] = {}
        by_payer: Dict[str, List[dict]] = {}
        for pol in all_policies:
            pk = _payer_key(pol.get("payer_name"))
            plk = _plan_key(pol.get("plan_name"))
            if pk and plk:
                exact_map[(pk, plk)] = pol
            if pk:
                by_payer.setdefault(pk, []).append(pol)

        rules_by_policy: Dict[str, List[dict]] = {}
        for rule in all_rules:
            rules_by_policy.setdefault(rule["policy_id"], []).append(rule)

        matched_policy_ids: set[str] = set()
        target_codes = {c.lower() for c in (clean_billing, clean_drg) if c is not None}

        offer_rows: List[PayerOfferRow] = []
        fallback_match_count = 0
        missing_payer_count = 0
        unmatched_mrf_count = 0
        non_dollar_count = 0

        for mrf in mrf_rows:
            row_payer = normalize_payer(mrf.get("payer_name"))
            row_plan = clean_text(mrf.get("plan_name"))
            row_setting = mrf.get("setting") or "UNKNOWN"
            row_code = clean_text(mrf.get("billing_code")) or clean_text(
                mrf.get("drg_code")
            )
            pk = _payer_key(row_payer)
            plk = _plan_key(row_plan)

            matched_policy, match_type = self._match_policy(
                pk, plk, exact_map, by_payer
            )

            if not pk:
                missing_payer_count += 1
            elif match_type == "payer_fallback":
                fallback_match_count += 1
            elif match_type == "unmatched":
                unmatched_mrf_count += 1

            if matched_policy is not None:
                matched_policy_ids.add(matched_policy["policy_id"])
                matched_rule = self._match_rule(
                    rules_by_policy.get(matched_policy["policy_id"], []),
                    row_code,
                    row_setting,
                )
                source = "mrf_and_policy"
            else:
                matched_rule = None
                source = "mrf_only"

            terms = self._resolve_policy_terms(matched_policy, matched_rule)
            price_rep = mrf.get("price_representation")
            price_amt = mrf.get("price_amount")
            is_valid_dollar = (
                price_rep == "dollar" and price_amt is not None and price_amt > 0
            )
            if not is_valid_dollar:
                non_dollar_count += 1

            oop_val, oop_note = self._estimate_patient_oop(
                price_amt if is_valid_dollar else None,
                terms,
            )

            offer_rows.append(
                PayerOfferRow(
                    mrf_record_id=mrf.get("id"),
                    payer_name=row_payer,
                    plan_name=row_plan,
                    policy_id=matched_policy["policy_id"] if matched_policy else None,
                    hospital_name=mrf.get("hospital_name"),
                    setting=row_setting,
                    source=source,
                    match_type=match_type,
                    policy_status=terms["policy_status"],
                    missing_policy_fields=terms["missing_policy_fields"],
                    price_type=mrf.get("price_type"),
                    price_representation=price_rep,
                    price_amount=price_amt,
                    price_percentage=mrf.get("price_percentage"),
                    price_algorithm=mrf.get("price_algorithm"),
                    currency=mrf.get("currency"),
                    is_covered=terms["is_covered"],
                    requires_pre_auth=terms["requires_pre_auth"],
                    annual_deductible=terms["annual_deductible"],
                    oop_max=terms["oop_max"],
                    copay_amount=terms["copay_amount"],
                    coinsurance_pct=terms["coinsurance_pct"],
                    coverage_limit=terms["coverage_limit"],
                    exclusion_reason=terms["exclusion_reason"],
                    estimated_patient_oop=oop_val,
                    oop_assumption=oop_note,
                    validation_status=mrf.get("validation_status"),
                    quality_score=mrf.get("quality_score"),
                    is_benchmark_eligible=mrf.get("is_benchmark_eligible"),
                    record_warnings=list(mrf.get("warnings") or []),
                )
            )

        # 3. Append policy-only rows where an active policy has a matching rule but no MRF row
        for pol in all_policies:
            if pol["policy_id"] in matched_policy_ids:
                continue
            pk = _payer_key(pol.get("payer_name"))
            if payer_filter_keys and pk not in payer_filter_keys:
                continue
            pol_rules = [
                r
                for r in rules_by_policy.get(pol["policy_id"], [])
                if (r.get("billing_code") or "").lower() in target_codes
                and (
                    not norm_setting
                    or norm_setting == "BOTH"
                    or r.get("setting") in (norm_setting, "BOTH")
                )
            ]
            for rule in pol_rules:
                terms = self._resolve_policy_terms(pol, rule)
                offer_rows.append(
                    PayerOfferRow(
                        mrf_record_id=None,
                        payer_name=pol.get("payer_name"),
                        plan_name=pol.get("plan_name"),
                        policy_id=pol["policy_id"],
                        hospital_name=None,
                        setting=rule.get("setting") or "UNKNOWN",
                        source="policy_only",
                        match_type="exact_plan",
                        policy_status=terms["policy_status"],
                        missing_policy_fields=terms["missing_policy_fields"],
                        is_covered=terms["is_covered"],
                        requires_pre_auth=terms["requires_pre_auth"],
                        annual_deductible=terms["annual_deductible"],
                        oop_max=terms["oop_max"],
                        copay_amount=terms["copay_amount"],
                        coinsurance_pct=terms["coinsurance_pct"],
                        coverage_limit=terms["coverage_limit"],
                        exclusion_reason=terms["exclusion_reason"],
                        record_warnings=[],
                    )
                )

        # 4. Compute strict dollar-only summary stats, deltas, and ranks
        dollar_rows: List[PayerOfferRow] = []
        other_rows: List[PayerOfferRow] = []
        for r in offer_rows:
            if (
                r.price_representation == "dollar"
                and r.price_amount is not None
                and r.price_amount > 0
            ):
                dollar_rows.append(r)
            else:
                other_rows.append(r)

        dollar_rows.sort(
            key=lambda r: (r.price_amount, r.payer_name or "", r.plan_name or "")
        )
        other_rows.sort(key=lambda r: (r.source, r.payer_name or "", r.plan_name or ""))

        summary = ComparisonSummaryStats(
            payer_count=len(
                {_payer_key(r.payer_name) for r in offer_rows if r.payer_name}
            ),
            offer_count=len(offer_rows),
            dollar_offer_count=len(dollar_rows),
            non_dollar_offer_count=non_dollar_count,
        )

        if dollar_rows:
            amounts = [r.price_amount for r in dollar_rows]
            min_price = min(amounts)
            max_price = max(amounts)
            median_price = float(statistics.median(amounts))
            mean_price = float(statistics.mean(amounts))
            spread = max_price - min_price
            spread_pct = round((spread / min_price) * 100, 2) if min_price > 0 else None

            summary.min_price = round(min_price, 2)
            summary.max_price = round(max_price, 2)
            summary.median_price = round(median_price, 2)
            summary.mean_price = round(mean_price, 2)
            summary.price_spread = round(spread, 2)
            summary.spread_pct = spread_pct
            summary.lowest_payer = dollar_rows[0].payer_name
            summary.highest_payer = dollar_rows[-1].payer_name

            # Standard competition ranking (ties share rank)
            prev_price: Optional[float] = None
            current_rank = 0
            for idx, row in enumerate(dollar_rows, start=1):
                if prev_price is None or row.price_amount != prev_price:
                    current_rank = idx
                    prev_price = row.price_amount
                row.rank = current_rank
                row.delta_from_min = round(row.price_amount - min_price, 2)
                row.delta_from_min_pct = (
                    round(((row.price_amount - min_price) / min_price) * 100, 2)
                    if min_price > 0
                    else None
                )
                row.delta_from_median = round(row.price_amount - median_price, 2)
                row.delta_from_median_pct = (
                    round(((row.price_amount - median_price) / median_price) * 100, 2)
                    if median_price > 0
                    else None
                )

        sorted_rows = dollar_rows + other_rows

        # 5. Build transparent data-quality warnings

        distinct_hospitals = sorted(
            {r.get("hospital_name") for r in mrf_rows if r.get("hospital_name")}
        )

        distinct_settings = sorted(
            {r.get("setting") for r in mrf_rows if r.get("setting")}
        )

        if len(distinct_hospitals) > 1 and not norm_hospital:
            warnings.append(
                f"Results span {len(distinct_hospitals)} distinct hospitals "
                f"({', '.join(distinct_hospitals[:5])}); pass hospital_name for apples-to-apples comparison."
            )

        if len(distinct_settings) > 1 and not norm_setting:
            warnings.append(
                f"Results mix care settings ({', '.join(distinct_settings)}); "
                "filter by setting (INPATIENT or OUTPATIENT) for accurate deltas."
            )
        if non_dollar_count:
            warnings.append(
                f"{non_dollar_count} MRF row(s) excluded from dollar statistics due to "
                "non-dollar or missing price_amount."
            )
        if missing_payer_count:
            warnings.append(
                f"{missing_payer_count} MRF row(s) are missing payer_name and were not matched to policies."
            )
        if fallback_match_count:
            warnings.append(
                f"{fallback_match_count} MRF row(s) matched a payer-level policy fallback; "
                "exact plan_name did not match."
            )
        if unmatched_mrf_count:
            warnings.append(
                f"{unmatched_mrf_count} MRF row(s) have no matching payer_policies record; "
                "policy/coverage fields are null."
            )

        service_desc = next(
            (
                m.get("service_description")
                for m in mrf_rows
                if m.get("service_description")
            ),
            None,
        ) or next(
            (
                r.get("service_description")
                for r in all_rules
                if (r.get("billing_code") or "").lower() in target_codes
                and r.get("service_description")
            ),
            None,
        )

        return CrossPayerComparisonResponse(
            billing_code=clean_billing,
            drg_code=clean_drg,
            service_description=service_desc,
            hospital_name=norm_hospital,
            setting=norm_setting,
            filters_applied={
                "payers": norm_payers or None,
                "benchmark_only": benchmark_only,
                "include_non_dollar": include_non_dollar,
            },
            summary=summary,
            rows=sorted_rows,
            warnings=warnings,
        )

    # ── Policy-to-Policy Matrix Comparison ───────────────────────────────────

    def compare_policy_matrix(self, req: PolicyMatrixRequest) -> PolicyMatrixResponse:
        # Preserve order and deduplicate
        unique_ids: List[str] = []
        for pid in req.policy_ids:
            if pid not in unique_ids:
                unique_ids.append(pid)
        if len(unique_ids) < 2:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Provide at least 2 distinct policy_ids to compare.",
            )

        policies: List[dict] = []
        missing_ids: List[str] = []
        for pid in unique_ids:
            pol = self._db.fetch_policy_by_id(pid)
            if not pol:
                missing_ids.append(pid)
            else:
                policies.append(pol)

        if missing_ids:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Policy ID(s) not found: {', '.join(missing_ids)}",
            )

        warnings: List[str] = []
        code_filter = [
            c.strip() for c in (req.billing_codes or []) if c.strip()
        ] or None
        all_rules = self._db.fetch_coverage_rules_for_policies(unique_ids, code_filter)

        # Build plan-level differences
        plan_differences: Dict[str, Any] = {}
        for numeric_field in (
            "annual_deductible",
            "oop_max",
            "default_copay",
            "default_coinsurance_pct",
        ):
            present = [
                (p["policy_id"], p[numeric_field])
                for p in policies
                if p.get(numeric_field) is not None
            ]
            if present:
                min_pair = min(present, key=lambda x: x[1])
                max_pair = max(present, key=lambda x: x[1])
                plan_differences[numeric_field] = {
                    "min": min_pair[1],
                    "max": max_pair[1],
                    "lowest_policy_id": min_pair[0],
                    "highest_policy_id": max_pair[0],
                    "differs": min_pair[1] != max_pair[1],
                }
            else:
                plan_differences[numeric_field] = {
                    "min": None,
                    "max": None,
                    "lowest_policy_id": None,
                    "highest_policy_id": None,
                    "differs": False,
                }

        pre_auth_vals = {
            p.get("requires_pre_auth")
            for p in policies
            if p.get("requires_pre_auth") is not None
        }
        plan_differences["requires_pre_auth_differs"] = len(pre_auth_vals) > 1

        # Organize rules by (billing_code, setting)
        rules_index: Dict[Tuple[str, str], Dict[str, dict]] = {}
        code_meta: Dict[Tuple[str, str], dict] = {}
        for rule in all_rules:
            key = (rule["billing_code"], rule["setting"])
            rules_index.setdefault(key, {})[rule["policy_id"]] = rule
            meta = code_meta.setdefault(
                key,
                {
                    "billing_code_type": rule.get("billing_code_type"),
                    "service_description": rule.get("service_description"),
                },
            )
            if not meta["billing_code_type"] and rule.get("billing_code_type"):
                meta["billing_code_type"] = rule.get("billing_code_type")
            if not meta["service_description"] and rule.get("service_description"):
                meta["service_description"] = rule.get("service_description")

        coverage_rows: List[PolicyCoverageMatrixRow] = []
        covered_by_all = 0
        covered_by_some = 0
        pre_auth_diffs = 0
        cost_sharing_diffs = 0

        for code, setting_val in sorted(rules_index.keys()):
            per_policy_rules = rules_index[(code, setting_val)]
            by_policy: Dict[str, PolicyCoverageCell] = {}

            for pol in policies:
                pid = pol["policy_id"]
                rule = per_policy_rules.get(pid)
                if rule:
                    copay = (
                        rule["copay_amount"]
                        if rule.get("copay_amount") is not None
                        else pol.get("default_copay")
                    )
                    coins = (
                        rule["coinsurance_pct"]
                        if rule.get("coinsurance_pct") is not None
                        else pol.get("default_coinsurance_pct")
                    )
                    pre_auth = (
                        rule["requires_pre_auth"]
                        if rule.get("requires_pre_auth") is not None
                        else pol.get("requires_pre_auth")
                    )
                    by_policy[pid] = PolicyCoverageCell(
                        is_covered=rule.get("is_covered"),
                        requires_pre_auth=pre_auth,
                        copay_amount=copay,
                        coinsurance_pct=coins,
                        coverage_limit=rule.get("coverage_limit"),
                        exclusion_reason=rule.get("exclusion_reason"),
                        source="rule_override",
                    )
                else:
                    has_defaults = any(
                        pol.get(k) is not None
                        for k in (
                            "requires_pre_auth",
                            "default_copay",
                            "default_coinsurance_pct",
                        )
                    )
                    by_policy[pid] = PolicyCoverageCell(
                        is_covered=None,
                        requires_pre_auth=pol.get("requires_pre_auth"),
                        copay_amount=pol.get("default_copay"),
                        coinsurance_pct=pol.get("default_coinsurance_pct"),
                        coverage_limit=None,
                        exclusion_reason=None,
                        source="policy_default" if has_defaults else "missing",
                    )

            cells = list(by_policy.values())
            covered_flags = [c.is_covered for c in cells if c.is_covered is not None]
            has_incomplete = any(c.is_covered is None for c in cells)
            cov_diff = len(set(covered_flags)) > 1
            if covered_flags and not has_incomplete and all(covered_flags):
                covered_by_all += 1
            elif any(covered_flags):
                covered_by_some += 1

            pre_vals = {
                c.requires_pre_auth for c in cells if c.requires_pre_auth is not None
            }
            pre_diff = len(pre_vals) > 1
            if pre_diff:
                pre_auth_diffs += 1

            copay_vals = {c.copay_amount for c in cells if c.copay_amount is not None}
            coins_vals = {
                c.coinsurance_pct for c in cells if c.coinsurance_pct is not None
            }
            limit_vals = {
                c.coverage_limit for c in cells if c.coverage_limit is not None
            }
            cost_diff = (
                len(copay_vals) > 1 or len(coins_vals) > 1 or len(limit_vals) > 1
            )
            if cost_diff:
                cost_sharing_diffs += 1

            diff_kinds = sum([cov_diff, pre_diff, cost_diff])
            if diff_kinds > 1:
                comp_status = "multiple_differences"
            elif cov_diff:
                comp_status = "coverage_differs"
            elif pre_diff:
                comp_status = "pre_auth_differs"
            elif cost_diff:
                comp_status = "cost_sharing_differs"
            elif has_incomplete:
                comp_status = "incomplete"
            else:
                comp_status = "identical"

            coverage_rows.append(
                PolicyCoverageMatrixRow(
                    billing_code=code,
                    billing_code_type=code_meta[(code, setting_val)][
                        "billing_code_type"
                    ],
                    service_description=code_meta[(code, setting_val)][
                        "service_description"
                    ],
                    setting=setting_val,
                    comparison_status=comp_status,
                    by_policy=by_policy,
                )
            )

        if not coverage_rows:
            warnings.append(
                "No policy_coverage_rules found for the selected policies/filters."
            )

        return PolicyMatrixResponse(
            policies=[PolicySummary(**p) for p in policies],
            plan_differences=plan_differences,
            coverage_rows=coverage_rows,
            summary=PolicyMatrixSummary(
                total_codes_compared=len(coverage_rows),
                covered_by_all=covered_by_all,
                covered_by_some=covered_by_some,
                pre_auth_differences=pre_auth_diffs,
                cost_sharing_differences=cost_sharing_diffs,
            ),
            warnings=warnings,
        )

    # ── Export Helper ────────────────────────────────────────────────────────

    def format_comparison_csv(self, comparison: CrossPayerComparisonResponse) -> str:
        fieldnames = [
            "payer_name",
            "plan_name",
            "policy_id",
            "hospital_name",
            "setting",
            "source",
            "match_type",
            "policy_status",
            "price_type",
            "price_representation",
            "price_amount",
            "currency",
            "rank",
            "delta_from_min",
            "delta_from_min_pct",
            "delta_from_median",
            "is_covered",
            "requires_pre_auth",
            "annual_deductible",
            "oop_max",
            "copay_amount",
            "coinsurance_pct",
            "estimated_patient_oop",
            "validation_status",
            "quality_score",
        ]
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        for row in comparison.rows:
            data = row.model_dump()
            writer.writerow(
                {k: ("" if data.get(k) is None else data.get(k)) for k in fieldnames}
            )
        return buf.getvalue()

    # ── Internal Helpers ─────────────────────────────────────────────────────

    def _normalize_rule_input(self, rule: Any) -> dict:
        return {
            "billing_code": clean_text(rule.billing_code),
            "billing_code_type": clean_text(rule.billing_code_type),
            "service_description": clean_text(rule.service_description),
            "setting": normalize_setting(rule.setting),
            "is_covered": rule.is_covered,
            "requires_pre_auth": rule.requires_pre_auth,
            "copay_amount": rule.copay_amount,
            "coinsurance_pct": rule.coinsurance_pct,
            "coverage_limit": rule.coverage_limit,
            "exclusion_reason": clean_text(rule.exclusion_reason),
        }

    def _match_policy(
        self,
        payer_k: str,
        plan_k: str,
        exact_map: Dict[Tuple[str, str], dict],
        by_payer: Dict[str, List[dict]],
    ) -> Tuple[Optional[dict], str]:
        if not payer_k:
            return None, "unmatched"
        if plan_k and (payer_k, plan_k) in exact_map:
            return exact_map[(payer_k, plan_k)], "exact_plan"

        candidates = by_payer.get(payer_k, [])
        if not candidates:
            return None, "unmatched"
        defaults = [p for p in candidates if p.get("is_default_for_payer")]
        if len(defaults) == 1:
            return defaults[0], "payer_fallback"
        if len(candidates) == 1:
            return candidates[0], "payer_fallback"
        return None, "unmatched"

    def _match_rule(
        self,
        rules: List[dict],
        billing_code: Optional[str],
        setting: str,
    ) -> Optional[dict]:
        if not billing_code or not rules:
            return None
        code_lower = billing_code.lower()
        exact = next(
            (
                r
                for r in rules
                if (r.get("billing_code") or "").lower() == code_lower
                and r.get("setting") == setting
            ),
            None,
        )
        if exact:
            return exact
        return next(
            (
                r
                for r in rules
                if (r.get("billing_code") or "").lower() == code_lower
                and r.get("setting") == "BOTH"
            ),
            None,
        )

    def _resolve_policy_terms(
        self,
        policy: Optional[dict],
        rule: Optional[dict],
    ) -> dict:
        is_covered = rule.get("is_covered") if rule else None
        requires_pre_auth = (
            rule["requires_pre_auth"]
            if rule and rule.get("requires_pre_auth") is not None
            else (policy.get("requires_pre_auth") if policy else None)
        )
        copay = (
            rule["copay_amount"]
            if rule and rule.get("copay_amount") is not None
            else (policy.get("default_copay") if policy else None)
        )
        coinsurance = (
            rule["coinsurance_pct"]
            if rule and rule.get("coinsurance_pct") is not None
            else (policy.get("default_coinsurance_pct") if policy else None)
        )
        deductible = policy.get("annual_deductible") if policy else None
        oop_max = policy.get("oop_max") if policy else None
        coverage_limit = rule.get("coverage_limit") if rule else None
        exclusion_reason = rule.get("exclusion_reason") if rule else None

        values = {
            "is_covered": is_covered,
            "requires_pre_auth": requires_pre_auth,
            "annual_deductible": deductible,
            "oop_max": oop_max,
            "copay_amount": copay,
            "coinsurance_pct": coinsurance,
            "coverage_limit": coverage_limit,
            "exclusion_reason": exclusion_reason,
        }
        missing = [f for f in _REQUIRED_POLICY_FIELDS if values.get(f) is None]
        if policy is None and rule is None:
            policy_status = "missing"
        elif not missing:
            policy_status = "complete"
        else:
            policy_status = "partial"

        values["missing_policy_fields"] = missing
        values["policy_status"] = policy_status
        return values

    def _estimate_patient_oop(
        self,
        price_amount: Optional[float],
        terms: dict,
    ) -> Tuple[Optional[float], Optional[str]]:
        if price_amount is None or price_amount <= 0:
            return None, None
        if terms.get("is_covered") is False:
            return None, "Service marked not covered by policy."
        copay = terms.get("copay_amount")
        coinsurance = terms.get("coinsurance_pct")
        if copay is None or coinsurance is None:
            return None, None

        remaining = max(0.0, price_amount - copay)
        estimate = copay + remaining * (coinsurance / 100.0)
        oop_max = terms.get("oop_max")
        assumption = (
            "deductible_met_estimate: copay + max(0, price - copay) * coinsurance_pct"
        )
        if oop_max is not None:
            estimate = min(estimate, oop_max)
            assumption += ", capped at oop_max"
        return round(estimate, 2), assumption
