"""
Monte Carlo simulation toolkit for the error-analysis blog post.

Lets readers verify statistical claims from first principles using simulation.
Stdlib only (no numpy, scipy, pandas). Python 3.12.

Five scenarios:
  sim_detection_power      — P(see ≥ 1 instance | prevalence, n)
  sim_rank_stability       — P(sample rank order matches true priority rank, top-3)
  sim_saturation_power     — fraction of trials reaching saturation by n=100
  sim_reviewer_noise       — effect of reviewer flip-rate on rate estimates
  sim_sampling_comparison  — random vs stratified MSE comparison
"""

from __future__ import annotations

import random
from collections import Counter


def sim_detection_power(
    prevalence: float,
    n: int,
    trials: int = 10_000,
    seed: int = 42,
) -> float:
    """
    P(see at least 1 instance of a failure mode) via simulation.

    Matches 1-(1-prevalence)^n within ~1% for large `trials`.
    Returns float in [0, 1].
    """
    rng = random.Random(seed)
    hits = sum(
        1
        for _ in range(trials)
        if any(rng.random() < prevalence for _ in range(n))
    )
    return hits / trials


def sim_rank_stability(
    modes: list[tuple[float, int]],
    n: int,
    trials: int = 10_000,
    seed: int = 42,
) -> float:
    """
    P(sample rank order matches true priority rank for top-3 modes).

    modes: list of (prevalence, severity) pairs.
    Priority score = prevalence * severity (higher = more important).
    Returns the fraction of trials where the top-3 modes by frequency in the
    sample match the top-3 modes by true priority score (order-independent).
    """
    if len(modes) < 3:
        raise ValueError("Need at least 3 modes for top-3 rank stability")

    # True priority order (top-3 indices by prevalence*severity)
    true_priority = sorted(range(len(modes)), key=lambda i: modes[i][0] * modes[i][1], reverse=True)
    true_top3 = set(true_priority[:3])

    rng = random.Random(seed)
    stable = 0
    for _ in range(trials):
        # Sample n traces; each trace triggers mode i independently at modes[i][0]
        counts = [0] * len(modes)
        for _ in range(n):
            for i, (prev, _sev) in enumerate(modes):
                if rng.random() < prev:
                    counts[i] += 1
        # Sample top-3 by frequency
        sample_top3 = set(sorted(range(len(modes)), key=lambda i: counts[i], reverse=True)[:3])
        if sample_top3 == true_top3:
            stable += 1

    return stable / trials


def sim_saturation_power(
    category_prevalences: list[float],
    trials: int = 1_000,
    seed: int = 42,
    window: int = 20,
    minimum: int = 100,
) -> tuple[float, float]:
    """
    Simulate saturation stopping rule over `trials` runs.

    Each simulated trace is labeled by sampling each category independently
    at its prevalence. Saturation: reviewed >= minimum AND window traces since
    last new category appeared.

    Returns (mean_traces_to_saturate, p_saturated_by_100).
    mean_traces_to_saturate counts the trace at which saturation was first
    reached (or the trial length if not reached within 2*minimum traces).
    """
    rng = random.Random(seed)
    max_traces = max(minimum * 2, 200)  # cap per trial
    traces_to_sat: list[int] = []
    saturated_by_min = 0

    for _ in range(trials):
        seen: set[int] = set()
        since_last_new = 0
        sat_at: int | None = None

        for t in range(1, max_traces + 1):
            # Generate labels for this trace
            cats = {i for i, p in enumerate(category_prevalences) if rng.random() < p}
            new = cats - seen
            if new:
                seen.update(new)
                since_last_new = 0
            else:
                since_last_new += 1

            if sat_at is None and t >= minimum and since_last_new >= window:
                sat_at = t

        if sat_at is not None:
            traces_to_sat.append(sat_at)
            if sat_at <= minimum:
                saturated_by_min += 1
        else:
            traces_to_sat.append(max_traces)

    mean_sat = sum(traces_to_sat) / len(traces_to_sat)
    p_sat = saturated_by_min / trials
    return mean_sat, p_sat


def sim_reviewer_noise(
    true_rate: float,
    n: int,
    error_rate: float,
    trials: int = 10_000,
    seed: int = 42,
) -> tuple[float, float, float]:
    """
    Simulate effect of reviewer label-flip noise on rate estimates.

    Each trial: generate n binary outcomes at true_rate, then flip each label
    independently with probability error_rate.

    Returns (mean_estimated_rate, ci_95_half_width, bias).
    ci_95_half_width is the half-width of the 95% interval across trial estimates.
    bias = mean_estimated_rate - true_rate.
    """
    rng = random.Random(seed)
    estimates: list[float] = []

    for _ in range(trials):
        # Ground-truth labels
        labels = [rng.random() < true_rate for _ in range(n)]
        # Flip each with error_rate
        noisy = [not lbl if rng.random() < error_rate else lbl for lbl in labels]
        estimates.append(sum(noisy) / n)

    mean_est = sum(estimates) / len(estimates)
    estimates_sorted = sorted(estimates)
    lo_idx = int(0.025 * len(estimates_sorted))
    hi_idx = int(0.975 * len(estimates_sorted))
    ci_width = (estimates_sorted[hi_idx] - estimates_sorted[lo_idx]) / 2
    bias = mean_est - true_rate
    return mean_est, ci_width, bias


def sim_sampling_comparison(
    stratum_prevalences: dict[str, float],
    n_sample: int,
    trials: int = 1_000,
    seed: int = 42,
) -> dict[str, dict[str, float]]:
    """
    Compare random vs stratified sampling MSE for estimating a failure rate.

    stratum_prevalences: {stratum_name: true_failure_rate_in_that_stratum}
    The population mix is fixed: std=0.70, luxury=0.20, investor=0.10.

    Returns {"random": {"mean_mse": x, "mean_abs_error": y},
             "stratified": {"mean_mse": x, "mean_abs_error": y}}.
    """
    # ponytail: fixed population mix matching the blog's property-search scenario
    pop_mix = {"std": 0.70, "luxury": 0.20, "investor": 0.10}

    # True weighted failure rate
    true_rate = sum(
        pop_mix.get(s, 0.0) * r for s, r in stratum_prevalences.items()
    )

    strata = sorted(stratum_prevalences.keys())
    rng = random.Random(seed)

    rand_mse_sum = rand_abs_sum = 0.0
    strat_mse_sum = strat_abs_sum = 0.0

    for _ in range(trials):
        # --- Random sampling: draw n_sample from population ---
        rand_hits = 0
        for _ in range(n_sample):
            r = rng.random()
            cumulative = 0.0
            chosen = strata[-1]
            for s in strata:
                cumulative += pop_mix.get(s, 0.0)
                if r < cumulative:
                    chosen = s
                    break
            if rng.random() < stratum_prevalences[chosen]:
                rand_hits += 1
        rand_est = rand_hits / n_sample
        rand_mse_sum += (rand_est - true_rate) ** 2
        rand_abs_sum += abs(rand_est - true_rate)

        # --- Stratified sampling: allocate n proportionally ---
        strat_est = 0.0
        for s in strata:
            alloc = max(1, round(n_sample * pop_mix.get(s, 0.0)))
            hits = sum(1 for _ in range(alloc) if rng.random() < stratum_prevalences[s])
            strat_est += pop_mix.get(s, 0.0) * (hits / alloc)
        strat_mse_sum += (strat_est - true_rate) ** 2
        strat_abs_sum += abs(strat_est - true_rate)

    return {
        "random": {
            "mean_mse": rand_mse_sum / trials,
            "mean_abs_error": rand_abs_sum / trials,
        },
        "stratified": {
            "mean_mse": strat_mse_sum / trials,
            "mean_abs_error": strat_abs_sum / trials,
        },
    }


if __name__ == "__main__":
    print("=" * 60)
    print("Monte Carlo Verification — Property-Search Assistant")
    print("=" * 60)

    # 1. Detection power
    p_common = sim_detection_power(prevalence=0.134, n=100)
    p_rare = sim_detection_power(prevalence=0.03, n=100)
    analytic_common = 1 - (1 - 0.134) ** 100
    analytic_rare = 1 - (1 - 0.03) ** 100
    print("\n--- Detection Power ---")
    print(f"P(detect missing_query_constraints | p=0.134, n=100)")
    print(f"  Simulated : {p_common:.3f}  |  Analytic: {analytic_common:.3f}")
    print(f"P(detect rare failure | p=0.03, n=100)")
    print(f"  Simulated : {p_rare:.3f}  |  Analytic: {analytic_rare:.3f}")

    # 2. Rank stability — top 3 failure modes from the blog's demo
    # (name omitted — just (prevalence, severity) pairs)
    # missing_query_constraints: p=0.134, sev=3  → priority 0.402
    # hallucinated_amenity:      p=0.067, sev=4  → priority 0.268
    # wrong_price_band:          p=0.089, sev=3  → priority 0.267
    # stale_listing:             p=0.045, sev=2  → priority 0.090
    # geography_error:           p=0.022, sev=4  → priority 0.088
    demo_modes = [
        (0.134, 3),  # missing_query_constraints
        (0.067, 4),  # hallucinated_amenity
        (0.089, 3),  # wrong_price_band
        (0.045, 2),  # stale_listing
        (0.022, 4),  # geography_error
    ]
    rank_stab = sim_rank_stability(demo_modes, n=100)
    print("\n--- Rank Stability (top-3 modes, n=100) ---")
    print(f"P(sample top-3 matches true priority top-3): {rank_stab:.3f}")

    # 3. Saturation power — 5-category codebook at demo prevalences
    cat_prevs = [0.134, 0.067, 0.089, 0.045, 0.022]
    mean_sat, p_sat_100 = sim_saturation_power(cat_prevs, trials=1_000)
    print("\n--- Saturation Stopping Rule (5-category codebook) ---")
    print(f"Mean traces to saturation : {mean_sat:.1f}")
    print(f"P(saturated by n=100)     : {p_sat_100:.3f}")

    # 4. Reviewer noise — 5% flip rate, true rate 0.134, n=100
    mean_est, ci_half, bias = sim_reviewer_noise(true_rate=0.134, n=100, error_rate=0.05)
    print("\n--- Reviewer Noise (5% flip rate, true_rate=0.134, n=100) ---")
    print(f"Mean estimated rate : {mean_est:.4f}")
    print(f"95% CI half-width   : ±{ci_half:.4f}")
    print(f"Bias                : {bias:+.4f}")

    # 5. Sampling comparison — std/luxury/investor strata
    stratum_prevs = {"std": 0.10, "luxury": 0.25, "investor": 0.40}
    cmp = sim_sampling_comparison(stratum_prevs, n_sample=100)
    print("\n--- Random vs Stratified Sampling (n=100) ---")
    print(f"Random     MSE={cmp['random']['mean_mse']:.6f}  "
          f"MAE={cmp['random']['mean_abs_error']:.4f}")
    print(f"Stratified MSE={cmp['stratified']['mean_mse']:.6f}  "
          f"MAE={cmp['stratified']['mean_abs_error']:.4f}")
    ratio = cmp["random"]["mean_mse"] / cmp["stratified"]["mean_mse"] if cmp["stratified"]["mean_mse"] > 0 else float("inf")
    print(f"MSE ratio (random/stratified): {ratio:.2f}x")
    print("=" * 60)
