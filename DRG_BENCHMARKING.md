# DRG-Level Benchmarking: What Was Built

This feature compares the price of the same inpatient treatment (DRG) across hospitals and insurance
payers, flags unusual prices, and explains each flag in plain English. It is part of MediVerify, at
`/benchmark`.

> A price difference is a lead for review. It does not prove overpayment or fraud.

## 1. Summary

| | |
|---|---|
| Hospital files read | 14 (Massachusetts and Connecticut) |
| Hospitals compared | 11. The other 3 files contain no DRG prices |
| Rows read | 9,932,935 |
| MS-DRG rows found | 194,147, of which 102,912 could be converted to a price per stay |
| Final prices analysed | 67,280 (one per hospital, DRG and payer) |
| DRGs covered | 770 |
| Commercial prices tested | 6,196 |
| Commercial prices flagged | 122 (2%): 6 high, 30 medium, 86 low confidence |

## 2. Required features

| Feature | How it was done |
|---|---|
| DRG grouping | Prices grouped by FY2026 MS-DRG code. Other systems, such as APR-DRG, are kept out |
| Hospital comparison | One price per hospital and DRG: the median across its payers |
| Payer comparison | Median, lowest and highest price for each payer |
| Median and mean pricing | Calculated for every DRG |
| Percentile analysis | P25, P75 and P90 |
| Peer benchmarking | Each hospital is compared with the other hospitals, never with itself |
| Price deviation | (Actual - Median) / Median x 100 |
| Outlier detection | Five methods combined into one confidence rating |
| Benchmark filtering | DRG, coverage type, payer, state, hospital size and teaching status |

| Dashboard requirement | Where it is |
|---|---|
| DRG selector | Search by code or condition name |
| Hospital and payer comparison charts | "Compare a DRG" tab |
| Price distribution histogram and box plot | "Compare a DRG" tab |
| Anomaly highlighting | Red bar with a flag icon, plus the "Unusual prices" tab |
| Benchmark statistics | Statistics row above the charts |
| Export comparison report | CSV download for one DRG, or for all flagged prices |

Three tabs go beyond the list: **Severity check** (a more severe DRG priced below a milder one),
**Detection test** (how many planted mistakes are caught) and **Data quality** (what each hospital file
contained and what was set aside).

## 3. How it works

```
Hospital price files -> Read -> Convert to price per stay -> One price per hospital, DRG and payer
                     -> Compare with other hospitals -> Flag and explain -> API -> Dashboard
```

### Data sources
- Price files that hospitals publish by law, found through each hospital's `cms-hpt.txt` index.
- CMS FY2026 tables: DRG weights, typical length of stay, base rates and hospital characteristics.
- Hospitals whose sites blocked automated access or disallowed it in `robots.txt` were left out.
- No patient data is used.

### Converting to price per stay

| Published as | Converted by |
|---|---|
| Case rate or dollar amount | Used as published |
| Daily rate | Multiplied by Medicare's typical length of stay for that DRG |
| Percent of charges | Multiplied by the hospital's listed charge for that DRG |
| Formula or percentage with no dollar value | Median amount actually paid, when published |

### Rows that could not be used

| Reason | Rows |
|---|---|
| Contract formula only, no amount published | 59,448 |
| Percentage of a charge that is not published | 22,127 |
| DRG code retired or not in FY2026 | 9,660 |

A further 926 converted prices were set aside as likely unit errors: under 0.2 or over 25 times
Medicare. Some payer types, such as veterans' and behavioral-health plans, are also left out.

## 4. Outlier detection

| Method | Rule | Role |
|---|---|---|
| IQR | Outside 1.5 x IQR | Can raise a flag |
| Z-score | Above 3 | Can raise a flag |
| MAD | Above 3.5 | Can raise a flag |
| Percentile | Outside the 5th to 95th | Supporting evidence only |
| Isolation Forest | Unusual combination of price, DRG and hospital | Supporting evidence only |

**Controls on false alarms**
- At least 5 other hospitals are needed before anything is flagged.
- The gap must be at least 25%.
- High confidence needs IQR, Z-score and MAD to agree, or MAD, one of the other two and Isolation Forest.
- A price based on one payer is capped at low confidence. Prices based on paid medians or on a
  percentage of charges are capped at medium.
- A hospital that is dearer or cheaper on most DRGs is reported once, as a hospital-wide pattern.

### How many mistakes does it catch?

There is no public list of hospital prices confirmed to be wrong, so real accuracy cannot be measured.
Instead, 300 mistakes of each kind were planted in copies of the real commercial prices.

| Planted mistake | Caught when every payer is affected | Caught when one payer is affected |
|---|---|---|
| Decimal point slipped, 10 times too high | 99% | 95% |
| 3 times too high | 83% | 59% |
| 2 times too high | 48% | 44% |
| 1.5 times too high | 20% | 18% |
| Half the right price | 40% | 44% |
| Daily rate entered as a full stay | 86% | 64% |
| Decimal point slipped, a tenth of the price | 100% | 96% |

- The one-payer column applies when the payer filter is set to that payer.
- "Caught" includes prices set aside for being far outside Medicare's range.
- Planting the mistakes caused under 0.2% of the other prices to be newly flagged.
- **This is not an accuracy score.** It does not show how many everyday flags are real errors.

### Which flags to review first
Flags can be ordered by estimated yearly gap: the price gap times the estimated number of Medicare stays.
Stays are the hospital's total Medicare stays spread across DRGs in the national proportions, both from CMS
FY2026 files. CMS's actual counts per hospital and DRG are on a site that blocks automated downloads.

The unusually high commercial prices come to about $28 million a year on this basis. That is a rough guide
for ordering reviews, **not a savings figure**. It uses Medicare stays, not privately insured ones, and can be far off for
specialised care such as transplants.

### Note on the example in the requirements
The example gives a median of $18,000 and says Hospital C ($32,000) is +77.8%. The median of all four
hospitals is actually $19,500. $18,000 is the median of the **other three**, which gives +77.8%. The
system uses that second method, so an extreme price cannot hide by shifting its own benchmark.

## 5. What the data shows

Commercial insurance. Hospital names are replaced by letters.

### DRG 470: major hip or knee replacement

| Median | Mean | P25 | P75 | P90 | Lowest | Highest |
|---|---|---|---|---|---|---|
| $29,816 | $29,423 | $27,479 | $32,737 | $36,414 | $17,084 | $46,235 |

| Hospital | Price | Median of others | Deviation |
|---|---|---|---|
| K | $46,235 | $29,248 | +58.1% |
| F | $33,959 | $29,248 | +16.1% |
| I | $32,737 | $29,248 | +11.9% |
| A | $30,765 | $29,248 | +5.2% |
| H | $29,816 | $29,723 | +0.3% |
| G | $28,681 | $30,290 | -5.3% |
| J | $27,479 | $30,290 | -9.3% |
| O | $18,049 | $30,290 | -40.4% |
| B | $17,084 | $30,290 | -43.6% |

No single price is flagged here. K, O and B differ by similar amounts on most of their other DRGs.

### The six high-confidence flags

| DRG | Hospital | Price | Median of others | Deviation |
|---|---|---|---|---|
| 007 Lung transplant | I | $655,205 | $162,850 | +302.3% |
| 228 Other cardiothoracic procedures with MCC | O | $34,494 | $84,905 | -59.4% |
| 557 Tendonitis, myositis and bursitis with MCC | L | $6,860 | $21,182 | -67.6% |
| 391 Digestive disorders with MCC | L | $6,860 | $17,272 | -60.3% |
| 445 Biliary tract disorders with CC | L | $6,860 | $17,176 | -60.1% |
| 389 Gastrointestinal obstruction with CC | L | $6,860 | $13,863 | -50.5% |

Hospital L lists the same $6,860 for four unrelated conditions. One possible cause is a daily rate
published as a full-stay price. This has not been confirmed.

### Other findings
- **Hospital-wide patterns:** L (+48%) and K (+41%) are typically above the others. B (-39%), O (-35%),
  A (-31%, on only 17 DRGs) and P (-30%) are typically below. Payer mix may explain part of this.
- **Severity inversions:** in 105 commercial cases, a more severe DRG is priced below a milder one at
  the same hospital with the same payer.
- **Missing prices:** three hospital files, with 2.4 million rows between them, list no DRG prices.

## 6. Where the code is

| Location | Purpose |
|---|---|
| `pricing/download.py`, `sources.json` | Hospital list and downloads |
| `pricing/ingest.py` | Reads CSV, JSON and ZIP files row by row, so large files fit in memory |
| `pricing/normalize.py` | Cleaning, payer names and price conversion |
| `pricing/reference.py` | Medicare weights and base rates |
| `pricing/build.py`, `market.py` | Produce the final dataset |
| `pricing/benchmark.py` | Statistics, outlier detection and explanations |
| `pricing/evaluate.py` | Planted-mistake test |
| `pricing/service.py`, `api/routers/benchmark.py` | API |
| `frontend/src/pages/DrgBenchmark.tsx` | Dashboard |
| `data/` | Final prices, quality report and reference tables |
| `tests/test_pricing.py` | Automated tests |

| API endpoint (under `/api/benchmark`) | Returns |
|---|---|
| `/options` | Filter choices |
| `/drg/{code}` | Statistics and comparisons for one DRG |
| `/anomalies` | Flagged prices with explanations |
| `/severity` | Severity inversions |
| `/evaluation` | Results of the planted-mistake test |
| `/quality` | What each file contained |
| `/export` | CSV report |

## 7. How to run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # first time only
.venv/bin/python -m pricing.serve            # terminal 1: API, no database needed
cd frontend && npm install && npm run dev    # terminal 2: dashboard
```

Open http://localhost:5173/benchmark. Steps for rebuilding the data are in `pricing/README.md`.

## 8. Testing

- All 51 tests in `test_pricing.py` pass. They cover file reading, conversion, statistics, detection, the API and
  hiding hospital names.
- The dashboard was checked in a browser in light, dark and mobile views.
- All 196 existing MediVerify tests pass. Four had been failing because of a shared test record, which
  has been fixed. The benchmark work did not cause them.

## 9. Limits

- Two states and 11 hospitals, so narrow filters can leave too few hospitals to test.
- Hospitals have different payers. Filter to one payer for the fairest comparison.
- Many commercial contracts are published only as formulas, so coverage is uneven.
- Paid medians often rest on ten or fewer stays.
- Too few hospitals publish Medicaid prices for anything to be flagged.
- Medicare Advantage flags need care: Medicare legitimately pays some hospitals more, such as teaching hospitals.
- The Medicare estimate leaves out outlier, transfer and quality adjustments.

## 10. Possible next steps

1. Add the 4 hospitals already registered but not downloaded.
2. Investigate Hospital L's repeated $6,860 rate.
3. Link prices to payer coverage policies (Problem Statement 1), planned in `POLICY_BENCHMARKING_PLAN.md`.
