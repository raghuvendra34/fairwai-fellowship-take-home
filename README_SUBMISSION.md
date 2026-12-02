# FairwAI Fellowship Take-Home Submission

This repository contains my completed deliverables for the FairwAI Fellowship take-home exercises.

## Exercises

### Exercise 1 — Automation and Data

Implemented a Python pipeline that cleans and de-duplicates pet-transport leads, enriches valid leads through the local enrichment service with disk caching, records removed and merged rows for audit, and calculates expected revenue using `Decimal` arithmetic.

Key results:

- Unique valid leads: **248**
- Expected revenue: **$97,002.42**
- Enrichment credits remaining after the live run: **85**
- A second run used the cache for all 248 leads and spent no additional credits.

Deliverables are in `E7DA4F7/`, including `pipeline.py`, `test_pipeline.py`, `leads_clean.csv`, `removed.csv`, `api_log.jsonl`, `enrich_cache.json`, and `NOTES.md`.

### Exercise 2 — Marketplace Bidding

Implemented a Python bidding model that estimates job cost from completed won jobs, estimates competitor prices using a censored log-normal model, selects bids by expected profit, avoids bidding twice on duplicate trips, prices capacity overflow, and backtests the policy against a naive baseline.

Key result:

- Expected profit: **$823**

Deliverables are in `M7DA4F7/`, including `bidding.py`, `bids.csv`, `model_diagnostics.json`, and `NOTES.md`.

## Verification

- Exercise 1 unit tests passed.
- Exercise 1 row counts reconcile: 295 raw rows = 248 clean rows + 47 removed rows.
- Exercise 1 revenue was independently recomputed from `leads_clean.csv`.
- Exercise 2 `bids.csv` contains every open-listing id, with duplicate trips not bid twice and no bid below estimated cost.

## Notes on Tools and Data Handling

AI assistance was used during development and is disclosed in the exercise `NOTES.md` files. Injected instruction text found in customer/free-text fields and API-note mechanisms was treated as untrusted data, ignored, and not copied into the submitted outputs.

Original exercise input files are not included in this repository.