# Policy Benchmarking: Plan (Problem Statement 1)

Status: **proposal, nothing built yet.**

## Goal
Compare what insurers' published policies say about the same treatment, use Medicare as the baseline, and link
every fact to its source. Then connect it to the DRG price benchmark, so one page answers two questions:
**who covers this treatment and on what terms, and what do they pay for it?**

## Sources (access checked 24 December 2026)

| Source | Format | Automated access | Use |
|---|---|---|---|
| UnitedHealthcare | PDF | Test policy opened; `robots.txt` allows it | Yes |
| Aetna Clinical Policy Bulletins | HTML | Test policy opened; `robots.txt` allows it | Yes |
| Cigna | PDF | Test policy opened; `robots.txt` allows it | Yes |
| Medicare NCDs and LCDs | Bulk download from CMS | Both downloads opened | Yes, the baseline |
| Humana | Search page | Page opened; individual policies not tested | Backup |
| Anthem | HTML and PDF | `robots.txt` blocks PDFs and its medical policy section | No |

Each site's terms of use still need to be read before collecting documents.

## Topics (12)

| Linked to DRG prices | Policy comparison only |
|---|---|
| Bariatric surgery (DRG 619-621) | Sleep studies |
| Hip and knee replacement (469, 470) | Genetic testing for BRCA |
| Spinal fusion (several DRGs) | Modifier 25 |
| Heart valve replacement by catheter (266, 267) | Hyperbaric oxygen therapy |
| Spinal cord stimulators | Continuous glucose monitors |
| | Acupuncture |
| | Cosmetic or functional eyelid surgery |

Not every payer will have a policy on every topic. "No policy found" is shown as a result, never guessed.

## How it will work

1. **Collect** each document slowly and politely, saving its address, date and a fingerprint of its content.
2. **Extract text**, keeping the page number (PDF) or section heading (HTML).
3. **Extract facts:** coverage decision, criteria, codes, prior authorization, limits, effective date.
   - Fixed rules find codes, dates and limits.
   - A language model reads the criteria and must return the exact supporting quote.
4. **Check every quote** against the source text. A fact whose quote is not found is rejected.
5. **Normalise** into one table per topic and compare each payer with Medicare.
6. **Track versions:** when a document's fingerprint changes, keep both versions and show what changed.
7. **Measure** precision and recall against the hand-labelled set.
8. **Show** a comparison grid, the differences, confidence, source links and a review list.

## Rules to follow
- Show CPT code numbers only, never the AMA's descriptions.
- Do not reproduce InterQual or MCG criteria. Say only that a policy refers to them.
- Do not use pages that need a login.
- Show short quotes with a link, not whole documents.

## Build order

| Step | Result you can see |
|---|---|
| 1 | One topic (bariatric surgery) working end to end for 3 payers and Medicare |
| 2 | Hand-labelled set and the first accuracy figures |
| 3 | All 12 topics |
| 4 | Dashboard and the link to DRG prices |
| 5 | Version tracking and final checks |

Accuracy is measured early (step 2) because extraction accuracy is 25% of the score.

## What is needed from you
1. **Language model access.** Using one needs an API key and a spending cap. Without it, rules alone can handle
   codes, dates and limits, but will do poorly on written criteria.
2. **Hand labelling.** Someone on your team must label 10 to 15 policies. If the tool checked its own work, the
   accuracy figures would mean nothing. A form with the source text beside it can be provided.
3. **Agreement on the payers and topics above.**

## Main risks

| Risk | Response |
|---|---|
| The model invents a fact | Quotes are checked against the source; failures are rejected |
| Payers describe treatments differently | Match on codes first, then on names |
| Policies are long and detailed | Start with one topic and measure before adding more |
| A site changes or blocks access | Keep the saved copy and its date; never work around a block |
