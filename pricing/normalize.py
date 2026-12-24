"""Turn published rates into comparable dollars per case, or say why that is not possible.

No row is dropped silently: every row gets a `status`, and only `ok` rows are analysed.
"""
import math
import re

PLACEHOLDER_HIGH = 9_999_999

PAYERS = [  # first match wins
    ("Blue Cross MA", r"blue cross.*\bma\b|bcbs\s*(of\s*)?ma\b|bcbsma|(blue cross|bcbs).*mass"),
    ("Anthem", r"anthem"), ("Blue Cross (other)", r"blue cross|bcbs|\bblue\b"),
    ("UnitedHealthcare", r"united\s*health|united behavioral|\buhc\b|optum|\bumr\b|oxford"), ("Aetna", r"aetna|meritain"),
    ("Cigna", r"cigna"), ("Humana", r"humana"), ("Harvard Pilgrim", r"harvard|hphc|\bhpi\b"),
    ("Tufts", r"tufts"), ("Point32Health", r"point\s*32"),
    ("Mass General Brigham HP", r"mass general|\bmgb|allways|neighborhood health"),
    ("Fallon", r"fallon"), ("Health New England", r"health new england|\bhne\b"),
    ("WellSense", r"well\s*sense|bmc health"), ("ConnectiCare", r"connecti\s*care"),
    ("Wellcare", r"well\s*care"), ("MultiPlan", r"multiplan|\bphcs\b"),
]


def payer_family(payer, plan=""):
    generic = None
    for text in (payer.lower(), plan.lower()):
        text = re.sub(r"[\s\-]+", " ", text)  # "United-Healthcare" is "United Healthcare"
        for name, pattern in PAYERS:
            if re.search(pattern, text):
                if name != "Blue Cross (other)":
                    return name
                generic = name  # the plan name may say which Blue plan it is
                break
    return generic or " ".join(re.sub(r"\[.*?\]", "", payer).split()).title() or "Unknown"


def payer_class(payer, plan=""):
    # "MA" alone is not read as Medicare Advantage: in these files it usually means Massachusetts.
    t = f"{payer} {plan}".lower()
    if re.search(r"auto(mobile)?\b|motor|\bworkers\W*comp|work comp|liability|\btricare|veteran|\bva(ccn)?\b|champ|triwest|"
                 r"healthnet federal|hospice|prison|correction|\bpace\b|other government|traditional medicare|"
                 r"self.?pay|\bgrants?\b|other commercial|usfhp|us family|mbhp|beacon|carelon|magellan|optum bh|behavioral", t):
        return "other"  # includes behavioral-health carve-outs, which list psychiatric rates on every DRG
    if re.search(r"one care|\bsco\b|senior care options|\bdual|senior whole|commonwealth care|commcare", t):
        return "medicare_advantage"  # dual-eligible plans, priced on Medicare rates
    if re.search(r"medicaid|\bmcd|masshealth|mass health|husky|\baco\b|\bmco\b|connectorcare|connector care|"
                 r"community plan|health safety net|be healthy", t):
        return "medicaid"
    if re.search(r"medicare|\bmcr|\bmapd\b|advantage|senior|\bdsnp\b|\bsnp\b", t):
        return "medicare_advantage"
    return "commercial"


AMOUNT = re.compile(r"\s*[-+]?\s*\$?\s*[-+]?((?:\d{1,3}(?:,\d{3})+|\d+)?(?:\.\d*)?(?:e[-+]?\d+)?)\s*(%?)\s*", re.I)


def number(text, percent=False):
    """Read one amount. Two numbers in a cell, or a percentage where dollars belong, is not an amount."""
    text = str(text or "")
    m = AMOUNT.fullmatch(text)
    if not m or (m[2] and not percent):
        return None
    try:
        value = float(re.sub(r"[$,%\s]", "", text))
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def is_placeholder(value):
    return value <= 1 or value >= PLACEHOLDER_HIGH or bool(re.fullmatch(r"9{5,}\.(9+|0+)", f"{value:.2f}"))


def normalize(row, drg_ref):
    """Return `row` plus drg, status, basis, dollars_per_case, payer_family, payer_class."""
    out = dict(row)
    code = str(row.get("drg") or "").strip()
    out["drg"] = code = code.zfill(3) if code.isdigit() else code
    payer, plan = row.get("payer") or "", row.get("plan") or ""
    out |= {"payer_family": payer_family(payer, plan) if payer else "", "status": "ok", "basis": "",
            "payer_class": payer_class(payer, plan) if payer else "", "dollars_per_case": None}
    for f in ("gross", "cash", "dollar", "pct", "median", "p10", "p90"):
        out[f] = number(row.get(f), percent=f == "pct")

    def stop(status):
        out["status"] = status
        return out

    if code not in drg_ref:
        return stop("drg_not_in_fy2026")
    if (row.get("setting") or "").strip().lower() == "outpatient":
        return stop("outpatient")
    if (row.get("billing_class") or "").strip().lower() == "professional":
        return stop("professional_fee")
    if not payer:
        return stop("no_payer_rate")

    method = (row.get("methodology") or "").strip().lower()
    paid = out["median"] if out["median"] and not is_placeholder(out["median"]) else None
    if out["dollar"] is not None:
        value = out["dollar"]
        if is_placeholder(value):
            return stop("placeholder_rate")
        if "per diem" in method:
            value, out["basis"] = value * drg_ref[code]["gmlos"], "per_diem_x_gmlos"
        else:
            out["basis"] = "case_rate" if method == "case rate" else "stated_dollar"
    elif paid:
        # Formula or percentage contract: the median allowed amount is what a stay really paid.
        value, out["basis"] = paid, "allowed_median"
    elif out["pct"] is not None:
        if "percent of total" not in method:
            return stop("percent_of_unknown_base")
        if not 1 < out["pct"] <= 100:
            return stop("invalid_percentage")
        if out["gross"] is None:
            return stop("percent_without_gross_charge")
        if is_placeholder(out["gross"]):
            return stop("placeholder_gross_charge")
        value, out["basis"] = out["gross"] * out["pct"] / 100, "percent_x_gross"
    else:
        return stop("algorithm_only" if row.get("algorithm") else "no_rate")
    out["dollars_per_case"] = round(value, 2)
    return out
