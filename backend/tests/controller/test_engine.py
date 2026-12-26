"""Unit tests for the M7 Adaptive Controller decision engine."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math

from pydantic import ValidationError
import pytest

from app.controller import (
    AdaptiveControllerEngine,
    ControlDecision,
    ControllerConfig,
    DecisionAction,
    PredictionInput,
    ServiceMetricsInput,
)


class _FakeClock:
    def __init__(self, start_mono: float = 100.0) -> None:
        self.mono = start_mono
        self.utc = datetime(2026, 12, 21, 12, 0, 0, tzinfo=timezone.utc)

    def advance(self, seconds: float) -> None:
        self.mono += seconds
        self.utc = self.utc + timedelta(seconds=seconds)

    def monotonic(self) -> float:
        return self.mono

    def now_utc(self) -> datetime:
        return self.utc


def _valid_metrics(observed_at: datetime, *, is_stale: bool = False) -> ServiceMetricsInput:
    return ServiceMetricsInput(
        cpu=45.0,
        latency_ms=120.0,
        rps=25.0,
        error_rate=0.01,
        queue_depth=2,
        observed_at=observed_at,
        is_stale=is_stale,
    )


def _available_pred(risk: float, *, model_version: str = "logreg-v1") -> PredictionInput:
    return PredictionInput(
        status="available",
        risk_score=risk,
        model_version=model_version,
    )


@pytest.mark.parametrize(
    "risk,expected_action,expected_rate",
    [
        (1.0, DecisionAction.REDUCE, 80.0),              # max valid risk (-20%)
        (0.700000000001, DecisionAction.REDUCE, 80.0),   # immediately above 0.70 (-20%)
        (0.70, DecisionAction.REDUCE, 80.0),             # exact high-risk boundary (-20%)
        (0.699999999999, DecisionAction.REDUCE, 90.0),   # immediately below 0.70 -> medium (-10%)
        (0.450000000001, DecisionAction.REDUCE, 90.0),   # immediately above 0.45 -> medium (-10%)
        (0.45, DecisionAction.REDUCE, 90.0),             # exact medium-risk boundary (-10%)
        (0.449999999999, DecisionAction.HOLD, None),     # immediately below 0.45 -> hold
        (0.300000000001, DecisionAction.HOLD, None),     # immediately above 0.30 -> hold
        (0.30, DecisionAction.HOLD, None),               # exact hold-band lower boundary
        (0.299999999999, DecisionAction.HOLD, None),     # immediately below 0.30 -> low risk streak 1/10
        (0.0, DecisionAction.HOLD, None),                # minimum valid risk streak 1/10
    ],
)
def test_exact_risk_threshold_boundaries(risk, expected_action, expected_rate):
    clock = _FakeClock()
    engine = AdaptiveControllerEngine(monotonic_clock=clock.monotonic, utc_clock=clock.now_utc)
    decision = engine.evaluate(
        service_key="query",
        baseline_rate_limit_rps=100.0,
        active_rate_limit_rps=80.0 if expected_rate is None and risk < 0.30 else 100.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(risk),
    )
    assert isinstance(decision, ControlDecision)
    assert decision.action == expected_action
    assert decision.proposed_rate_limit_rps == expected_rate
    assert decision.should_propose is (expected_rate is not None)
    if risk < 0.30:
        assert decision.consecutive_low_risk_samples == 1
    else:
        assert decision.consecutive_low_risk_samples == 0


def test_high_and_medium_reductions_scale_from_current_active_limit():
    clock = _FakeClock()
    engine = AdaptiveControllerEngine(monotonic_clock=clock.monotonic, utc_clock=clock.now_utc)

    # First reduction: high risk on active=80 -> 80 * 0.8 = 64
    d1 = engine.evaluate(
        service_key="identity",
        baseline_rate_limit_rps=80.0,
        active_rate_limit_rps=80.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.75),
    )
    assert d1.action == DecisionAction.REDUCE
    assert d1.proposed_rate_limit_rps == 64.0
    engine.record_application_result(d1, applied=True)

    # Advance past 5s cooldown -> medium risk on active=64 -> 64 * 0.9 = 57.6 (not 80 * 0.9)
    clock.advance(5.0)
    d2 = engine.evaluate(
        service_key="identity",
        baseline_rate_limit_rps=80.0,
        active_rate_limit_rps=64.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.50),
    )
    assert d2.action == DecisionAction.REDUCE
    assert d2.proposed_rate_limit_rps == 57.6


def test_min_25_percent_clamp_max_baseline_clamp_and_1_rps_floor():
    clock = _FakeClock()
    engine = AdaptiveControllerEngine(monotonic_clock=clock.monotonic, utc_clock=clock.now_utc)

    # Baseline 20 -> min is 5.0 (25%). Active 6.0 * 0.8 = 4.8 -> clamped to 5.0
    d1 = engine.evaluate(
        service_key="heavy_compute",
        baseline_rate_limit_rps=20.0,
        active_rate_limit_rps=6.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.80),
    )
    assert d1.action == DecisionAction.REDUCE
    assert d1.proposed_rate_limit_rps == 5.0
    engine.record_application_result(d1, applied=True)

    # Already at min 5.0 -> HOLD (no proposal)
    clock.advance(5.0)
    d2 = engine.evaluate(
        service_key="heavy_compute",
        baseline_rate_limit_rps=20.0,
        active_rate_limit_rps=5.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.90),
    )
    assert d2.action == DecisionAction.HOLD
    assert d2.should_propose is False

    # Small baseline 2.0 -> 25% is 0.5, but gateway min floor is 1.0 RPS
    d3 = engine.evaluate(
        service_key="tiny",
        baseline_rate_limit_rps=2.0,
        active_rate_limit_rps=1.2,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.85),
    )
    assert d3.action == DecisionAction.REDUCE
    assert d3.proposed_rate_limit_rps == 1.0

    # Incompatible baseline below gateway minimum 1.0 RPS is explicitly rejected
    with pytest.raises(ValueError, match="min_absolute_rate_rps"):
        engine.evaluate(
            service_key="too_small",
            baseline_rate_limit_rps=0.5,
            active_rate_limit_rps=0.5,
            metrics=_valid_metrics(clock.now_utc()),
            prediction=_available_pred(0.85),
        )


def test_five_second_cooldown_and_not_consumed_by_hold_skip_or_blocked():
    clock = _FakeClock()
    engine = AdaptiveControllerEngine(monotonic_clock=clock.monotonic, utc_clock=clock.now_utc)

    # t=100: hold does NOT start cooldown
    d_hold = engine.evaluate(
        service_key="core_api",
        baseline_rate_limit_rps=60.0,
        active_rate_limit_rps=60.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.35),
    )
    assert d_hold.action == DecisionAction.HOLD

    # t=101: immediate reduction succeeds because hold didn't consume cooldown
    clock.advance(1.0)
    d_red1 = engine.evaluate(
        service_key="core_api",
        baseline_rate_limit_rps=60.0,
        active_rate_limit_rps=60.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.70),
    )
    assert d_red1.action == DecisionAction.REDUCE
    assert d_red1.proposed_rate_limit_rps == 48.0
    engine.record_application_result(d_red1, applied=True)

    # t=104 (3s later): blocked by 5s cooldown, does NOT reset cooldown timer
    clock.advance(3.0)
    d_blk = engine.evaluate(
        service_key="core_api",
        baseline_rate_limit_rps=60.0,
        active_rate_limit_rps=48.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.80),
    )
    assert d_blk.action == DecisionAction.COOLDOWN_BLOCKED
    assert d_blk.cooldown_blocked is True
    assert d_blk.should_propose is False

    # t=106 (5s after t=101): reduction succeeds
    clock.advance(2.0)
    d_red2 = engine.evaluate(
        service_key="core_api",
        baseline_rate_limit_rps=60.0,
        active_rate_limit_rps=48.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.80),
    )
    assert d_red2.action == DecisionAction.REDUCE
    assert d_red2.proposed_rate_limit_rps == 38.4


def test_one_second_evaluation_gate_skips_without_mutating_state():
    clock = _FakeClock()
    engine = AdaptiveControllerEngine(monotonic_clock=clock.monotonic, utc_clock=clock.now_utc)

    d1 = engine.evaluate(
        service_key="identity",
        baseline_rate_limit_rps=80.0,
        active_rate_limit_rps=64.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.10),
    )
    assert d1.consecutive_low_risk_samples == 1

    # 0.5s later -> skipped, streak stays 1
    clock.advance(0.5)
    d_skip = engine.evaluate(
        service_key="identity",
        baseline_rate_limit_rps=80.0,
        active_rate_limit_rps=64.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.10),
    )
    assert d_skip.action == DecisionAction.SKIPPED
    assert d_skip.should_propose is False
    assert d_skip.consecutive_low_risk_samples == 1

    # 0.5s more (1.0s since d1) -> evaluated, streak becomes 2
    clock.advance(0.5)
    d2 = engine.evaluate(
        service_key="identity",
        baseline_rate_limit_rps=80.0,
        active_rate_limit_rps=64.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.10),
    )
    assert d2.action == DecisionAction.HOLD
    assert d2.consecutive_low_risk_samples == 2


def test_gradual_recovery_10_samples_then_10s_steps_capped_at_baseline():
    clock = _FakeClock()
    engine = AdaptiveControllerEngine(monotonic_clock=clock.monotonic, utc_clock=clock.now_utc)

    # Start from reduced active rate: 64.0 of 80.0 baseline (+10% baseline = +8.0 RPS/step)
    active = 64.0
    for i in range(1, 10):
        d = engine.evaluate(
            service_key="identity",
            baseline_rate_limit_rps=80.0,
            active_rate_limit_rps=active,
            metrics=_valid_metrics(clock.now_utc()),
            prediction=_available_pred(0.20),
        )
        assert d.action == DecisionAction.HOLD
        assert d.recovery_active is False
        assert d.consecutive_low_risk_samples == i
        clock.advance(1.0)

    # 10th consecutive sample -> enters recovery, NO immediate increment
    d10 = engine.evaluate(
        service_key="identity",
        baseline_rate_limit_rps=80.0,
        active_rate_limit_rps=active,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.20),
    )
    assert d10.action == DecisionAction.HOLD
    assert d10.should_propose is False
    assert d10.recovery_active is True

    # 9s after recovery entry -> still waiting
    clock.advance(9.0)
    d_wait = engine.evaluate(
        service_key="identity",
        baseline_rate_limit_rps=80.0,
        active_rate_limit_rps=active,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.15),
    )
    assert d_wait.action == DecisionAction.HOLD
    assert d_wait.should_propose is False

    # 10s after recovery entry -> first +10% baseline increment (64 -> 72)
    clock.advance(1.0)
    d_step1 = engine.evaluate(
        service_key="identity",
        baseline_rate_limit_rps=80.0,
        active_rate_limit_rps=active,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.15),
    )
    assert d_step1.action == DecisionAction.RECOVERY_STEP
    assert d_step1.should_propose is True
    assert d_step1.proposed_rate_limit_rps == 72.0
    engine.record_application_result(d_step1, applied=True)
    active = 72.0

    # 10s later -> second increment (72 -> 80, capped at baseline)
    clock.advance(10.0)
    d_step2 = engine.evaluate(
        service_key="identity",
        baseline_rate_limit_rps=80.0,
        active_rate_limit_rps=active,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.10),
    )
    assert d_step2.action == DecisionAction.RECOVERY_STEP
    assert d_step2.proposed_rate_limit_rps == 80.0
    engine.record_application_result(d_step2, applied=True)

    # Reaching baseline completes recovery and clears recovery timing state
    st_done = engine.get_state("identity")
    assert st_done is not None
    assert st_done.recovery_active is False
    assert st_done.recovery_entered_monotonic is None
    assert st_done.last_recovery_step_monotonic is None
    assert st_done.recovery_steps_completed == 0
    assert st_done.consecutive_low_risk_samples == 0

    # Future low-risk samples at baseline hold without re-entering recovery or proposing
    for _ in range(12):
        clock.advance(1.0)
        d_at_base = engine.evaluate(
            service_key="identity",
            baseline_rate_limit_rps=80.0,
            active_rate_limit_rps=80.0,
            metrics=_valid_metrics(clock.now_utc()),
            prediction=_available_pred(0.10),
        )
        assert d_at_base.action == DecisionAction.HOLD
        assert d_at_base.should_propose is False
        assert d_at_base.recovery_active is False

    # Later high-risk reduction can enter a fresh recovery cycle
    clock.advance(5.0)
    d_late_red = engine.evaluate(
        service_key="identity",
        baseline_rate_limit_rps=80.0,
        active_rate_limit_rps=80.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.80),
    )
    assert d_late_red.action == DecisionAction.REDUCE
    engine.record_application_result(d_late_red, applied=True)

    for _ in range(10):
        clock.advance(1.0)
        engine.evaluate(
            service_key="identity",
            baseline_rate_limit_rps=80.0,
            active_rate_limit_rps=64.0,
            metrics=_valid_metrics(clock.now_utc()),
            prediction=_available_pred(0.10),
        )
    assert engine.get_state("identity").recovery_active is True  # type: ignore[union-attr]


def test_recovery_interruption_on_rising_risk_and_invalid_inputs():
    clock = _FakeClock()
    engine = AdaptiveControllerEngine(monotonic_clock=clock.monotonic, utc_clock=clock.now_utc)

    # Enter recovery with 10 low-risk samples
    for _ in range(10):
        engine.evaluate(
            service_key="worker",
            baseline_rate_limit_rps=30.0,
            active_rate_limit_rps=20.0,
            metrics=_valid_metrics(clock.now_utc()),
            prediction=_available_pred(0.10),
        )
        clock.advance(1.0)
    assert engine.get_state("worker").recovery_active is True  # type: ignore[union-attr]

    # Risk rises to 0.30 -> stops recovery, resets streak, holds
    d_rise = engine.evaluate(
        service_key="worker",
        baseline_rate_limit_rps=30.0,
        active_rate_limit_rps=20.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.30),
    )
    assert d_rise.action == DecisionAction.HOLD
    assert d_rise.recovery_active is False
    assert d_rise.consecutive_low_risk_samples == 0

    # Re-enter recovery, then interrupt with stale metrics, missing metrics, and unavailable/failed predictions
    for bad_case in ("stale", "missing_metrics", "all_none_metrics", "pred_unavailable", "pred_failed"):
        clock.advance(1.0)
        for _ in range(10):
            engine.evaluate(
                service_key="worker",
                baseline_rate_limit_rps=30.0,
                active_rate_limit_rps=20.0,
                metrics=_valid_metrics(clock.now_utc()),
                prediction=_available_pred(0.10),
            )
            clock.advance(1.0)
        assert engine.get_state("worker").recovery_active is True  # type: ignore[union-attr]

        metrics_arg: object = _valid_metrics(clock.now_utc())
        pred_arg: object = _available_pred(0.10)
        if bad_case == "stale":
            metrics_arg = _valid_metrics(clock.now_utc(), is_stale=True)
        elif bad_case == "missing_metrics":
            metrics_arg = None
        elif bad_case == "all_none_metrics":
            metrics_arg = ServiceMetricsInput(observed_at=clock.now_utc(), is_stale=False)
        elif bad_case == "pred_unavailable":
            pred_arg = PredictionInput(status="unavailable", reason="insufficient window")
        elif bad_case == "pred_failed":
            pred_arg = PredictionInput(status="failed", reason="model exception")

        d_bad = engine.evaluate(
            service_key="worker",
            baseline_rate_limit_rps=30.0,
            active_rate_limit_rps=20.0,
            metrics=metrics_arg,
            prediction=pred_arg,
        )
        assert d_bad.action == DecisionAction.INPUT_UNAVAILABLE
        assert d_bad.should_propose is False
        assert d_bad.proposed_rate_limit_rps is None
        assert d_bad.recovery_active is False
        assert d_bad.consecutive_low_risk_samples == 0


def test_invalid_models_non_finite_values_and_per_service_independence():
    with pytest.raises(ValidationError):
        PredictionInput(status="available", risk_score=float("nan"))
    with pytest.raises(ValidationError):
        PredictionInput(status="available", risk_score=float("inf"))
    with pytest.raises(ValidationError):
        PredictionInput(status="available", risk_score=1.01)
    with pytest.raises(ValidationError):
        PredictionInput(status="available", risk_score=-0.01)
    with pytest.raises(ValidationError):
        PredictionInput(status="unavailable", risk_score=0.2, reason="bad")
    with pytest.raises(ValidationError):
        ControllerConfig(high_risk_threshold=0.40, medium_risk_threshold=0.45)

    clock = _FakeClock()
    engine = AdaptiveControllerEngine(monotonic_clock=clock.monotonic, utc_clock=clock.now_utc)

    # Identity enters cooldown; core_api remains unaffected
    d_id = engine.evaluate(
        service_key="identity",
        baseline_rate_limit_rps=80.0,
        active_rate_limit_rps=80.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.80),
    )
    assert d_id.action == DecisionAction.REDUCE

    d_core = engine.evaluate(
        service_key="core_api",
        baseline_rate_limit_rps=60.0,
        active_rate_limit_rps=60.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.80),
    )
    assert d_core.action == DecisionAction.REDUCE
    assert d_core.proposed_rate_limit_rps == 48.0

    # Floating-point precision near floor: 20.0 * 0.25 = 5.0; 6.25 * 0.8 = 5.0
    clock.advance(5.0)
    d_fp = engine.evaluate(
        service_key="heavy_compute",
        baseline_rate_limit_rps=20.0,
        active_rate_limit_rps=6.2500000001,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.75),
    )
    assert d_fp.action == DecisionAction.REDUCE
    assert d_fp.proposed_rate_limit_rps == 5.0
    assert math.isfinite(d_fp.proposed_rate_limit_rps)


def test_proposal_acknowledgement_separates_cooldown_and_recovery_progress():
    clock = _FakeClock()
    engine = AdaptiveControllerEngine(monotonic_clock=clock.monotonic, utc_clock=clock.now_utc)

    # 1. Proposal generated but NOT acknowledged -> does not start cooldown
    d_unack = engine.evaluate(
        service_key="query",
        baseline_rate_limit_rps=100.0,
        active_rate_limit_rps=100.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.75),
    )
    assert d_unack.action == DecisionAction.REDUCE
    assert engine.get_state("query").last_policy_change_monotonic is None  # type: ignore[union-attr]

    # 2. Rejected proposal (applied=False) -> does not consume cooldown
    clock.advance(1.0)
    d_rej = engine.evaluate(
        service_key="query",
        baseline_rate_limit_rps=100.0,
        active_rate_limit_rps=100.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.75),
    )
    assert d_rej.action == DecisionAction.REDUCE
    engine.record_application_result(d_rej, applied=False)
    assert engine.get_state("query").last_policy_change_monotonic is None  # type: ignore[union-attr]

    # 3. Successful application (applied=True) -> starts 5s cooldown
    clock.advance(1.0)
    d_ack = engine.evaluate(
        service_key="query",
        baseline_rate_limit_rps=100.0,
        active_rate_limit_rps=100.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.75),
    )
    assert d_ack.action == DecisionAction.REDUCE
    engine.record_application_result(d_ack, applied=True)
    assert engine.get_state("query").last_policy_change_monotonic == clock.monotonic()  # type: ignore[union-attr]

    clock.advance(2.0)
    d_blocked = engine.evaluate(
        service_key="query",
        baseline_rate_limit_rps=100.0,
        active_rate_limit_rps=80.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.75),
    )
    assert d_blocked.action == DecisionAction.COOLDOWN_BLOCKED

    # 4. Failed recovery proposal does not advance steps or reset recovery timing
    clock.advance(4.0)
    for _ in range(10):
        clock.advance(1.0)
        engine.evaluate(
            service_key="query",
            baseline_rate_limit_rps=100.0,
            active_rate_limit_rps=70.0,
            metrics=_valid_metrics(clock.now_utc()),
            prediction=_available_pred(0.10),
        )
    clock.advance(10.0)
    d_rec_fail = engine.evaluate(
        service_key="query",
        baseline_rate_limit_rps=100.0,
        active_rate_limit_rps=70.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.10),
    )
    assert d_rec_fail.action == DecisionAction.RECOVERY_STEP
    engine.record_application_result(d_rec_fail, applied=False)
    st_after_fail = engine.get_state("query")
    assert st_after_fail is not None
    assert st_after_fail.recovery_steps_completed == 0
    assert st_after_fail.last_recovery_step_monotonic is None

    # 5. Next evaluation still sees elapsed >= 10s, proposes again, and applied=True starts next 10s interval
    clock.advance(1.0)
    d_rec_ok = engine.evaluate(
        service_key="query",
        baseline_rate_limit_rps=100.0,
        active_rate_limit_rps=70.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.10),
    )
    assert d_rec_ok.action == DecisionAction.RECOVERY_STEP
    engine.record_application_result(d_rec_ok, applied=True)
    st_after_ok = engine.get_state("query")
    assert st_after_ok is not None
    assert st_after_ok.recovery_steps_completed == 1
    assert st_after_ok.last_recovery_step_monotonic == clock.monotonic()

    # Wait 9s -> still in next 10s recovery interval
    clock.advance(9.0)
    d_wait = engine.evaluate(
        service_key="query",
        baseline_rate_limit_rps=100.0,
        active_rate_limit_rps=80.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.10),
    )
    assert d_wait.action == DecisionAction.HOLD


def test_evaluation_jitter_tolerance_allows_095s_and_skips_05s():
    clock = _FakeClock()
    engine = AdaptiveControllerEngine(
        ControllerConfig(evaluation_jitter_tolerance_seconds=0.15),
        monotonic_clock=clock.monotonic,
        utc_clock=clock.now_utc,
    )

    d1 = engine.evaluate(
        service_key="identity",
        baseline_rate_limit_rps=80.0,
        active_rate_limit_rps=64.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.10),
    )
    assert d1.consecutive_low_risk_samples == 1

    # 0.5s later (< 1.0 - 0.15 = 0.85s) -> skipped, streak unchanged
    clock.advance(0.5)
    d_skip = engine.evaluate(
        service_key="identity",
        baseline_rate_limit_rps=80.0,
        active_rate_limit_rps=64.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.10),
    )
    assert d_skip.action == DecisionAction.SKIPPED
    assert d_skip.should_propose is False
    assert d_skip.consecutive_low_risk_samples == 1

    # Advance 0.45s more -> total 0.95s since d1 (>= 0.85s) -> evaluated
    clock.advance(0.45)
    d2 = engine.evaluate(
        service_key="identity",
        baseline_rate_limit_rps=80.0,
        active_rate_limit_rps=64.0,
        metrics=_valid_metrics(clock.now_utc()),
        prediction=_available_pred(0.10),
    )
    assert d2.action == DecisionAction.HOLD
    assert d2.consecutive_low_risk_samples == 2


@pytest.mark.parametrize(
    "missing_field",
    ["cpu", "latency_ms", "rps", "error_rate", "queue_depth"],
)
def test_partial_metrics_with_any_required_field_none_returns_input_unavailable(missing_field: str):
    clock = _FakeClock()
    engine = AdaptiveControllerEngine(monotonic_clock=clock.monotonic, utc_clock=clock.now_utc)

    # Build low-risk streak first so we verify interruption as well as hold.
    for _ in range(3):
        engine.evaluate(
            service_key="identity",
            baseline_rate_limit_rps=80.0,
            active_rate_limit_rps=64.0,
            metrics=_valid_metrics(clock.now_utc()),
            prediction=_available_pred(0.10),
        )
        clock.advance(1.0)
    assert engine.get_state("identity").consecutive_low_risk_samples == 3  # type: ignore[union-attr]

    partial = _valid_metrics(clock.now_utc()).model_copy(update={missing_field: None})
    decision = engine.evaluate(
        service_key="identity",
        baseline_rate_limit_rps=80.0,
        active_rate_limit_rps=64.0,
        metrics=partial,
        prediction=_available_pred(0.80),
    )
    assert decision.action == DecisionAction.INPUT_UNAVAILABLE
    assert decision.should_propose is False
    assert decision.proposed_rate_limit_rps is None
    assert decision.consecutive_low_risk_samples == 0
    assert decision.recovery_active is False


def test_all_zero_metrics_are_accepted_as_valid_observations():
    clock = _FakeClock()
    engine = AdaptiveControllerEngine(monotonic_clock=clock.monotonic, utc_clock=clock.now_utc)

    zero_metrics = ServiceMetricsInput(
        cpu=0.0,
        latency_ms=0.0,
        rps=0.0,
        error_rate=0.0,
        queue_depth=0,
        observed_at=clock.now_utc(),
        is_stale=False,
    )
    decision = engine.evaluate(
        service_key="identity",
        baseline_rate_limit_rps=80.0,
        active_rate_limit_rps=80.0,
        metrics=zero_metrics,
        prediction=_available_pred(0.80),
    )
    assert decision.action == DecisionAction.REDUCE
    assert decision.proposed_rate_limit_rps == 64.0
    assert decision.should_propose is True
