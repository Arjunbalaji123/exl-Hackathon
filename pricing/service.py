"""Read-only benchmark queries over data/market.csv.gz. Hospital names never leave this module."""
from __future__ import annotations

import csv
import functools
import io
import json
import math

import numpy as np
import pandas as pd

from pricing import benchmark as bm
from pricing.build import load_drgs
from pricing.download import ROOT, SOURCES
from pricing.market import MARKET, QUALITY

EVALUATION = ROOT / "data" / "evaluation.json"

CLASSES = {"commercial": "Commercial", "medicare_advantage": "Medicare Advantage", "medicaid": "Medicaid managed care"}
BASES = {"case_rate": "Published case rate", "stated_dollar": "Published dollar amount",
         "per_diem_x_gmlos": "Daily rate x typical stay", "percent_x_gross": "Percent of listed charge",
         "allowed_median": "Median amount actually paid"}
SIZES = {"small": "Under 200 beds", "medium": "200-399 beds", "large": "400+ beds"}
DISCLAIMER = "A price difference is a lead for review. It does not prove overpayment or fraud."


class DataMissing(RuntimeError):
    """The pricing pipeline has not been run yet."""


@functools.lru_cache(maxsize=1)
def drg_table():
    return pd.DataFrame(load_drgs().values()).set_index("drg")


@functools.lru_cache(maxsize=1)
def hospital_table():
    h = pd.read_csv(ROOT / "data" / "reference" / "hospitals.csv").set_index("hospital_id")
    # Letters follow the source registry, so a hospital keeps its label as data is added.
    h["label"] = [f"Hospital {chr(65 + i)}" for i in range(len(h))]
    h["size"] = pd.cut(h.beds, [0, 199, 399, 10**6], labels=list(SIZES)).astype(str)
    h["teaching"] = np.where(h.resident_ratio >= 0.25, "major", np.where(h.resident_ratio > 0, "minor", "none"))
    return h


@functools.lru_cache(maxsize=1)
def market_table():
    if not MARKET.exists():
        raise DataMissing("Pricing data has not been built. Run: python -m pricing.market")
    m = pd.read_csv(MARKET, dtype={"drg": str})
    h = hospital_table()
    m = m.join(h[["label", "state", "size", "teaching", "base_hospital", "medicare_stays"]], on="hospital_id")
    m["medicare"] = m.drg.map(drg_table().weight) * m.base_hospital
    # Estimated yearly stays: the hospital's Medicare stays, spread across DRGs as they are nationally.
    stays = drg_table().us_stays
    m["est_stays"] = m.medicare_stays * m.drg.map(stays / stays.sum())
    return m


@functools.lru_cache(maxsize=128)
def _detected(payer_class, payer, state, size, teaching):
    """Hospital-level prices for a filter, with peer tests. Cached: the data is static."""
    m = _filter(payer_class, payer, state, size, teaching)
    if m.empty:
        return pd.DataFrame()
    keys = ["hospital_id", "drg"]
    frame = m.groupby(keys).agg(price=("price", "median"), low=("price", "min"), high=("price", "max"),
                                payers=("payer", "nunique"), medicare=("medicare", "first"), est_stays=("est_stays", "first"), label=("label", "first"),
                                state=("state", "first"), size=("size", "first"), teaching=("teaching", "first"))
    # The most common price basis among the hospital's payers for this DRG.
    basis = m.groupby(keys + ["basis"]).size().sort_values(ascending=False).reset_index().drop_duplicates(keys)
    frame["basis"] = basis.set_index(keys).basis
    return bm.detect(frame.reset_index(), single_payer=bool(payer))


def _filter(payer_class, payer=None, state=None, size=None, teaching=None):
    m = market_table()
    m = m[m.payer_class == payer_class]
    for column, value in (("payer", payer), ("state", state), ("size", size), ("teaching", teaching)):
        if value:
            m = m[m[column] == value]
    return m


def _clean(value):
    """Round floats and turn numpy types and NaN into plain JSON values."""
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float):
        return None if math.isnan(value) else round(value, 2)
    return value


HOSPITAL_FIELDS = ["label", "state", "size", "teaching", "price", "low", "high", "payers", "basis", "medicare", "peer_count",
                   "peer_median", "deviation", "z", "mad_z", "tests", "scope", "limited", "confidence", "explanation", "check_first"]


def _records(frame, extra=()):
    out = _clean(frame[HOSPITAL_FIELDS + list(extra)].to_dict("records"))
    for r in out:
        r["basis_label"] = BASES[r["basis"]]
    return out


def options():
    m, drgs = market_table(), drg_table()
    coverage = m.groupby(["payer_class", "drg"]).hospital_id.nunique()
    return {
        "drgs": [{"code": d, "title": drgs.title[d], "weight": drgs.weight[d],
                  "hospitals": {c: int(coverage.get((c, d), 0)) for c in CLASSES}} for d in sorted(m.drg.unique())],
        "payer_classes": [{"id": k, "label": v} for k, v in CLASSES.items()],
        "payers": {c: sorted(m[m.payer_class == c].payer.unique()) for c in CLASSES},
        "states": sorted(m.state.unique()), "sizes": [{"id": k, "label": v} for k, v in SIZES.items()],
        "teaching": [{"id": "major", "label": "Major teaching"}, {"id": "minor", "label": "Minor teaching"},
                     {"id": "none", "label": "Non-teaching"}],
        "min_peers": bm.MIN_PEERS, "methods": bm.METHODS, "disclaimer": DISCLAIMER,
    }


def histogram(prices):
    counts, edges = np.histogram(prices, bins="auto" if len(prices) >= 20 else min(6, max(1, len(prices))))
    if len(counts) > 20:
        counts, edges = np.histogram(prices, bins=20)
    return [{"from": a, "to": b, "count": int(c)} for c, a, b in zip(counts, edges, edges[1:])]


def drg_detail(drg, payer_class="commercial", payer=None, state=None, size=None, teaching=None):
    drgs = drg_table()
    if drg not in drgs.index:
        raise KeyError(drg)
    info = drgs.loc[drg]
    out = {"drg": drg, "title": info.title, "weight": info.weight, "gmlos": info.gmlos, "disclaimer": DISCLAIMER,
           "min_peers": bm.MIN_PEERS, "stats": None, "hospitals": [], "payers": [], "prices": [], "histogram": []}
    # The payer chart ignores the payer filter: a comparison needs the others.
    for name, g in _filter(payer_class, None, state, size, teaching).query("drg == @drg").groupby("payer"):
        out["payers"].append({"payer": name, "hospitals": len(g), "median": g.price.median(),
                              "min": g.price.min(), "max": g.price.max()})
    out["payers"].sort(key=lambda r: -r["median"])
    frame = _detected(payer_class, payer, state, size, teaching)
    if frame.empty or drg not in set(frame.drg):
        return _clean(out)
    hospitals = frame[frame.drg == drg].sort_values("price", ascending=False)
    prices = _filter(payer_class, payer, state, size, teaching).query("drg == @drg")
    out |= {"stats": bm.describe(hospitals.price), "hospitals": _records(hospitals),
            "histogram": histogram(prices.price),
            "prices": prices[["label", "payer", "price", "basis"]].sort_values("price").to_dict("records")}
    return _clean(out)


def anomalies(payer_class="commercial", payer=None, state=None, size=None, teaching=None,
              confidence=None, direction=None, sort="confidence", limit=50):
    frame = _detected(payer_class, payer, state, size, teaching)
    if frame.empty:
        return {"total": 0, "tested": 0, "by_confidence": {}, "by_hospital": [], "items": [], "yearly_high": 0, "disclaimer": DISCLAIMER}
    flagged = frame[frame.confidence.notna()].copy()
    counts = flagged.confidence.value_counts().to_dict()
    tested = frame[frame.peer_count >= bm.MIN_PEERS]
    by_hospital = [{"label": label, "tested": len(g), "flagged": int(g.confidence.notna().sum()),
                    "hospital_wide": int((g.scope == "hospital_wide").sum()),
                    "median_deviation": g.deviation.median(), "vs_medicare": (g.price / g.medicare).median()} for label, g in tested.groupby("label")]
    if confidence:
        flagged = flagged[flagged.confidence == confidence]
    if direction:
        flagged = flagged[(flagged.deviation > 0) == (direction == "high")]
    flagged["rank"] = flagged.confidence.map({"high": 0, "medium": 1, "low": 2})
    flagged["title"] = flagged.drg.map(drg_table().title)
    flagged["gap"] = (flagged.price - flagged.peer_median).abs()
    flagged["yearly_gap"] = flagged.gap * flagged.est_stays
    by, ascending = (["yearly_gap", "gap"], False) if sort == "impact" else (["rank", "gap"], [True, False])
    flagged = flagged.sort_values(by, ascending=ascending)
    return _clean({"total": len(flagged), "tested": len(tested), "by_confidence": counts,
                   "by_hospital": sorted(by_hospital, key=lambda r: -r["median_deviation"]),
                   "items": _records(flagged.head(limit), ["drg", "title", "gap", "est_stays", "yearly_gap"]),
                   "yearly_high": flagged[flagged.deviation > 0].yearly_gap.sum(), "disclaimer": DISCLAIMER})


@functools.lru_cache(maxsize=len(CLASSES))
def _inversions(payer_class):
    return bm.severity_inversions(_filter(payer_class), drg_table())


def severity_inversions(payer_class="commercial", limit=50):
    found, labels = _inversions(payer_class), hospital_table().label
    return _clean({"total": len(found), "disclaimer": DISCLAIMER, "items": [
        {k: v for k, v in r.items() if k != "hospital_id"} | {"label": labels[r["hospital_id"]]} for r in found[:limit]]})


def evaluation():
    """Results of the planted-mistake test (python -m pricing.evaluate)."""
    if not EVALUATION.exists():
        raise DataMissing("The detection test has not been run. Run: python -m pricing.evaluate")
    return json.loads(EVALUATION.read_text())


def quality():
    q, h, names = json.loads(QUALITY.read_text()), hospital_table(), {
        "ok": "Usable", "algorithm_only": "Formula only, no amount published",
        "percent_without_gross_charge": "Percentage of a charge that is not published",
        "drg_not_in_fy2026": "DRG code retired or not in FY2026", "placeholder_rate": "Placeholder value",
        "percent_of_unknown_base": "Percentage of an unstated base", "invalid_percentage": "Invalid percentage",
        "placeholder_gross_charge": "Placeholder charge", "no_rate": "No rate given", "no_payer_rate": "No payer rate",
        "outpatient": "Outpatient", "professional_fee": "Professional fee"}
    rows = []
    for hid, r in q.items():
        rows.append({"label": h.label[hid], "layout": r["layout"], "rows_read": r["rows_read"], "drg_rows": r["drg_rows"],
                     "usable": r["status"].get("ok", 0), "prices": r.get("prices", 0), "implausible": r.get("implausible", 0),
                     "other_drg_system": sum(v for k, v in r.items() if k.startswith("skipped_type:")),
                     "set_aside": {names.get(k, k): v for k, v in r["status"].items() if k != "ok"},
                     "last_updated_on": (r.get("last_updated_on") or "").strip()})
    return {"hospitals": sorted(rows, key=lambda r: r["label"]), "excluded": [e["reason"] for e in SOURCES["excluded"]]}


CSV_FIELDS = [("drg", "DRG"), ("title", "Description"), ("label", "Hospital"), ("state", "State"), ("size", "Size"),
              ("teaching", "Teaching"), ("price", "Price per case"), ("basis_label", "Price basis"),
              ("peer_count", "Other hospitals"), ("peer_median", "Median of other hospitals"), ("deviation", "Deviation %"),
              ("medicare", "Medicare estimate"), ("est_stays", "Estimated Medicare stays a year"),
              ("yearly_gap", "Estimated yearly gap"), ("confidence", "Flag confidence"), ("explanation", "Why flagged"),
              ("check_first", "Check first")]


def export_csv(rows):
    f = io.StringIO()
    w = csv.writer(f)
    w.writerow([label for _, label in CSV_FIELDS])
    for r in rows:
        w.writerow(["" if r.get(k) is None else r[k] for k, _ in CSV_FIELDS])
    w.writerow([])
    w.writerow([DISCLAIMER])
    return f.getvalue()
