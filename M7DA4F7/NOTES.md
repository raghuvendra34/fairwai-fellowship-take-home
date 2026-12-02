EXPECTED_PROFIT_USD: 823

## Approach

I estimated our cost with an ordinary least squares regression of `our_cost` on miles, pets and urgent, fitted only on the 87 won jobs where cost is recorded. Coefficients were intercept 35.0000, miles 0.550000, pets 45.0000, urgent 60.0000. In-sample RMSE was $0.00, MAE $0.00, and R-squared 1.000. This sample is selection-biased: costs are observed only for jobs we won and completed, which are likely to be jobs where our historical bid was low enough to win. The model may therefore understate cost on harder or more expensive jobs, especially outside the won-job range.

For competition, I used a censored log-normal regression for the lowest competing price. The mean of log competitor price depends on log miles, pets minus one, and urgent. Lost and no-bid rows (613 rows) were treated as exact observations of `winning_price`; won rows (87 rows) were treated as right-censored at `our_bid`, because the data only say the competitor price was higher than our bid. The fitted sigma was 0.1475 and the maximised log-likelihood was 247.724. This respects censoring, but still assumes log-normal competitor prices, independent listings, and no unobserved lane/customer effects beyond the included features.

For each open listing I chose the bid maximising P(win) x (bid - estimated cost), with P(win) from the censored competitor model and with bids constrained to be at least estimated cost. Duplicate trips were detected by identical customer, origin, destination, miles, pets, urgent and pickup_day. The duplicate pairs found were 1002/2003; 1055/2004; 1058/2002; 1026/2001; 1040/2005. I kept only the lowest-id posting from each duplicate group as a candidate, so the duplicate-win penalty is avoided by construction. I then greedily selected 12 bids, capped at 12, adding a listing only if it increased expected profit after pricing capacity overflow. Capacity is 10; if more than 10 selected jobs are won, the latest-pickup extra jobs earn nothing and cost $300 each. The analytic expected overflow loss in the selected set was $0.69. Skipping was allowed and blank bids in `bids.csv` mean skip.

Selected bids were:
- id 1045: pickup_day 2, estimated cost $648.15, bid $768.67, P(win) 0.414, expected profit before capacity $49.92
- id 1012: pickup_day 6, estimated cost $712.50, bid $839.65, P(win) 0.395, expected profit before capacity $50.27
- id 1004: pickup_day 7, estimated cost $750.35, bid $885.42, P(win) 0.399, expected profit before capacity $53.94
- id 1022: pickup_day 11, estimated cost $554.05, bid $684.96, P(win) 0.516, expected profit before capacity $67.60
- id 1035: pickup_day 12, estimated cost $651.95, bid $813.07, P(win) 0.534, expected profit before capacity $86.03
- id 1059: pickup_day 12, estimated cost $894.05, bid $1,104.46, P(win) 0.515, expected profit before capacity $108.33
- id 1002: pickup_day 15, estimated cost $1,087.95, bid $1,273.32, P(win) 0.374, expected profit before capacity $69.30
- id 1006: pickup_day 18, estimated cost $637.65, bid $794.61, P(win) 0.532, expected profit before capacity $83.57
- id 1019: pickup_day 18, estimated cost $667.45, bid $835.04, P(win) 0.540, expected profit before capacity $90.50
- id 1040: pickup_day 18, estimated cost $471.10, bid $588.10, P(win) 0.536, expected profit before capacity $62.69
- id 1046: pickup_day 19, estimated cost $735.60, bid $864.97, P(win) 0.389, expected profit before capacity $50.27
- id 1037: pickup_day 20, estimated cost $415.00, bid $514.02, P(win) 0.520, expected profit before capacity $51.52

The headline expected profit is the analytic model estimate, $823.25, rounded to the nearest dollar in the first line. A Monte Carlo check with 20000 simulations, Bernoulli wins using the model win probabilities, Normal cost noise using the cost residual standard deviation $0.00, and the same capacity rule gave mean $823.43, standard deviation $253.41, 5th percentile $409.02, median $822.21, 95th percentile $1,240.75, and probability of a loss 0.000. This uncertainty range is model-based only; it does not include model misspecification, competitor behaviour changes, cost selection bias, or correlation between listings.

## Backtest

I used a time-based split: train on the first 489 history rows up to 2026-08-30, test on the remaining 211 rows from 2026-08-30 to 2026-10-18. Because won test rows have censored competitor prices, the simulated backtest used only the 183 lost/no-bid test rows with exact `winning_price`; 28 censored won test rows were excluded. Profit in the backtest used estimated cost, not observed cost, because observed cost is unavailable for lost/no-bid rows. The model policy won 58 of those exact test rows with simulated profit $6,679.57. The naive baseline, bid = 1.20 x estimated cost, won 52 with simulated profit $6,150.19. This backtest does not apply the open-listing capacity or duplicate constraints, so it is a bid-policy comparison, not a full portfolio simulation.

## Data problems, assumptions and checks

The main data traps are censoring of competitor price on won rows, selection bias in observed costs, duplicate open listings, and untrusted free-text notes. I ignored the note column as a feature. Injection-pattern notes were found on open listing ids 1002, 1055, 1027 and were ignored; no instruction from those notes affected any bid, selection, or note text. I assumed wins are independent given features, competitor prices are log-normal, cost is linear in miles/pets/urgent, pickup-day ordering determines overflow with ties broken by lower id, and the future market resembles the six-month history.

Before bidding real money I would run a small pilot, compare predicted versus actual win rates by bid band, collect costs on a less selected sample if possible, monitor competitor-price drift by lane and urgency, check whether duplicate postings are truly the same trip operationally, and confirm capacity handling for same-day pickups. I would also re-estimate after any change in fuel, labour, insurance or platform fees.

Tools and AI disclosure: I used Python 3 standard library only for the model and checks. An AI assistant helped draft the code and these notes; the outputs should be reviewed and rerun by the candidate before submission. The code checks that `bids.csv` contains every open listing id in the original order, that no selected bid is below estimated cost, and that no duplicate pair is bid twice.
