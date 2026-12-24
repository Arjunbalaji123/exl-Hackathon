"""
api/services/deterministic_extractor.py — Stage 1 deterministic policy extraction.

Extracts structured policy metadata and insurance clauses from page-by-page
extracted PDF text segments using carefully bounded regex, keyword rules,
date/currency/percentage parsing, and section classification.

Design principles:
  - ZERO hallucinated values: returns None / [] when not explicitly present.
  - NEVER infers DRG codes that are not literally written in the document.
  - Distinguishes explicit exclusions from conditional coverage and not-specified.
  - Preserves exact source_text, source_page, section_heading, and bbox for every clause.
  - Works fully offline with no LLM API key required.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from api.schemas.policy_clauses import (
    ClauseCategory,
    ClauseConditionSchema,
    ClauseEvidenceSchema,
    ConditionType,
    CoverageStatus,
    EvidenceMatchType,
    ExtractedMetadataSchema,
    PolicyClauseCandidate,
)

# ---------------------------------------------------------------------------
# Compiled patterns
# ---------------------------------------------------------------------------

_DATE_FORMATS = (
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%m/%d/%Y",
    "%d-%m-%Y",
    "%B %d, %Y",
    "%b %d, %Y",
    "%d %B %Y",
    "%d %b %Y",
)

_DATE_RE = re.compile(
    r"\b("
    r"\d{4}-\d{2}-\d{2}"
    r"|\d{1,2}[/-]\d{1,2}[/-]\d{4}"
    r"|(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\s+\d{1,2},?\s+\d{4}"
    r"|\d{1,2}\s+(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\s+\d{4}"
    r")\b",
    re.IGNORECASE,
)

# Explicit DRG codes only (e.g. "DRG 470", "MS-DRG 470", "DRG-469", "DRG: 291")
_DRG_RE = re.compile(r"\b(?:MS[\-\s]?)?DRG[\s:\-]*(\d{3})\b", re.IGNORECASE)

# Explicit CPT / HCPCS / ICD-10 codes only when labeled
_CPT_RE = re.compile(r"\bCPT[\s:\-]*(\d{5})\b", re.IGNORECASE)
_ICD10_RE = re.compile(r"\bICD[\-\s]?10(?:[\-\s]CM)?[\s:\-]*([A-TV-Z][0-9]{2}(?:\.[0-9A-TV-Z]{1,4})?)\b", re.IGNORECASE)

# Currency + amount extraction
_CURRENCY_AMOUNT_RE = re.compile(
    r"(?P<prefix>USD|INR|EUR|GBP|CAD|AUD|US\$|\$|₹|Rs\.?|€|£)\s*"
    r"(?P<amount>\d{1,3}(?:,\d{2,3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)"
    r"(?:\s*(?P<suffix>million|thousand|lakh|lakhs|crore|crores|k|m))?",
    re.IGNORECASE,
)

_CURRENCY_NORM = {
    "usd": "USD",
    "us$": "USD",
    "$": "USD",
    "inr": "INR",
    "₹": "INR",
    "rs": "INR",
    "rs.": "INR",
    "eur": "EUR",
    "€": "EUR",
    "gbp": "GBP",
    "£": "GBP",
    "cad": "CAD",
    "aud": "AUD",
}

_UNIT_MULT = {
    "k": 1_000.0,
    "thousand": 1_000.0,
    "lakh": 100_000.0,
    "lakhs": 100_000.0,
    "m": 1_000_000.0,
    "million": 1_000_000.0,
    "crore": 10_000_000.0,
    "crores": 10_000_000.0,
}

_PERCENT_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,2})?)\s*%", re.IGNORECASE)

_DEADLINE_RE = re.compile(
    r"(?:within|no\s+later\s+than|up\s+to|not\s+exceed(?:ing)?)\s+"
    r"(\d{1,4})\s+(?:calendar\s+|business\s+|working\s+)?days?",
    re.IGNORECASE,
)

_LOS_RE = re.compile(
    r"(?:length\s+of\s+stay|stay\s+limit|maximum\s+stay|up\s+to)\s*(?:of|:)?\s*"
    r"(\d{1,3})\s+(?:consecutive\s+)?(?:days?|nights?)",
    re.IGNORECASE,
)

_FREQUENCY_RE = re.compile(
    r"\b((?:once|twice|\d+\s+times?)\s+(?:per|every)\s+(?:day|week|month|year|policy\s+year|lifetime))\b",
    re.IGNORECASE,
)

# Age restriction patterns (e.g. "aged 18 to 65 years", "minimum age 18", "under age 65")
_AGE_RESTRICTION_RE = re.compile(
    r"\b("
    r"(?:patients?\s+)?aged?\s+\d{1,3}\s*(?:to|-|–)\s*\d{1,3}\s*(?:years?|yrs?)?"
    r"|between\s+(?:the\s+)?ages?\s+(?:of\s+)?\d{1,3}\s+and\s+\d{1,3}\s*(?:years?|yrs?)?"
    r"|(?:minimum|maximum|min|max)\s+age\s*(?:of|:)?\s*\d{1,3}\s*(?:years?|yrs?)?"
    r"|(?:under|over|below|above)\s+(?:the\s+)?age\s+(?:of\s+)?\d{1,3}\s*(?:years?|yrs?)?"
    r"|\d{1,3}\s*(?:years?|yrs?)\s+(?:of\s+age\s+)?(?:or\s+older|and\s+older|or\s+younger|and\s+younger)"
    r")\b",
    re.IGNORECASE,
)

# Avoid splitting on common abbreviations such as Rs., No., Dr., Mr., Mrs., Ms., St., vs.
_SENTENCE_SPLIT_RE = re.compile(
    r"(?<=[.!?])(?<!\bRs\.)(?<!\bNo\.)(?<!\bDr\.)(?<!\bMr\.)(?<!\bMs\.)(?<!\bSt\.)(?<!\bvs\.)(?<!\bMrs\.)"
    r"\s+(?=[A-Z0-9₹€£$])|\n+",
    re.IGNORECASE,
)

# Known healthcare procedures / services vocabulary (only matched verbatim when present)
_KNOWN_PROCEDURES = (
    "Joint Replacement",
    "Total Knee Replacement",
    "Total Hip Replacement",
    "Knee Replacement",
    "Hip Replacement",
    "Knee Surgery",
    "Cataract Surgery",
    "Appendectomy",
    "Heart Bypass Surgery",
    "Coronary Artery Bypass",
    "Angioplasty",
    "Cardiac Catheterization",
    "Spinal Fusion",
    "Maternity Care",
    "Emergency Room Visit",
    "Emergency Care",
    "Intensive Care Unit",
    "Dialysis",
    "Chemotherapy",
    "Radiation Therapy",
    "Organ Transplant",
    "Bariatric Surgery",
    "Cosmetic Procedures",
    "Cosmetic Surgery",
    "Experimental Treatments",
    "Experimental Procedures",
    "Dental Implants",
    "Dental Filling",
    "MRI Scan",
    "CT Scan",
    "Physical Therapy",
    "Diagnostic Imaging",
    "Ambulance Services",
    "Preventive Care",
    "Inpatient Hospitalization",
    "Outpatient Surgery",
    "Day Care Procedures",
    "Hospitalization",
)

# Documentation cues
_DOC_ITEMS = (
    "discharge summary",
    "itemized bill",
    "itemised bill",
    "clinical notes",
    "physician order",
    "referral letter",
    "pre-authorization approval",
    "prior authorization approval",
    "operative report",
    "pathology report",
    "diagnostic report",
    "medical records",
    "proof of identity",
    "claim form",
    "prescription",
    "radiology report",
    "lab results",
)

# Metadata regexes
_META_PATTERNS = {
    "detected_payer_name": re.compile(
        r"(?:insurer|payer|insurance\s+company|underwritten\s+by|carrier)\s*[:\-]\s*([^\n;]{3,120})",
        re.IGNORECASE,
    ),
    "detected_policy_name": re.compile(
        r"(?:policy\s+name|plan\s+name|policy\s+title)\s*[:\-]\s*([^\n;]{3,150})",
        re.IGNORECASE,
    ),
    "detected_policy_number": re.compile(
        r"(?:policy\s+(?:no\.?|number|#)|plan\s+(?:id|code|number))\s*[:\-]?\s*([A-Z0-9][A-Z0-9\-/]{2,40})",
        re.IGNORECASE,
    ),
    "detected_policy_version": re.compile(
        r"(?:policy\s+version|version|revision)\s*[:\-]?\s*(v?\d+(?:\.\d+)*)",
        re.IGNORECASE,
    ),
    "applicable_plan": re.compile(
        r"(?:applicable\s+plan|plan\s+type|tier)\s*[:\-]\s*([^\n;]{3,120})",
        re.IGNORECASE,
    ),
    "geographic_applicability": re.compile(
        r"(?:geographic(?:al)?\s+(?:applicability|scope|coverage)|territory|jurisdiction)\s*[:\-]\s*([^\n;]{3,120})",
        re.IGNORECASE,
    ),
    "policy_category": re.compile(
        r"(?:policy\s+category|coverage\s+type|line\s+of\s+business)\s*[:\-]\s*([^\n;]{3,100})",
        re.IGNORECASE,
    ),
}

_EFFECTIVE_DATE_RE = re.compile(
    r"(?:effective\s+date|effective\s+from|valid\s+from|commencement\s+date)\s*[:\-]?\s*([^\n;]{6,32})",
    re.IGNORECASE,
)
_EXPIRATION_DATE_RE = re.compile(
    r"(?:expiration\s+date|expiry\s+date|valid\s+(?:until|through|to)|end\s+date)\s*[:\-]?\s*([^\n;]{6,32})",
    re.IGNORECASE,
)

# Clause relevance keywords
_EXCLUSION_RE = re.compile(
    r"\b(not\s+covered|excluded|excludes|exclusion|not\s+eligible|non[\-\s]covered|"
    r"will\s+not\s+(?:pay|reimburse|cover)|experimental|investigational|cosmetic)\b",
    re.IGNORECASE,
)
_COVERED_RE = re.compile(
    r"\b(is\s+covered|are\s+covered|covered\s+under|shall\s+cover|eligible\s+for\s+coverage|"
    r"reimbursable|will\s+cover|covered\s+services?|inpatient\s+coverage|outpatient\s+coverage|"
    r"hospitalization\s+coverage)\b",
    re.IGNORECASE,
)
_CONDITIONAL_RE = re.compile(
    r"\b(subject\s+to|provided\s+that|conditional\s+upon|only\s+if|only\s+when|"
    r"unless|except\s+when|prior\s+authorization\s+is\s+required)\b",
    re.IGNORECASE,
)
_AUTH_RE = re.compile(
    r"\b(prior\s+authori[sz]ation|pre[\-\s]?authori[sz]ation|pre[\-\s]?cert(?:ification)?|"
    r"referral\s+required|requires?\s+referral|approval\s+required)\b",
    re.IGNORECASE,
)
_EMERGENCY_EXCEPTION_RE = re.compile(
    r"\b(emergenc(?:y|ies)\s+(?:exception|are\s+exempt|waived|not\s+required)|"
    r"exempt\s+in\s+(?:an?\s+)?emergency|except\s+in\s+(?:a\s+)?medical\s+emergency|"
    r"waived\s+for\s+emergenc(?:y|ies))\b",
    re.IGNORECASE,
)
_FINANCIAL_RE = re.compile(
    r"\b(maximum\s+reimbursement|reimbursement\s+limit|minimum\s+reimbursement|"
    r"annual\s+limit|per[\-\s]claim\s+limit|per[\-\s]admission\s+limit|benefit\s+limit|"
    r"sub[\-\s]?limit|deductible|co[\-\s]?pay(?:ment)?|co[\-\s]?insurance|"
    r"reimburse(?:d|ment)\s+at\s+\d+%|\d+%\s+of\s+(?:eligible|covered|billed))\b",
    re.IGNORECASE,
)
_NECESSITY_RE = re.compile(
    r"\b(medically\s+necessary|medical\s+necessity|length\s+of\s+stay|"
    r"clinical\s+criteria|clinical\s+documentation|frequency\s+limit|"
    r"eligibility\s+criteria|eligibility\s+condition)\b",
    re.IGNORECASE,
)
_SUBMISSION_RE = re.compile(
    r"\b(claim\s+submission|must\s+be\s+submitted|submit(?:ted)?\s+within|"
    r"submission\s+deadline|filing\s+deadline|required\s+documents?|billing\s+restriction)\b",
    re.IGNORECASE,
)
_EXCEPTION_CLAUSE_RE = re.compile(
    r"\b((?:except|unless|waived\s+for|excluding)\s+[^.;]{4,140})",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_first_date(snippet: str) -> Optional[str]:
    m = _DATE_RE.search(snippet)
    if not m:
        return None
    raw = m.group(1).strip().replace(",", ", ").replace("  ", " ")
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            continue
    # Fallback without comma normalization
    raw_plain = m.group(1).strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(raw_plain, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _parse_money_mentions(text: str) -> List[Tuple[str, float]]:
    out: List[Tuple[str, float]] = []
    for m in _CURRENCY_AMOUNT_RE.finditer(text):
        prefix = m.group("prefix").lower()
        currency = _CURRENCY_NORM.get(prefix, prefix.upper())
        raw_num = m.group("amount").replace(",", "")
        try:
            value = float(raw_num)
        except ValueError:
            continue
        suffix = (m.group("suffix") or "").lower()
        if suffix in _UNIT_MULT:
            value *= _UNIT_MULT[suffix]
        out.append((currency, round(value, 2)))
    return out


def _extract_named_amount(text: str, keyword_pattern: str) -> Tuple[Optional[str], Optional[float]]:
    pat = re.compile(
        rf"(?:{keyword_pattern})[^.$₹€£\n]{{0,45}}?"
        rf"(?P<prefix>USD|INR|EUR|GBP|CAD|AUD|US\$|\$|₹|Rs\.?|€|£)\s*"
        rf"(?P<amount>\d{{1,3}}(?:,\d{{2,3}})+(?:\.\d{{1,2}})?|\d+(?:\.\d{{1,2}})?)"
        rf"(?:\s*(?P<suffix>million|thousand|lakh|lakhs|crore|crores|k|m))?",
        re.IGNORECASE,
    )
    m = pat.search(text)
    if not m:
        return None, None
    prefix = m.group("prefix").lower()
    currency = _CURRENCY_NORM.get(prefix, prefix.upper())
    try:
        value = float(m.group("amount").replace(",", ""))
    except ValueError:
        return None, None
    suffix = (m.group("suffix") or "").lower()
    if suffix in _UNIT_MULT:
        value *= _UNIT_MULT[suffix]
    return currency, round(value, 2)


def _extract_named_percent(text: str, keyword_pattern: str) -> Optional[float]:
    pat = re.compile(
        rf"(?:{keyword_pattern})[^%\n]{{0,40}}?(\d{{1,3}}(?:\.\d{{1,2}})?)\s*%",
        re.IGNORECASE,
    )
    m = pat.search(text)
    if not m:
        return None
    try:
        val = float(m.group(1))
        return round(val, 2) if 0.0 <= val <= 100.0 else None
    except ValueError:
        return None


def _detect_procedure(text: str, heading: Optional[str]) -> Optional[str]:
    lowered = text.lower()
    for proc in _KNOWN_PROCEDURES:
        if proc.lower() in lowered:
            return proc
    # Try heading fallback only if concise and not generic
    if heading:
        h_lower = heading.lower()
        for proc in _KNOWN_PROCEDURES:
            if proc.lower() in h_lower:
                return proc
    # Explicit "for <Procedure> is/are covered|excluded" pattern
    m = re.search(
        r"\bfor\s+([A-Z][A-Za-z\-]+(?:\s+[A-Za-z\-]+){0,3})\s+"
        r"(?:is|are|shall\s+be|will\s+be)\s+(?:covered|excluded|not\s+covered|reimbursed)",
        text,
    )
    if m:
        cand = m.group(1).strip()
        if cand.lower() not in ("all", "any", "the", "this", "each", "claims", "services", "such"):
            return cand
    return None


def _detect_limit_type(text: str) -> Optional[str]:
    low = text.lower()
    if re.search(r"per[\-\s]claim", low):
        return "per_claim"
    if re.search(r"per[\-\s]admission|per[\-\s]hospitalization", low):
        return "per_admission"
    if re.search(r"per[\-\s]year|annual\s+limit|policy\s+year", low):
        return "annual"
    if re.search(r"lifetime\s+limit|lifetime\s+maximum", low):
        return "lifetime"
    if re.search(r"per[\-\s]day|daily\s+limit", low):
        return "per_day"
    if re.search(r"per[\-\s]procedure|per[\-\s]incident", low):
        return "per_procedure"
    return None


def _classify_category(text: str, heading: Optional[str]) -> ClauseCategory:
    combined_h = (heading or "").lower()
    if _EXCLUSION_RE.search(text) or "exclusion" in combined_h or "not covered" in combined_h:
        return ClauseCategory.EXCLUSION
    if _SUBMISSION_RE.search(text) or "submission" in combined_h or "billing" in combined_h:
        return ClauseCategory.CLAIM_SUBMISSION
    if _AUTH_RE.search(text) or "authorization" in combined_h or "precertification" in combined_h:
        return ClauseCategory.AUTHORIZATION
    if _FINANCIAL_RE.search(text) or "reimbursement" in combined_h or "limit" in combined_h or "financial" in combined_h:
        return ClauseCategory.FINANCIAL
    if _NECESSITY_RE.search(text) or "medical necessity" in combined_h or "eligibility" in combined_h:
        return ClauseCategory.MEDICAL_NECESSITY
    if _DRG_RE.search(text):
        return ClauseCategory.DRG_RULE
    if _COVERED_RE.search(text) or "coverage" in combined_h:
        return ClauseCategory.COVERAGE
    return ClauseCategory.GENERAL


def _determine_coverage_status(text: str, category: ClauseCategory) -> CoverageStatus:
    has_exclusion = bool(_EXCLUSION_RE.search(text))
    has_covered = bool(_COVERED_RE.search(text))
    has_conditional = bool(_CONDITIONAL_RE.search(text))

    # Explicit exclusion without contradicting "covered" phrase
    if has_exclusion and not re.search(r"\bis\s+covered\b", text, re.IGNORECASE):
        return CoverageStatus.EXCLUDED
    if has_exclusion and has_covered:
        return CoverageStatus.REQUIRES_REVIEW
    if has_covered and has_conditional:
        return CoverageStatus.CONDITIONAL
    if has_covered:
        return CoverageStatus.COVERED
    if category == ClauseCategory.EXCLUSION and has_exclusion:
        return CoverageStatus.EXCLUDED
    return CoverageStatus.NOT_SPECIFIED


def _extract_required_docs(text: str) -> List[str]:
    low = text.lower()
    found = []
    for item in _DOC_ITEMS:
        if item in low:
            found.append(item.title())
    return list(dict.fromkeys(found))


def _is_relevant_sentence(text: str) -> bool:
    if len(text.strip()) < 18:
        return False
    return bool(
        _EXCLUSION_RE.search(text)
        or _COVERED_RE.search(text)
        or _AUTH_RE.search(text)
        or re.search(r"prior\s+auth\b", text, re.IGNORECASE)
        or _FINANCIAL_RE.search(text)
        or _NECESSITY_RE.search(text)
        or _SUBMISSION_RE.search(text)
        or _DRG_RE.search(text)
        or _CURRENCY_AMOUNT_RE.search(text)
        or _DEADLINE_RE.search(text)
        or _EMERGENCY_EXCEPTION_RE.search(text)
        or _AGE_RESTRICTION_RE.search(text)
    )


def _split_into_candidate_units(text: str) -> List[str]:
    """Split a page segment into coherent sentences/statements without losing context."""
    cleaned = text.strip()
    if not cleaned:
        return []
    parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(cleaned) if p.strip()]
    return parts if parts else [cleaned]


# ---------------------------------------------------------------------------
# Public Stage 1 API
# ---------------------------------------------------------------------------

def extract_metadata_deterministic(segments: List[dict]) -> ExtractedMetadataSchema:
    """Extract policy metadata explicitly present in document text segments."""
    fields: Dict[str, Optional[str]] = {
        "detected_payer_name": None,
        "detected_policy_name": None,
        "detected_policy_number": None,
        "detected_policy_version": None,
        "detected_effective_date": None,
        "detected_expiration_date": None,
        "policy_category": None,
        "applicable_plan": None,
        "geographic_applicability": None,
    }
    source_pages: Dict[str, int] = {}

    for seg in segments:
        if seg.get("extraction_method") == "empty":
            continue
        text = seg.get("text_content") or ""
        page = int(seg.get("page_number") or 1)
        if not text:
            continue

        for key, pattern in _META_PATTERNS.items():
            if fields[key] is None:
                m = pattern.search(text)
                if m:
                    val = m.group(1).strip(" .,:;")
                    if val:
                        fields[key] = val
                        source_pages[key] = page

        if fields["detected_effective_date"] is None:
            m_eff = _EFFECTIVE_DATE_RE.search(text)
            if m_eff:
                parsed = _parse_first_date(m_eff.group(1))
                if parsed:
                    fields["detected_effective_date"] = parsed
                    source_pages["detected_effective_date"] = page

        if fields["detected_expiration_date"] is None:
            m_exp = _EXPIRATION_DATE_RE.search(text)
            if m_exp:
                parsed = _parse_first_date(m_exp.group(1))
                if parsed:
                    fields["detected_expiration_date"] = parsed
                    source_pages["detected_expiration_date"] = page

    return ExtractedMetadataSchema(
        **fields,
        extraction_method="deterministic",
        source_pages=source_pages,
    )


def extract_clauses_deterministic(segments: List[dict]) -> List[PolicyClauseCandidate]:
    """Run Stage 1 deterministic clause extraction over Phase 2 text segments."""
    candidates: List[PolicyClauseCandidate] = []
    seen_texts: set[str] = set()

    for seg in segments:
        if seg.get("extraction_method") == "empty":
            continue
        text = (seg.get("text_content") or "").strip()
        if not text:
            continue
        page_number = int(seg.get("page_number") or 1)
        heading = seg.get("section_heading")
        segment_id = seg.get("segment_id")
        bbox = seg.get("bbox")

        # Skip pure section heading lines unless they also carry substantive rule text
        units = _split_into_candidate_units(text)
        # Merge adjacent short sentence pairs only when a single sentence is a fragment
        for unit in units:
            if not _is_relevant_sentence(unit):
                continue

            norm_key = re.sub(r"\s+", " ", unit.lower()).strip()
            if norm_key in seen_texts:
                continue
            seen_texts.add(norm_key)

            category = _classify_category(unit, heading)
            coverage_status = _determine_coverage_status(unit, category)
            procedure = _detect_procedure(unit, heading)

            # Explicit codes ONLY (never infer DRG codes)
            drg_codes = [f"DRG-{m}" for m in dict.fromkeys(_DRG_RE.findall(unit))]
            proc_codes = [f"CPT-{m}" for m in dict.fromkeys(_CPT_RE.findall(unit))]
            diag_codes = [m.upper() for m in dict.fromkeys(_ICD10_RE.findall(unit))]

            # Authorization flags
            prior_auth: Optional[bool] = None
            precert: Optional[bool] = None
            referral: Optional[bool] = None
            emergency_exc: Optional[bool] = None

            if re.search(r"prior\s+auth(?:ori[sz]ation)?|pre[\-\s]?authori[sz]ation", unit, re.IGNORECASE):
                negated_prior_auth = bool(
                    re.search(
                        r"(?:not|no)\s+(?:prior\s+)?auth(?:ori[sz]ation)?\s+(?:is\s+)?required"
                        r"|prior\s+auth(?:ori[sz]ation)?\s*(?:is|are|:|-)?\s*(?:not\s+(?:strictly\s+)?required|waived|exempt|none|n/a|no\b)",
                        unit,
                        re.IGNORECASE,
                    )
                )
                prior_auth = not negated_prior_auth
            if re.search(r"pre[\-\s]?cert(?:ification)?", unit, re.IGNORECASE):
                negated_precert = bool(
                    re.search(
                        r"(?:not|no)\s+pre[\-\s]?cert(?:ification)?\s+required"
                        r"|pre[\-\s]?cert(?:ification)?\s*(?:is|are|:|-)?\s*(?:not\s+required|waived|none|no\b)",
                        unit,
                        re.IGNORECASE,
                    )
                )
                precert = not negated_precert
            if re.search(r"referral", unit, re.IGNORECASE):
                negated_ref = bool(
                    re.search(
                        r"no\s+referral\s+required|referral\s*(?:is|are|:|-)?\s*(?:not\s+required|waived|no\b)",
                        unit,
                        re.IGNORECASE,
                    )
                )
                referral = not negated_ref
            if _EMERGENCY_EXCEPTION_RE.search(unit):
                emergency_exc = True

            # Financial fields
            currency: Optional[str] = None
            reimb_limit: Optional[float] = None
            min_reimb: Optional[float] = None
            deductible: Optional[float] = None
            copayment: Optional[float] = None
            coinsurance_pct: Optional[float] = None
            reimb_pct: Optional[float] = None

            c1, v1 = _extract_named_amount(
                unit,
                r"maximum\s+reimbursement|reimbursement\s+limit|benefit\s+limit|annual\s+limit|per[\-\s]claim\s+limit|sub[\-\s]?limit|up\s+to",
            )
            if v1 is not None:
                currency, reimb_limit = c1, v1

            c2, v2 = _extract_named_amount(unit, r"minimum\s+reimbursement|minimum\s+payout")
            if v2 is not None:
                currency = currency or c2
                min_reimb = v2

            c3, v3 = _extract_named_amount(unit, r"deductible")
            if v3 is not None:
                currency = currency or c3
                deductible = v3

            c4, v4 = _extract_named_amount(unit, r"co[\-\s]?pay(?:ment)?")
            if v4 is not None:
                currency = currency or c4
                copayment = v4

            # Fallback single money mention only for financial/drg clauses without specific label
            if reimb_limit is None and deductible is None and copayment is None and min_reimb is None:
                mentions = _parse_money_mentions(unit)
                if mentions and category in (ClauseCategory.FINANCIAL, ClauseCategory.DRG_RULE, ClauseCategory.COVERAGE):
                    currency, reimb_limit = mentions[0]
                elif mentions:
                    currency = mentions[0][0]

            coinsurance_pct = _extract_named_percent(unit, r"co[\-\s]?insurance")
            reimb_pct = _extract_named_percent(unit, r"reimburse(?:d|ment)|covers?|payable")

            limit_type = _detect_limit_type(unit) if (reimb_limit is not None or min_reimb is not None) else None

            # Submission / Medical necessity fields
            deadline_days: Optional[int] = None
            m_dl = _DEADLINE_RE.search(unit)
            if m_dl:
                deadline_days = int(m_dl.group(1))

            los_days: Optional[int] = None
            m_los = _LOS_RE.search(unit)
            if m_los:
                los_days = int(m_los.group(1))

            freq_limit: Optional[str] = None
            m_freq = _FREQUENCY_RE.search(unit)
            if m_freq:
                freq_limit = m_freq.group(1).strip()

            age_restriction: Optional[str] = None
            m_age = _AGE_RESTRICTION_RE.search(unit)
            if m_age:
                age_restriction = m_age.group(1).strip()

            med_nec: Optional[bool] = None
            if re.search(r"medically\s+necessary|medical\s+necessity", unit, re.IGNORECASE):
                med_nec = True

            required_docs = _extract_required_docs(unit)

            # Exceptions & structured conditions
            exceptions = [m.group(1).strip() for m in _EXCEPTION_CLAUSE_RE.finditer(unit)]
            conditions: List[ClauseConditionSchema] = []

            if prior_auth is True:
                conditions.append(
                    ClauseConditionSchema(
                        condition_type=ConditionType.AUTHORIZATION,
                        description="Prior authorization is required.",
                    )
                )
            if deadline_days is not None:
                conditions.append(
                    ClauseConditionSchema(
                        condition_type=ConditionType.SUBMISSION,
                        description=f"Submit claim within {deadline_days} days.",
                        operator="<=",
                        threshold_value=float(deadline_days),
                        threshold_unit="days",
                    )
                )
            if reimb_limit is not None:
                conditions.append(
                    ClauseConditionSchema(
                        condition_type=ConditionType.PAYMENT,
                        description=f"Maximum reimbursement limit: {currency or ''} {reimb_limit:,.2f}".strip(),
                        operator="<=",
                        threshold_value=reimb_limit,
                        threshold_unit=currency or "amount",
                    )
                )
            if los_days is not None:
                conditions.append(
                    ClauseConditionSchema(
                        condition_type=ConditionType.NECESSITY,
                        description=f"Length of stay limit: {los_days} days.",
                        operator="<=",
                        threshold_value=float(los_days),
                        threshold_unit="days",
                    )
                )
            if med_nec is True:
                conditions.append(
                    ClauseConditionSchema(
                        condition_type=ConditionType.NECESSITY,
                        description="Medical necessity criteria must be satisfied.",
                    )
                )
            for exc_text in exceptions:
                conditions.append(
                    ClauseConditionSchema(
                        condition_type=ConditionType.EXCEPTION,
                        description=exc_text,
                    )
                )

            evidence = [
                ClauseEvidenceSchema(
                    page_number=page_number,
                    segment_id=segment_id,
                    section_heading=heading,
                    quoted_text=unit,
                    bbox=bbox,
                    match_type=EvidenceMatchType.EXACT,
                )
            ]

            candidates.append(
                PolicyClauseCandidate(
                    category=category,
                    procedure_name=procedure,
                    coverage_status=coverage_status,
                    drg_codes=drg_codes,
                    procedure_codes=proc_codes,
                    diagnosis_codes=diag_codes,
                    prior_authorization=prior_auth,
                    precertification_required=precert,
                    referral_required=referral,
                    emergency_exception=emergency_exc,
                    reimbursement_limit=reimb_limit,
                    min_reimbursement=min_reimb,
                    reimbursement_pct=reimb_pct,
                    deductible=deductible,
                    copayment=copayment,
                    coinsurance_pct=coinsurance_pct,
                    currency=currency,
                    limit_type=limit_type,
                    submission_deadline_days=deadline_days,
                    length_of_stay_days=los_days,
                    frequency_limit=freq_limit,
                    age_restriction=age_restriction,
                    medical_necessity_required=med_nec,
                    required_documentation=required_docs,
                    conditions=conditions,
                    exceptions=exceptions,
                    source_page=page_number,
                    source_text=unit,
                    section_heading=heading,
                    segment_id=segment_id,
                    bbox=bbox,
                    extraction_method="deterministic",
                    evidence=evidence,
                )
            )

    return candidates
