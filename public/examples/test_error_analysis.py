"""
Tests for error_analysis.py.
Covers all specified boundaries.
"""

import math
import pytest

from error_analysis import (
    Action,
    Annotation,
    Category,
    Codebook,
    LabelMatrix,
    Rate,
    Trace,
    TriageInput,
    cohens_kappa,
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
# Helpers
# ---------------------------------------------------------------------------

def make_traces(n: int, segment: str = "std") -> list[Trace]:
    return [
        Trace(f"t{i:04d}", f"q{i}", [], f"a{i}", {"segment": segment})
        for i in range(n)
    ]


def make_mixed_traces(counts: dict[str, int]) -> list[Trace]:
    traces = []
    for seg, n in counts.items():
        traces.extend(make_traces(n, seg))
    return traces


# ---------------------------------------------------------------------------
# Wilson interval
# ---------------------------------------------------------------------------

class TestWilsonInterval:
    def test_n_zero_returns_full_interval(self):
        assert wilson_interval(0, 0) == (0.0, 1.0)

    def test_known_10_100(self):
        lo, hi = wilson_interval(10, 100)
        assert 0.0552 <= lo <= 0.0553, f"low={lo}"
        assert 0.1743 <= hi <= 0.1745, f"high={hi}"

    def test_known_9_100(self):
        lo, hi = wilson_interval(9, 100)
        assert 0.0480 <= lo <= 0.0482, f"low={lo}"
        assert 0.1622 <= hi <= 0.1624, f"high={hi}"

    def test_k_negative_raises(self):
        with pytest.raises(ValueError):
            wilson_interval(-1, 10)

    def test_k_gt_n_raises(self):
        with pytest.raises(ValueError):
            wilson_interval(11, 10)

    def test_n_negative_raises(self):
        with pytest.raises(ValueError):
            wilson_interval(0, -1)

    def test_symmetry_ish(self):
        lo, hi = wilson_interval(50, 100)
        assert lo < 0.5 < hi

    def test_clips_to_01(self):
        lo, hi = wilson_interval(0, 5)
        assert 0.0 <= lo <= hi <= 1.0
        lo2, hi2 = wilson_interval(5, 5)
        assert 0.0 <= lo2 <= hi2 <= 1.0


# ---------------------------------------------------------------------------
# p_see_at_least_one
# ---------------------------------------------------------------------------

class TestPSeeAtLeastOne:
    def test_n_zero(self):
        assert p_see_at_least_one(0.1, 0) == pytest.approx(0.0)

    def test_increases_with_n(self):
        assert p_see_at_least_one(0.1, 10) > p_see_at_least_one(0.1, 5)

    def test_p1(self):
        assert p_see_at_least_one(1.0, 1) == pytest.approx(1.0)

    def test_negative_n_raises(self):
        with pytest.raises(ValueError):
            p_see_at_least_one(0.1, -1)


# ---------------------------------------------------------------------------
# traces_needed
# ---------------------------------------------------------------------------

class TestTracesNeeded:
    def test_p003(self):
        # spec says p=0.03 -> 99
        assert traces_needed(0.03) == 99

    def test_p01(self):
        n = traces_needed(0.01)
        # P(see >=1 in n) >= 0.95
        assert p_see_at_least_one(0.01, n) >= 0.95
        assert p_see_at_least_one(0.01, n - 1) < 0.95

    def test_invalid_p(self):
        with pytest.raises(ValueError):
            traces_needed(0.0)
        with pytest.raises(ValueError):
            traces_needed(1.0)


# ---------------------------------------------------------------------------
# p_see_at_least_k
# ---------------------------------------------------------------------------

class TestPSeeAtLeastK:
    def test_p_at_least_3_in_100_at_3pct(self):
        result = p_see_at_least_k(0.03, 100, 3)
        assert 0.57 <= result <= 0.60, f"got {result}"

    def test_k_zero_always_one(self):
        assert p_see_at_least_k(0.03, 100, 0) == pytest.approx(1.0)

    def test_n_zero_k_positive(self):
        assert p_see_at_least_k(0.03, 0, 1) == pytest.approx(0.0)

    def test_negative_n_raises(self):
        with pytest.raises(ValueError):
            p_see_at_least_k(0.03, -1, 1)

    def test_negative_k_raises(self):
        with pytest.raises(ValueError):
            p_see_at_least_k(0.03, 10, -1)


# ---------------------------------------------------------------------------
# cohens_kappa
# ---------------------------------------------------------------------------

class TestCohensKappa:
    def test_perfect_agreement(self):
        a = [True, False, True, True, False]
        assert cohens_kappa(a, a) == pytest.approx(1.0)

    def test_all_same_class(self):
        a = [True, True, True]
        b = [True, True, True]
        # p_e = 1 -> return 1.0
        assert cohens_kappa(a, b) == pytest.approx(1.0)

    def test_mismatched_lengths(self):
        with pytest.raises(ValueError):
            cohens_kappa([True, False], [True])

    def test_empty(self):
        assert cohens_kappa([], []) == pytest.approx(0.0)

    def test_no_agreement(self):
        # a=[T,T,F,F], b=[F,F,T,T] -> agree=0, p_a=0.5, p_b=0.5, p_e=0.5 -> kappa=-1
        a = [True, True, False, False]
        b = [False, False, True, True]
        kappa = cohens_kappa(a, b)
        assert kappa < 0


# ---------------------------------------------------------------------------
# random_sample
# ---------------------------------------------------------------------------

class TestRandomSample:
    def test_n_negative_raises(self):
        with pytest.raises(ValueError):
            random_sample(make_traces(10), -1, 42)

    def test_n_zero_returns_empty(self):
        assert random_sample(make_traces(10), 0, 42) == []

    def test_n_gt_pool_returns_pool(self):
        traces = make_traces(5)
        result = random_sample(traces, 10, 42)
        assert len(result) == 5

    def test_deterministic_same_seed(self):
        traces = make_traces(100)
        assert random_sample(traces, 20, 7) == random_sample(traces, 20, 7)

    def test_different_seeds_different_samples(self):
        traces = make_traces(100)
        assert random_sample(traces, 20, 7) != random_sample(traces, 42, 7)

    def test_shuffled_pool_same_seed_gives_same_sample(self):
        import random as _random
        traces = make_traces(100)
        shuffled = traces[:]
        _random.Random(99).shuffle(shuffled)
        assert random_sample(traces, 20, 7) == random_sample(shuffled, 20, 7)

    def test_exact_n(self):
        traces = make_traces(50)
        result = random_sample(traces, 20, 7)
        assert len(result) == 20


# ---------------------------------------------------------------------------
# stratified_sample
# ---------------------------------------------------------------------------

class TestStratifiedSample:
    def test_n_negative_raises(self):
        with pytest.raises(ValueError):
            stratified_sample(make_traces(10), -1, "segment", 42)

    def test_n_zero_returns_empty(self):
        assert stratified_sample(make_traces(10), 0, "segment", 42) == []

    def test_missing_key_raises(self):
        traces = [Trace("x", "q", [], "a", {})]
        with pytest.raises(ValueError, match="missing meta key"):
            stratified_sample(traces, 1, "segment", 42)

    def test_n_gt_pool_returns_pool(self):
        traces = make_mixed_traces({"a": 3, "b": 3})
        result = stratified_sample(traces, 100, "segment", 42)
        assert len(result) == 6

    def test_even_distribution(self):
        traces = make_mixed_traces({"a": 50, "b": 50})
        result = stratified_sample(traces, 20, "segment", 7)
        a_count = sum(1 for t in result if t.meta["segment"] == "a")
        b_count = sum(1 for t in result if t.meta["segment"] == "b")
        # 10 each with even split
        assert a_count + b_count == 20
        assert abs(a_count - b_count) <= 1

    def test_deterministic(self):
        traces = make_mixed_traces({"a": 50, "b": 50, "c": 50})
        r1 = stratified_sample(traces, 30, "segment", 7)
        r2 = stratified_sample(traces, 30, "segment", 7)
        assert [t.trace_id for t in r1] == [t.trace_id for t in r2]

    def test_different_seeds_different(self):
        traces = make_mixed_traces({"a": 50, "b": 50, "c": 50})
        r1 = stratified_sample(traces, 30, "segment", 7)
        r2 = stratified_sample(traces, 30, "segment", 42)
        assert [t.trace_id for t in r1] != [t.trace_id for t in r2]

    def test_shuffled_pool_same_seed_gives_same_sample(self):
        import random as _r
        traces = make_mixed_traces({"a": 50, "b": 50})
        shuffled = traces[:]
        _r.Random(5).shuffle(shuffled)
        r1 = [t.trace_id for t in stratified_sample(traces, 20, "segment", 7)]
        r2 = [t.trace_id for t in stratified_sample(shuffled, 20, "segment", 7)]
        assert r1 == r2


# ---------------------------------------------------------------------------
# outlier_sample
# ---------------------------------------------------------------------------

class TestOutlierSample:
    def test_n_negative_raises(self):
        with pytest.raises(ValueError):
            outlier_sample(make_traces(10), -1, lambda t: 0.0)

    def test_n_zero_returns_empty(self):
        assert outlier_sample(make_traces(10), 0, lambda t: 0.0) == []

    def test_n_gt_pool_returns_pool(self):
        traces = make_traces(5)
        result = outlier_sample(traces, 20, lambda t: float(t.trace_id))
        assert len(result) == 5

    def test_low_and_high_ends(self):
        traces = [
            Trace(f"t{i:04d}", i, [], i, {}) for i in range(10)
        ]
        result = outlier_sample(traces, 4, lambda t: t.output)
        ids = {t.output for t in result}
        # floor(4/2)=2 low, 2 high -> 0,1 and 8,9
        assert 0 in ids
        assert 9 in ids

    def test_odd_n(self):
        traces = [Trace(f"t{i:04d}", i, [], i, {}) for i in range(10)]
        result = outlier_sample(traces, 5, lambda t: t.output)
        # floor(5/2)=2 low, 3 high
        assert len(result) == 5

    def test_no_duplicates(self):
        traces = [Trace(f"t{i:04d}", i, [], i, {}) for i in range(4)]
        # n=4 == pool, returned as-is
        result = outlier_sample(traces, 4, lambda t: t.output)
        assert len(result) == len({t.trace_id for t in result})


# ---------------------------------------------------------------------------
# Codebook
# ---------------------------------------------------------------------------

class TestCodebook:
    def test_add_bumps_version(self):
        cb = Codebook()
        assert cb.version == 0
        cb.add("cat_a", "defn A")
        assert cb.version == 1

    def test_add_duplicate_raises(self):
        cb = Codebook()
        cb.add("a", "defn")
        with pytest.raises(ValueError):
            cb.add("a", "defn2")

    def test_redefine(self):
        cb = Codebook()
        cb.add("a", "old")
        cb.redefine("a", "new")
        assert cb.categories["a"].definition == "new"
        assert cb.version == 2

    def test_redefine_unknown_raises(self):
        cb = Codebook()
        with pytest.raises(ValueError):
            cb.redefine("nope", "x")

    def test_merge_basic(self):
        cb = Codebook()
        cb.add("a", "A", ("inc_a",), ("exc_a",))
        cb.add("b", "B", ("inc_b",), ("exc_b",))
        mapping = cb.merge(["a", "b"], "ab", "AB merged")
        assert mapping == {"a": "ab", "b": "ab"}
        assert "ab" in cb.categories
        assert "a" not in cb.categories
        # include/exclude concatenated
        ab = cb.categories["ab"]
        assert "inc_a" in ab.include
        assert "inc_b" in ab.include

    def test_merge_into_existing_other_name_raises(self):
        cb = Codebook()
        cb.add("a", "A")
        cb.add("b", "B")
        cb.add("c", "C")
        with pytest.raises(ValueError):
            cb.merge(["a", "b"], "c", "new")

    def test_merge_into_one_of_its_own_names_ok(self):
        cb = Codebook()
        cb.add("a", "A")
        cb.add("b", "B")
        # merging a,b into "a" is allowed because "a" is one of the merged names
        mapping = cb.merge(["a", "b"], "a", "merged into a")
        assert "a" in cb.categories
        assert "b" not in cb.categories

    def test_merge_unknown_raises(self):
        cb = Codebook()
        cb.add("a", "A")
        with pytest.raises(ValueError):
            cb.merge(["a", "z"], "new", "X")

    def test_merge_fewer_than_2_raises(self):
        cb = Codebook()
        cb.add("a", "A")
        with pytest.raises(ValueError):
            cb.merge(["a"], "b", "X")

    def test_merge_duplicate_in_list_raises(self):
        cb = Codebook()
        cb.add("a", "A")
        with pytest.raises(ValueError):
            cb.merge(["a", "a"], "b", "X")

    def test_split_basic(self):
        cb = Codebook()
        cb.add("ab", "both")
        mapping = cb.split("ab", ["a", "b"], ["defn A", "defn B"])
        # split returns {new_name: old_name} for each new target
        assert "ab" not in cb.categories
        assert "a" in cb.categories and "b" in cb.categories
        # mapping keys are the new names; values are the old source
        assert set(mapping.keys()) == {"a", "b"}
        assert all(v == "ab" for v in mapping.values())

    def test_split_into_existing_raises(self):
        cb = Codebook()
        cb.add("ab", "both")
        cb.add("a", "already here")
        with pytest.raises(ValueError):
            cb.split("ab", ["a", "b"], ["x", "y"])

    def test_split_fewer_than_2_raises(self):
        cb = Codebook()
        cb.add("ab", "both")
        with pytest.raises(ValueError):
            cb.split("ab", ["a"], ["defn"])

    def test_split_unknown_raises(self):
        cb = Codebook()
        with pytest.raises(ValueError):
            cb.split("nope", ["a", "b"], ["x", "y"])

    def test_split_duplicate_target_raises(self):
        cb = Codebook()
        cb.add("ab", "both")
        with pytest.raises(ValueError):
            cb.split("ab", ["a", "a"], ["x", "y"])

    def test_atomicity_merge_no_partial_state(self):
        cb = Codebook()
        cb.add("a", "A")
        cb.add("b", "B")
        cb.add("c", "C")
        v_before = cb.version
        with pytest.raises(ValueError):
            cb.merge(["a", "b"], "c", "new")  # c already exists
        # state unchanged
        assert cb.version == v_before
        assert "a" in cb.categories
        assert "b" in cb.categories

    def test_atomicity_split_no_partial_state(self):
        cb = Codebook()
        cb.add("ab", "both")
        cb.add("a", "already")
        v_before = cb.version
        with pytest.raises(ValueError):
            cb.split("ab", ["a", "b"], ["x", "y"])
        assert cb.version == v_before
        assert "ab" in cb.categories


# ---------------------------------------------------------------------------
# LabelMatrix
# ---------------------------------------------------------------------------

class TestLabelMatrix:
    def setup_method(self):
        self.cb = Codebook()
        self.cb.add("cat_a", "A")
        self.cb.add("cat_b", "B")
        self.lm = LabelMatrix(self.cb)

    def test_label_unknown_category_raises(self):
        with pytest.raises(ValueError):
            self.lm.label("t1", {"unknown_cat"})

    def test_label_bare_str_raises(self):
        with pytest.raises(TypeError):
            self.lm.label("t1", "cat_a")  # type: ignore

    def test_label_and_counts(self):
        self.lm.label("t1", {"cat_a"})
        self.lm.label("t2", {"cat_a", "cat_b"})
        c = self.lm.counts()
        assert c["cat_a"] == 2
        assert c["cat_b"] == 1

    def test_validate_raises_after_merge_without_remap(self):
        self.lm.label("t1", {"cat_a"})
        self.cb.merge(["cat_a", "cat_b"], "cat_ab", "merged")
        with pytest.raises(ValueError, match="call remap"):
            self.lm.validate()

    def test_remap_after_merge(self):
        self.lm.label("t1", {"cat_a"})
        mapping = self.cb.merge(["cat_a", "cat_b"], "cat_ab", "merged")
        self.lm.remap(mapping)
        self.lm.validate()  # should not raise
        c = self.lm.counts()
        assert c["cat_ab"] == 1

    def test_remap_after_split(self):
        # split returns {new_name: old_name}; build remap dict {old: chosen_new} manually
        cb2 = Codebook()
        cb2.add("src", "source")
        lm2 = LabelMatrix(cb2)
        lm2.label("t1", {"src"})
        m = cb2.split("src", ["dst1", "dst2"], ["D1", "D2"])
        # m == {"dst1": "src", "dst2": "src"} -> invert to pick one target for old rows
        remap_dict = {old: new for new, old in m.items() if old == "src"}
        # Last-wins: remap_dict = {"src": "dst2"}; apply it
        lm2.remap(remap_dict)
        lm2.validate()

    def test_rates_sorted_desc_then_name(self):
        self.lm.label("t1", {"cat_a", "cat_b"})
        self.lm.label("t2", {"cat_a"})
        rates = self.lm.rates()
        assert rates[0].category == "cat_a"
        assert rates[1].category == "cat_b"

    def test_rates_n_zero(self):
        # Empty matrix - n=0
        cb = Codebook()
        cb.add("x", "X")
        lm = LabelMatrix(cb)
        rates = lm.rates()
        assert len(rates) == 1
        r = rates[0]
        assert r.rate == 0.0
        assert r.low == 0.0
        assert r.high == 1.0

    def test_fail_rate(self):
        self.lm.label("t1", {"cat_a"})
        self.lm.label("t2", set())  # passing
        assert self.lm.fail_rate() == pytest.approx(0.5)

    def test_validate_called_by_counts(self):
        self.lm.label("t1", {"cat_a"})
        self.cb.merge(["cat_a", "cat_b"], "cat_ab", "merged")
        with pytest.raises(ValueError):
            self.lm.counts()

    def test_validate_called_by_rates(self):
        self.lm.label("t1", {"cat_a"})
        self.cb.merge(["cat_a", "cat_b"], "cat_ab", "merged")
        with pytest.raises(ValueError):
            self.lm.rates()

    def test_validate_called_by_fail_rate(self):
        self.lm.label("t1", {"cat_a"})
        self.cb.merge(["cat_a", "cat_b"], "cat_ab", "merged")
        with pytest.raises(ValueError):
            self.lm.fail_rate()


# ---------------------------------------------------------------------------
# Poststratification
# ---------------------------------------------------------------------------

class TestPoststratification:
    def setup_method(self):
        self.cb = Codebook()
        self.cb.add("cat_a", "A")
        self.lm = LabelMatrix(self.cb)
        # 6 std traces, 4 lux traces
        for i in range(6):
            seg = "std"
            self.lm.label(f"std_{i}", {"cat_a"} if i < 3 else set())
        for i in range(4):
            self.lm.label(f"lux_{i}", {"cat_a"} if i < 2 else set())
        self.stratum_of = lambda tid: "std" if tid.startswith("std") else "lux"

    def test_basic_estimate(self):
        # std rate = 3/6=0.5, lux rate = 2/4=0.5; weighted estimate = 0.5
        est = self.lm.poststratified_rate(
            "cat_a", self.stratum_of, {"std": 0.7, "lux": 0.3}
        )
        assert est == pytest.approx(0.5)

    def test_interval_clipped(self):
        lo, hi = self.lm.poststratified_interval(
            "cat_a", self.stratum_of, {"std": 0.7, "lux": 0.3}
        )
        assert 0.0 <= lo <= hi <= 1.0

    def test_negative_weight_raises(self):
        with pytest.raises(ValueError):
            self.lm.poststratified_rate(
                "cat_a", self.stratum_of, {"std": 1.5, "lux": -0.5}
            )

    def test_nan_weight_raises(self):
        with pytest.raises(ValueError):
            self.lm.poststratified_rate(
                "cat_a", self.stratum_of, {"std": float("nan"), "lux": 0.5}
            )

    def test_shares_not_summing_to_one_raises(self):
        with pytest.raises(ValueError, match="sum to 1"):
            self.lm.poststratified_rate(
                "cat_a", self.stratum_of, {"std": 0.6, "lux": 0.3}
            )

    def test_reviewed_stratum_missing_from_shares_raises(self):
        with pytest.raises(ValueError):
            self.lm.poststratified_rate(
                "cat_a", self.stratum_of, {"std": 1.0}
            )

    def test_zero_weight_stratum_with_no_traces_ok(self):
        # "inv" has zero weight but no traces -> allowed
        est = self.lm.poststratified_rate(
            "cat_a", self.stratum_of, {"std": 0.7, "lux": 0.3, "inv": 0.0}
        )
        assert 0.0 <= est <= 1.0

    def test_validate_called(self):
        cb2 = Codebook()
        cb2.add("x", "X")
        lm2 = LabelMatrix(cb2)
        lm2.label("t1", {"x"})
        cb2.add("y", "Y")
        cb2.merge(["x", "y"], "xy", "merged")
        with pytest.raises(ValueError):
            lm2.poststratified_rate(
                "xy", lambda _: "s", {"s": 1.0}
            )


# ---------------------------------------------------------------------------
# Saturation
# ---------------------------------------------------------------------------

class TestSaturation:
    def test_window_lt_1_raises(self):
        with pytest.raises(ValueError):
            saturation([("t1", {"a"})], window=0)

    def test_all_pass_raises(self):
        with pytest.raises(ValueError, match="vacuous"):
            saturation([("t1", set()), ("t2", set())])

    def test_basic_not_saturated(self):
        labels = [(f"t{i}", {"cat_x"}) for i in range(50)]
        reviewed, distinct, since, saturated = saturation(labels, window=20, minimum=100)
        assert reviewed == 50
        assert not saturated

    def test_saturated_at_minimum(self):
        # 100 traces: first 10 introduce cat, rest are passes
        labels = [(f"t{i}", {"cat_x"} if i == 0 else set()) for i in range(100)]
        reviewed, distinct, since, saturated = saturation(labels, window=20, minimum=100)
        assert saturated
        assert since == 99  # 99 traces after the first (new cat at i=0)

    def test_since_last_new_at_19(self):
        # 1 new cat at position 0, then 19 passes -> since=19, not saturated (window=20)
        labels = [("t0", {"a"})] + [(f"t{i}", set()) for i in range(1, 20)]
        _, _, since, saturated = saturation(labels, window=20, minimum=0)
        assert since == 19
        assert not saturated

    def test_since_last_new_at_20(self):
        labels = [("t0", {"a"})] + [(f"t{i}", set()) for i in range(1, 21)]
        _, _, since, saturated = saturation(labels, window=20, minimum=0)
        assert since == 20
        assert saturated

    def test_since_last_new_at_21(self):
        labels = [("t0", {"a"})] + [(f"t{i}", set()) for i in range(1, 22)]
        _, _, since, saturated = saturation(labels, window=20, minimum=0)
        assert since == 21
        assert saturated

    def test_passing_traces_count_toward_window(self):
        # New cats at 0, then 5 passes, then new cat, then 20 more passes
        labels = (
            [("t0", {"a"})]
            + [(f"tp{i}", set()) for i in range(5)]
            + [("t_new", {"b"})]
            + [(f"tf{i}", set()) for i in range(20)]
        )
        _, distinct, since, saturated = saturation(labels, window=20, minimum=0)
        assert distinct == 2
        assert since == 20
        assert saturated

    def test_new_cat_resets_since(self):
        labels = (
            [("t0", {"a"})]
            + [(f"t{i}", set()) for i in range(10)]
            + [("tnew", {"b"})]
        )
        _, _, since, _ = saturation(labels, window=20, minimum=0)
        assert since == 0

    def test_minimum_not_reached_no_saturate(self):
        labels = [("t0", {"a"})] + [(f"t{i}", set()) for i in range(25)]
        _, _, _, saturated = saturation(labels, window=20, minimum=100)
        assert not saturated


# ---------------------------------------------------------------------------
# first_failure_counts
# ---------------------------------------------------------------------------

class TestFirstFailureCounts:
    def test_basic(self):
        anns = [
            Annotation("t1", False, "", "sql"),
            Annotation("t2", False, "", "answer"),
            Annotation("t3", True, "", None),
        ]
        counts = first_failure_counts(anns, ["sql", "answer", "format"])
        assert counts["sql"] == 1
        assert counts["answer"] == 1
        assert counts["format"] == 0

    def test_unknown_stage_raises(self):
        anns = [Annotation("t1", False, "", "unknown_stage")]
        with pytest.raises(ValueError, match="Unknown stage"):
            first_failure_counts(anns, ["sql", "answer"])

    def test_failing_no_stage_raises(self):
        anns = [Annotation("t1", False, "", None)]
        with pytest.raises(ValueError, match="no stage"):
            first_failure_counts(anns, ["sql"])


# ---------------------------------------------------------------------------
# Triage
# ---------------------------------------------------------------------------

class TestTriage:
    def test_guardrail_objective_gives_code_check(self):
        inp = TriageInput(0.01, 2, guardrail=True, objective=True,
                          will_iterate=False, obvious_fix=False,
                          fix_applied_and_persists=False)
        assert triage(inp) == Action.CODE_CHECK

    def test_guardrail_subjective_gives_judge(self):
        inp = TriageInput(0.01, 2, guardrail=True, objective=False,
                          will_iterate=False, obvious_fix=False,
                          fix_applied_and_persists=False)
        assert triage(inp) == Action.JUDGE

    def test_guardrail_regardless_of_will_iterate(self):
        # guardrail ignores will_iterate
        for wi in [True, False]:
            inp = TriageInput(0.5, 5, guardrail=True, objective=True,
                              will_iterate=wi, obvious_fix=True,
                              fix_applied_and_persists=False)
            assert triage(inp) == Action.CODE_CHECK

    def test_guardrail_regardless_of_fix_applied(self):
        for fa in [True, False]:
            inp = TriageInput(0.5, 5, guardrail=True, objective=False,
                              will_iterate=True, obvious_fix=True,
                              fix_applied_and_persists=fa)
            assert triage(inp) == Action.JUDGE

    def test_obvious_fix_not_applied(self):
        inp = TriageInput(0.1, 3, guardrail=False, objective=True,
                          will_iterate=True, obvious_fix=True,
                          fix_applied_and_persists=False)
        assert triage(inp) == Action.FIX

    def test_obvious_fix_applied_persists_no_fix(self):
        inp = TriageInput(0.1, 3, guardrail=False, objective=True,
                          will_iterate=True, obvious_fix=True,
                          fix_applied_and_persists=True)
        # falls through to worth_it check
        assert triage(inp) in {Action.CODE_CHECK, Action.JUDGE, Action.DEFER}

    def test_rate_exactly_005_severity_3_will_iterate(self):
        # rate == min_rate boundary -> worth_it = True
        inp = TriageInput(0.05, 3, guardrail=False, objective=True,
                          will_iterate=True, obvious_fix=False,
                          fix_applied_and_persists=False)
        assert triage(inp) == Action.CODE_CHECK

    def test_rate_below_005_severity_3_will_iterate_defers(self):
        inp = TriageInput(0.049, 3, guardrail=False, objective=True,
                          will_iterate=True, obvious_fix=False,
                          fix_applied_and_persists=False)
        assert triage(inp) == Action.DEFER

    def test_severity_exactly_4_rate_low(self):
        # severity == 4 -> worth_it even with low rate
        inp = TriageInput(0.001, 4, guardrail=False, objective=False,
                          will_iterate=True, obvious_fix=False,
                          fix_applied_and_persists=False)
        assert triage(inp) == Action.JUDGE

    def test_severity_3_rate_low_defers(self):
        inp = TriageInput(0.001, 3, guardrail=False, objective=False,
                          will_iterate=True, obvious_fix=False,
                          fix_applied_and_persists=False)
        assert triage(inp) == Action.DEFER

    def test_not_will_iterate_always_defers(self):
        inp = TriageInput(0.99, 5, guardrail=False, objective=True,
                          will_iterate=False, obvious_fix=False,
                          fix_applied_and_persists=False)
        assert triage(inp) == Action.DEFER

    def test_objective_true_gives_code_check(self):
        inp = TriageInput(0.1, 3, guardrail=False, objective=True,
                          will_iterate=True, obvious_fix=False,
                          fix_applied_and_persists=False)
        assert triage(inp) == Action.CODE_CHECK

    def test_objective_false_gives_judge(self):
        inp = TriageInput(0.1, 3, guardrail=False, objective=False,
                          will_iterate=True, obvious_fix=False,
                          fix_applied_and_persists=False)
        assert triage(inp) == Action.JUDGE


# ---------------------------------------------------------------------------
# priority
# ---------------------------------------------------------------------------

class TestPriority:
    def test_basic(self):
        assert priority(0.1, 5) == pytest.approx(0.5)

    def test_zero_rate(self):
        assert priority(0.0, 5) == pytest.approx(0.0)
