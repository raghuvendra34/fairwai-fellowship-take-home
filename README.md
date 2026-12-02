# FairwAI Fellowship Take-Home

Completed take-home exercises for the FairwAI Fellowship: a leads-cleaning and enrichment pipeline, and a marketplace bidding model.

**Stack:** Python 3 · **Status:** Completed · **License:** All rights reserved

## Overview & Key Features

This repository contains completed deliverables for two Python exercises by Raghuvendra Kumar.

- **Exercise 1 — Automation and data:** cleans and de-duplicates pet-transport leads, enriches valid leads through a local service client with disk caching, writes an audit file for removed and merged rows, and reports expected revenue.
- **Exercise 2 — Marketplace bidding:** estimates job cost from won jobs, estimates competitor prices with a censored log-normal model, chooses bids by expected profit, avoids duplicate-trip double bidding, prices capacity overflow, and backtests against a naive baseline.

Verified headline results:

| Exercise | Result |
| --- | --- |
| Exercise 1 | `UNIQUE_VALID_LEADS: 248` |
| Exercise 1 | `EXPECTED_REVENUE_USD: 97002.42` |
| Exercise 2 | `EXPECTED_PROFIT_USD: 823` |

## Project Structure

```text
.
├── README.md
├── README_SUBMISSION.md
├── E7DA4F7/
│   ├── pipeline.py          # Exercise 1 cleaning, de-duplication, enrichment client
│   ├── test_pipeline.py     # Exercise 1 unit tests, including mocked enrichment client
│   ├── leads_clean.csv      # Cleaned, de-duplicated, enriched leads
│   ├── removed.csv          # Removed and merged row audit
│   ├── api_log.jsonl        # Enrichment service log
│   ├── enrich_cache.json    # Cached enrichment results; reruns spend no credits
│   └── NOTES.md             # Exercise 1 decisions, uncertainty, verification
└── M7DA4F7/
    ├── bidding.py           # Exercise 2 cost and competitor models, bid selection
    ├── bids.csv             # Bid for every open listing; blank means skip
    ├── model_diagnostics.json
    └── NOTES.md             # Exercise 2 method, backtest, uncertainty
```

Original exercise input files are not included in this repository.

## Installation & Setup

Prerequisites:

- Python 3
- No third-party Python packages are required for the submitted code.

Clone the repository:

```bash
git clone https://github.com/raghuvendra34/fairwai-fellowship-take-home.git
cd fairwai-fellowship-take-home
```

Configuration:

- Exercise 1 constants are in the `CONFIG` block at the top of `E7DA4F7/pipeline.py`, including cutoff date, rate per mile, kilometre-to-miles factor, API base URL, batch size, throttle interval, and retry limit.
- No `.env` file is required.
- Exercise 1 live enrichment requires the original local enrichment service and input file, which are not included here.

## Usage

Run Exercise 1 tests:

```bash
cd E7DA4F7
python3 -m unittest -v test_pipeline.py
```

Run Exercise 1 in mock mode, with the original input file present:

```bash
cd E7DA4F7
python3 pipeline.py --mock --output-dir preview_mock
```

Run Exercise 1 live enrichment only when the local service is running and credits are intentionally being spent:

```bash
cd E7DA4F7
python3 pipeline.py --live
```

Run Exercise 2, with the original history and open-listings inputs present:

```bash
cd M7DA4F7
python3 bidding.py
```

## Testing & Contributing

Run the Exercise 1 test suite:

```bash
cd E7DA4F7
python3 -m unittest -v test_pipeline.py
```

Exercise 2 verification is summarised in `M7DA4F7/NOTES.md` and `M7DA4F7/model_diagnostics.json`, including bid-id matching, duplicate-pair checks, no-bid-below-estimated-cost checks, and a time-based backtest.

This is a take-home submission repository, so external contributions are not being accepted.

## License & Contact

License: All rights reserved. This repository is shared for FairwAI Fellowship take-home review.

Maintainer: Raghuvendra Kumar

- Email: raghuvendrakumar34@gmail.com
- GitHub: https://github.com/raghuvendra34
- LinkedIn: https://www.linkedin.com/in/raghuvendra-kumar-76919128a/