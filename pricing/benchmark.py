"""DRG benchmarks: descriptive statistics, peer comparison and outlier detection.

Unit of analysis
    One value per hospital + DRG + payer: the median of that payer's plans. A payer
    listing twenty identical plans therefore counts once, not twenty times.

Peer rule
    A price is always compared with *other* hospitals, never with a group that
    includes itself, so an extreme price cannot pull its own benchmark towards it.

Hospital-wide versus DRG-specific
    A hospital that is dearer than its peers on everything is one finding, not
    hundreds. Its typical gap is measured first, and a DRG is listed as an anomaly
    only if it still stands out once that gap is allowed for.

A flag is a lead for review. It is not evidence of overpayment or fraud.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

MIN_PEERS = 5            # fewest other hospitals needed before anything is flagged
Z_CUTOFF = 3.0           # standard z-score, measured against peers only
MAD_CUTOFF = 3.5         # Iglewicz & Hoaglin's cutoff for the modified z-score
MIN_DEVIATION = 25.0     # percent; smaller gaps are not worth an auditor's time
MIN_LOG_SCALE = 0.05     # floor on spread, so near-identical peers do not flag tiny gaps
METHODS = {"iqr": "IQR fences", "zscore": "Z-score", "mad": "Median absolute deviation",
           "percentile": "Percentile", "isolation_forest": "Isolation Forest"}


def deviation(actual, median):
    """Deviation % = (actual - median) / median x 100."""
    return (actual - median) / median * 100


def describe(values):
    v = np.asarray(values, dtype=float)
    if not len(v):
        return None
    p25, p50, p75, p90 = np.percentile(v, [25, 50, 75, 90])
    return {"count": len(v), "mean": v.mean(), "median": p50, "p25": p25, "p75": p75, "p90": p90,
            "min": v.min(), "max": v.max(), "iqr": p75 - p25, "std": v.std(ddof=1) if len(v) > 1 else 0.0}


def peer_tests(value, peers):
    """Which statistical tests call `value` unusual against `peers` (other hospitals)?

    Prices are right-skewed, so tests run on logs: half price and double price
    count as equally far from the median.
    """
    x, p = math.log(value), np.log(np.asarray(peers, dtype=float))
    med = np.median(p)
    q1, q3 = np.percentile(p, [25, 75])
    iqr = max(q3 - q1, MIN_LOG_SCALE)
    z = (x - p.mean()) / max(p.std(ddof=1), MIN_LOG_SCALE)
    mad_z = 0.6745 * (x - med) / max(np.median(np.abs(p - med)), MIN_LOG_SCALE * 0.6745)
    p5, p95 = np.percentile(p, [5, 95])
    return {"iqr": bool(x < q1 - 1.5 * iqr or x > q3 + 1.5 * iqr), "zscore": bool(abs(z) > Z_CUTOFF),
            "mad": bool(abs(mad_z) > MAD_CUTOFF), "percentile": bool(x < p5 or x > p95)}, float(z), float(mad_z)


def isolation_flags(frame):
    """Isolation Forest over the whole market: does this price combine oddly with its context?"""
    from sklearn.ensemble import IsolationForest
    if len(frame) < 50:
        return np.zeros(len(frame), dtype=bool)
    log_ratio = np.log(frame.price / frame.medicare)
    x = np.column_stack([log_ratio, log_ratio - log_ratio.groupby(frame.drg).transform("median"),
                         log_ratio - log_ratio.groupby(frame.hospital_id).transform("median")])
    return IsolationForest(n_estimators=200, contamination=0.03, random_state=0).fit_predict(x) == -1


def confidence(tests, limited=None):
    """High needs the robust test (MAD) plus agreement. Isolation Forest alone never flags.

    `limited` caps the result where the price itself rests on thin evidence.
    """
    votes = sum(tests[m] for m in ("iqr", "zscore", "mad"))
    if votes == 0:
        return None
    level = 3 if votes == 3 or (tests["mad"] and votes == 2 and tests["isolation_forest"]) else 2 if votes == 2 else 1
    cap = {"one_payer": 1, "paid_median": 2, "charge_based": 2}.get(limited, 3)
    return {1: "low", 2: "medium", 3: "high"}[min(level, cap)]


def money(v):
    return f"${v:,.0f}"


def explain(r, peers, tests):
    above = r["deviation"] > 0
    size = f"{r['price'] / r['peer_median']:.1f} times" if r["deviation"] >= 100 else f"{abs(r['deviation']):.0f}% {'above' if above else 'below'}"
    text = (f"{money(r['price'])} is {size} the {money(r['peer_median'])} median of {len(peers)} other hospitals "
            f"for DRG {r['drg']}. The other hospitals range from {money(min(peers))} to {money(max(peers))}. "
            f"Medicare would pay about {money(r['medicare'])} here.")
    agreed = [METHODS[m] for m, hit in tests.items() if hit]
    return text + f" Tests that agree: {', '.join(agreed)}."


def check_first(r):
    """The likeliest innocent cause to rule out, based on how the price was derived."""
    if r["price"] < 0.35 * r["medicare"]:
        return "Price is far below Medicare. Check whether a daily rate was published as a case rate."
    if r["limited"] == "paid_median":
        return ("Price is the median actually paid, often from ten or fewer stays. "
                "Check whether one unusually long or short stay is driving it.")
    if r["limited"] == "one_payer":
        return "Only one payer's price is available here. Check whether other payers show the same gap."
    if r["basis"] == "percent_x_gross":
        return "Price is a percentage of the hospital's listed charge. Check whether that charge is inflated."
    if r["basis"] == "per_diem_x_gmlos":
        return "Price is a daily rate times Medicare's typical stay. Check the contract's actual day limits."
    if r["deviation"] > 0:
        return "Check whether this rate bundles items other hospitals bill separately, such as implants."
    return "Check whether this rate leaves out items other hospitals include."


def severity_families(drgs):
    """Group DRGs that differ only by severity, most severe first."""
    import re
    order = [("WITH MCC", 3), ("WITH CC", 2), ("WITHOUT CC/MCC", 1), ("WITHOUT MCC", 1)]
    fam = {}
    for d, r in drgs.iterrows():
        for suffix, level in order:
            m = re.fullmatch(rf"(.*\S)\s+{re.escape(suffix)}", r.title.upper())
            if m:
                fam.setdefault(m[1], []).append((level, d))
                break
    return {k: [d for _, d in sorted(v, reverse=True)] for k, v in fam.items()
            if len(v) > 1 and len({lvl for lvl, _ in v}) == len(v)}


def severity_inversions(frame, drgs):
    """Same hospital and payer pays less for the more severe version of a condition.

    Uses negotiated rates only. Medians of a few paid stays cross over by chance, and
    percentages of an average billed charge repeat one quirk for every payer.
    """
    frame = frame[~frame.basis.isin(["allowed_median", "percent_x_gross"])]
    prices = frame.set_index(["hospital_id", "payer", "drg"]).price.to_dict()
    pairs = frame[["hospital_id", "payer"]].drop_duplicates().itertuples(index=False)
    chains = severity_families(drgs)
    out = []
    for h, p in pairs:
        for name, chain in chains.items():
            for hi, lo in zip(chain, chain[1:]):
                a, b = prices.get((h, p, hi)), prices.get((h, p, lo))
                if a and b and a < 0.95 * b and drgs.weight[hi] > drgs.weight[lo]:
                    out.append({"hospital_id": h, "payer": p, "severe_drg": hi, "milder_drg": lo, "condition": name.title(),
                                "severe_price": a, "milder_price": b, "gap": b - a,
                                "explanation": f"DRG {hi} is the more severe version, yet it is priced at {money(a)} versus "
                                               f"{money(b)} for the milder DRG {lo}. Medicare pays "
                                               f"{drgs.weight[hi] / drgs.weight[lo]:.1f} times as much for the severe one."})
    return sorted(out, key=lambda r: -r["gap"])


def detect(frame, single_payer=False, min_peers=MIN_PEERS):
    """Compare each hospital's price for each DRG with the other hospitals' prices.

    `frame` has one row per hospital and DRG: hospital_id, drg, price, basis, payers,
    medicare. Adds peer columns, `tests`, `scope`, `confidence` and `explanation`.
    Pass single_payer=True when the frame is one payer's prices by design.
    """
    frame = frame.reset_index(drop=True)
    iso, rows, peer_sets = isolation_flags(frame), frame.to_dict("records"), {}
    groups = {d: (g.hospital_id.to_numpy(), g.price.to_numpy()) for d, g in frame.groupby("drg")}
    for i, r in enumerate(rows):
        ids, prices = groups[r["drg"]]
        peers = peer_sets[i] = prices[ids != r["hospital_id"]]
        r |= {"peer_count": len(peers), "peer_median": None, "deviation": None, "z": None, "mad_z": None, "tests": {},
              "scope": None, "limited": None, "confidence": None, "explanation": None, "check_first": None}
        if len(peers):
            r["peer_median"] = float(np.median(peers))
            r["deviation"] = deviation(r["price"], r["peer_median"])

    offsets = {}
    for r in rows:
        if r["peer_count"] >= min_peers:
            offsets.setdefault(r["hospital_id"], []).append(math.log(r["price"] / r["peer_median"]))
    # With few DRGs there is no "typical gap" to speak of, so nothing is adjusted for.
    offsets = {h: float(np.median(v)) if len(v) >= 20 else 0.0 for h, v in offsets.items()}

    for i, r in enumerate(rows):
        if r["peer_count"] < min_peers:
            continue
        tests, r["z"], r["mad_z"] = peer_tests(r["price"], peer_sets[i])
        r["tests"] = tests | {"isolation_forest": bool(iso[i])}
        if r["basis"] == "allowed_median":
            r["limited"] = "paid_median"
        elif r["basis"] == "percent_x_gross":
            r["limited"] = "charge_based"  # its payers all share one charge, so they are not independent
        if r["payers"] < 2 and not single_payer:
            r["limited"] = "one_payer"
        level = confidence(r["tests"], r["limited"])
        if level is None or abs(r["deviation"]) < MIN_DEVIATION:
            continue
        own = r["price"] / math.exp(offsets[r["hospital_id"]])
        residual = deviation(own, r["peer_median"])
        if abs(residual) < MIN_DEVIATION or residual * r["deviation"] < 0:
            r["scope"] = "hospital_wide"
            continue
        r["scope"], r["confidence"] = "drg_specific", level
        r["explanation"], r["check_first"] = explain(r, peer_sets[i], r["tests"]), check_first(r)
    return pd.DataFrame(rows)
