"""Tests for RiskPolicy — risk band interpretation and rate computations."""
from __future__ import annotations

import pytest

from app.controller.risk_policy import DEFAULT_RISK_POLICY, RISK_POLICY_VERSION, RiskPolicy


class TestRiskBandClassification:
    def test_score_above_critical_returns_reduce_high(self) -> None:
        assert DEFAULT_RISK_POLICY.get_action_for_score(0.95) == "reduce_high"

    def test_score_at_critical_returns_reduce_high(self) -> None:
        assert DEFAULT_RISK_POLICY.get_action_for_score(0.70) == "reduce_high"

    def test_score_above_elevated_returns_reduce_low(self) -> None:
        # 0.60 is >= 0.45 and < 0.70
        assert DEFAULT_RISK_POLICY.get_action_for_score(0.60) == "reduce_low"

    def test_score_at_elevated_returns_reduce_low(self) -> None:
        assert DEFAULT_RISK_POLICY.get_action_for_score(0.45) == "reduce_low"

    def test_score_above_watch_returns_hold(self) -> None:
        # 0.40 is >= 0.30 and < 0.45
        assert DEFAULT_RISK_POLICY.get_action_for_score(0.40) == "hold"

    def test_score_at_watch_returns_hold(self) -> None:
        assert DEFAULT_RISK_POLICY.get_action_for_score(0.30) == "hold"

    def test_score_below_watch_returns_recover_candidate(self) -> None:
        assert DEFAULT_RISK_POLICY.get_action_for_score(0.10) == "recover_candidate"

    def test_score_zero_returns_recover_candidate(self) -> None:
        assert DEFAULT_RISK_POLICY.get_action_for_score(0.0) == "recover_candidate"

    def test_score_one_returns_reduce_high(self) -> None:
        assert DEFAULT_RISK_POLICY.get_action_for_score(1.0) == "reduce_high"

    def test_invalid_score_raises(self) -> None:
        with pytest.raises(ValueError):
            DEFAULT_RISK_POLICY.get_action_for_score(1.1)
        with pytest.raises(ValueError):
            DEFAULT_RISK_POLICY.get_action_for_score(-0.1)
        with pytest.raises(ValueError):
            DEFAULT_RISK_POLICY.get_action_for_score(float("nan"))
        with pytest.raises(ValueError):
            DEFAULT_RISK_POLICY.get_action_for_score(float("inf"))


class TestComputeReducedRate:
    def test_compute_reduced_rate_high_band(self) -> None:
        # 20% reduction: 100 * (1 - 0.20) = 80
        result = DEFAULT_RISK_POLICY.compute_reduced_rate(100.0, "reduce_high", 100.0)
        assert abs(result - 80.0) < 0.001

    def test_compute_reduced_rate_low_band(self) -> None:
        # 10% reduction: 100 * (1 - 0.10) = 90
        result = DEFAULT_RISK_POLICY.compute_reduced_rate(100.0, "reduce_low", 100.0)
        assert abs(result - 90.0) < 0.001

    def test_compute_reduced_rate_clamped_at_floor(self) -> None:
        # Baseline=100, floor=25. Current=30, 20% reduction → 24, should clamp to 25
        result = DEFAULT_RISK_POLICY.compute_reduced_rate(30.0, "reduce_high", 100.0)
        assert abs(result - 25.0) < 0.001

    def test_compute_reduced_rate_cannot_exceed_baseline(self) -> None:
        # Even if baseline is high, reduced rate doesn't exceed baseline ceiling
        result = DEFAULT_RISK_POLICY.compute_reduced_rate(100.0, "reduce_low", 100.0)
        assert result <= 100.0

    def test_compute_reduced_rate_invalid_action_raises(self) -> None:
        with pytest.raises(ValueError):
            DEFAULT_RISK_POLICY.compute_reduced_rate(100.0, "hold", 100.0)

    def test_compute_reduced_rate_multiple_reductions(self) -> None:
        """Successive 20% reductions from 100 converge toward the floor."""
        policy = DEFAULT_RISK_POLICY
        rate = 100.0
        baseline = 100.0
        for _ in range(20):
            rate = policy.compute_reduced_rate(rate, "reduce_high", baseline)
        # After 20 reductions of 20%, must be clamped at floor (25% of 100 = 25)
        assert rate >= baseline * policy.min_rate_factor - 0.001


class TestComputeRecoveryRate:
    def test_compute_recovery_rate(self) -> None:
        # From 50 RPS with baseline 100: recovery adds 10% of 100 = 10, so 60
        result = DEFAULT_RISK_POLICY.compute_recovery_rate(50.0, 100.0)
        assert abs(result - 60.0) < 0.001

    def test_compute_recovery_rate_clamped_at_baseline(self) -> None:
        # From 98 RPS with baseline 100: would go to 108, clamped to 100
        result = DEFAULT_RISK_POLICY.compute_recovery_rate(98.0, 100.0)
        assert abs(result - 100.0) < 0.001

    def test_compute_recovery_rate_already_at_floor(self) -> None:
        # From floor (25) recovery adds 10% of baseline (10) → 35
        result = DEFAULT_RISK_POLICY.compute_recovery_rate(25.0, 100.0)
        assert abs(result - 35.0) < 0.001


class TestRiskPolicyVersion:
    def test_policy_version_is_set(self) -> None:
        assert DEFAULT_RISK_POLICY.version == RISK_POLICY_VERSION
        assert DEFAULT_RISK_POLICY.version == "v1-trd-defaults-proposed"

    def test_custom_policy_preserves_bands(self) -> None:
        policy = RiskPolicy(band_critical=0.80, band_elevated=0.50, band_watch=0.35)
        assert policy.get_action_for_score(0.80) == "reduce_high"
        assert policy.get_action_for_score(0.50) == "reduce_low"
        assert policy.get_action_for_score(0.35) == "hold"
        assert policy.get_action_for_score(0.34) == "recover_candidate"
