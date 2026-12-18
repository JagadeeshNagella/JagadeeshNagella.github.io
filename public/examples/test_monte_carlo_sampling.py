"""
Tests for monte_carlo_sampling.py.
pytest, no fixtures beyond capsys.
"""

import pytest
from monte_carlo_sampling import (
    sim_detection_power,
    sim_rank_stability,
    sim_saturation_power,
    sim_reviewer_noise,
    sim_sampling_comparison,
)


# ---------------------------------------------------------------------------
# sim_detection_power
# ---------------------------------------------------------------------------

def test_detection_power_in_range():
    result = sim_detection_power(prevalence=0.1, n=50)
    assert 0.0 <= result <= 1.0


def test_detection_power_matches_analytic():
    p, n = 0.134, 100
    analytic = 1 - (1 - p) ** n
    simulated = sim_detection_power(p, n, trials=20_000, seed=42)
    assert abs(simulated - analytic) < 0.02


def test_detection_power_zero_prevalence():
    assert sim_detection_power(0.0, 100) == 0.0


def test_detection_power_full_prevalence():
    assert sim_detection_power(1.0, 100) == 1.0


def test_detection_power_determinism():
    r1 = sim_detection_power(0.1, 50, seed=7)
    r2 = sim_detection_power(0.1, 50, seed=7)
    assert r1 == r2


def test_detection_power_different_seed():
    r1 = sim_detection_power(0.1, 50, seed=1)
    r2 = sim_detection_power(0.1, 50, seed=999)
    # With enough trials these should differ (extremely unlikely to match)
    assert r1 != r2


# ---------------------------------------------------------------------------
# sim_rank_stability
# ---------------------------------------------------------------------------

def test_rank_stability_in_range():
    modes = [(0.5, 3), (0.1, 2), (0.01, 1), (0.3, 1)]
    result = sim_rank_stability(modes, n=100)
    assert 0.0 <= result <= 1.0


def test_rank_stability_high_separation():
    # Very different prevalences → top-3 almost always correctly identified
    modes = [(0.5, 1), (0.1, 1), (0.05, 1), (0.005, 1)]
    result = sim_rank_stability(modes, n=100, trials=5_000)
    assert result > 0.8


def test_rank_stability_determinism():
    modes = [(0.5, 1), (0.1, 1), (0.05, 1), (0.005, 1)]
    r1 = sim_rank_stability(modes, n=50, seed=42)
    r2 = sim_rank_stability(modes, n=50, seed=42)
    assert r1 == r2


def test_rank_stability_needs_3_modes():
    with pytest.raises(ValueError):
        sim_rank_stability([(0.5, 1), (0.1, 1)], n=50)


# ---------------------------------------------------------------------------
# sim_saturation_power
# ---------------------------------------------------------------------------

def test_saturation_power_returns_two_floats():
    result = sim_saturation_power([0.3, 0.2, 0.15, 0.1, 0.05], trials=200)
    assert len(result) == 2
    mean_sat, p_sat = result
    assert isinstance(mean_sat, float)
    assert isinstance(p_sat, float)


def test_saturation_power_values_in_range():
    mean_sat, p_sat = sim_saturation_power([0.3, 0.2, 0.1], trials=200)
    assert mean_sat > 0
    assert 0.0 <= p_sat <= 1.0


def test_saturation_power_high_prevalence():
    # All categories very common → should saturate quickly, well before 100
    mean_sat, p_sat = sim_saturation_power([0.9, 0.85, 0.8], trials=500, seed=42)
    assert p_sat > 0.7


def test_saturation_power_determinism():
    r1 = sim_saturation_power([0.3, 0.2, 0.1], trials=100, seed=99)
    r2 = sim_saturation_power([0.3, 0.2, 0.1], trials=100, seed=99)
    assert r1 == r2


# ---------------------------------------------------------------------------
# sim_reviewer_noise
# ---------------------------------------------------------------------------

def test_reviewer_noise_returns_three_floats():
    result = sim_reviewer_noise(true_rate=0.2, n=50, error_rate=0.05)
    assert len(result) == 3
    mean_est, ci_half, bias = result
    assert isinstance(mean_est, float)
    assert isinstance(ci_half, float)
    assert isinstance(bias, float)


def test_reviewer_noise_zero_error_rate_unbiased():
    # With no flips, mean estimate should equal true_rate closely
    mean_est, _ci, bias = sim_reviewer_noise(true_rate=0.3, n=200, error_rate=0.0, trials=10_000)
    assert abs(bias) < 0.02
    assert abs(mean_est - 0.3) < 0.02


def test_reviewer_noise_half_rate_dominates():
    # At error_rate=0.5, flips are uniform noise → estimated rate ≈ 0.5 regardless of true_rate
    for true_rate in (0.1, 0.9):
        mean_est, _ci, _bias = sim_reviewer_noise(
            true_rate=true_rate, n=500, error_rate=0.5, trials=5_000, seed=42
        )
        assert abs(mean_est - 0.5) < 0.05, f"true_rate={true_rate}: mean_est={mean_est}"


def test_reviewer_noise_determinism():
    r1 = sim_reviewer_noise(0.2, 50, 0.1, seed=7)
    r2 = sim_reviewer_noise(0.2, 50, 0.1, seed=7)
    assert r1 == r2


# ---------------------------------------------------------------------------
# sim_sampling_comparison
# ---------------------------------------------------------------------------

def test_sampling_comparison_returns_correct_shape():
    sp = {"std": 0.1, "luxury": 0.25, "investor": 0.4}
    result = sim_sampling_comparison(sp, n_sample=100)
    assert "random" in result
    assert "stratified" in result
    for key in ("random", "stratified"):
        assert "mean_mse" in result[key]
        assert "mean_abs_error" in result[key]


def test_sampling_comparison_stratified_lower_mse():
    # Strata with very different rates → stratified should win on MSE
    sp = {"std": 0.05, "luxury": 0.30, "investor": 0.60}
    result = sim_sampling_comparison(sp, n_sample=100, trials=1_000, seed=42)
    assert result["stratified"]["mean_mse"] < result["random"]["mean_mse"]


def test_sampling_comparison_determinism():
    sp = {"std": 0.1, "luxury": 0.3, "investor": 0.5}
    r1 = sim_sampling_comparison(sp, n_sample=50, trials=100, seed=11)
    r2 = sim_sampling_comparison(sp, n_sample=50, trials=100, seed=11)
    assert r1 == r2
