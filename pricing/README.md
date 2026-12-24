# DRG price benchmark

Compares what hospitals charge insurers for the same inpatient stay (MS-DRG), using public
hospital price files, and explains which prices look unusual. A flag is a lead for review. It
does not prove overpayment or fraud.

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pricing.serve        # API on http://127.0.0.1:8000, no database needed
cd frontend && npm install && npm run dev   # then open http://localhost:5173/benchmark
```

The processed dataset is in the repo, so nothing has to be downloaded first. The same endpoints
are also part of the main MediVerify API (`main.py`).

## Rebuild the data

```bash
python -m pricing.download          # smaller files; --all for every hospital (~2.6 GB)
python -m pricing.reference         # Medicare weights, lengths of stay, base rates
python -m pricing.build             # parse and convert (streams, so large files are fine)
python -m pricing.market            # one price per hospital, DRG and payer
python -m pricing.evaluate          # planted-mistake test (about a minute)
```

| File | Contents |
|---|---|
| `pricing/sources.json` | Every hospital, its file URL, and hospitals left out with the reason |
| `data/market.csv.gz` | The analysed prices |
| `data/quality.json` | Rows read, used and set aside for each hospital |
| `data/reference/` | CMS FY2026 Table 5 and Impact File extracts |

## How a rate becomes dollars per stay

| Published as | Converted by |
|---|---|
| Case rate or dollar amount | Used as published |
| Daily rate | x Medicare geometric mean length of stay |
| Percent of charges | x the hospital's listed charge for that DRG, when published |
| Formula or percent with no dollar value | The median amount actually paid, when published |

Set aside and counted, never silently dropped: placeholders ($0, $1, 9,999,999), retired DRG
codes, outpatient and professional rows, APR-DRG rows, percentages of an unpublished charge, and
prices under 0.2x or over 25x Medicare (almost certainly unit errors).

**Medicare estimate** = DRG weight x (operating rate, wage-adjusted, + capital rate), plus the
hospital's teaching and low-income add-ons. It excludes outlier, transfer and quality adjustments.

## How a price gets flagged

1. One price per hospital and DRG: the median across its payers, within one coverage type.
2. It is compared with the **other** hospitals only, and only if there are at least 5.
3. Tests run on log prices: IQR fences, Z-score (over 3), MAD (over 3.5), percentile (outside
   5th to 95th), and Isolation Forest.
4. A flag needs IQR, Z-score or MAD to fire **and** a gap of at least 25%. Percentile and
   Isolation Forest are supporting evidence and never flag alone.
5. High confidence means IQR, Z-score and MAD agree, or MAD plus one of them plus Isolation Forest.
6. A price from one payer is capped at low; a median of paid stays, or a
   percentage of listed charges, is capped at medium.
7. A hospital that is dearer or cheaper on everything is reported once, as a hospital-wide pattern.

## Known limits

- Massachusetts and Connecticut only, and few hospitals per DRG. Peer filters can leave too few to test.
- Payer mix differs by hospital. Filter to one payer for the fairest comparison.
- Some hospitals publish most commercial contracts as formulas, so coverage is uneven.
- Paid medians often rest on ten or fewer stays.
- Hospital names are replaced by labels in the API, but size, state and teaching status are shown,
  and `sources.json` lists the hospitals. The labels are for presentation, not secrecy.
