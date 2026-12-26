"""Comprehensive tests for AdaptiveController wired to AdaptiveControllerEngine & ControllerCoordinator."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest

from app.controller.controller import (
    EXPECTED_MODEL_VERSION,
    RISK_POLICY_VERSION,
    AdaptiveController,
)
from app.controller.engine_models import ControllerConfig
from app.controller.models import ControllerDecisionState
from app.gateway.policy import PolicyVersionTracker, apply_policy_proposal, PolicyProposal
from app.gateway.registry import ServiceRegistry
from app.predictor.contracts import PredictionResult
from tests.gateway.fake_traffic import FakeTrafficManager

GOOD_MODEL_VERSION = EXPECTED_MODEL_VERSION
BAD_MODEL_VERSION = "sf-wrong-model-version"

_DEFAULT_BASELINES: Dict[str, float] = {
    "identity": 80.0,
    "core_api": 60.0,
    "query": 100.0,
    "worker": 30.0,
    "heavy_compute": 20.0,
}


class _MutableClock:
    def __init__(self, start_mono: float = 1000.0) -> None:
        self.mono = start_mono
        self.utc = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)

    def advance(self, seconds: float) -> None:
        self.mono += seconds
        self.utc = self.utc + timedelta(seconds=seconds)

    def now_utc(self) -> datetime:
        return self.utc

    def monotonic(self) -> float:
        return self.mono


def _valid_features() -> Dict[str, Any]:
    return {
        "cpu": 45.0,
        "latencyMs": 120.0,
        "rps": 25.0,
        "errorRate": 0.01,
        "queueDepth": 2,
    }


def make_prediction(
    *,
    status: str = "available",
    risk_score: Optional[float] = 0.80,
    service_id: Optional[UUID] = None,
    experiment_id: Optional[UUID] = None,
    model_version: Optional[str] = GOOD_MODEL_VERSION,
    reason: Optional[str] = None,
    input_features: Optional[Dict[str, Any]] = None,
    observed_at: Optional[datetime] = None,
) -> PredictionResult:
    """Build a PredictionResult with valid features by default unless overridden."""
    sid = service_id or uuid4()
    eid = experiment_id
    obs_end = observed_at or datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)
    obs_start = obs_end - timedelta(seconds=10)
    feats = _valid_features() if input_features is None else input_features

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
            input_features=feats,
            reason=None,
        )
    return PredictionResult(
        service_id=sid,
        experiment_id=eid,
        observation_window_start=obs_start,
        observation_window_end=obs_end,
        model_version=model_version,
        status=status,
        risk_score=None,
        risk_label=None,
        input_features=feats,
        reason=reason or f"Test {status} prediction",
    )


def _make_controller(
    *,
    config: Optional[ControllerConfig] = None,
    repo: Optional[Any] = None,
    clock: Optional[_MutableClock] = None,
    traffic_manager: Optional[Any] = None,
    registry: Optional[ServiceRegistry] = None,
    version_tracker: Optional[PolicyVersionTracker] = None,
    evidence_incomplete_callback: Optional[Any] = None,
    with_traffic_manager: bool = True,
) -> tuple[AdaptiveController, _MutableClock, Optional[FakeTrafficManager], PolicyVersionTracker]:
    clk = clock or _MutableClock()
    reg = registry or ServiceRegistry.from_defaults()
    tm = (
        traffic_manager
        if traffic_manager is not None
        else (
            FakeTrafficManager.from_config(
                {svc.key: svc.configured_rps_limit for svc in reg.list()}
            )
            if with_traffic_manager
            else None
        )
    )
    tracker = version_tracker or PolicyVersionTracker()
    ctrl = AdaptiveController(
        config=config or ControllerConfig(),
        registry=reg,
        traffic_manager=tm,
        version_tracker=tracker,
        repository=repo,
        evidence_incomplete_callback=evidence_incomplete_callback,
        expected_model_version=GOOD_MODEL_VERSION,
        clock=clk.now_utc,
        monotonic_clock=clk.monotonic,
    )
    return ctrl, clk, tm, tracker


def _register(
    controller: AdaptiveController,
    exp_id: UUID,
    *,
    mode: str = "adaptive",
    baselines: Optional[dict] = None,
    traffic_manager: Optional[FakeTrafficManager] = None,
) -> None:
    resolved = baselines or dict(_DEFAULT_BASELINES)
    if traffic_manager is not None:
        for key, limit in resolved.items():
            if key in traffic_manager.registered_services:
                traffic_manager.update_service_policy(key, float(limit))
            else:
                traffic_manager.register_service(key, float(limit))
    controller.register_experiment(exp_id, mode, resolved)


def _apply_and_ack(
    ctrl: AdaptiveController,
    exp_id: UUID,
    decision,
    engine_decision,
    *,
    registry: ServiceRegistry,
    tm: FakeTrafficManager,
    tracker: PolicyVersionTracker,
) -> bool:
    assert decision.proposed_rate_limit_rps is not None
    assert decision.proposed_policy_version is not None
    res = apply_policy_proposal(
        PolicyProposal(
            service_key=decision.service_key,
            proposed_rate_limit_rps=decision.proposed_rate_limit_rps,
            version=decision.proposed_policy_version,
            policy_mode="adaptive",
            reason=decision.reason,
        ),
        registry=registry,
        traffic_manager=tm,
        version_tracker=tracker,
    )
    applied = res.status == "applied"
    ctrl.acknowledge_decision(exp_id, engine_decision, applied=applied)
    return applied


# ---------------------------------------------------------------------------
# A. Prediction & metrics input handling
# ---------------------------------------------------------------------------


class TestPredictionHandling:
    @pytest.mark.asyncio
    async def test_unavailable_prediction_returns_unavailable_decision(self) -> None:
        ctrl, clk, _, _ = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)
        pred = make_prediction(
            status="unavailable",
            risk_score=None,
            experiment_id=exp_id,
            observed_at=clk.now_utc(),
        )
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.UNAVAILABLE
        assert decision.proposed_rate_limit_rps is None

    @pytest.mark.asyncio
    async def test_failed_prediction_returns_unavailable_decision(self) -> None:
        ctrl, clk, _, _ = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)
        pred = make_prediction(
            status="failed",
            risk_score=None,
            experiment_id=exp_id,
            observed_at=clk.now_utc(),
        )
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.UNAVAILABLE
        assert decision.proposed_rate_limit_rps is None

    @pytest.mark.asyncio
    async def test_available_prediction_invalid_score_returns_unavailable(self) -> None:
        ctrl, clk, _, _ = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)
        obs = clk.now_utc()
        bad_pred = PredictionResult.model_construct(
            id=uuid4(),
            experiment_id=exp_id,
            service_id=uuid4(),
            created_at=obs,
            observation_window_start=obs,
            observation_window_end=obs,
            model_version=GOOD_MODEL_VERSION,
            status="available",
            risk_score=float("nan"),
            risk_label=None,
            input_features=_valid_features(),
            reason=None,
        )
        decision = await ctrl.process_prediction(bad_pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.UNAVAILABLE
        assert decision.proposed_rate_limit_rps is None

    @pytest.mark.asyncio
    async def test_wrong_model_version_returns_unavailable(self) -> None:
        ctrl, clk, _, _ = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)
        pred = make_prediction(
            status="available",
            risk_score=0.80,
            model_version=BAD_MODEL_VERSION,
            experiment_id=exp_id,
            observed_at=clk.now_utc(),
        )
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.UNAVAILABLE
        assert "version" in decision.reason.lower()

    @pytest.mark.asyncio
    async def test_no_experiment_registered_returns_unavailable(self) -> None:
        ctrl, clk, _, _ = _make_controller()
        pred = make_prediction(
            status="available",
            risk_score=0.80,
            experiment_id=uuid4(),
            observed_at=clk.now_utc(),
        )
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.UNAVAILABLE

    @pytest.mark.asyncio
    async def test_no_experiment_id_in_prediction_returns_unavailable(self) -> None:
        ctrl, clk, _, _ = _make_controller()
        pred = make_prediction(
            status="available",
            risk_score=0.80,
            experiment_id=None,
            observed_at=clk.now_utc(),
        )
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.UNAVAILABLE

    @pytest.mark.asyncio
    async def test_missing_or_stale_input_features_returns_unavailable_and_resets_recovery(self) -> None:
        ctrl, clk, tm, _ = _make_controller()
        assert tm is not None
        tm.update_service_policy("identity", 64.0)
        exp_id = uuid4()
        _register(ctrl, exp_id)

        # Accumulate 2 valid low-risk samples
        for _ in range(2):
            d = await ctrl.process_prediction(
                make_prediction(status="available", risk_score=0.10, experiment_id=exp_id, observed_at=clk.now_utc()),
                service_key="identity",
            )
            assert d.decision_state == ControllerDecisionState.MONITOR
            clk.advance(1.0)

        # Empty input_features -> UNAVAILABLE and resets low-risk streak
        d_missing = await ctrl.process_prediction(
            make_prediction(
                status="available",
                risk_score=0.10,
                experiment_id=exp_id,
                input_features={},
                observed_at=clk.now_utc(),
            ),
            service_key="identity",
        )
        assert d_missing.decision_state == ControllerDecisionState.UNAVAILABLE
        st = ctrl.get_service_state(exp_id, "identity")
        assert st is not None and st.consecutive_low_risk_samples == 0

        # Stale input (> 3.0s old) -> UNAVAILABLE
        clk.advance(1.0)
        d_stale = await ctrl.process_prediction(
            make_prediction(
                status="available",
                risk_score=0.80,
                experiment_id=exp_id,
                observed_at=clk.now_utc() - timedelta(seconds=3.5),
            ),
            service_key="identity",
        )
        assert d_stale.decision_state == ControllerDecisionState.UNAVAILABLE

        # All-null input_features (nulls kept as null, never zero-filled) -> UNAVAILABLE
        clk.advance(1.0)
        d_nulls = await ctrl.process_prediction(
            make_prediction(
                status="available",
                risk_score=0.80,
                experiment_id=exp_id,
                input_features={"cpu": None, "latencyMs": None, "rps": None, "errorRate": None, "queueDepth": None},
                observed_at=clk.now_utc(),
            ),
            service_key="identity",
        )
        assert d_nulls.decision_state == ControllerDecisionState.UNAVAILABLE

    @pytest.mark.asyncio
    async def test_missing_traffic_manager_holds_without_baseline_fallback(self) -> None:
        ctrl, clk, _, _ = _make_controller(with_traffic_manager=False)
        exp_id = uuid4()
        _register(ctrl, exp_id)
        decision = await ctrl.process_prediction(
            make_prediction(status="available", risk_score=0.90, experiment_id=exp_id, observed_at=clk.now_utc()),
            service_key="identity",
        )
        assert decision.decision_state == ControllerDecisionState.HOLD
        assert decision.proposed_rate_limit_rps is None


# ---------------------------------------------------------------------------
# B. Risk band interpretation & action mapping
# ---------------------------------------------------------------------------


class TestRiskInterpretation:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "score,expected_state",
        [
            (0.75, ControllerDecisionState.REDUCE),
            (0.70, ControllerDecisionState.REDUCE),
            (0.55, ControllerDecisionState.REDUCE),
            (0.45, ControllerDecisionState.REDUCE),
            (0.449, ControllerDecisionState.HOLD),
            (0.35, ControllerDecisionState.HOLD),
            (0.30, ControllerDecisionState.HOLD),
        ],
    )
    async def test_risk_bands_map_to_expected_decision_state(
        self, score: float, expected_state: ControllerDecisionState
    ) -> None:
        ctrl, clk, _, _ = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)
        pred = make_prediction(
            status="available", risk_score=score, experiment_id=exp_id, observed_at=clk.now_utc()
        )
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == expected_state

    @pytest.mark.asyncio
    async def test_low_risk_below_baseline_maps_to_monitor_until_recovery(self) -> None:
        ctrl, clk, tm, _ = _make_controller()
        assert tm is not None
        tm.update_service_policy("identity", 64.0)
        exp_id = uuid4()
        _register(ctrl, exp_id)
        pred = make_prediction(
            status="available", risk_score=0.10, experiment_id=exp_id, observed_at=clk.now_utc()
        )
        decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.MONITOR


# ---------------------------------------------------------------------------
# C. Decision behavior, cooldown, recovery, and 1 Hz gate
# ---------------------------------------------------------------------------


class TestDecisionBehavior:
    @pytest.mark.asyncio
    async def test_fixed_mode_never_produces_reduce_or_recover(self) -> None:
        ctrl, clk, tm, _ = _make_controller()
        assert tm is not None
        exp_id = uuid4()
        _register(ctrl, exp_id, mode="fixed", baselines={"identity": 80.0})

        d_high = await ctrl.process_prediction(
            make_prediction(status="available", risk_score=0.95, experiment_id=exp_id, observed_at=clk.now_utc()),
            service_key="identity",
        )
        assert d_high.decision_state == ControllerDecisionState.HOLD
        assert "fixed" in d_high.reason.lower()

        for _ in range(15):
            clk.advance(1.0)
            d_low = await ctrl.process_prediction(
                make_prediction(status="available", risk_score=0.10, experiment_id=exp_id, observed_at=clk.now_utc()),
                service_key="identity",
            )
            assert d_low.decision_state == ControllerDecisionState.HOLD
        assert tm.snapshot("identity").refill_rate == 80.0

    @pytest.mark.asyncio
    async def test_reduce_decrements_rate_and_clamps_at_floor(self) -> None:
        reg = ServiceRegistry.from_defaults()
        ctrl, clk, tm, tracker = _make_controller(registry=reg)
        assert tm is not None
        exp_id = uuid4()
        _register(ctrl, exp_id, baselines={"identity": 100.0}, traffic_manager=tm)

        for _ in range(15):
            d, ed, _ = await ctrl.evaluate_prediction_locked(
                make_prediction(status="available", risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc()),
                service_key="identity",
            )
            if d.decision_state == ControllerDecisionState.REDUCE:
                _apply_and_ack(ctrl, exp_id, d, ed, registry=reg, tm=tm, tracker=tracker)
            clk.advance(6.0)

        assert tm.snapshot("identity").refill_rate == pytest.approx(25.0)
        # Next critical evaluation at floor -> HOLD
        d_floor = await ctrl.process_prediction(
            make_prediction(status="available", risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc()),
            service_key="identity",
        )
        assert d_floor.decision_state == ControllerDecisionState.HOLD
        assert d_floor.proposed_rate_limit_rps is None

    @pytest.mark.asyncio
    async def test_cooldown_prevents_successive_reduce_after_applied(self) -> None:
        reg = ServiceRegistry.from_defaults()
        ctrl, clk, tm, tracker = _make_controller(registry=reg)
        assert tm is not None
        exp_id = uuid4()
        _register(ctrl, exp_id, baselines={"identity": 80.0}, traffic_manager=tm)

        d1, ed1, _ = await ctrl.evaluate_prediction_locked(
            make_prediction(status="available", risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc()),
            service_key="identity",
        )
        assert d1.decision_state == ControllerDecisionState.REDUCE
        _apply_and_ack(ctrl, exp_id, d1, ed1, registry=reg, tm=tm, tracker=tracker)

        # 2s later (< 5s cooldown, >= 1s eval interval) -> HOLD (mapped from COOLDOWN_BLOCKED) with no rate
        clk.advance(2.0)
        d2 = await ctrl.process_prediction(
            make_prediction(status="available", risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc()),
            service_key="identity",
        )
        assert d2.decision_state == ControllerDecisionState.HOLD
        assert d2.proposed_rate_limit_rps is None
        assert "cooldown" in d2.reason.lower()

    @pytest.mark.asyncio
    async def test_gradual_recovery_requires_10_samples_then_10s_wait_and_10s_interval(self) -> None:
        reg = ServiceRegistry.from_defaults()
        ctrl, clk, tm, tracker = _make_controller(registry=reg)
        assert tm is not None
        exp_id = uuid4()
        _register(ctrl, exp_id, baselines={"identity": 80.0}, traffic_manager=tm)

        # Reduce 80 -> 64 and apply
        d_red, ed_red, _ = await ctrl.evaluate_prediction_locked(
            make_prediction(status="available", risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc()),
            service_key="identity",
        )
        assert d_red.decision_state == ControllerDecisionState.REDUCE
        _apply_and_ack(ctrl, exp_id, d_red, ed_red, registry=reg, tm=tm, tracker=tracker)

        clk.advance(10.0)
        # Samples 1..9: MONITOR; Sample 10: enters recovery and waits 10s (MONITOR)
        for i in range(10):
            d_mon = await ctrl.process_prediction(
                make_prediction(status="available", risk_score=0.10, experiment_id=exp_id, observed_at=clk.now_utc()),
                service_key="identity",
            )
            assert d_mon.decision_state == ControllerDecisionState.MONITOR, f"sample {i + 1}"
            assert d_mon.proposed_rate_limit_rps is None
            clk.advance(1.0)

        # Still only 9s after entering recovery -> MONITOR (waiting 10s)
        clk.advance(8.0)  # total 9s since sample 10
        d_wait9 = await ctrl.process_prediction(
            make_prediction(status="available", risk_score=0.10, experiment_id=exp_id, observed_at=clk.now_utc()),
            service_key="identity",
        )
        assert d_wait9.decision_state == ControllerDecisionState.MONITOR

        # 10s elapsed since entering recovery -> RECOVER step 1 (+10% of 80 = 72)
        clk.advance(1.0)
        d_rec1, ed_rec1, _ = await ctrl.evaluate_prediction_locked(
            make_prediction(status="available", risk_score=0.10, experiment_id=exp_id, observed_at=clk.now_utc()),
            service_key="identity",
        )
        assert d_rec1.decision_state == ControllerDecisionState.RECOVER
        assert d_rec1.proposed_rate_limit_rps == pytest.approx(72.0)
        _apply_and_ack(ctrl, exp_id, d_rec1, ed_rec1, registry=reg, tm=tm, tracker=tracker)

        # 1s later -> MONITOR (waiting 10s interval)
        clk.advance(1.0)
        d_rec_wait = await ctrl.process_prediction(
            make_prediction(status="available", risk_score=0.10, experiment_id=exp_id, observed_at=clk.now_utc()),
            service_key="identity",
        )
        assert d_rec_wait.decision_state == ControllerDecisionState.MONITOR

    @pytest.mark.asyncio
    async def test_already_at_baseline_does_not_produce_recover(self) -> None:
        ctrl, clk, _, _ = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id, baselines={"identity": 80.0})
        decision = None
        for _ in range(10):
            decision = await ctrl.process_prediction(
                make_prediction(status="available", risk_score=0.10, experiment_id=exp_id, observed_at=clk.now_utc()),
                service_key="identity",
            )
            clk.advance(1.0)
        assert decision is not None
        assert decision.decision_state == ControllerDecisionState.HOLD
        assert decision.proposed_rate_limit_rps is None

    @pytest.mark.asyncio
    async def test_skipped_cycle_under_interval_produces_no_control_event(self) -> None:
        repo = AsyncMock()
        repo.insert_control_event.return_value = True
        ctrl, clk, _, _ = _make_controller(repo=repo)
        exp_id = uuid4()
        _register(ctrl, exp_id)

        d1 = await ctrl.process_prediction(
            make_prediction(status="available", risk_score=0.35, experiment_id=exp_id, observed_at=clk.now_utc()),
            service_key="identity",
        )
        assert d1.skipped is False
        assert repo.insert_control_event.call_count == 1

        # 0.4s later -> SKIPPED, no control_event written
        clk.advance(0.4)
        d_skip = await ctrl.process_prediction(
            make_prediction(status="available", risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc()),
            service_key="identity",
        )
        assert d_skip.skipped is True
        assert repo.insert_control_event.call_count == 1

    @pytest.mark.asyncio
    async def test_high_risk_resets_recovery_streak(self) -> None:
        ctrl, clk, tm, _ = _make_controller()
        assert tm is not None
        tm.update_service_policy("identity", 64.0)
        exp_id = uuid4()
        _register(ctrl, exp_id)

        for _ in range(5):
            await ctrl.process_prediction(
                make_prediction(status="available", risk_score=0.10, experiment_id=exp_id, observed_at=clk.now_utc()),
                service_key="identity",
            )
            clk.advance(1.0)

        await ctrl.process_prediction(
            make_prediction(status="available", risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc()),
            service_key="identity",
        )
        state = ctrl.get_service_state(exp_id, "identity")
        assert state is not None
        assert state.consecutive_low_risk_samples == 0


# ---------------------------------------------------------------------------
# D. Isolation & lifecycle cleanup
# ---------------------------------------------------------------------------


class TestIsolation:
    @pytest.mark.asyncio
    async def test_two_services_and_two_experiments_isolated(self) -> None:
        ctrl, clk, tm, _ = _make_controller()
        assert tm is not None
        exp_a = uuid4()
        exp_b = uuid4()
        _register(ctrl, exp_a)
        _register(ctrl, exp_b)

        d_id = await ctrl.process_prediction(
            make_prediction(status="available", risk_score=0.80, experiment_id=exp_a, observed_at=clk.now_utc()),
            service_key="identity",
        )
        assert d_id.decision_state == ControllerDecisionState.REDUCE

        d_worker = await ctrl.process_prediction(
            make_prediction(status="available", risk_score=0.10, experiment_id=exp_a, observed_at=clk.now_utc()),
            service_key="worker",
        )
        assert d_worker.decision_state == ControllerDecisionState.HOLD
        assert ctrl.get_service_state(exp_b, "identity") is None

    @pytest.mark.asyncio
    async def test_close_experiment_clears_engine_coordinator_and_state(self) -> None:
        ctrl, clk, _, _ = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)
        await ctrl.process_prediction(
            make_prediction(status="available", risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc()),
            service_key="identity",
        )
        assert ctrl.get_service_state(exp_id, "identity") is not None

        ctrl.close_experiment(exp_id)
        assert ctrl.get_service_state(exp_id, "identity") is None
        assert str(exp_id) not in ctrl.stats()["activeExperiments"]
        assert not ctrl.is_experiment_open(exp_id)


# ---------------------------------------------------------------------------
# E. Failure handling & evidence integrity
# ---------------------------------------------------------------------------


class TestFailureHandling:
    @pytest.mark.asyncio
    async def test_persistence_failure_marks_evidence_incomplete_and_does_not_disrupt_decision(self) -> None:
        repo = AsyncMock()
        repo.insert_control_event.side_effect = RuntimeError("DB down")
        incomplete_calls = []

        ctrl, clk, _, _ = _make_controller(
            repo=repo,
            evidence_incomplete_callback=lambda eid, r: incomplete_calls.append((eid, r)),
        )
        exp_id = uuid4()
        _register(ctrl, exp_id)

        decision = await ctrl.process_prediction(
            make_prediction(status="available", risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc()),
            service_key="identity",
        )
        assert decision.decision_state == ControllerDecisionState.REDUCE
        assert ctrl.stats()["persistenceFailures"] == 1
        assert len(incomplete_calls) == 1
        assert incomplete_calls[0][0] == exp_id

    @pytest.mark.asyncio
    async def test_persistence_returning_false_marks_evidence_incomplete(self) -> None:
        repo = AsyncMock()
        repo.insert_control_event.return_value = False
        incomplete_calls = []

        ctrl, clk, _, _ = _make_controller(
            repo=repo,
            evidence_incomplete_callback=lambda eid, r: incomplete_calls.append((eid, r)),
        )
        exp_id = uuid4()
        _register(ctrl, exp_id)

        await ctrl.process_prediction(
            make_prediction(status="available", risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc()),
            service_key="identity",
        )
        assert ctrl.stats()["persistenceFailures"] == 1
        assert len(incomplete_calls) == 1

    @pytest.mark.asyncio
    async def test_controller_exception_returns_failed_decision(self) -> None:
        ctrl, clk, _, _ = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)
        pred = make_prediction(
            status="available", risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc()
        )
        with MagicMock() as _:
            ctrl._coordinators[exp_id] = MagicMock()
            ctrl._coordinators[exp_id].decide.side_effect = RuntimeError("bug")
            decision = await ctrl.process_prediction(pred, service_key="identity")
        assert decision.decision_state == ControllerDecisionState.FAILED
        assert "RuntimeError" in decision.reason


# ---------------------------------------------------------------------------
# F. Gateway safety & API dict shape
# ---------------------------------------------------------------------------


class TestGatewaySafety:
    @pytest.mark.asyncio
    async def test_process_prediction_does_not_modify_traffic_manager(self) -> None:
        reg = ServiceRegistry.from_defaults()
        tm = FakeTrafficManager.from_config({s.key: s.configured_rps_limit for s in reg.list()})
        ctrl, clk, _, _ = _make_controller(registry=reg, traffic_manager=tm)
        exp_id = uuid4()
        _register(ctrl, exp_id)
        await ctrl.process_prediction(
            make_prediction(status="available", risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc()),
            service_key="identity",
        )
        assert tm.policy_updates == []

    @pytest.mark.asyncio
    async def test_proposed_version_increments_from_version_tracker_only_when_applied(self) -> None:
        reg = ServiceRegistry.from_defaults()
        ctrl, clk, tm, tracker = _make_controller(registry=reg)
        assert tm is not None
        exp_id = uuid4()
        _register(ctrl, exp_id, baselines={"identity": 80.0}, traffic_manager=tm)

        d1, ed1, _ = await ctrl.evaluate_prediction_locked(
            make_prediction(status="available", risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc()),
            service_key="identity",
        )
        assert d1.proposed_policy_version == 1

        # Not applied yet -> next evaluation still proposes version 1
        clk.advance(6.0)
        d1_again, ed1_again, _ = await ctrl.evaluate_prediction_locked(
            make_prediction(status="available", risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc()),
            service_key="identity",
        )
        assert d1_again.proposed_policy_version == 1
        _apply_and_ack(ctrl, exp_id, d1_again, ed1_again, registry=reg, tm=tm, tracker=tracker)

        # After applied -> version 2
        clk.advance(6.0)
        d2, _, _ = await ctrl.evaluate_prediction_locked(
            make_prediction(status="available", risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc()),
            service_key="identity",
        )
        assert d2.proposed_policy_version == 2

    @pytest.mark.asyncio
    async def test_decision_api_dict_shape_preserves_policy_version_and_correlation_id(self) -> None:
        ctrl, clk, _, _ = _make_controller()
        exp_id = uuid4()
        _register(ctrl, exp_id)
        decision = await ctrl.process_prediction(
            make_prediction(status="available", risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc()),
            service_key="identity",
        )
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
        assert d["riskPolicyVersion"] == RISK_POLICY_VERSION
        assert UUID(d["correlationId"]) == decision.correlation_id


class TestRequiredRegressionProtections:
    @pytest.mark.parametrize(
        "missing_key",
        ["cpu", "latencyMs", "rps", "errorRate", "queueDepth"],
    )
    @pytest.mark.asyncio
    async def test_partial_input_features_hold_and_reset_recovery(
        self, missing_key: str
    ) -> None:
        ctrl, clk, tm, _ = _make_controller()
        assert tm is not None
        tm.update_service_policy("identity", 64.0)
        exp_id = uuid4()
        _register(ctrl, exp_id)

        for _ in range(2):
            d_ok = await ctrl.process_prediction(
                make_prediction(
                    status="available",
                    risk_score=0.10,
                    experiment_id=exp_id,
                    observed_at=clk.now_utc(),
                ),
                service_key="identity",
            )
            assert d_ok.decision_state == ControllerDecisionState.MONITOR
            clk.advance(1.0)

        feats = _valid_features()
        feats[missing_key] = None
        d_bad = await ctrl.process_prediction(
            make_prediction(
                status="available",
                risk_score=0.80,
                experiment_id=exp_id,
                input_features=feats,
                observed_at=clk.now_utc(),
            ),
            service_key="identity",
        )
        assert d_bad.decision_state == ControllerDecisionState.UNAVAILABLE
        assert d_bad.proposed_rate_limit_rps is None
        st = ctrl.get_service_state(exp_id, "identity")
        assert st is not None
        assert st.consecutive_low_risk_samples == 0
        assert st.recovery_active is False

    @pytest.mark.asyncio
    async def test_unexpected_model_version_resets_streak_and_recovery_without_clearing_cooldown(
        self,
    ) -> None:
        reg = ServiceRegistry.from_defaults()
        ctrl, clk, tm, tracker = _make_controller(registry=reg)
        assert tm is not None
        exp_id = uuid4()
        _register(ctrl, exp_id, baselines={"identity": 80.0}, traffic_manager=tm)

        # Apply a real reduction so cooldown (5s) and tracker version (1) are active.
        d_red, ed_red, _ = await ctrl.evaluate_prediction_locked(
            make_prediction(
                status="available",
                risk_score=0.80,
                experiment_id=exp_id,
                observed_at=clk.now_utc(),
            ),
            service_key="identity",
        )
        assert d_red.decision_state == ControllerDecisionState.REDUCE
        assert _apply_and_ack(ctrl, exp_id, d_red, ed_red, registry=reg, tm=tm, tracker=tracker) is True
        cooldown_ts = ctrl.get_service_state(exp_id, "identity").last_policy_change_monotonic  # type: ignore[union-attr]
        assert cooldown_ts is not None
        assert tm.snapshot("identity").refill_rate == 64.0
        assert tracker.last_version("identity") == 1

        # Build 10 consecutive low-risk samples to enter active recovery before unexpected version interruption.
        for _ in range(10):
            clk.advance(1.0)
            d_low = await ctrl.process_prediction(
                make_prediction(
                    status="available",
                    risk_score=0.10,
                    experiment_id=exp_id,
                    observed_at=clk.now_utc(),
                ),
                service_key="identity",
            )
            assert d_low.decision_state == ControllerDecisionState.MONITOR

        assert ctrl.get_service_state(exp_id, "identity").recovery_active is True  # type: ignore[union-attr]

        clk.advance(1.0)
        d_bad = await ctrl.process_prediction(
            make_prediction(
                status="available",
                risk_score=0.10,
                model_version=BAD_MODEL_VERSION,
                experiment_id=exp_id,
                observed_at=clk.now_utc(),
            ),
            service_key="identity",
        )
        assert d_bad.decision_state == ControllerDecisionState.UNAVAILABLE
        st_after_bad = ctrl.get_service_state(exp_id, "identity")
        assert st_after_bad is not None
        assert st_after_bad.consecutive_low_risk_samples == 0
        assert st_after_bad.recovery_active is False
        assert st_after_bad.last_policy_change_monotonic == cooldown_ts
        assert tm.snapshot("identity").refill_rate == 64.0
        assert tracker.last_version("identity") == 1

        # Next valid low-risk prediction restarts at streak 1/10 (does NOT hit recovery).
        clk.advance(1.0)
        d_next = await ctrl.process_prediction(
            make_prediction(
                status="available",
                risk_score=0.10,
                experiment_id=exp_id,
                observed_at=clk.now_utc(),
            ),
            service_key="identity",
        )
        assert d_next.decision_state == ControllerDecisionState.MONITOR
        assert ctrl.get_service_state(exp_id, "identity").consecutive_low_risk_samples == 1  # type: ignore[union-attr]

        # Now apply another reduction and verify invalid model version inside active recovery+cooldown preserves cooldown.
        clk.advance(1.0)
        d_red2, ed_red2, _ = await ctrl.evaluate_prediction_locked(
            make_prediction(
                status="available",
                risk_score=0.80,
                experiment_id=exp_id,
                observed_at=clk.now_utc(),
            ),
            service_key="identity",
        )
        assert _apply_and_ack(ctrl, exp_id, d_red2, ed_red2, registry=reg, tm=tm, tracker=tracker) is True
        cooldown_ts2 = ctrl.get_service_state(exp_id, "identity").last_policy_change_monotonic  # type: ignore[union-attr]
        assert cooldown_ts2 is not None
        assert tracker.last_version("identity") == 2

        clk.advance(1.0)
        await ctrl.process_prediction(
            make_prediction(
                status="available",
                risk_score=0.10,
                model_version=BAD_MODEL_VERSION,
                experiment_id=exp_id,
                observed_at=clk.now_utc(),
            ),
            service_key="identity",
        )
        # 2s total since d_red2 (< 5s cooldown): high risk must still be cooldown-blocked!
        clk.advance(1.0)
        d_blk, _, _ = await ctrl.evaluate_prediction_locked(
            make_prediction(
                status="available",
                risk_score=0.80,
                experiment_id=exp_id,
                observed_at=clk.now_utc(),
            ),
            service_key="identity",
        )
        assert d_blk.decision_state == ControllerDecisionState.HOLD
        assert "cooldown" in d_blk.reason.lower()
        assert ctrl.get_service_state(exp_id, "identity").last_policy_change_monotonic == cooldown_ts2  # type: ignore[union-attr]
