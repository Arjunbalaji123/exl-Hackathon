"""How many planted pricing mistakes does the benchmark catch?

There is no public list of hospital prices confirmed to be wrong, so real-world accuracy cannot be
measured. Instead, known mistakes are planted in copies of the real data and the share caught is counted.
This measures detection of these mistakes only. It says nothing about how many ordinary flags are true errors.

Two situations are tested:
  whole hospital  every payer's price for one DRG at one hospital is wrong (checked in the "all payers" view)
  one payer       a single payer's price is wrong (checked in that payer's own view)

Writes data/evaluation.json. Usage: python -m pricing.evaluate
"""
import json
import math
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from pricing import benchmark as bm
from pricing import service
from pricing.download import ROOT
from pricing.market import PLAUSIBLE

OUT = ROOT / "data" / "evaluation.json"
MISTAKES = [  # id, label, multiplier (None = divide by the typical length of stay)
    ("x10", "Decimal point slipped: 10 times too high", 10), ("x3", "3 times too high", 3), ("x2", "2 times too high", 2),
    ("x1_5", "1.5 times too high", 1.5), ("half", "Half the right price", .5), ("daily", "Daily rate entered as a full stay", None),
    ("tenth", "Decimal point slipped: a tenth of the price", .1)]
ROUNDS, PER_ROUND, SEED = 6, 50, 2026


def wilson(hits, n):
    """95% confidence interval for a proportion, in percent."""
    if not n:
        return [0.0, 0.0]
    z, p = 1.96, hits / n
    mid, half, scale = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)), 1 + z * z / n
    return [round(100 * max(0, (mid - half) / scale), 1), round(100 * min(1, (mid + half) / scale), 1)]


def factors(frame, multiplier):
    if multiplier is not None:
        return np.full(len(frame), float(multiplier))
    return 1 / frame.drg.map(service.drg_table().gmlos).to_numpy()


def run(job):
    """Plant one kind of mistake, at most once per DRG, and see what the detector says."""
    view, kind, multiplier, round_no = job
    rng = np.random.default_rng([SEED, round_no, [m[0] for m in MISTAKES].index(kind), view == "one payer"])
    payer = None
    if view == "one payer":
        market = service._filter("commercial")
        counts = market.groupby(["payer", "drg"]).hospital_id.nunique()
        usable = (counts > bm.MIN_PEERS).groupby("payer").sum()
        payer = sorted(usable[usable >= PER_ROUND].index)
        payer = payer[round_no % len(payer)]
    before = service._detected("commercial", payer, None, None, None)
    clean = before[(before.peer_count >= bm.MIN_PEERS) & before.confidence.isna()]
    if multiplier is None:  # a daily rate is only a different number when the usual stay is at least 2 days
        clean = clean[clean.drg.map(service.drg_table().gmlos) >= 2]
    picked = clean.sample(frac=1, random_state=int(rng.integers(2**31))).drop_duplicates("drg").head(PER_ROUND)
    frame = before[["hospital_id", "drg", "price", "basis", "payers", "medicare"]].copy()
    frame.loc[picked.index, "price"] = picked.price * factors(picked, multiplier)
    planted = frame.loc[picked.index]
    # The pipeline sets aside prices far outside Medicare's range before the detector sees them.
    set_aside = ~(planted.price / planted.medicare).between(*PLAUSIBLE)
    kept = frame.drop(index=planted.index[set_aside])
    after = bm.detect(kept, single_payer=bool(payer))
    after.index = kept.index
    found = after.loc[planted.index[~set_aside], "confidence"]
    others = after.drop(index=planted.index[~set_aside])
    new_alarms = int((others.confidence.notna() & before.confidence.loc[others.index].isna()).sum())
    return {"view": view, "kind": kind, "planted": len(planted), "set_aside": int(set_aside.sum()), "flagged": int(found.notna().sum()),
            "strong": int(found.isin(["high", "medium"]).sum()), "others": len(others), "new_alarms": new_alarms}


def main():
    jobs = [(v, k, m, r) for v in ("whole hospital", "one payer") for k, _, m in MISTAKES for r in range(ROUNDS)]
    with ProcessPoolExecutor(6) as pool:
        results = list(pool.map(run, jobs))
    out = {"rounds": ROUNDS, "seed": SEED, "views": []}
    for view in ("whole hospital", "one payer"):
        rows = []
        for kind, label, _ in MISTAKES:
            r = [x for x in results if x["view"] == view and x["kind"] == kind]
            n = sum(x["planted"] for x in r)
            caught = sum(x["set_aside"] + x["flagged"] for x in r)
            rows.append({"mistake": label, "planted": n, "caught": caught, "caught_pct": round(100 * caught / n, 1), "range": wilson(caught, n),
                         "set_aside": sum(x["set_aside"] for x in r), "strong": sum(x["strong"] for x in r)})
        r = [x for x in results if x["view"] == view]
        out["views"].append({"view": view, "rows": rows, "new_alarms_pct": round(100 * sum(x["new_alarms"] for x in r) / sum(x["others"] for x in r), 2)})
    OUT.write_text(json.dumps(out, indent=1))
    for v in out["views"]:
        print(f"\n{v['view']}: other prices newly flagged {v['new_alarms_pct']}%")
        for r in v["rows"]:
            print(f"  {r['mistake']:46} {r['caught']:>3}/{r['planted']} = {r['caught_pct']}%  (95% range {r['range'][0]}-{r['range'][1]}; set aside {r['set_aside']}, medium/high {r['strong']})")


if __name__ == "__main__":
    main()
