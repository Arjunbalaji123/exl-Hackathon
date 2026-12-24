"""Reduce normalized rows to one price per hospital + DRG + payer.

Writes data/market.csv.gz and data/quality.json, the only files the API needs.

Usage: python -m pricing.market
"""
import json

import pandas as pd

from pricing.build import OUT, load_drgs
from pricing.download import ROOT, SOURCES

MARKET, QUALITY = ROOT / "data" / "market.csv.gz", ROOT / "data" / "quality.json"
# Outside these multiples of Medicare a "price per stay" is almost certainly a unit error.
PLAUSIBLE = (0.2, 25)


def summarise(rows, medicare):
    """Collapse plans to one price per payer. `rows` holds one hospital's `ok` rows."""
    ratio = rows.dollars_per_case / rows.drg.map(medicare)
    good = rows[ratio.between(*PLAUSIBLE)].copy()
    # A published dollar rate beats an after-the-fact paid median for the same payer.
    good["published"] = good.basis != "allowed_median"
    keys = ["hospital_id", "drg", "payer_class", "payer_family"]
    good = good[good.published == good.groupby(keys).published.transform("max")]
    out = good.groupby(keys).agg(price=("dollars_per_case", "median"), plans=("dollars_per_case", "size"),
                                 basis=("basis", lambda b: b.mode().iloc[0])).reset_index()
    return out.rename(columns={"payer_family": "payer"}), len(rows) - int(ratio.between(*PLAUSIBLE).sum())


def main():
    weights = pd.Series({d: r["weight"] for d, r in load_drgs().items()})
    base = pd.read_csv(ROOT / "data" / "reference" / "hospitals.csv").set_index("hospital_id").base_standard
    quality, frames = json.loads((OUT / "quality.json").read_text()), []
    for h in SOURCES["hospitals"]:
        path = OUT / f"{h['id']}.csv.gz"
        if not path.exists():
            continue
        rows = pd.read_csv(path, dtype=str, usecols=["hospital_id", "drg", "payer_class", "payer_family", "status",
                                                      "basis", "dollars_per_case"], keep_default_na=False)
        rows = rows[(rows.status == "ok") & (rows.payer_class != "other")]
        rows["dollars_per_case"] = rows.dollars_per_case.astype(float)
        q = quality[h["id"]]
        if rows.empty:
            q["implausible"], q["prices"] = 0, 0
            continue
        market, q["implausible"] = summarise(rows, weights * base[h["id"]])
        q["prices"] = len(market)
        frames.append(market)
    market = pd.concat(frames)
    market["price"] = market.price.round(2)
    market.to_csv(MARKET, index=False)
    QUALITY.write_text(json.dumps(quality, indent=1, sort_keys=True))
    print(f"{len(market):,} prices, {market.hospital_id.nunique()} hospitals, {market.drg.nunique()} DRGs")
    print(market.groupby(["payer_class", "hospital_id"]).drg.nunique().unstack(0).fillna(0).astype(int).to_string())


if __name__ == "__main__":
    main()
