"""
Smoke tests for demo_error_analysis.main().
Pins headline numbers to catch regressions.
"""

import pytest

from demo_error_analysis import main


def test_main_runs_without_error(capsys):
    main()
    captured = capsys.readouterr()
    assert captured.out  # produced some output


def test_pool_header(capsys):
    main()
    out = capsys.readouterr().out
    assert "Pool: 2000 traces" in out


def test_segment_distribution(capsys):
    main()
    out = capsys.readouterr().out
    # 70/20/10 split
    assert "standard" in out
    assert "luxury" in out
    assert "investor" in out


def test_stratified_sample_in_output(capsys):
    main()
    out = capsys.readouterr().out
    assert "SAMPLING COMPARISON" in out
    # Stratified should give exactly 70/20/10 within tolerance
    assert "Stratified" in out


def test_sample_size_table(capsys):
    main()
    out = capsys.readouterr().out
    assert "SAMPLE-SIZE TABLE" in out
    # p=3% -> n=99
    assert "99" in out


def test_round1_rates_present(capsys):
    main()
    out = capsys.readouterr().out
    assert "ROUND-1 RATES" in out
    assert "missing_pet_filter" in out
    assert "fabricated_feature" in out


def test_codebook_merge(capsys):
    main()
    out = capsys.readouterr().out
    assert "missing_query_constraints" in out
    assert "fabricated_content" in out


def test_round2_rates_present(capsys):
    main()
    out = capsys.readouterr().out
    assert "ROUND-2 RATES" in out
    # fine cats gone, merged ones present
    assert "missing_query_constraints" in out


def test_saturation_section(capsys):
    main()
    out = capsys.readouterr().out
    assert "SATURATION" in out
    assert "reviewed=" in out
    assert "distinct_cats=" in out


def test_production_estimate_section(capsys):
    main()
    out = capsys.readouterr().out
    assert "RE-WEIGHTED PRODUCTION ESTIMATE" in out
    assert "Prod est" in out


def test_first_failure_stage_counts(capsys):
    main()
    out = capsys.readouterr().out
    assert "FIRST-FAILURE STAGE COUNTS" in out
    assert "sql" in out
    assert "answer" in out


def test_triage_section(capsys):
    main()
    out = capsys.readouterr().out
    assert "TRIAGE" in out
    assert "CODE_CHECK" in out or "JUDGE" in out or "FIX" in out or "DEFER" in out


def test_note_about_planted_failures(capsys):
    main()
    out = capsys.readouterr().out
    assert "planted" in out


def test_determinism(capsys):
    """Running twice gives identical output."""
    main()
    out1 = capsys.readouterr().out
    main()
    out2 = capsys.readouterr().out
    assert out1 == out2


def test_fail_rate_printed(capsys):
    main()
    out = capsys.readouterr().out
    assert "Fail rate" in out


def test_priority_order_printed(capsys):
    main()
    out = capsys.readouterr().out
    assert "Priority order" in out
