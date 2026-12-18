"""
Error analysis toolkit for LLM eval workflows.
stdlib only — no numpy, pandas, scipy.
"""

from __future__ import annotations

import math
import random
import zlib
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Optional


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Trace:
    trace_id: str
    input: Any
    steps: list
    output: Any
    meta: dict


@dataclass(frozen=True)
class Annotation:
    trace_id: str
    passed: bool
    note: str
    first_failure_stage: Optional[str]


# ---------------------------------------------------------------------------
# Sampling
# ---------------------------------------------------------------------------

def _validate_n(n: int, pool_size: int) -> bool:
    """Return True if caller should return pool, raise on n<0."""
    if n < 0:
        raise ValueError(f"n must be >= 0, got {n}")
    return n == 0


def random_sample(traces: list[Trace], n: int, seed: int) -> list[Trace]:
    """
    Simple random sample of n traces.
    Deterministic for a given seed, independent of input order
    (sorts by trace_id first).
    """
    if n < 0:
        raise ValueError(f"n must be >= 0, got {n}")
    if n == 0:
        return []
    pool = sorted(traces, key=lambda t: t.trace_id)
    if n >= len(pool):
        return pool
    rng = random.Random(seed)
    return rng.sample(pool, n)


def stratified_sample(
    traces: list[Trace],
    n: int,
    key: str,
    seed: int,
) -> list[Trace]:
    """
    Even round-robin stratified sample.
    Sorts by trace_id first so results are independent of input order.
    Leftover quota distributed to strata in seed-driven rotation.
    Raises ValueError if any trace is missing ``key``.
    """
    if n < 0:
        raise ValueError(f"n must be >= 0, got {n}")
    if n == 0:
        return []

    # Validate all traces have the key
    for t in traces:
        if key not in (t.meta or {}):
            raise ValueError(f"Trace {t.trace_id!r} is missing meta key {key!r}")

    pool = sorted(traces, key=lambda t: t.trace_id)
    if n >= len(pool):
        return pool

    # Group by stratum
    strata: dict[str, list[Trace]] = {}
    for t in pool:
        s = t.meta[key]
        strata.setdefault(s, []).append(t)

    strata_keys = sorted(strata.keys())
    k = len(strata_keys)
    base = n // k
    remainder = n % k

    # Distribute remainder — rotate strata list by seed so it's deterministic
    rng = random.Random(seed)
    rotated = strata_keys[:]
    rng.shuffle(rotated)
    extra = set(rotated[:remainder])

    result: list[Trace] = []
    for s in strata_keys:
        quota = base + (1 if s in extra else 0)
        bucket = strata[s]
        take = min(quota, len(bucket))
        rng2 = random.Random(seed ^ zlib.adler32(s.encode()))  # ponytail: adler32 is PYTHONHASHSEED-independent
        result.extend(rng2.sample(bucket, take))

    return result


def outlier_sample(
    traces: list[Trace],
    n: int,
    metric: Callable[[Trace], float],
) -> list[Trace]:
    """
    floor(n/2) from the low end of ``metric``, rest from the high end.
    No duplicates when n > pool size.
    """
    if n < 0:
        raise ValueError(f"n must be >= 0, got {n}")
    if n == 0:
        return []
    pool = sorted(traces, key=lambda t: t.trace_id)
    if n >= len(pool):
        return pool
    sorted_pool = sorted(pool, key=metric)
    low_n = n // 2
    high_n = n - low_n
    low = sorted_pool[:low_n]
    high = sorted_pool[-high_n:]
    # de-dup while preserving order (high wins)
    seen = {t.trace_id for t in low}
    merged = low + [t for t in high if t.trace_id not in seen]
    return merged


# ---------------------------------------------------------------------------
# Codebook
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Category:
    """Frozen — do not mutate directly; use Codebook methods."""
    name: str
    definition: str
    include: tuple[str, ...]
    exclude: tuple[str, ...]


class Codebook:
    """
    Versioned codebook.  Every mutating operation bumps ``version`` and
    appends a history entry.

    Direct mutation of ``categories`` is unsupported and will silently
    corrupt the version history.
    """

    def __init__(self) -> None:
        self.version: int = 0
        self._cats: dict[str, Category] = {}
        self.history: list[str] = []

    @property
    def categories(self) -> dict[str, Category]:
        return dict(self._cats)

    def _bump(self, msg: str) -> None:
        self.version += 1
        self.history.append(f"v{self.version}: {msg}")

    def add(
        self,
        name: str,
        definition: str,
        include: tuple[str, ...] = (),
        exclude: tuple[str, ...] = (),
    ) -> None:
        if name in self._cats:
            raise ValueError(f"Category {name!r} already exists")
        self._cats[name] = Category(name, definition, include, exclude)
        self._bump(f"add {name!r}")

    def redefine(
        self,
        name: str,
        definition: str,
        include: tuple[str, ...] = (),
        exclude: tuple[str, ...] = (),
    ) -> None:
        if name not in self._cats:
            raise ValueError(f"Unknown category {name!r}")
        self._cats[name] = Category(name, definition, include, exclude)
        self._bump(f"redefine {name!r}")

    def merge(
        self,
        names: list[str],
        new_name: str,
        definition: str,
        include: Optional[tuple[str, ...]] = None,
        exclude: Optional[tuple[str, ...]] = None,
    ) -> dict[str, str]:
        """
        Merge ``names`` into ``new_name``.
        Returns {old_name: new_name} map.
        Atomic: validates everything before mutating.
        """
        # Validate
        if len(names) < 2:
            raise ValueError("merge requires at least 2 names")
        unknown = [n for n in names if n not in self._cats]
        if unknown:
            raise ValueError(f"Unknown categories: {unknown}")
        # new_name must not already exist unless it is one of the merged names
        if new_name in self._cats and new_name not in names:
            raise ValueError(f"{new_name!r} already exists and is not one of the merged names")
        # dedup check in names
        if len(set(names)) != len(names):
            raise ValueError("Duplicate names in merge list")

        # Collect include/exclude if not provided (concatenate)
        if include is None:
            inc: list[str] = []
            for n in names:
                inc.extend(self._cats[n].include)
            include = tuple(inc)
        if exclude is None:
            exc: list[str] = []
            for n in names:
                exc.extend(self._cats[n].exclude)
            exclude = tuple(exc)

        # Mutate
        for n in names:
            del self._cats[n]
        self._cats[new_name] = Category(new_name, definition, include, exclude)
        self._bump(f"merge {names} -> {new_name!r}")
        return {n: new_name for n in names}

    def split(
        self,
        name: str,
        new_names: list[str],
        definitions: list[str],
        includes: Optional[list[tuple[str, ...]]] = None,
        excludes: Optional[list[tuple[str, ...]]] = None,
    ) -> dict[str, str]:
        """
        Split ``name`` into ``new_names``.
        Returns {name: new_name} map (source -> each target).
        Atomic: validates everything before mutating.
        """
        if len(new_names) < 2:
            raise ValueError("split requires at least 2 target names")
        if len(new_names) != len(definitions):
            raise ValueError("new_names and definitions must have equal length")
        if name not in self._cats:
            raise ValueError(f"Unknown category {name!r}")
        if len(set(new_names)) != len(new_names):
            raise ValueError("Duplicate names in split list")
        # new_names must not already exist unless it is the source name
        conflicts = [n for n in new_names if n in self._cats and n != name]
        if conflicts:
            raise ValueError(f"These names already exist: {conflicts}")

        inc_list = includes if includes is not None else [() for _ in new_names]
        exc_list = excludes if excludes is not None else [() for _ in new_names]

        # Mutate
        del self._cats[name]
        for nn, nd, ni, ne in zip(new_names, definitions, inc_list, exc_list):
            self._cats[nn] = Category(nn, nd, ni, ne)
        self._bump(f"split {name!r} -> {new_names}")
        # Returns {new_name: old_name} for each target so callers can track provenance.
        # For remap after split, build your own {old: chosen_new} mapping.
        return {nn: name for nn in new_names}


# ---------------------------------------------------------------------------
# Stats
# ---------------------------------------------------------------------------

def wilson_interval(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95 % Wilson score interval (default z=1.96)."""
    if n < 0:
        raise ValueError(f"n must be >= 0, got {n}")
    if k < 0 or k > n:
        raise ValueError(f"k must satisfy 0 <= k <= n, got k={k}, n={n}")
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    spread = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - spread), min(1.0, centre + spread))


def p_see_at_least_one(prevalence: float, n: int) -> float:
    """P(see ≥ 1 failure) = 1 - (1-p)^n."""
    if n < 0:
        raise ValueError(f"n must be >= 0, got {n}")
    return 1.0 - (1.0 - prevalence) ** n


def traces_needed(prevalence: float, confidence: float = 0.95) -> int:
    """
    Minimum n such that P(see ≥ 1) >= confidence.
    = ceil(ln(1-c) / ln(1-p))
    """
    if prevalence <= 0 or prevalence >= 1:
        raise ValueError("prevalence must be in (0, 1)")
    if confidence <= 0 or confidence >= 1:
        raise ValueError("confidence must be in (0, 1)")
    return math.ceil(math.log(1 - confidence) / math.log(1 - prevalence))


def p_see_at_least_k(prevalence: float, n: int, k: int) -> float:
    """
    P(X >= k) where X ~ Binomial(n, prevalence).
    Computed as 1 - P(X < k) = 1 - sum_{i=0}^{k-1} C(n,i) p^i (1-p)^{n-i}.
    """
    if n < 0:
        raise ValueError(f"n must be >= 0, got {n}")
    if k < 0:
        raise ValueError(f"k must be >= 0, got {k}")
    if k == 0:
        return 1.0
    p = prevalence
    q = 1.0 - p

    def _binom(nn: int, ii: int) -> float:
        # Use log for large values
        if ii > nn:
            return 0.0
        log_c = (
            math.lgamma(nn + 1)
            - math.lgamma(ii + 1)
            - math.lgamma(nn - ii + 1)
        )
        log_p = ii * math.log(p) + (nn - ii) * math.log(q) if p > 0 and q > 0 else float("-inf")
        return math.exp(log_c + log_p)

    prob_less_than_k = sum(_binom(n, i) for i in range(k))
    return max(0.0, min(1.0, 1.0 - prob_less_than_k))


def cohens_kappa(
    labels_a: list[bool],
    labels_b: list[bool],
) -> float:
    """Standard Cohen's kappa for two binary raters."""
    if len(labels_a) != len(labels_b):
        raise ValueError("label lists must have equal length")
    n = len(labels_a)
    if n == 0:
        return 0.0
    agree = sum(a == b for a, b in zip(labels_a, labels_b)) / n
    p_a = sum(labels_a) / n
    p_b = sum(labels_b) / n
    p_e = p_a * p_b + (1 - p_a) * (1 - p_b)
    if p_e == 1.0:
        return 1.0
    return (agree - p_e) / (1.0 - p_e)


# ---------------------------------------------------------------------------
# Label matrix
# ---------------------------------------------------------------------------

@dataclass
class Rate:
    category: str
    k: int
    n: int
    rate: float
    low: float
    high: float


class LabelMatrix:
    """
    Rows keyed by trace_id.  Each row stores the codebook version it was
    labelled under.

    A trace can carry several labels, so rates() do not sum to fail_rate().
    """

    def __init__(self, codebook: Codebook) -> None:
        self._cb = codebook
        # {trace_id: (codebook_version, set[category_name])}
        self._rows: dict[str, tuple[int, set[str]]] = {}

    def label(self, trace_id: str, categories: set[str]) -> None:
        """
        Label a trace.  Rejects unknown categories and rejects a bare str.
        """
        if isinstance(categories, str):
            raise TypeError("categories must be a set, not a str")
        unknown = categories - set(self._cb._cats)
        if unknown:
            raise ValueError(f"Unknown categories: {unknown}")
        self._rows[trace_id] = (self._cb.version, set(categories))

    def remap(self, mapping: dict[str, str]) -> None:
        """Migrate stored rows after a merge/split."""
        new_rows: dict[str, tuple[int, set[str]]] = {}
        for tid, (ver, cats) in self._rows.items():
            new_cats = set()
            for c in cats:
                new_cats.add(mapping.get(c, c))
            new_rows[tid] = (ver, new_cats)
        self._rows = new_rows

    def validate(self) -> None:
        """
        Raise ValueError if any stored row references a category not in the
        current codebook.  Called by counts(), rates(), etc.
        """
        current = set(self._cb._cats)
        bad: set[str] = set()
        for _tid, (_ver, cats) in self._rows.items():
            bad.update(cats - current)
        if bad:
            raise ValueError(
                f"rows reference categories not in codebook v{self._cb.version} "
                f"{sorted(bad)}; call remap()"
            )

    def counts(self) -> dict[str, int]:
        self.validate()
        result: dict[str, int] = {c: 0 for c in self._cb._cats}
        for _tid, (_ver, cats) in self._rows.items():
            for c in cats:
                result[c] += 1
        return result

    def rates(self) -> list[Rate]:
        """
        Return Rate(category, k, n, rate, low, high) with 95% Wilson intervals,
        sorted by rate desc then name.
        Rate in this stratified sample, not production.
        """
        self.validate()
        n = len(self._rows)
        cts = self.counts()
        result: list[Rate] = []
        for cat, k in cts.items():
            rate = k / n if n > 0 else 0.0
            low, high = wilson_interval(k, n)
            result.append(Rate(cat, k, n, rate, low, high))
        result.sort(key=lambda r: (-r.rate, r.category))
        return result

    def fail_rate(self) -> float:
        """Share of traces with at least one label."""
        self.validate()
        n = len(self._rows)
        if n == 0:
            return 0.0
        failing = sum(1 for _tid, (_ver, cats) in self._rows.items() if cats)
        return failing / n

    def poststratified_rate(
        self,
        category: str,
        stratum_of: Callable[[str], str],
        population_share: dict[str, float],
    ) -> float:
        """
        Post-stratified rate estimate.
        stratum_of(trace_id) -> stratum label.
        population_share: {stratum: weight}, must sum to 1 (within 1e-6).
        Rate in this stratified sample, not production.
        """
        self._validate_poststrat(category, stratum_of, population_share)
        return self._compute_poststrat(category, stratum_of, population_share)[0]

    def poststratified_interval(
        self,
        category: str,
        stratum_of: Callable[[str], str],
        population_share: dict[str, float],
    ) -> tuple[float, float]:
        """
        95% CI for post-stratified rate.
        SE = sqrt(sum w_s^2 * p_s*(1-p_s)/n_s), clipped to [0,1].
        Rate in this stratified sample, not production.
        """
        self._validate_poststrat(category, stratum_of, population_share)
        est, strata_stats = self._compute_poststrat(
            category, stratum_of, population_share
        )
        se_sq = 0.0
        for s, (w, p_s, n_s) in strata_stats.items():
            if n_s > 0:
                se_sq += w * w * p_s * (1 - p_s) / n_s
        se = math.sqrt(se_sq)
        z = 1.96
        return (max(0.0, est - z * se), min(1.0, est + z * se))

    def _validate_poststrat(
        self,
        category: str,
        stratum_of: Callable[[str], str],
        population_share: dict[str, float],
    ) -> None:
        self.validate()
        if category not in self._cb._cats:
            raise ValueError(f"Unknown category {category!r}")
        # Reject negative/NaN weights
        for s, w in population_share.items():
            if math.isnan(w) or w < 0:
                raise ValueError(f"Invalid weight for stratum {s!r}: {w}")
        total = sum(population_share.values())
        if abs(total - 1.0) > 1e-6:
            raise ValueError(
                f"population_share must sum to 1.0, got {total}"
            )
        # Every reviewed trace must have a stratum
        for tid in self._rows:
            s = stratum_of(tid)
            if s is None:
                raise ValueError(f"Trace {tid!r} has no stratum")
        # Every reviewed stratum must be in shares
        reviewed_strata = {stratum_of(tid) for tid in self._rows}
        for s in reviewed_strata:
            if s not in population_share:
                raise ValueError(
                    f"Reviewed stratum {s!r} not in population_share"
                )

    def _compute_poststrat(
        self,
        category: str,
        stratum_of: Callable[[str], str],
        population_share: dict[str, float],
    ) -> tuple[float, dict[str, tuple[float, float, int]]]:
        """Return (estimate, {stratum: (weight, p_s, n_s)})."""
        strata_k: dict[str, int] = {}
        strata_n: dict[str, int] = {}
        for tid, (_ver, cats) in self._rows.items():
            s = stratum_of(tid)
            strata_n[s] = strata_n.get(s, 0) + 1
            if category in cats:
                strata_k[s] = strata_k.get(s, 0) + 1

        est = 0.0
        strata_stats: dict[str, tuple[float, float, int]] = {}
        for s, w in population_share.items():
            n_s = strata_n.get(s, 0)
            k_s = strata_k.get(s, 0)
            p_s = k_s / n_s if n_s > 0 else 0.0
            est += w * p_s
            strata_stats[s] = (w, p_s, n_s)
        return est, strata_stats


# ---------------------------------------------------------------------------
# Stopping rule
# ---------------------------------------------------------------------------

def saturation(
    ordered_labels: list[tuple[str, set[str]]],
    window: int = 20,
    minimum: int = 100,
) -> tuple[int, int, int, bool]:
    """
    Measure category discovery in review order.

    ordered_labels: [(trace_id, categories_set), ...]
    Returns (reviewed, distinct_categories, since_last_new, saturated).

    since_last_new counts traces (passing or failing) after the last NEW
    category first appeared.
    saturated = reviewed >= minimum AND since_last_new >= window.

    All-pass sequences (all sets empty) are vacuous — requires >= 1 failing
    trace (a trace with at least one category) to be considered valid for
    discovery; raises ValueError if none are found.

    Passing traces (empty category set) count toward the window.
    window >= 1 required.
    """
    if window < 1:
        raise ValueError("window must be >= 1")
    failing = [cats for _tid, cats in ordered_labels if cats]
    if not failing:
        raise ValueError(
            "saturation requires at least one failing trace; all-pass sequence is vacuous"
        )

    seen: set[str] = set()
    since_last_new = 0
    reviewed = 0

    for _tid, cats in ordered_labels:
        reviewed += 1
        new_cats = cats - seen
        if new_cats:
            seen.update(new_cats)
            since_last_new = 0
        else:
            since_last_new += 1

    saturated = reviewed >= minimum and since_last_new >= window
    return reviewed, len(seen), since_last_new, saturated


# ---------------------------------------------------------------------------
# First failure stage
# ---------------------------------------------------------------------------

def first_failure_counts(
    annotations: list[Annotation],
    stage_order: list[str],
) -> dict[str, int]:
    """
    Count first-failure stages across annotations.
    Raises if an annotation references an unknown stage or if a failing
    trace has no stage.
    """
    stage_set = set(stage_order)
    result: dict[str, int] = {s: 0 for s in stage_order}
    for ann in annotations:
        if ann.passed:
            continue
        if ann.first_failure_stage is None:
            raise ValueError(
                f"Failing annotation for trace {ann.trace_id!r} has no stage"
            )
        if ann.first_failure_stage not in stage_set:
            raise ValueError(
                f"Unknown stage {ann.first_failure_stage!r} in annotation for trace {ann.trace_id!r}"
            )
        result[ann.first_failure_stage] += 1
    return result


# ---------------------------------------------------------------------------
# Triage
# ---------------------------------------------------------------------------

class Action(Enum):
    FIX = "FIX"
    CODE_CHECK = "CODE_CHECK"
    JUDGE = "JUDGE"
    DEFER = "DEFER"
    FIX_THEN_GUARD = "FIX_THEN_GUARD"


@dataclass(frozen=True)
class TriageInput:
    rate: float
    severity: int              # 1-5
    guardrail: bool
    objective: bool
    will_iterate: bool
    obvious_fix: bool
    fix_applied_and_persists: bool


def triage(inp: TriageInput, min_rate: float = 0.05) -> Action:
    """
    Triage decision in this order:
    1. guardrail -> CODE_CHECK if objective else JUDGE
    2. obvious_fix and not fix_applied_and_persists -> FIX
    3. worth_it = will_iterate and (rate >= min_rate or severity >= 4);
       not worth_it -> DEFER
    4. objective -> CODE_CHECK else JUDGE
    """
    if inp.guardrail:
        return Action.CODE_CHECK if inp.objective else Action.JUDGE
    if inp.obvious_fix and not inp.fix_applied_and_persists:
        return Action.FIX
    worth_it = inp.will_iterate and (inp.rate >= min_rate or inp.severity >= 4)
    if not worth_it:
        return Action.DEFER
    return Action.CODE_CHECK if inp.objective else Action.JUDGE


def priority(rate: float, severity: int) -> float:
    """Sorting heuristic: rate * severity (higher = higher priority)."""
    return rate * severity
