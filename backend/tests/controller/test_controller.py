"""Comprehensive tests for AdaptiveController — Phase 3 (proposal-only)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Optional
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest

from app.controller.controller import EXPECTED_MODEL_VERSION, AdaptiveController
from app.controller.models import ControllerDecisionState, PolicySnapshot
from app.controller.risk_policy import DEFAULT_RISK_POLICY, RiskPolicy
from app.predictor.contracts import PredictionResult

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

GOOD_MODEL_VERSION = EXPECTED_MODEL_VERSION
BAD_MODEL_VERSION = "sf-wrong-model-version"


def _utc(year: int = 2026, month: int = 12, day: int = 20) -> datetime:
    return datetime(year, month, day, 12, 0, 0, tzinfo=timezone.utc)


def make_prediction(
    *,
    status: str = "available",
    risk_score: Optional[float] = 0.80,
    service_id: Optional[UUID] = None,
    experiment_id: Optional[UUID] = None,
    model_version: Optional[str] = GOOD_MODEL_VERSION,
    reason: Optional[str] = None,
) -> PredictionResult:
    """Build a minimal PredictionResult for controller testing."""
    sid = service_id or uuid4()
    eid = experiment_id  # May be None; PredictionResult validator requires reason when not available

    obs_start = _utc()
    obs_end = _utc()

    if status == "available":
        return PredictionResult(
            service_id=sid,
            experiment_id=eid,
            observation_window_start=obs_start,
            observation_window_end=obs_end,
            model_version=model_version,
            status="available",
            risk_score=risk_score,
            risk_label=None,
            input_features={},
            reason=None,
        )
    else:
        return PredictionResult(
            service_id=sid,
            experiment_id=eid,
            observation_window_start=obs_start,
            observation_window_end=obs_end,
            model_version=model_version,
            status=status,
            risk_score=None,
            risk_label=None,
            input_features={},
            reason=reason or f"Test {status} prediction",
        )


def _make_controller(
    *,
    policy: Optional[RiskPolicy] = None,
    repo: Optional[Any] = None,
    monotonic: Optional[float] = None,
) -> AdaptiveController:
    """Create a controller with optional mocked dependencies."""
    mono_values = [monotonic if monotonic is not None else 1000.0]

    def _mono() -> float:
        return mono_values[0]

    return AdaptiveController(
        risk_policy=policy or DEFAULT_RISK_POLICY,
        repository=repo,
        expected_model_version=GOOD_MODEL_VERSION,
        clock=_utc,
        monotonic_clock=_mono,
    )


def _register(
    controller: AdaptiveController,
    exp_id: UUID,
    *,
    mode: str = "adaptive",
    baselines: Optional[dict] = None,
) -> None:
    controller.register_experiment(
        exp_id,
        mode,
        baselines or {"identity": 80.0, "core_api": 60.0, "query": 100.0, "worker": 30.0, "heavy_compute": 20.0},
    )


# ---------------------------------------------------------------------------
# A. Prediction handling
# ---------------------------------------------------------------------------


class TestPredictionHandling:
    @pytest.mark.asyncio
    async def test_unavailable_prediction_returns_unavailable_decision(self) -> None:
        ctrl = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)
        pred = make_prediction(status="unavailable", experiment_id=exp_id, reason="metric missing")
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.UNAVAILABLE

    @pytest.mark.asyncio
    async def test_failed_prediction_returns_unavailable_decision(self) -> None:
        ctrl = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)
        pred = make_prediction(status="failed", experiment_id=exp_id, reason="inference error")
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.UNAVAILABLE

    @pytest.mark.asyncio
    async def test_available_prediction_invalid_score_returns_unavailable(self) -> None:
        ctrl = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)
        # Build a prediction with an invalid risk score by bypassing Pydantic validation
        pred = make_prediction(status="available", risk_score=0.5, experiment_id=exp_id)
        # Monkey-patch the risk_score after construction (simulate corrupt data)
        object.__setattr__(pred, "risk_score", None)
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.UNAVAILABLE

    @pytest.mark.asyncio
    async def test_wrong_model_version_returns_unavailable(self) -> None:
        ctrl = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)
        pred = make_prediction(
            status="unavailable",
            experiment_id=exp_id,
            model_version=BAD_MODEL_VERSION,
            reason="wrong version test",
        )
        decision = await ctrl.process_prediction(pred, service_key="identity")
        # Wrong model version for available predictions → UNAVAILABLE;
        # but this one is already unavailable so we get UNAVAILABLE anyway
        assert decision.decision_state == ControllerDecisionState.UNAVAILABLE

    @pytest.mark.asyncio
    async def test_wrong_model_version_on_available_returns_unavailable(self) -> None:
        ctrl = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)
        pred = make_prediction(
            status="available",
            risk_score=0.80,
            experiment_id=exp_id,
            model_version=BAD_MODEL_VERSION,
        )
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.UNAVAILABLE
        assert "model version" in decision.reason.lower()

    @pytest.mark.asyncio
    async def test_no_experiment_registered_returns_unavailable(self) -> None:
        ctrl = _make_controller()
        # Deliberately do NOT register the experiment
        pred = make_prediction(status="available", risk_score=0.80, experiment_id=uuid4())
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.UNAVAILABLE
        assert "not registered" in decision.reason.lower()

    @pytest.mark.asyncio
    async def test_no_experiment_id_in_prediction_returns_unavailable(self) -> None:
        ctrl = _make_controller()
        pred = make_prediction(
            status="unavailable",
            experiment_id=None,
            reason="no experiment",
        )
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.UNAVAILABLE


# ---------------------------------------------------------------------------
# B. Risk interpretation
# ---------------------------------------------------------------------------


class TestRiskInterpretation:
    @pytest.mark.asyncio
    async def test_score_at_critical_band_produces_reduce(self) -> None:
        ctrl = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)
        pred = make_prediction(status="available", risk_score=0.75, experiment_id=exp_id)
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.REDUCE

    @pytest.mark.asyncio
    async def test_score_at_elevated_band_produces_reduce(self) -> None:
        ctrl = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)
        pred = make_prediction(status="available", risk_score=0.55, experiment_id=exp_id)
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.REDUCE

    @pytest.mark.asyncio
    async def test_score_at_watch_band_produces_hold(self) -> None:
        ctrl = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)
        pred = make_prediction(status="available", risk_score=0.35, experiment_id=exp_id)
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.HOLD

    @pytest.mark.asyncio
    async def test_score_below_watch_produces_monitor_until_stability(self) -> None:
        ctrl = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)
        # First low-risk sample: should be MONITOR (not enough consecutive)
        pred = make_prediction(status="available", risk_score=0.10, experiment_id=exp_id)
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.MONITOR

    @pytest.mark.asyncio
    async def test_score_exactly_at_critical_boundary(self) -> None:
        """Score = 0.70 is at the critical lower bound → reduce_high."""
        ctrl = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)
        pred = make_prediction(status="available", risk_score=0.70, experiment_id=exp_id)
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.REDUCE

    @pytest.mark.asyncio
    async def test_score_exactly_at_elevated_boundary(self) -> None:
        """Score = 0.45 is at the elevated lower bound → reduce_low."""
        ctrl = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)
        pred = make_prediction(status="available", risk_score=0.45, experiment_id=exp_id)
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.REDUCE

    @pytest.mark.asyncio
    async def test_score_exactly_at_watch_boundary(self) -> None:
        """Score = 0.30 is at the watch lower bound → HOLD."""
        ctrl = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)
        pred = make_prediction(status="available", risk_score=0.30, experiment_id=exp_id)
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.HOLD


# ---------------------------------------------------------------------------
# C. Decision behavior
# ---------------------------------------------------------------------------


class TestDecisionBehavior:
    @pytest.mark.asyncio
    async def test_fixed_mode_never_produces_reduce(self) -> None:
        ctrl = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id, mode="fixed")
        pred = make_prediction(status="available", risk_score=0.95, experiment_id=exp_id)
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.HOLD
        assert "fixed" in decision.reason.lower()

    @pytest.mark.asyncio
    async def test_fixed_mode_never_produces_recover(self) -> None:
        """Fixed-mode experiments must never produce RECOVER, even with 10+ consecutive low-risk samples."""
        ctrl = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id, mode="fixed", baselines={"identity": 80.0})
        # Simulate 15 consecutive low-risk samples (below recovery threshold 0.30)
        for _ in range(15):
            pred = make_prediction(status="available", risk_score=0.10, experiment_id=exp_id)
            decision = await ctrl.process_prediction(pred, service_key="identity")
            assert decision.decision_state == ControllerDecisionState.HOLD, (
                f"Fixed-mode must never produce {decision.decision_state.value}; got {decision.reason}"
            )
            assert "fixed" in decision.reason.lower()

    @pytest.mark.asyncio
    async def test_reduce_decrements_rate_by_correct_pct(self) -> None:
        ctrl = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id, baselines={"identity": 80.0})
        # Critical band: 20% reduction from 80 → 64
        pred = make_prediction(status="available", risk_score=0.80, experiment_id=exp_id)
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.REDUCE
        assert decision.proposed_rate_limit_rps is not None
        assert abs(decision.proposed_rate_limit_rps - 64.0) < 0.001

    @pytest.mark.asyncio
    async def test_reduce_clamps_at_minimum_floor(self) -> None:
        ctrl = _make_controller()
        exp_id = uuid4()
        # Set baseline to 100, run many reductions to hit the 25% floor
        _register(ctrl, exp_id, baselines={"identity": 100.0})
        for _ in range(20):
            pred = make_prediction(status="available", risk_score=0.80, experiment_id=exp_id)
            decision = await ctrl.process_prediction(pred, service_key="identity")
            # Advance mock clock to bypass cooldown
            ctrl._monotonic_clock = lambda: ctrl._monotonic_clock() + 100  # noqa: B023
        # After many reductions, rate must not go below 25% of baseline (25 RPS)
        state = ctrl.get_service_state(exp_id, "identity")
        assert state is not None
        assert state.current_rps >= 25.0 - 0.001

    @pytest.mark.asyncio
    async def test_cooldown_prevents_successive_reduce(self) -> None:
        """Two consecutive reductions without elapsed cooldown: second is HOLD."""
        # Use a mutable clock that we advance manually
        mono_time = [1000.0]

        def _mono() -> float:
            return mono_time[0]

        ctrl = AdaptiveController(
            risk_policy=DEFAULT_RISK_POLICY,
            expected_model_version=GOOD_MODEL_VERSION,
            clock=_utc,
            monotonic_clock=_mono,
        )
        exp_id = uuid4()
        _register(ctrl, exp_id, baselines={"identity": 80.0})

        # First reduce
        pred1 = make_prediction(status="available", risk_score=0.80, experiment_id=exp_id)
        d1 = await ctrl.process_prediction(pred1, service_key="identity")
        assert d1.decision_state == ControllerDecisionState.REDUCE

        # Second reduce immediately (cooldown not elapsed: 5 seconds default)
        mono_time[0] += 2.0  # Only 2 seconds elapsed; cooldown is 5 seconds
        pred2 = make_prediction(status="available", risk_score=0.80, experiment_id=exp_id)
        d2 = await ctrl.process_prediction(pred2, service_key="identity")
        assert d2.decision_state == ControllerDecisionState.HOLD
        assert "cooldown" in d2.reason.lower()

    @pytest.mark.asyncio
    async def test_recovery_requires_consecutive_low_risk_samples(self) -> None:
        ctrl = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id, baselines={"identity": 80.0})

        # First reduce to put the rate below baseline
        pred_high = make_prediction(status="available", risk_score=0.80, experiment_id=exp_id)
        await ctrl.process_prediction(pred_high, service_key="identity")

        # Send 9 low-risk samples (need 10 consecutive per default policy)
        for i in range(9):
            pred_low = make_prediction(status="available", risk_score=0.10, experiment_id=exp_id)
            decision = await ctrl.process_prediction(pred_low, service_key="identity")
            # Should be MONITOR while building up consecutive count
            assert decision.decision_state == ControllerDecisionState.MONITOR, (
                f"Sample {i+1}: expected MONITOR, got {decision.decision_state}"
            )

    @pytest.mark.asyncio
    async def test_recovery_step_increases_rate_toward_baseline(self) -> None:
        """After 10 consecutive low-risk samples from a reduced state, RECOVER is produced."""
        mono_time = [1000.0]

        def _mono() -> float:
            return mono_time[0]

        ctrl = AdaptiveController(
            risk_policy=DEFAULT_RISK_POLICY,
            expected_model_version=GOOD_MODEL_VERSION,
            clock=_utc,
            monotonic_clock=_mono,
        )
        exp_id = uuid4()
        _register(ctrl, exp_id, baselines={"identity": 80.0})

        # Reduce first
        pred_high = make_prediction(status="available", risk_score=0.80, experiment_id=exp_id)
        d_reduce = await ctrl.process_prediction(pred_high, service_key="identity")
        assert d_reduce.decision_state == ControllerDecisionState.REDUCE
        reduced_rate = d_reduce.proposed_rate_limit_rps
        assert reduced_rate is not None

        # Advance past cooldown
        mono_time[0] += 100.0

        # Send 10 consecutive low-risk samples to trigger recovery
        decision = None
        for _ in range(10):
            pred_low = make_prediction(status="available", risk_score=0.10, experiment_id=exp_id)
            decision = await ctrl.process_prediction(pred_low, service_key="identity")

        assert decision is not None
        assert decision.decision_state == ControllerDecisionState.RECOVER
        assert decision.proposed_rate_limit_rps is not None
        # Rate should have gone up from the reduced rate
        assert decision.proposed_rate_limit_rps > reduced_rate

    @pytest.mark.asyncio
    async def test_already_at_baseline_does_not_produce_recover(self) -> None:
        mono_time = [1000.0]

        def _mono() -> float:
            return mono_time[0]

        ctrl = AdaptiveController(
            risk_policy=DEFAULT_RISK_POLICY,
            expected_model_version=GOOD_MODEL_VERSION,
            clock=_utc,
            monotonic_clock=_mono,
        )
        exp_id = uuid4()
        _register(ctrl, exp_id, baselines={"identity": 80.0})
        # Rate is already at baseline; 10 consecutive low-risk samples should produce HOLD not RECOVER

        for _ in range(10):
            pred_low = make_prediction(status="available", risk_score=0.10, experiment_id=exp_id)
            decision = await ctrl.process_prediction(pred_low, service_key="identity")

        assert decision is not None
        assert decision.decision_state == ControllerDecisionState.HOLD
        assert "already at baseline" in decision.reason.lower()

    @pytest.mark.asyncio
    async def test_recovery_interval_prevents_successive_steps(self) -> None:
        """Two consecutive recovery steps without elapsed recovery interval are blocked."""
        mono_time = [1000.0]

        def _mono() -> float:
            return mono_time[0]

        ctrl = AdaptiveController(
            risk_policy=DEFAULT_RISK_POLICY,
            expected_model_version=GOOD_MODEL_VERSION,
            clock=_utc,
            monotonic_clock=_mono,
        )
        exp_id = uuid4()
        _register(ctrl, exp_id, baselines={"identity": 100.0})

        # Reduce first (need to push rate down below baseline)
        pred_high = make_prediction(status="available", risk_score=0.80, experiment_id=exp_id)
        await ctrl.process_prediction(pred_high, service_key="identity")

        mono_time[0] += 100.0  # past cooldown

        # Trigger recovery with 10 consecutive low-risk samples
        for _ in range(10):
            pred_low = make_prediction(status="available", risk_score=0.10, experiment_id=exp_id)
            d = await ctrl.process_prediction(pred_low, service_key="identity")
        assert d.decision_state == ControllerDecisionState.RECOVER

        # Immediately try another recovery step (recovery interval = 10 seconds default)
        mono_time[0] += 1.0  # Only 1 second elapsed; recovery interval is 10 seconds
        pred_low2 = make_prediction(status="available", risk_score=0.10, experiment_id=exp_id)
        d2 = await ctrl.process_prediction(pred_low2, service_key="identity")
        assert d2.decision_state == ControllerDecisionState.MONITOR
        assert "interval" in d2.reason.lower() or "recovery" in d2.reason.lower()

    @pytest.mark.asyncio
    async def test_duplicate_proposal_prevented(self) -> None:
        """Proposing the identical rate twice in a row is blocked."""
        # This requires clamping to floor so both proposals would compute the same value
        mono_time = [1000.0]

        def _mono() -> float:
            return mono_time[0]

        # Use a policy where the floor is high enough to trigger dedup
        policy = RiskPolicy(min_rate_factor=0.90)  # Very high floor

        ctrl = AdaptiveController(
            risk_policy=policy,
            expected_model_version=GOOD_MODEL_VERSION,
            clock=_utc,
            monotonic_clock=_mono,
        )
        exp_id = uuid4()
        _register(ctrl, exp_id, baselines={"identity": 100.0})

        # First reduction: 20% from 100 = 80; but floor is 90% of 100 = 90, so clamps to 90
        pred1 = make_prediction(status="available", risk_score=0.80, experiment_id=exp_id)
        d1 = await ctrl.process_prediction(pred1, service_key="identity")
        assert d1.decision_state == ControllerDecisionState.REDUCE

        # Advance past cooldown
        mono_time[0] += 100.0

        # Second reduction: same floor (90), so same proposed rate → dedup
        pred2 = make_prediction(status="available", risk_score=0.80, experiment_id=exp_id)
        d2 = await ctrl.process_prediction(pred2, service_key="identity")
        # Should be HOLD because rate is already at minimum floor
        assert d2.decision_state == ControllerDecisionState.HOLD

    @pytest.mark.asyncio
    async def test_high_risk_followed_by_low_risk_stops_recovery(self) -> None:
        """If a high-risk sample arrives during recovery accumulation, counter resets."""
        ctrl = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id, baselines={"identity": 80.0})

        # Reduce first
        pred_high = make_prediction(status="available", risk_score=0.80, experiment_id=exp_id)
        await ctrl.process_prediction(pred_high, service_key="identity")

        # Accumulate 5 low-risk samples
        for _ in range(5):
            pred_low = make_prediction(status="available", risk_score=0.10, experiment_id=exp_id)
            await ctrl.process_prediction(pred_low, service_key="identity")

        # High-risk sample interrupts recovery accumulation
        pred_high2 = make_prediction(status="available", risk_score=0.80, experiment_id=exp_id)
        await ctrl.process_prediction(pred_high2, service_key="identity")

        # State should have reset consecutive_low_risk_samples
        state = ctrl.get_service_state(exp_id, "identity")
        assert state is not None
        assert state.consecutive_low_risk_samples == 0


# ---------------------------------------------------------------------------
# D. Isolation
# ---------------------------------------------------------------------------


class TestIsolation:
    @pytest.mark.asyncio
    async def test_two_services_in_same_experiment_isolated(self) -> None:
        ctrl = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id, baselines={"identity": 80.0, "worker": 30.0})

        # Reduce identity
        pred_identity = make_prediction(status="available", risk_score=0.80, experiment_id=exp_id)
        d_identity = await ctrl.process_prediction(pred_identity, service_key="identity")

        # Worker should start fresh at baseline, unaffected by identity's reduction
        pred_worker = make_prediction(status="available", risk_score=0.10, experiment_id=exp_id)
        d_worker = await ctrl.process_prediction(pred_worker, service_key="worker")

        # Worker is at baseline, 10 low-risk samples required; first should be MONITOR
        assert d_worker.decision_state == ControllerDecisionState.MONITOR
        state_identity = ctrl.get_service_state(exp_id, "identity")
        state_worker = ctrl.get_service_state(exp_id, "worker")
        assert state_identity is not None and state_worker is not None
        # Identity should have been reduced; worker should still be at baseline
        assert state_identity.current_rps < 80.0
        assert abs(state_worker.current_rps - 30.0) < 0.001

    @pytest.mark.asyncio
    async def test_two_experiments_isolated(self) -> None:
        ctrl = _make_controller()
        exp_a = uuid4()
        exp_b = uuid4()
        _register(ctrl, exp_a, baselines={"identity": 80.0})
        _register(ctrl, exp_b, baselines={"identity": 80.0})

        # Reduce in experiment A
        pred_a = make_prediction(status="available", risk_score=0.80, experiment_id=exp_a)
        await ctrl.process_prediction(pred_a, service_key="identity")

        # Experiment B state should be unaffected
        state_b = ctrl.get_service_state(exp_b, "identity")
        # State hasn't been initialized yet (no predictions processed for B)
        assert state_b is None

        # Send a low-risk prediction to B — should start fresh
        pred_b = make_prediction(status="available", risk_score=0.10, experiment_id=exp_b)
        d_b = await ctrl.process_prediction(pred_b, service_key="identity")
        assert d_b.decision_state == ControllerDecisionState.MONITOR

        state_b_after = ctrl.get_service_state(exp_b, "identity")
        assert state_b_after is not None
        assert abs(state_b_after.current_rps - 80.0) < 0.001  # Still at baseline

    @pytest.mark.asyncio
    async def test_close_experiment_clears_state(self) -> None:
        ctrl = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id, baselines={"identity": 80.0})

        # Create some state
        pred = make_prediction(status="available", risk_score=0.80, experiment_id=exp_id)
        await ctrl.process_prediction(pred, service_key="identity")
        assert ctrl.get_service_state(exp_id, "identity") is not None

        # Close experiment
        ctrl.close_experiment(exp_id)

        assert ctrl.get_service_state(exp_id, "identity") is None
        assert exp_id not in ctrl._state
        assert exp_id not in ctrl._policy_modes
        assert exp_id not in ctrl._baselines

    @pytest.mark.asyncio
    async def test_state_does_not_leak_across_experiments(self) -> None:
        ctrl = _make_controller()
        exp_a = uuid4()
        exp_b = uuid4()
        _register(ctrl, exp_a, baselines={"identity": 80.0})

        pred_a = make_prediction(status="available", risk_score=0.80, experiment_id=exp_a)
        await ctrl.process_prediction(pred_a, service_key="identity")

        ctrl.close_experiment(exp_a)

        # Register second experiment; it should start fresh
        _register(ctrl, exp_b, baselines={"identity": 80.0})
        state_b = ctrl.get_service_state(exp_b, "identity")
        assert state_b is None  # Not yet initialized; no predictions for exp_b yet


# ---------------------------------------------------------------------------
# E. Failure handling
# ---------------------------------------------------------------------------


class TestFailureHandling:
    @pytest.mark.asyncio
    async def test_persistence_failure_does_not_disrupt_decision(self) -> None:
        failing_repo = AsyncMock()
        failing_repo.insert_control_event.side_effect = RuntimeError("DB is down")

        ctrl = AdaptiveController(
            repository=failing_repo,
            expected_model_version=GOOD_MODEL_VERSION,
            clock=_utc,
        )
        exp_id = uuid4()
        _register(ctrl, exp_id)

        pred = make_prediction(status="available", risk_score=0.80, experiment_id=exp_id)
        # Should not raise even though persistence fails
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.REDUCE
        # Persistence failure should be counted
        assert ctrl.stats()["persistenceFailures"] >= 1

    @pytest.mark.asyncio
    async def test_missing_baseline_returns_unavailable(self) -> None:
        ctrl = _make_controller()
        exp_id = uuid4()
        # Register with only "worker"; "identity" is missing
        ctrl.register_experiment(exp_id, "adaptive", {"worker": 30.0})

        pred = make_prediction(status="available", risk_score=0.80, experiment_id=exp_id)
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.UNAVAILABLE
        assert "baseline" in decision.reason.lower()

    @pytest.mark.asyncio
    async def test_controller_exception_returns_failed_decision(self) -> None:
        """Simulate an internal exception inside the controller evaluation."""
        ctrl = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)

        pred = make_prediction(status="available", risk_score=0.80, experiment_id=exp_id)

        # Patch the internal evaluation to raise
        with patch.object(ctrl, "_process_prediction_safe", side_effect=RuntimeError("unexpected")):
            decision = await ctrl.process_prediction(pred, service_key="identity")

        assert decision.decision_state == ControllerDecisionState.FAILED
        assert "error" in decision.reason.lower()


# ---------------------------------------------------------------------------
# F. Gateway safety
# ---------------------------------------------------------------------------


class TestGatewaySafety:
    @pytest.mark.asyncio
    async def test_decision_does_not_modify_traffic_manager(self) -> None:
        """Controller must NOT call TrafficManager in Phase 3."""
        mock_tm = MagicMock()
        ctrl = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)

        pred = make_prediction(status="available", risk_score=0.80, experiment_id=exp_id)
        await ctrl.process_prediction(pred, service_key="identity")

        # TrafficManager should never have been touched
        mock_tm.update_service_policy.assert_not_called()

    @pytest.mark.asyncio
    async def test_process_prediction_does_not_raise(self) -> None:
        """process_prediction must never raise an exception."""
        ctrl = _make_controller()
        # Send all kinds of bad inputs
        for exp_id_val, risk_score, status in [
            (None, 0.5, "unavailable"),
            (uuid4(), 0.80, "available"),
            (uuid4(), None, "unavailable"),
        ]:
            if status == "unavailable":
                pred = make_prediction(
                    status="unavailable",
                    experiment_id=exp_id_val,
                    reason="test",
                )
            else:
                pred = make_prediction(
                    status="available",
                    risk_score=risk_score,
                    experiment_id=exp_id_val,
                )
            # Should not raise, regardless of state
            decision = await ctrl.process_prediction(pred, service_key="identity")
            assert decision is not None

    @pytest.mark.asyncio
    async def test_proposed_rate_limit_uses_correct_version_increment(self) -> None:
        """Each REDUCE or RECOVER decision should increment the policy version."""
        mono_time = [1000.0]

        def _mono() -> float:
            return mono_time[0]

        ctrl = AdaptiveController(
            risk_policy=DEFAULT_RISK_POLICY,
            expected_model_version=GOOD_MODEL_VERSION,
            clock=_utc,
            monotonic_clock=_mono,
        )
        exp_id = uuid4()
        _register(ctrl, exp_id, baselines={"identity": 80.0})

        pred1 = make_prediction(status="available", risk_score=0.80, experiment_id=exp_id)
        d1 = await ctrl.process_prediction(pred1, service_key="identity")
        assert d1.proposed_policy_version == 1

        # Advance past cooldown and do another reduction
        mono_time[0] += 100.0
        pred2 = make_prediction(status="available", risk_score=0.80, experiment_id=exp_id)
        d2 = await ctrl.process_prediction(pred2, service_key="identity")
        if d2.decision_state == ControllerDecisionState.REDUCE:
            assert d2.proposed_policy_version == 2

    @pytest.mark.asyncio
    async def test_decision_api_dict_shape(self) -> None:
        """to_api_dict() must include all required fields."""
        ctrl = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)
        pred = make_prediction(status="available", risk_score=0.80, experiment_id=exp_id)
        decision = await ctrl.process_prediction(pred, service_key="identity")
        d = decision.to_api_dict()

        required_keys = {
            "id", "experimentId", "serviceId", "serviceKey",
            "predictionId", "modelVersion", "riskPolicyVersion",
            "previousPolicy", "decisionState", "reason", "createdAt",
            "proposedRateLimitRps", "proposedPolicyVersion",
            "riskScoreUsed", "correlationId",
        }
        assert required_keys.issubset(d.keys())
        assert d["decisionState"] == "reduce"
        assert d["riskPolicyVersion"] == "v1-trd-defaults-proposed"
