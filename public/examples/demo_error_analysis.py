"""
Demo: property-search assistant error analysis.

Synthetic pipeline: query -> SQL -> calendar -> reply.
Seed=7.  2000-trace pool.  Segments: 70% standard / 20% luxury / 10% investor.

Failures planted INDEPENDENTLY with fixed probabilities (see FAILURE_SPECS).

NOTE: failures are planted, so the demo shows the bookkeeping works,
not that the method works.

Rate in this stratified sample, not production — labelled on each table.
"""

from __future__ import annotations

import random
from typing import Any

from error_analysis import (
    Action,
    Annotation,
    Codebook,
    LabelMatrix,
    Trace,
    TriageInput,
    first_failure_counts,
    outlier_sample,
    p_see_at_least_k,
    p_see_at_least_one,
    priority,
    random_sample,
    saturation,
    stratified_sample,
    triage,
    traces_needed,
    wilson_interval,
)

# ---------------------------------------------------------------------------
# Failure specs
# ---------------------------------------------------------------------------

FAILURE_SPECS: list[tuple[str, float, str]] = [
    # (category_name, base_rate, stage)
    ("missing_pet_filter",          0.07, "sql"),
    ("missing_bedroom_filter",      0.05, "sql"),
    ("missing_price_filter",        0.04, "sql"),
    ("fabricated_feature",          0.06, "answer"),
    ("fabricated_client_activity",  0.03, "answer"),
    ("double_booked_calendar",      0.05, "scheduling"),
    ("wrong_tone",                  0.05, "answer"),   # ×3 for luxury applied below
    ("malformed_output",            0.02, "format"),
]

STAGE_ORDER = ["sql", "scheduling", "answer", "format"]


# ---------------------------------------------------------------------------
# Build pool
# ---------------------------------------------------------------------------

def build_pool(seed: int = 7, n: int = 2000) -> list[Trace]:
    rng = random.Random(seed)
    segments = (
        ["standard"] * int(n * 0.70)
        + ["luxury"] * int(n * 0.20)
        + ["investor"] * int(n * 0.10)
    )
    # pad to exactly n
    while len(segments) < n:
        segments.append("standard")

    traces = []
    for i, seg in enumerate(segments):
        failures: dict[str, str] = {}  # category -> stage
        for cat, rate, stage in FAILURE_SPECS:
            effective = rate * 3 if (cat == "wrong_tone" and seg == "luxury") else rate
            if rng.random() < effective:
                if stage not in {v for v in failures.values()}:
                    # first failure stage = earliest in STAGE_ORDER
                    pass
                failures[cat] = stage

        # first failure stage = earliest stage in failures
        first_stage: str | None = None
        if failures:
            for s in STAGE_ORDER:
                if s in failures.values():
                    first_stage = s
                    break

        traces.append(
            Trace(
                trace_id=f"trace_{i:04d}",
                input={"query": f"search query {i}", "segment": seg},
                steps=list(failures.keys()),
                output={"answer": f"answer {i}"},
                meta={
                    "segment": seg,
                    "failures": failures,
                    "first_failure_stage": first_stage,
                },
            )
        )
    return traces


# ---------------------------------------------------------------------------
# Build codebook and label matrix from pool sample
# ---------------------------------------------------------------------------

def build_codebook() -> Codebook:
    cb = Codebook()
    for cat, _rate, _stage in FAILURE_SPECS:
        cb.add(cat, f"Failure type: {cat.replace('_', ' ')}")
    return cb


def label_traces(
    traces: list[Trace],
    cb: Codebook,
) -> tuple[LabelMatrix, list[Annotation]]:
    lm = LabelMatrix(cb)
    annotations: list[Annotation] = []
    for t in traces:
        failures: dict[str, str] = t.meta.get("failures", {})
        cats = set(failures.keys()) & set(cb.categories.keys())
        passed = len(cats) == 0
        lm.label(t.trace_id, cats)
        annotations.append(
            Annotation(
                trace_id=t.trace_id,
                passed=passed,
                note="auto-labelled from planted failures",
                first_failure_stage=t.meta.get("first_failure_stage"),
            )
        )
    return lm, annotations


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def _fmt_pct(v: float, digits: int = 1) -> str:
    return f"{v * 100:.{digits}f}%"


def _fmt_rate_row(cat: str, k: int, n: int, rate: float, lo: float, hi: float) -> str:
    return (
        f"  {cat:<35s} {k:4d}/{n:<4d}  {_fmt_pct(rate):>7s}  "
        f"[{_fmt_pct(lo)}, {_fmt_pct(hi)}]"
    )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    print("=" * 70)
    print("PROPERTY-SEARCH ASSISTANT — ERROR ANALYSIS DEMO")
    print("NOTE: failures are planted, so the demo shows the bookkeeping works,")
    print("      not that the method works.")
    print("=" * 70)

    # Build pool
    pool = build_pool(seed=7, n=2000)
    seg_counts = {}
    for t in pool:
        s = t.meta["segment"]
        seg_counts[s] = seg_counts.get(s, 0) + 1

    print(f"\nPool: {len(pool)} traces")
    for s, c in sorted(seg_counts.items()):
        print(f"  {s:<12s}: {c} ({_fmt_pct(c/len(pool))})")

    # --- 1. Sampling comparison ---
    print("\n--- 1. SAMPLING COMPARISON (n=100) ---")
    rnd = random_sample(pool, 100, seed=7)
    strat = stratified_sample(pool, 100, key="segment", seed=7)

    def seg_dist(traces: list[Trace]) -> dict[str, int]:
        d: dict[str, int] = {}
        for t in traces:
            s = t.meta["segment"]
            d[s] = d.get(s, 0) + 1
        return d

    rnd_dist = seg_dist(rnd)
    strat_dist = seg_dist(strat)
    print(f"{'Segment':<12s} {'Random':>8s} {'Stratified':>12s} {'Pop%':>8s}")
    for s in ["standard", "luxury", "investor"]:
        pop_pct = seg_counts.get(s, 0) / len(pool)
        print(
            f"  {s:<10s} {rnd_dist.get(s, 0):>8d} {strat_dist.get(s, 0):>12d} "
            f"{_fmt_pct(pop_pct):>8s}"
        )

    # --- 2. Sample-size table ---
    print("\n--- 2. SAMPLE-SIZE TABLE (P(see >=1) >= 95%) ---")
    print(f"  {'p':>6s}  {'n needed':>10s}  {'P(>=1 at n)':>12s}")
    for p in [0.10, 0.05, 0.03, 0.01]:
        n_needed = traces_needed(p)
        prob = p_see_at_least_one(p, n_needed)
        print(f"  {_fmt_pct(p):>6s}  {n_needed:>10d}  {_fmt_pct(prob):>12s}")

    # Use stratified sample for the rest
    sample = strat
    cb = build_codebook()
    lm, annotations = label_traces(sample, cb)

    # --- 3. Round-1 rates ---
    print("\n--- 3. ROUND-1 RATES (rate in this stratified sample, not production) ---")
    print(f"  {'Category':<35s} {'k/n':>9s}  {'Rate':>7s}  {'95% Wilson CI'}")
    for r in lm.rates():
        print(_fmt_rate_row(r.category, r.k, r.n, r.rate, r.low, r.high))
    print(f"\n  Fail rate (>=1 label): {_fmt_pct(lm.fail_rate())}")

    # --- 4. Codebook merges ---
    print("\n--- 4. CODEBOOK MERGES ---")
    merge1_map = cb.merge(
        ["missing_pet_filter", "missing_bedroom_filter", "missing_price_filter"],
        "missing_query_constraints",
        "Any SQL filter (pet, bedroom, or price) was missing or incorrect.",
    )
    print(f"  merge -> {set(merge1_map.values()).pop()}")
    lm.remap(merge1_map)

    merge2_map = cb.merge(
        ["fabricated_feature", "fabricated_client_activity"],
        "fabricated_content",
        "Model hallucinated property features or client activity.",
    )
    print(f"  merge -> {set(merge2_map.values()).pop()}")
    lm.remap(merge2_map)
    print(f"  Codebook now at v{cb.version}: {sorted(cb.categories.keys())}")

    # --- 5. Round-2 rates ---
    print("\n--- 5. ROUND-2 RATES (rate in this stratified sample, not production) ---")
    print(f"  {'Category':<35s} {'k/n':>9s}  {'Rate':>7s}  {'95% Wilson CI'}")
    for r in lm.rates():
        print(_fmt_rate_row(r.category, r.k, r.n, r.rate, r.low, r.high))

    # --- 6. Saturation ---
    print("\n--- 6. SATURATION ---")
    for label, lm_ref, label_dict_fn in [
        ("Round-1 (fine cats, pre-merge)", None, None),
        ("Round-2 (merged cats)", lm, None),
    ]:
        pass

    # Rebuild round-1 labels from pool in review order for saturation check
    cb1 = build_codebook()
    lm1, _ = label_traces(sample, cb1)
    ordered_r1 = [
        (t.trace_id, set(t.meta["failures"].keys()) & set(cb1.categories.keys()))
        for t in sample
    ]
    rev1, dist1, since1, sat1 = saturation(ordered_r1, window=20, minimum=100)
    print(
        f"  Round-1: reviewed={rev1}, distinct_cats={dist1}, "
        f"since_last_new={since1}, saturated={sat1}"
    )

    # Round-2: use merged categories
    cb2 = build_codebook()
    cb2.merge(
        ["missing_pet_filter", "missing_bedroom_filter", "missing_price_filter"],
        "missing_query_constraints",
        "merged",
    )
    cb2.merge(
        ["fabricated_feature", "fabricated_client_activity"],
        "fabricated_content",
        "merged",
    )
    lm2_temp, _ = label_traces(sample, build_codebook())
    # remap
    m1 = {
        "missing_pet_filter": "missing_query_constraints",
        "missing_bedroom_filter": "missing_query_constraints",
        "missing_price_filter": "missing_query_constraints",
    }
    m2 = {
        "fabricated_feature": "fabricated_content",
        "fabricated_client_activity": "fabricated_content",
    }
    lm2_temp.remap(m1)
    lm2_temp.remap(m2)

    ordered_r2 = [
        (t.trace_id, lm2_temp._rows[t.trace_id][1] if t.trace_id in lm2_temp._rows else set())
        for t in sample
    ]
    # Need valid cats for saturation - just pass through, saturation doesn't validate
    rev2, dist2, since2, sat2 = saturation(ordered_r2, window=20, minimum=100)
    print(
        f"  Round-2: reviewed={rev2}, distinct_cats={dist2}, "
        f"since_last_new={since2}, saturated={sat2}"
    )

    # --- 7. Stratified rate vs re-weighted production estimate ---
    print("\n--- 7. RE-WEIGHTED PRODUCTION ESTIMATE ---")
    print("  (rate in this stratified sample, not production)")
    population_share = {"standard": 0.70, "luxury": 0.20, "investor": 0.10}

    def stratum_of(tid: str) -> str:
        for t in sample:
            if t.trace_id == tid:
                return t.meta["segment"]
        raise ValueError(f"Unknown trace_id {tid!r}")

    # Build a fast lookup
    _seg_lookup = {t.trace_id: t.meta["segment"] for t in sample}
    stratum_of_fast = lambda tid: _seg_lookup[tid]

    print(f"  {'Category':<35s} {'Sample rate':>12s}  {'Prod est':>10s}  {'95% CI'}")
    for r in lm.rates():
        try:
            prod_est = lm.poststratified_rate(
                r.category, stratum_of_fast, population_share
            )
            lo, hi = lm.poststratified_interval(
                r.category, stratum_of_fast, population_share
            )
            print(
                f"  {r.category:<35s} {_fmt_pct(r.rate):>12s}  "
                f"{_fmt_pct(prod_est):>10s}  [{_fmt_pct(lo)}, {_fmt_pct(hi)}]"
            )
        except ValueError as e:
            print(f"  {r.category:<35s} SKIP: {e}")

    # --- 8. First-failure stage counts ---
    print("\n--- 8. FIRST-FAILURE STAGE COUNTS ---")
    # Build annotations from the sample using the merged codebook
    merged_annotations = []
    for t in sample:
        passed = t.trace_id in lm._rows and not lm._rows[t.trace_id][1]
        # a trace passes if it has no categories after merge
        cats_in_lm = lm._rows.get(t.trace_id, (0, set()))[1]
        passed = len(cats_in_lm) == 0
        merged_annotations.append(
            Annotation(
                trace_id=t.trace_id,
                passed=passed,
                note="",
                first_failure_stage=t.meta.get("first_failure_stage"),
            )
        )
    stage_counts = first_failure_counts(merged_annotations, STAGE_ORDER)
    for s, c in stage_counts.items():
        print(f"  {s:<15s}: {c}")

    # --- 9. Triage using re-weighted rates ---
    print("\n--- 9. TRIAGE (re-weighted production rates) ---")
    print(f"  {'Category':<35s} {'Prod est':>10s}  {'Severity':>9s}  {'Action'}")
    severity_map = {
        "missing_query_constraints": 4,
        "fabricated_content": 5,
        "double_booked_calendar": 5,
        "wrong_tone": 2,
        "malformed_output": 3,
    }
    triage_rows = []
    for r in lm.rates():
        try:
            prod_est = lm.poststratified_rate(
                r.category, stratum_of_fast, population_share
            )
        except ValueError:
            prod_est = r.rate
        sev = severity_map.get(r.category, 3)
        inp = TriageInput(
            rate=prod_est,
            severity=sev,
            guardrail=r.category in {"fabricated_content", "missing_query_constraints"},
            objective=r.category in {
                "missing_query_constraints",
                "double_booked_calendar",
                "malformed_output",
            },
            will_iterate=True,
            obvious_fix=False,
            fix_applied_and_persists=False,
        )
        action = triage(inp)
        triage_rows.append((r.category, prod_est, sev, action))
        print(
            f"  {r.category:<35s} {_fmt_pct(prod_est):>10s}  "
            f"{sev:>9d}  {action.value}"
        )

    pri_sorted = sorted(triage_rows, key=lambda row: priority(row[1], row[2]), reverse=True)
    print("\n  Priority order (rate × severity):")
    for cat, prod_est, sev, action in pri_sorted:
        print(f"    {cat:<35s}  pri={priority(prod_est, sev):.4f}  {action.value}")

    print("\n" + "=" * 70)
    print("DONE")


if __name__ == "__main__":
    main()
