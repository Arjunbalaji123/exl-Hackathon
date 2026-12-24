"""
api/services/clause_validator.py — Stage 3 source-grounding & consistency validator.

Validates every extracted clause candidate against the actual extracted PDF text:
  - Valid source_page bounds (1 <= page <= page_count)
  - Verifies source_text exists on the cited page (exact / normalized / partial / unverified)
  - Verifies numeric amounts/deadlines/percentages actually appear in source text
  - Strips any DRG code NOT literally present in the source text (prevents inferred DRGs)
  - Checks currency & date consistency
  - Detects contradictory clauses (e.g. same procedure both 'covered' and 'excluded')
  - NEVER fabricates fake confidence scores — uses transparent validation_status & flags
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date
from typing import Dict, List, Optional, Tuple

from api.schemas.policy_clauses import (
    ClauseEvidenceSchema,
    ContradictionWarning,
    CoverageStatus,
    EvidenceMatchType,
    ExtractedMetadataSchema,
    PolicyClauseCandidate,
    ValidationStatus,
    ValidationSummary,
)

_NORM_WS_RE = re.compile(r"\s+")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9\s]")


def _norm(text: str) -> str:
    return _NORM_WS_RE.sub(" ", text.lower()).strip()


def _norm_tokens(text: str) -> set[str]:
    cleaned = _NON_ALNUM_RE.sub(" ", text.lower())
    return {tok for tok in cleaned.split() if len(tok) >= 3}


def _match_quote_against_page(quote: str, page_text: str) -> EvidenceMatchType:
    if not quote.strip() or not page_text.strip():
        return EvidenceMatchType.UNVERIFIED
    if quote.strip() in page_text:
        return EvidenceMatchType.EXACT
    if _norm(quote) in _norm(page_text):
        return EvidenceMatchType.NORMALIZED
    q_tokens = _norm_tokens(quote)
    if not q_tokens:
        return EvidenceMatchType.UNVERIFIED
    p_tokens = _norm_tokens(page_text)
    overlap = len(q_tokens & p_tokens) / len(q_tokens)
    if overlap >= 0.7:
        return EvidenceMatchType.PARTIAL
    return EvidenceMatchType.UNVERIFIED


def _number_appears_in_text(value: float, text: str) -> bool:
    """Check whether a numeric value (or formatted variants like 20,000 / 20000) appears in text."""
    raw = text.replace(",", "").lower()
    if value.is_integer():
        iv = int(value)
        if re.search(rf"(?<!\d){iv}(?!\d)", raw):
            return True
        # Handle shorthand like "20k" or "2 lakh"
        if iv >= 1000 and iv % 1000 == 0:
            if re.search(rf"(?<!\d){iv // 1000}\s*k\b", raw):
                return True
        if iv >= 100000 and iv % 100000 == 0:
            if re.search(rf"(?<!\d){iv // 100000}\s*lakhs?\b", raw):
                return True
        if iv >= 1000000 and iv % 1000000 == 0:
            if re.search(rf"(?<!\d){iv // 1000000}\s*(?:m|million)\b", raw):
                return True
        return False
    formatted = f"{value:g}"
    if formatted in raw:
        return True
    return f"{value:.2f}" in raw


def _drg_appears_in_text(drg_code: str, text: str) -> bool:
    digits = re.sub(r"\D", "", drg_code)
    if not digits:
        return False
    return bool(re.search(rf"\b(?:MS[\-\s]?)?DRG[\s:\-]*{re.escape(digits)}\b", text, re.IGNORECASE))


def merge_hybrid_clauses(
    deterministic_clauses: List[PolicyClauseCandidate],
    llm_clauses: List[PolicyClauseCandidate],
) -> Tuple[List[PolicyClauseCandidate], str]:
    """Merge deterministic and LLM clause candidates without duplicating identical quotes."""
    if not llm_clauses:
        return deterministic_clauses, "deterministic"

    merged: List[PolicyClauseCandidate] = []
    det_by_key: Dict[Tuple[Optional[int], str], PolicyClauseCandidate] = {}

    for dc in deterministic_clauses:
        key = (dc.source_page, _norm(dc.source_text)[:120])
        det_by_key[key] = dc
        merged.append(dc)

    for lc in llm_clauses:
        key = (lc.source_page, _norm(lc.source_text)[:120])
        if key in det_by_key:
            # Enrich deterministic clause with LLM fields only where deterministic had None
            existing = det_by_key[key]
            for fld in (
                "procedure_name", "reimbursement_limit", "min_reimbursement",
                "reimbursement_pct", "deductible", "copayment", "coinsurance_pct",
                "currency", "limit_type", "submission_deadline_days",
                "length_of_stay_days", "frequency_limit", "prior_authorization",
                "precertification_required", "referral_required",
                "emergency_exception", "medical_necessity_required",
            ):
                if getattr(existing, fld) is None and getattr(lc, fld) is not None:
                    setattr(existing, fld, getattr(lc, fld))
            existing.drg_codes = list(dict.fromkeys(existing.drg_codes + lc.drg_codes))
            existing.procedure_codes = list(dict.fromkeys(existing.procedure_codes + lc.procedure_codes))
            existing.diagnosis_codes = list(dict.fromkeys(existing.diagnosis_codes + lc.diagnosis_codes))
            existing.required_documentation = list(dict.fromkeys(existing.required_documentation + lc.required_documentation))
            existing.exceptions = list(dict.fromkeys(existing.exceptions + lc.exceptions))
            existing.extraction_method = "hybrid"
        else:
            merged.append(lc)

    return merged, "hybrid"


def validate_clauses(
    clauses: List[PolicyClauseCandidate],
    segments: List[dict],
    *,
    page_count: int,
    effective_date: Optional[str] = None,
    expiration_date: Optional[str] = None,
    extracted_metadata: Optional[ExtractedMetadataSchema] = None,
) -> Tuple[List[PolicyClauseCandidate], ValidationSummary]:
    """Validate every clause against extracted PDF pages and compute summary metrics."""
    page_texts: Dict[int, str] = defaultdict(str)
    for seg in segments:
        p = int(seg.get("page_number") or 0)
        if p >= 1:
            txt = (seg.get("text_content") or "").strip()
            if txt:
                page_texts[p] = f"{page_texts[p]}\n{txt}".strip()

    # Check date consistency across analyst + extracted metadata
    date_ok = True
    eff_str = effective_date or (extracted_metadata.detected_effective_date if extracted_metadata else None)
    exp_str = expiration_date or (extracted_metadata.detected_expiration_date if extracted_metadata else None)
    if eff_str and exp_str:
        try:
            if date.fromisoformat(exp_str) < date.fromisoformat(eff_str):
                date_ok = False
        except ValueError:
            date_ok = False

    flags_counter: Counter[str] = Counter()
    currencies: set[str] = set()
    grounded_count = 0
    requires_review_count = 0
    unverified_count = 0

    for clause in clauses:
        flags: List[str] = []

        # 1. Source page validation
        if clause.source_page is None or clause.source_page < 1 or (
            page_count > 0 and clause.source_page > page_count
        ):
            flags.append("invalid_source_page")
            match_type = EvidenceMatchType.UNVERIFIED
        else:
            page_text = page_texts.get(clause.source_page, "")
            match_type = _match_quote_against_page(clause.source_text, page_text)
            if match_type == EvidenceMatchType.UNVERIFIED:
                flags.append("evidence_not_found_on_page")
            elif match_type == EvidenceMatchType.PARTIAL:
                flags.append("partial_evidence_match")

        # Update evidence match_type cleanly
        if clause.evidence:
            clause.evidence[0].match_type = match_type
        elif clause.source_page and clause.source_page >= 1 and clause.source_text:
            clause.evidence = [
                ClauseEvidenceSchema(
                    page_number=clause.source_page,
                    section_heading=clause.section_heading,
                    quoted_text=clause.source_text,
                    bbox=clause.bbox,
                    match_type=match_type,
                )
            ]

        check_text = clause.source_text or page_texts.get(clause.source_page or 0, "")

        # 2. Numeric grounding check
        for num_field in (
            "reimbursement_limit", "min_reimbursement", "reimbursement_pct",
            "deductible", "copayment", "coinsurance_pct",
        ):
            val = getattr(clause, num_field)
            if val is not None and not _number_appears_in_text(float(val), check_text):
                flags.append(f"numeric_unverified:{num_field}")

        if clause.submission_deadline_days is not None:
            if not _number_appears_in_text(float(clause.submission_deadline_days), check_text):
                flags.append("numeric_unverified:submission_deadline_days")

        if clause.length_of_stay_days is not None:
            if not _number_appears_in_text(float(clause.length_of_stay_days), check_text):
                flags.append("numeric_unverified:length_of_stay_days")

        # 3. Never allow inferred DRG codes — strip any DRG not literally in source text
        verified_drgs: List[str] = []
        for drg in clause.drg_codes:
            if _drg_appears_in_text(drg, check_text):
                verified_drgs.append(drg.upper())
            else:
                flags.append("ungrounded_drg_removed")
        clause.drg_codes = list(dict.fromkeys(verified_drgs))

        # 4. Track currencies for multi-currency consistency warning
        if clause.currency:
            currencies.add(clause.currency.upper())

        # 5. Flag missing procedure / requires_review coverage status
        if clause.coverage_status == CoverageStatus.REQUIRES_REVIEW:
            flags.append("ambiguous_coverage_status")

        clause.validation_flags = list(dict.fromkeys(flags))
        for fl in clause.validation_flags:
            flags_counter[fl] += 1

        if match_type in (EvidenceMatchType.EXACT, EvidenceMatchType.NORMALIZED) and not any(
            fl.startswith("numeric_unverified")
            or fl in ("invalid_source_page", "ambiguous_coverage_status", "ungrounded_drg_removed")
            for fl in clause.validation_flags
        ):
            clause.validation_status = ValidationStatus.GROUNDED
        elif match_type == EvidenceMatchType.UNVERIFIED or "invalid_source_page" in clause.validation_flags:
            clause.validation_status = ValidationStatus.UNVERIFIED
        else:
            clause.validation_status = ValidationStatus.REQUIRES_REVIEW

    # 6. Contradictory clause detection (same procedure marked covered AND excluded)
    proc_map: Dict[str, List[Tuple[int, PolicyClauseCandidate]]] = defaultdict(list)
    for idx, c in enumerate(clauses):
        if c.procedure_name:
            proc_map[c.procedure_name.strip().lower()].append((idx, c))

    contradictions: List[ContradictionWarning] = []
    for proc_low, items in proc_map.items():
        statuses = {c.coverage_status for _, c in items}
        if CoverageStatus.COVERED in statuses and CoverageStatus.EXCLUDED in statuses:
            display_name = items[0][1].procedure_name or proc_low
            ids = [f"IDX-{idx + 1}" for idx, _ in items]
            contradictions.append(
                ContradictionWarning(
                    procedure_name=display_name,
                    clause_ids=ids,
                    statuses=sorted(s.value for s in statuses),
                    detail=(
                        f"'{display_name}' appears with conflicting coverage statuses "
                        f"({', '.join(sorted(s.value for s in statuses))}) in this policy."
                    ),
                )
            )
            for _, c in items:
                if "contradictory_clause" not in c.validation_flags:
                    c.validation_flags.append("contradictory_clause")
                    flags_counter["contradictory_clause"] += 1
                if c.validation_status == ValidationStatus.GROUNDED:
                    c.validation_status = ValidationStatus.REQUIRES_REVIEW

    for c in clauses:
        if c.validation_status == ValidationStatus.GROUNDED:
            grounded_count += 1
        elif c.validation_status == ValidationStatus.UNVERIFIED:
            unverified_count += 1
        else:
            requires_review_count += 1

    if len(currencies) > 1:
        flags_counter["multiple_currencies_detected"] += 1
    if not date_ok:
        flags_counter["date_consistency_issue"] += 1

    summary = ValidationSummary(
        total_clauses=len(clauses),
        grounded_count=grounded_count,
        requires_review_count=requires_review_count,
        unverified_count=unverified_count,
        contradictions=contradictions,
        currencies_detected=sorted(currencies),
        date_consistency_ok=date_ok,
        flags_breakdown=dict(flags_counter),
    )
    return clauses, summary
