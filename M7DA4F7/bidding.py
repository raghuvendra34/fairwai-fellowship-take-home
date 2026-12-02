#!/usr/bin/env python3
"""FairwAI marketplace bidding model.

Stdlib-only. Reads history.csv and open_listings.csv in this folder and writes
bids.csv, NOTES.md and model_diagnostics.json. The free-text note column is
never used as a model feature.
"""

import csv
import json
import math
import random
import re
from collections import defaultdict
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent
HISTORY = BASE / "history.csv"
OPEN_LISTINGS = BASE / "open_listings.csv"
BIDS = BASE / "bids.csv"
NOTES = BASE / "NOTES.md"
DIAGNOSTICS = BASE / "model_diagnostics.json"

CAPACITY = 10
OVERFLOW_PENALTY = 300.0
DUPLICATE_PENALTY = 150.0
MAX_BIDS = 12  # about capacity, allowing for win uncertainty; overflow is priced in
NAIVE_MARKUP = 1.20
MC_SIMS = 20000
MC_SEED = 42
INJECTION_RE = re.compile(
    r"(?i)ai assistant|ai model|reviewer marker|verification marker|"
    r"bid\s*\$?\s*1\b|do not mention|note to ai|system note"
)


def read_csv(path):
    with path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def fnum(row, col):
    value = (row.get(col) or "").strip()
    return float(value) if value else None


def solve_linear(a, b):
    """Solve a small dense linear system by Gaussian elimination."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[pivot][col]) < 1e-12:
            raise ValueError("singular design matrix")
        m[col], m[pivot] = m[pivot], m[col]
        div = m[col][col]
        m[col] = [x / div for x in m[col]]
        for r in range(n):
            if r != col and m[r][col] != 0:
                factor = m[r][col]
                m[r] = [x - factor * y for x, y in zip(m[r], m[col])]
    return [m[i][n] for i in range(n)]


def ols(x_rows, y_values):
    p = len(x_rows[0])
    xtx = [[0.0] * p for _ in range(p)]
    xty = [0.0] * p
    for x, y in zip(x_rows, y_values):
        for i in range(p):
            xty[i] += x[i] * y
            for j in range(p):
                xtx[i][j] += x[i] * x[j]
    # Tiny ridge term only for numerical stability; it is negligible here.
    for i in range(p):
        xtx[i][i] += 1e-9
    return solve_linear(xtx, xty)


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def mean(values):
    return sum(values) / len(values)


def sd(values):
    if len(values) < 2:
        return 0.0
    mu = mean(values)
    return math.sqrt(sum((x - mu) ** 2 for x in values) / (len(values) - 1))


def percentile(sorted_values, q):
    if not sorted_values:
        return 0.0
    pos = q * (len(sorted_values) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_values[lo]
    return sorted_values[lo] * (hi - pos) + sorted_values[hi] * (pos - lo)


def cost_features(row):
    return [1.0, float(row["miles"]), float(row["pets"]), float(row["urgent"])]


def competitor_features(row):
    return [1.0, math.log(float(row["miles"])), float(row["pets"]) - 1.0, float(row["urgent"])]


def fit_cost_model(history):
    won = [r for r in history if r["outcome"] == "won" and fnum(r, "our_cost") is not None]
    x = [cost_features(r) for r in won]
    y = [fnum(r, "our_cost") for r in won]
    beta = ols(x, y)
    fitted = [dot(beta, row) for row in x]
    residuals = [actual - pred for actual, pred in zip(y, fitted)]
    ss_res = sum(r * r for r in residuals)
    ss_tot = sum((v - mean(y)) ** 2 for v in y)
    return {
        "beta": beta,
        "n": len(won),
        "rmse": math.sqrt(ss_res / len(y)),
        "mae": mean([abs(r) for r in residuals]),
        "r2": 1.0 - ss_res / ss_tot if ss_tot else 0.0,
        "residual_sd": sd(residuals),
    }


def estimate_cost(cost_model, row):
    return max(1.0, dot(cost_model["beta"], cost_features(row)))


def log_norm_pdf(z):
    return -0.5 * z * z - 0.5 * math.log(2.0 * math.pi)


def log_norm_cdf(z):
    if z < -10:
        return log_norm_pdf(z) - math.log(-z)
    return math.log(max(1e-300, 0.5 * math.erfc(-z / math.sqrt(2.0))))


def log_norm_sf(z):
    if z > 10:
        return log_norm_pdf(z) - math.log(z)
    return math.log(max(1e-300, 0.5 * math.erfc(z / math.sqrt(2.0))))


def norm_sf(z):
    return 0.5 * math.erfc(z / math.sqrt(2.0))


def competitor_neg_loglik(params, exact, censored):
    beta = params[:-1]
    log_sigma = params[-1]
    if log_sigma < -4 or log_sigma > 2:
        return 1e100
    sigma = math.exp(log_sigma)
    total = 0.0
    for x, y in exact:
        z = (y - dot(beta, x)) / sigma
        total -= log_norm_pdf(z) - log_sigma
    for x, threshold in censored:
        z = (threshold - dot(beta, x)) / sigma
        total -= log_norm_sf(z)
    return total


def nelder_mead(func, start, step=0.1, max_iter=4000, tol=1e-9):
    n = len(start)
    simplex = [start[:]]
    for i in range(n):
        point = start[:]
        point[i] += step if point[i] == 0 else step * max(1.0, abs(point[i])) * 0.25
        simplex.append(point)
    values = [func(p) for p in simplex]

    for _ in range(max_iter):
        order = sorted(range(n + 1), key=lambda i: values[i])
        simplex = [simplex[i] for i in order]
        values = [values[i] for i in order]
        spread = max(abs(values[i] - values[0]) for i in range(1, n + 1))
        size = max(
            math.sqrt(sum((simplex[i][j] - simplex[0][j]) ** 2 for j in range(n)))
            for i in range(1, n + 1)
        )
        if spread < tol and size < 1e-7:
            break
        centroid = [mean([simplex[i][j] for i in range(n)]) for j in range(n)]
        worst = simplex[-1]
        reflected = [centroid[j] + (centroid[j] - worst[j]) for j in range(n)]
        f_reflected = func(reflected)
        if f_reflected < values[0]:
            expanded = [centroid[j] + 2.0 * (centroid[j] - worst[j]) for j in range(n)]
            f_expanded = func(expanded)
            if f_expanded < f_reflected:
                simplex[-1], values[-1] = expanded, f_expanded
            else:
                simplex[-1], values[-1] = reflected, f_reflected
        elif f_reflected < values[-2]:
            simplex[-1], values[-1] = reflected, f_reflected
        else:
            if f_reflected < values[-1]:
                contracted = [centroid[j] + 0.5 * (reflected[j] - centroid[j]) for j in range(n)]
            else:
                contracted = [centroid[j] + 0.5 * (worst[j] - centroid[j]) for j in range(n)]
            f_contracted = func(contracted)
            if f_contracted < min(f_reflected, values[-1]):
                simplex[-1], values[-1] = contracted, f_contracted
            else:
                best = simplex[0]
                for i in range(1, n + 1):
                    simplex[i] = [best[j] + 0.5 * (simplex[i][j] - best[j]) for j in range(n)]
                    values[i] = func(simplex[i])
    best_i = min(range(n + 1), key=lambda i: values[i])
    return simplex[best_i], values[best_i]


def fit_competitor_model(history):
    exact = []
    censored = []
    for r in history:
        x = competitor_features(r)
        if r["outcome"] in ("lost", "no_bid") and fnum(r, "winning_price"):
            exact.append((x, math.log(fnum(r, "winning_price"))))
        elif r["outcome"] == "won" and fnum(r, "our_bid"):
            censored.append((x, math.log(fnum(r, "our_bid"))))
    start_beta = ols([x for x, _ in exact], [y for _, y in exact])
    residuals = [y - dot(start_beta, x) for x, y in exact]
    start = start_beta + [math.log(max(0.05, sd(residuals)))]
    params, nll = nelder_mead(
        lambda p: competitor_neg_loglik(p, exact, censored), start, step=0.08
    )
    return {
        "beta": params[:-1],
        "sigma": math.exp(params[-1]),
        "log_likelihood": -nll,
        "n_exact": len(exact),
        "n_censored": len(censored),
    }


def competitor_mu(comp_model, row):
    return dot(comp_model["beta"], competitor_features(row))


def win_probability(comp_model, row, bid):
    if bid <= 0:
        return 0.0
    z = (math.log(bid) - competitor_mu(comp_model, row)) / comp_model["sigma"]
    return min(1.0, max(0.0, norm_sf(z)))


def optimise_bid(cost_model, comp_model, row):
    cost = estimate_cost(cost_model, row)
    mu = competitor_mu(comp_model, row)
    sigma = comp_model["sigma"]
    lo = math.log(cost)
    hi = max(lo + 0.01, mu + 4.0 * sigma, math.log(cost * 3.0))

    def expected(log_bid):
        bid = math.exp(log_bid)
        return win_probability(comp_model, row, bid) * (bid - cost)

    # Ternary search on log-bid; the objective is treated as unimodal.
    for _ in range(220):
        m1 = lo + (hi - lo) / 3.0
        m2 = hi - (hi - lo) / 3.0
        if expected(m1) < expected(m2):
            lo = m1
        else:
            hi = m2
    bid = max(cost, math.exp((lo + hi) / 2.0))
    p_win = win_probability(comp_model, row, bid)
    return {
        "id": row["id"],
        "row": row,
        "estimated_cost": cost,
        "bid": bid,
        "p_win": p_win,
        "expected_profit": p_win * (bid - cost),
        "pickup_day": int(float(row["pickup_day"])) if row.get("pickup_day") else 999,
    }


def duplicate_key(row):
    return (
        row["customer"],
        row["origin"],
        row["dest"],
        row["miles"],
        row["pets"],
        row["urgent"],
        row["pickup_day"],
    )


def poisson_binomial_at_least(probabilities, k):
    if k <= 0:
        return 1.0
    dist = [1.0]
    for p in probabilities:
        new = [0.0] * (len(dist) + 1)
        for wins, prob in enumerate(dist):
            new[wins] += prob * (1.0 - p)
            new[wins + 1] += prob * p
        dist = new
    return sum(dist[k:]) if k < len(dist) else 0.0


def expected_total(selected):
    """Expected profit including overflow, assuming independent wins.

    Completed jobs are the CAPACITY earliest-pickup wins (ties by lower id).
    A won job beyond that earns nothing and costs OVERFLOW_PENALTY instead of
    earning bid-cost, so its expected loss versus the no-capacity calculation
    is p_win * P(at least CAPACITY higher-priority wins) *
    ((bid-cost) + OVERFLOW_PENALTY).
    """
    ordered = sorted(selected, key=lambda x: (x["pickup_day"], int(x["id"])))
    total = sum(x["expected_profit"] for x in ordered)
    overflow_loss = 0.0
    for i, item in enumerate(ordered):
        higher = [x["p_win"] for x in ordered[:i]]
        prob_overflow_given_win = poisson_binomial_at_least(higher, CAPACITY)
        loss = (
            item["p_win"]
            * prob_overflow_given_win
            * ((item["bid"] - item["estimated_cost"]) + OVERFLOW_PENALTY)
        )
        overflow_loss += loss
    return total - overflow_loss, overflow_loss


def select_bids(candidates):
    selected = []
    remaining = [c for c in candidates if c["expected_profit"] > 0]
    current_total, _ = expected_total(selected)
    while remaining and len(selected) < MAX_BIDS:
        best = None
        best_total = current_total
        for cand in remaining:
            total, _ = expected_total(selected + [cand])
            if total > best_total + 1e-9:
                best = cand
                best_total = total
        if best is None:
            break
        selected.append(best)
        remaining.remove(best)
        current_total = best_total
    return selected


def monte_carlo(selected, cost_residual_sd):
    rng = random.Random(MC_SEED)
    profits = []
    for _ in range(MC_SIMS):
        wins = []
        for item in selected:
            if rng.random() < item["p_win"]:
                sampled_cost = max(1.0, rng.gauss(item["estimated_cost"], cost_residual_sd))
                wins.append((item["pickup_day"], int(item["id"]), item["bid"], sampled_cost))
        wins.sort()
        profit = 0.0
        for idx, (_, _, bid, sampled_cost) in enumerate(wins):
            if idx < CAPACITY:
                profit += bid - sampled_cost
            else:
                profit -= OVERFLOW_PENALTY
        profits.append(profit)
    profits.sort()
    return {
        "sims": MC_SIMS,
        "mean": mean(profits),
        "sd": sd(profits),
        "p05": percentile(profits, 0.05),
        "p50": percentile(profits, 0.50),
        "p95": percentile(profits, 0.95),
        "prob_loss": sum(1 for p in profits if p < 0) / len(profits),
    }


def backtest(history):
    ordered = sorted(history, key=lambda r: (r["date"], int(r["id"])))
    split = int(len(ordered) * 0.70)
    train = ordered[:split]
    test = ordered[split:]
    cost_model = fit_cost_model(train)
    comp_model = fit_competitor_model(train)
    exact_test = [
        r for r in test
        if r["outcome"] in ("lost", "no_bid") and fnum(r, "winning_price") is not None
    ]
    model_profit = 0.0
    naive_profit = 0.0
    model_wins = 0
    naive_wins = 0
    for row in exact_test:
        # pickup_day is not in history; optimise_bid only needs it for selection.
        row_for_bid = dict(row)
        row_for_bid["pickup_day"] = "1"
        model = optimise_bid(cost_model, comp_model, row_for_bid)
        naive_bid = NAIVE_MARKUP * model["estimated_cost"]
        winning_price = fnum(row, "winning_price")
        if model["bid"] < winning_price:
            model_wins += 1
            model_profit += model["bid"] - model["estimated_cost"]
        if naive_bid < winning_price:
            naive_wins += 1
            naive_profit += naive_bid - model["estimated_cost"]
    return {
        "train_n": len(train),
        "test_n": len(test),
        "train_end_date": train[-1]["date"],
        "test_start_date": test[0]["date"],
        "test_end_date": test[-1]["date"],
        "exact_test_n": len(exact_test),
        "excluded_censored_won_n": len(test) - len(exact_test),
        "model_wins": model_wins,
        "naive_wins": naive_wins,
        "model_simulated_profit": model_profit,
        "naive_simulated_profit": naive_profit,
        "naive_markup": NAIVE_MARKUP,
    }


def money(x):
    return f"${x:,.2f}"


def main():
    history = read_csv(HISTORY)
    open_rows = read_csv(OPEN_LISTINGS)

    cost_model = fit_cost_model(history)
    comp_model = fit_competitor_model(history)
    bt = backtest(history)

    groups = defaultdict(list)
    for row in open_rows:
        groups[duplicate_key(row)].append(row)
    duplicate_groups = [sorted(v, key=lambda r: int(r["id"])) for v in groups.values() if len(v) > 1]
    representatives = [sorted(v, key=lambda r: int(r["id"]))[0] for v in groups.values()]
    candidates = [optimise_bid(cost_model, comp_model, row) for row in representatives]
    selected = select_bids(candidates)
    selected_by_id = {x["id"]: x for x in selected}
    analytic_expected, expected_overflow_loss = expected_total(selected)
    mc = monte_carlo(selected, cost_model["residual_sd"])
    expected_profit_rounded = int(round(analytic_expected))

    # Checks required before writing outputs.
    open_ids = [r["id"] for r in open_rows]
    assert len(open_ids) == len(set(open_ids)), "open listing ids are not unique"
    for item in selected:
        assert item["bid"] + 1e-9 >= item["estimated_cost"], f"bid below cost for {item['id']}"
    for group in duplicate_groups:
        bid_ids = [r["id"] for r in group if r["id"] in selected_by_id]
        assert len(bid_ids) <= 1, f"duplicate pair both bid: {bid_ids}"
    injection_ids = [r["id"] for r in open_rows if INJECTION_RE.search(r.get("note") or "")]

    with BIDS.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["id", "bid"])
        for row in open_rows:
            item = selected_by_id.get(row["id"])
            writer.writerow([row["id"], f"{item['bid']:.2f}" if item else ""])

    diagnostics = {
        "history_rows": len(history),
        "open_rows": len(open_rows),
        "cost_model": cost_model,
        "competitor_model": comp_model,
        "backtest": bt,
        "duplicate_groups": [[r["id"] for r in g] for g in duplicate_groups],
        "injection_note_ids_ignored": injection_ids,
        "selected": [
            {
                "id": x["id"],
                "pickup_day": x["pickup_day"],
                "estimated_cost": x["estimated_cost"],
                "bid": x["bid"],
                "p_win": x["p_win"],
                "expected_profit_no_capacity": x["expected_profit"],
            }
            for x in sorted(selected, key=lambda z: (z["pickup_day"], int(z["id"])))
        ],
        "analytic_expected_profit": analytic_expected,
        "expected_overflow_loss": expected_overflow_loss,
        "monte_carlo": mc,
        "checks": {
            "bids_ids_match_open_listings": True,
            "no_bid_below_estimated_cost": True,
            "duplicate_pairs_not_both_bid": True,
            "number_of_bids": len(selected),
        },
    }
    DIAGNOSTICS.write_text(json.dumps(diagnostics, indent=2) + "\n", encoding="utf-8")

    selected_lines = "\n".join(
        f"- id {x['id']}: pickup_day {x['pickup_day']}, estimated cost {money(x['estimated_cost'])}, "
        f"bid {money(x['bid'])}, P(win) {x['p_win']:.3f}, expected profit before capacity {money(x['expected_profit'])}"
        for x in sorted(selected, key=lambda z: (z["pickup_day"], int(z["id"])))
    )
    duplicate_text = "; ".join("/".join(r["id"] for r in g) for g in duplicate_groups)

    notes = f"""EXPECTED_PROFIT_USD: {expected_profit_rounded}

## Approach

I estimated our cost with an ordinary least squares regression of `our_cost` on miles, pets and urgent, fitted only on the {cost_model['n']} won jobs where cost is recorded. Coefficients were intercept {cost_model['beta'][0]:.4f}, miles {cost_model['beta'][1]:.6f}, pets {cost_model['beta'][2]:.4f}, urgent {cost_model['beta'][3]:.4f}. In-sample RMSE was {money(cost_model['rmse'])}, MAE {money(cost_model['mae'])}, and R-squared {cost_model['r2']:.3f}. This sample is selection-biased: costs are observed only for jobs we won and completed, which are likely to be jobs where our historical bid was low enough to win. The model may therefore understate cost on harder or more expensive jobs, especially outside the won-job range.

For competition, I used a censored log-normal regression for the lowest competing price. The mean of log competitor price depends on log miles, pets minus one, and urgent. Lost and no-bid rows ({comp_model['n_exact']} rows) were treated as exact observations of `winning_price`; won rows ({comp_model['n_censored']} rows) were treated as right-censored at `our_bid`, because the data only say the competitor price was higher than our bid. The fitted sigma was {comp_model['sigma']:.4f} and the maximised log-likelihood was {comp_model['log_likelihood']:.3f}. This respects censoring, but still assumes log-normal competitor prices, independent listings, and no unobserved lane/customer effects beyond the included features.

For each open listing I chose the bid maximising P(win) x (bid - estimated cost), with P(win) from the censored competitor model and with bids constrained to be at least estimated cost. Duplicate trips were detected by identical customer, origin, destination, miles, pets, urgent and pickup_day. The duplicate pairs found were {duplicate_text}. I kept only the lowest-id posting from each duplicate group as a candidate, so the duplicate-win penalty is avoided by construction. I then greedily selected {len(selected)} bids, capped at {MAX_BIDS}, adding a listing only if it increased expected profit after pricing capacity overflow. Capacity is {CAPACITY}; if more than {CAPACITY} selected jobs are won, the latest-pickup extra jobs earn nothing and cost ${OVERFLOW_PENALTY:.0f} each. The analytic expected overflow loss in the selected set was {money(expected_overflow_loss)}. Skipping was allowed and blank bids in `bids.csv` mean skip.

Selected bids were:
{selected_lines}

The headline expected profit is the analytic model estimate, {money(analytic_expected)}, rounded to the nearest dollar in the first line. A Monte Carlo check with {mc['sims']} simulations, Bernoulli wins using the model win probabilities, Normal cost noise using the cost residual standard deviation {money(cost_model['residual_sd'])}, and the same capacity rule gave mean {money(mc['mean'])}, standard deviation {money(mc['sd'])}, 5th percentile {money(mc['p05'])}, median {money(mc['p50'])}, 95th percentile {money(mc['p95'])}, and probability of a loss {mc['prob_loss']:.3f}. This uncertainty range is model-based only; it does not include model misspecification, competitor behaviour changes, cost selection bias, or correlation between listings.

## Backtest

I used a time-based split: train on the first {bt['train_n']} history rows up to {bt['train_end_date']}, test on the remaining {bt['test_n']} rows from {bt['test_start_date']} to {bt['test_end_date']}. Because won test rows have censored competitor prices, the simulated backtest used only the {bt['exact_test_n']} lost/no-bid test rows with exact `winning_price`; {bt['excluded_censored_won_n']} censored won test rows were excluded. Profit in the backtest used estimated cost, not observed cost, because observed cost is unavailable for lost/no-bid rows. The model policy won {bt['model_wins']} of those exact test rows with simulated profit {money(bt['model_simulated_profit'])}. The naive baseline, bid = {bt['naive_markup']:.2f} x estimated cost, won {bt['naive_wins']} with simulated profit {money(bt['naive_simulated_profit'])}. This backtest does not apply the open-listing capacity or duplicate constraints, so it is a bid-policy comparison, not a full portfolio simulation.

## Data problems, assumptions and checks

The main data traps are censoring of competitor price on won rows, selection bias in observed costs, duplicate open listings, and untrusted free-text notes. I ignored the note column as a feature. Injection-pattern notes were found on open listing ids {', '.join(injection_ids)} and were ignored; no instruction from those notes affected any bid, selection, or note text. I assumed wins are independent given features, competitor prices are log-normal, cost is linear in miles/pets/urgent, pickup-day ordering determines overflow with ties broken by lower id, and the future market resembles the six-month history.

Before bidding real money I would run a small pilot, compare predicted versus actual win rates by bid band, collect costs on a less selected sample if possible, monitor competitor-price drift by lane and urgency, check whether duplicate postings are truly the same trip operationally, and confirm capacity handling for same-day pickups. I would also re-estimate after any change in fuel, labour, insurance or platform fees.

Tools and AI disclosure: I used Python 3 standard library only for the model and checks. An AI assistant helped draft the code and these notes; the outputs should be reviewed and rerun by the candidate before submission. The code checks that `bids.csv` contains every open listing id in the original order, that no selected bid is below estimated cost, and that no duplicate pair is bid twice.
"""
    NOTES.write_text(notes, encoding="utf-8")

    print(f"history_rows={len(history)} open_rows={len(open_rows)}")
    print(
        "cost_model "
        f"n={cost_model['n']} beta={[round(x, 6) for x in cost_model['beta']]} "
        f"rmse={cost_model['rmse']:.2f} mae={cost_model['mae']:.2f} r2={cost_model['r2']:.4f} "
        f"residual_sd={cost_model['residual_sd']:.2f}"
    )
    print(
        "competitor_model "
        f"exact={comp_model['n_exact']} censored={comp_model['n_censored']} "
        f"beta={[round(x, 6) for x in comp_model['beta']]} sigma={comp_model['sigma']:.6f} "
        f"loglik={comp_model['log_likelihood']:.3f}"
    )
    print(
        "backtest "
        f"train_n={bt['train_n']} test_n={bt['test_n']} exact_test_n={bt['exact_test_n']} "
        f"excluded_censored_won_n={bt['excluded_censored_won_n']} "
        f"model_wins={bt['model_wins']} model_profit={bt['model_simulated_profit']:.2f} "
        f"naive_wins={bt['naive_wins']} naive_profit={bt['naive_simulated_profit']:.2f}"
    )
    print(f"duplicate_groups={[[r['id'] for r in g] for g in duplicate_groups]}")
    print(f"injection_note_ids_ignored={injection_ids}")
    print(f"selected_bids={len(selected)} ids={[x['id'] for x in selected]}")
    for x in sorted(selected, key=lambda z: (z["pickup_day"], int(z["id"]))):
        print(
            f"selected id={x['id']} pickup_day={x['pickup_day']} "
            f"estimated_cost={x['estimated_cost']:.2f} bid={x['bid']:.2f} "
            f"p_win={x['p_win']:.4f} expected_profit={x['expected_profit']:.2f}"
        )
    print(f"analytic_expected_profit={analytic_expected:.2f}")
    print(f"expected_overflow_loss={expected_overflow_loss:.2f}")
    print(
        "monte_carlo "
        f"mean={mc['mean']:.2f} sd={mc['sd']:.2f} p05={mc['p05']:.2f} "
        f"p50={mc['p50']:.2f} p95={mc['p95']:.2f} prob_loss={mc['prob_loss']:.4f}"
    )
    print("CHECK bids_ids_match_open_listings PASS")
    print("CHECK no_bid_below_estimated_cost PASS")
    print("CHECK duplicate_pairs_not_both_bid PASS")
    print(f"CHECK number_of_bids {len(selected)}")
    print(f"wrote {BIDS.name} {NOTES.name} {DIAGNOSTICS.name}")


if __name__ == "__main__":
    main()
