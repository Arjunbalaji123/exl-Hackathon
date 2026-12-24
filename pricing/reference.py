"""Build Medicare reference tables from the CMS FY2026 IPPS final rule files.

Writes data/reference/drg.csv (Table 5, with national Medicare stays from the BOR file) and data/reference/hospitals.csv (Impact
File plus each hospital's Medicare base rate).

Usage: python -m pricing.reference
"""
import csv
import io
import json
import subprocess
import zipfile
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw" / "cms"
OUT = ROOT / "data" / "reference"
URL = "https://www.cms.gov/files/zip/fy2026-ipps-fr-{}.zip"

# FY2026 Table 1A (wage index > 1, quality data submitted, meaningful EHR user) and Table 1D.
LABOR, NONLABOR, CAPITAL = 4456.72, 2295.89, 524.15


def workbook(name):
    path = RAW / f"fy2026-{name}.zip"
    if not path.exists():
        RAW.mkdir(parents=True, exist_ok=True)
        subprocess.run(["curl", "-sSfL", "-o", str(path), URL.format(name)], check=True)
    with zipfile.ZipFile(path) as z:
        member = next(n for n in z.namelist() if n.endswith(".xlsx"))
        return openpyxl.load_workbook(io.BytesIO(z.read(member)), read_only=True, data_only=True)


def base_rates(wage_index, gaf, op_ime, op_dsh, cap_ime, cap_dsh):
    """Return (standard, hospital-specific) dollars per 1.0 relative weight.

    Standard = wage-adjusted operating + capital. Hospital-specific also adds the
    teaching (IME) and disproportionate-share (DSH) percentages Medicare pays.
    """
    if wage_index <= 1:
        raise ValueError("Table 1A applies only when the wage index is above 1")
    operating, capital = LABOR * wage_index + NONLABOR, CAPITAL * gaf
    return (operating + capital,
            operating * (1 + op_ime + op_dsh) + capital * (1 + cap_ime + cap_dsh))


def write(name, rows):
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / name, "w", newline="") as f:
        w = csv.DictWriter(f, rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    print(f"{name}: {len(rows)} rows")


def national_stays():
    """Medicare stays per DRG nationwide: the before-outliers-removed file, current (v43) DRG grouping."""
    rows = workbook("aor-bor")["BORv43"].iter_rows(values_only=True)
    next(rows)
    return {str(r[0]).strip().zfill(3): int(r[1]) for r in rows if r[0]}


def main():
    drgs, stays = [], national_stays()
    for r in workbook("table-5").worksheets[0].iter_rows(values_only=True):
        code = str(r[0]).strip()
        if code.isdigit() and isinstance(r[7], (int, float)):
            drgs.append(dict(drg=code.zfill(3), mdc=r[3], type=r[4], title=" ".join(r[5].split()),
                             weight=r[7], gmlos=r[8], amlos=r[9],
                             us_stays=stays.get(code.zfill(3), 0)))
    write("drg.csv", drgs)

    rows = workbook("impact-file")["FY 2026 FR"].iter_rows(values_only=True)
    header = next(r for r in rows if r[0] == "Provider Number")
    col = {" ".join(str(h).split()): i for i, h in enumerate(header)}
    impact = {str(r[0]).zfill(6): r for r in rows if r[0]}
    hospitals = []
    for h in json.loads((Path(__file__).parent / "sources.json").read_text())["hospitals"]:
        r = impact[h["ccn"]]
        get = lambda name: float(r[col[name]] or 0)
        std, own = base_rates(get("FY 2026 Wage Index"), get("GAF"), get("TCHOP"),
                              get("DSHOPP"), get("TCHCP"), get("DSHCPP"))
        hospitals.append(dict(
            hospital_id=h["id"], ccn=h["ccn"], state=h["state"], name=h["name"],
            cms_name=r[col["Name"]], beds=int(get("Beds")), resident_ratio=round(get("Resident to Bed Ratio"), 4),
            wage_index=get("FY 2026 Wage Index"), ccr=round(get("Operating CCR") + get("Capital CCR"), 4),
            base_standard=round(std, 2), base_hospital=round(own, 2),
            medicare_stays=int(get("Bills"))))
    write("hospitals.csv", hospitals)


if __name__ == "__main__":
    main()
