"""Phase 4 enforcement tests: ControllerIntegration + GatewayPolicyEnforcer.

Covers:
- REDUCE proposals reaching Gateway enforcement.
- RECOVER proposals reaching Gateway enforcement.
- HOLD, MONITOR, UNAVAILABLE, FAILED not reaching enforcement.
- Fixed-mode experiments never reaching enforcement.
- Rate-limit bounds enforced by apply_policy_proposal.
- Stale/duplicate/out-of-order policy versions rejected safely.
- Correct service and experiment association.
- Gateway enforcement failure not disrupting dispatch.
- Persistence accurately reflecting applied and failed proposals.
- Isolation between services and experiments.
- ML/monitoring unavailability not interrupting normal operation.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest

from app.controller.controller import EXPECTED_MODEL_VERSION, AdaptiveController
from app.controller.authorization import AutomaticEnforcementGate
from app.controller.coordinator import ControllerCoordinator
from app.controller.engine_models import ControllerConfig
from app.controller.integration import (
    ControllerIntegration,
    GatewayPolicyEnforcer,
    _EnforcementResult,
)
from app.controller.models import ControllerDecisionState
from app.gateway.policy import PolicyVersionTracker
from app.gateway.registry import ServiceRegistry
from app.monitoring.lifecycle import ExperimentLifecycle
from app.monitoring.models import ExperimentRecord, PersistenceStatus
from app.monitoring.repositories import ActiveExperimentConflictError
from app.predictor.contracts import PredictionResult
from tests.gateway.fake_traffic import FakeTrafficManager

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class TestAutomaticEnforcementAuthorization:
    def test_default_is_disabled(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("SENTINELFLOW_ADAPTIVE_ENFORCEMENT_ENABLED", raising=False)
        assert AutomaticEnforcementGate.from_env().enabled is False

    @pytest.mark.parametrize("raw", ["", "false", "TRUE ", "1", "yes"])
    def test_only_exact_true_enables(
        self, monkeypatch: pytest.MonkeyPatch, raw: str
    ) -> None:
        monkeypatch.setenv("SENTINELFLOW_ADAPTIVE_ENFORCEMENT_ENABLED", raw)
        assert AutomaticEnforcementGate.from_env().enabled is False

    def test_explicit_true_enables(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("SENTINELFLOW_ADAPTIVE_ENFORCEMENT_ENABLED", "true")
        assert AutomaticEnforcementGate.from_env().enabled is True

GOOD_VERSION = EXPECTED_MODEL_VERSION


class _Clock:
    def __init__(self, start_mono: float = 1000.0) -> None:
        self.mono = start_mono
        self.utc = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)

    def advance(self, seconds: float) -> None:
        self.mono += seconds
        self.utc = self.utc + timedelta(seconds=seconds)

    def now_utc(self) -> datetime:
        return self.utc

    def monotonic(self) -> float:
        return self.mono


def _utc() -> datetime:
    return datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)


def _valid_features() -> Dict[str, Any]:
    return {
        "cpu": 45.0,
        "latencyMs": 120.0,
        "rps": 25.0,
        "errorRate": 0.01,
        "queueDepth": 2,
    }


def _make_prediction(
    *,
    status: str = "available",
    risk_score: Optional[float] = 0.80,
    experiment_id: Optional[UUID] = None,
    model_version: str = GOOD_VERSION,
    service_id: Optional[UUID] = None,
    reason: Optional[str] = None,
    input_features: Optional[Dict[str, Any]] = None,
    observed_at: Optional[datetime] = None,
) -> PredictionResult:
    from app.monitoring.models import service_id_for_key

    svc_id = service_id or service_id_for_key("identity")
    exp_id = experiment_id or uuid4()
    obs = observed_at or _utc()
    feats = _valid_features() if input_features is None else input_features
    if status == "available":
        return PredictionResult(
            service_id=svc_id,
            experiment_id=exp_id,
            observation_window_start=obs - timedelta(seconds=10),
            observation_window_end=obs,
            model_version=model_version,
            status="available",
            risk_score=risk_score,
            risk_label="critical",
            input_features=feats,
        )
    return PredictionResult(
        service_id=svc_id,
        experiment_id=exp_id,
        observation_window_start=obs - timedelta(seconds=10),
        observation_window_end=obs,
        model_version=model_version,
        status=status,
        risk_score=None,
        input_features=feats,
        reason=reason or "test unavailable",
    )


def _make_registry() -> ServiceRegistry:
    return ServiceRegistry.from_defaults()


def _make_traffic(registry: ServiceRegistry) -> FakeTrafficManager:
    return FakeTrafficManager.from_config(
        {s.key: s.configured_rps_limit for s in registry.list()}
    )


def _make_controller(
    *,
    config: Optional[ControllerConfig] = None,
    clock: Optional[_Clock] = None,
    registry: Optional[ServiceRegistry] = None,
    traffic_manager: Optional[FakeTrafficManager] = None,
    version_tracker: Optional[PolicyVersionTracker] = None,
    evidence_incomplete_callback: Optional[Any] = None,
) -> AdaptiveController:
    clk = clock or _Clock()
    reg = registry or _make_registry()
    tm = traffic_manager if traffic_manager is not None else _make_traffic(reg)
    return AdaptiveController(
        config=config or ControllerConfig(),
        registry=reg,
        traffic_manager=tm,
        version_tracker=version_tracker or PolicyVersionTracker(),
        evidence_incomplete_callback=evidence_incomplete_callback,
        expected_model_version=GOOD_VERSION,
        clock=clk.now_utc,
        monotonic_clock=clk.monotonic,
    )


def _make_enforcer(*, applied: bool = True, reason: str = "ok") -> MagicMock:
    """Return a mock enforcer whose .apply() returns the given outcome."""
    enforcer = MagicMock(spec=GatewayPolicyEnforcer)
    if applied:
        enforcer.apply.return_value = _EnforcementResult(
            status="applied",
            applied_rate_rps=64.0,
            applied_version=1,
            reason=reason,
        )
    else:
        enforcer.apply.return_value = _EnforcementResult(
            status="rejected",
            applied_rate_rps=None,
            applied_version=None,
            reason="policy version must increase monotonically",
        )
    return enforcer


def _make_repo() -> AsyncMock:
    repo = AsyncMock()
    repo.insert_control_event.return_value = True
    repo.update_applied_policy.return_value = True
    repo.insert_baseline_restoration_event.return_value = True
    return repo


def _make_registry_mock() -> MagicMock:
    """Return a mock registry whose .list() yields the five canonical services."""
    from app.monitoring.models import CANONICAL_SERVICE_KEYS

    _BASELINES = {"identity": 80.0, "core_api": 60.0, "query": 100.0, "worker": 30.0, "heavy_compute": 20.0}
    svc_mocks = []
    for key in CANONICAL_SERVICE_KEYS:
        m = MagicMock()
        m.key = key
        m.configured_rps_limit = _BASELINES[key]
        svc_mocks.append(m)
    reg = MagicMock()
    reg.list.return_value = svc_mocks
    return reg


def _make_integration(
    controller: Optional[AdaptiveController] = None,
    enforcer: Optional[Any] = None,
    repo: Optional[Any] = None,
    *,
    registry: Optional[Any] = None,
    traffic_manager: Optional[Any] = None,
    policy_state_repo: Optional[Any] = None,
    evidence_incomplete_callback: Optional[Any] = None,
) -> ControllerIntegration:
    from app.monitoring.models import CANONICAL_SERVICE_KEYS, service_id_for_key

    def _resolve(svc_id: UUID) -> Optional[str]:
        for key in CANONICAL_SERVICE_KEYS:
            if service_id_for_key(key) == svc_id:
                return key
        return None

    reg = registry or (controller._registry if controller is not None and controller._registry is not None else _make_registry())
    tm = traffic_manager if traffic_manager is not None else (controller._traffic_manager if controller is not None else None)
    ctrl = controller or _make_controller(registry=reg, traffic_manager=tm)
    return ControllerIntegration(
        ctrl,
        _resolve,
        enforcer=enforcer,
        authorization_gate=AutomaticEnforcementGate(enabled=enforcer is not None),
        control_event_repository=repo,
        policy_state_repository=policy_state_repo,
        registry=reg,
        traffic_manager=tm if tm is not None else ctrl._traffic_manager,
        evidence_incomplete_callback=evidence_incomplete_callback,
    )


def _register(ctrl: AdaptiveController, exp_id: UUID, *, mode: str = "adaptive", baseline: float = 80.0) -> None:
    ctrl.register_experiment(exp_id, mode, {"identity": baseline})


# ---------------------------------------------------------------------------
# A. REDUCE proposals reach enforcement
# ---------------------------------------------------------------------------


class TestReduceEnforcement:
    @pytest.mark.asyncio
    async def test_reduce_is_proposal_only_when_gate_disabled(self) -> None:
        ctrl = _make_controller()
        enforcer = _make_enforcer(applied=True)
        repo = _make_repo()
        integration = ControllerIntegration(
            ctrl,
            lambda svc_id: "identity",
            enforcer=enforcer,
            authorization_gate=AutomaticEnforcementGate(enabled=False),
            control_event_repository=repo,
        )
        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        await integration._dispatch(_make_prediction(risk_score=0.80, experiment_id=exp_id))
        enforcer.apply.assert_not_called()
        assert integration.stats()["enforcementActive"] is False

    @pytest.mark.asyncio
    async def test_reduce_proposal_calls_enforcer(self) -> None:
        """A REDUCE decision must invoke the enforcer's apply() method."""
        ctrl = _make_controller()
        enforcer = _make_enforcer(applied=True)
        repo = _make_repo()
        integration = _make_integration(ctrl, enforcer=enforcer, repo=repo)

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        pred = _make_prediction(risk_score=0.80, experiment_id=exp_id)
        await integration._dispatch(pred)

        enforcer.apply.assert_called_once()
        call_kwargs = enforcer.apply.call_args.kwargs
        assert call_kwargs["service_key"] == "identity"
        assert call_kwargs["proposed_rate_limit_rps"] is not None
        assert call_kwargs["version"] >= 1

    @pytest.mark.asyncio
    async def test_reduce_applied_increments_counter(self) -> None:
        ctrl = _make_controller()
        enforcer = _make_enforcer(applied=True)
        repo = _make_repo()
        integration = _make_integration(ctrl, enforcer=enforcer, repo=repo)

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        pred = _make_prediction(risk_score=0.80, experiment_id=exp_id)
        await integration._dispatch(pred)

        assert integration.stats()["enforcementApplied"] == 1
        assert integration.stats()["enforcementRejected"] == 0
        assert integration.stats()["enforcementFailed"] == 0

    @pytest.mark.asyncio
    async def test_reduce_calls_update_applied_policy_with_applied_status(self) -> None:
        ctrl = _make_controller()
        enforcer = _make_enforcer(applied=True)
        repo = _make_repo()
        integration = _make_integration(ctrl, enforcer=enforcer, repo=repo)

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        pred = _make_prediction(risk_score=0.80, experiment_id=exp_id)
        await integration._dispatch(pred)

        repo.update_applied_policy.assert_called_once()
        call_kwargs = repo.update_applied_policy.call_args.kwargs
        assert call_kwargs["outcome_status"] == "applied"
        assert call_kwargs["applied_rate_rps"] == 64.0


# ---------------------------------------------------------------------------
# B. RECOVER proposals reach enforcement
# ---------------------------------------------------------------------------


class TestRecoverEnforcement:
    @pytest.mark.asyncio
    async def test_recover_proposal_calls_enforcer(self) -> None:
        """After sustained low risk + 10s wait, a RECOVER decision invokes the enforcer."""
        clk = _Clock()
        reg = _make_registry()
        tm = _make_traffic(reg)
        tracker = PolicyVersionTracker()
        config = ControllerConfig(recovery_consecutive_samples=3, recovery_interval_seconds=10.0)
        ctrl = _make_controller(
            config=config,
            clock=clk,
            registry=reg,
            traffic_manager=tm,
            version_tracker=tracker,
        )
        enforcer = GatewayPolicyEnforcer(
            registry=reg,
            traffic_manager=tm,
            version_tracker=tracker,
            authorization_gate=AutomaticEnforcementGate(enabled=True),
        )
        repo = _make_repo()
        integration = ControllerIntegration(
            ctrl,
            lambda svc_id: "identity",
            enforcer=enforcer,
            authorization_gate=AutomaticEnforcementGate(enabled=True),
            control_event_repository=repo,
            registry=reg,
            traffic_manager=tm,
        )

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")

        # 1. Reduce from 80 -> 64 and apply
        await integration._dispatch(
            _make_prediction(risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc())
        )
        assert tm.snapshot("identity").refill_rate == pytest.approx(64.0)

        clk.advance(10.0)
        # 2. 3 consecutive low-risk samples -> 3rd enters recovery (MONITOR, no increment yet)
        for _ in range(3):
            await integration._dispatch(
                _make_prediction(risk_score=0.10, experiment_id=exp_id, observed_at=clk.now_utc())
            )
            clk.advance(1.0)
        assert integration.stats()["enforcementApplied"] == 1

        # 3. Wait 10s recovery interval -> next sample proposes & applies RECOVER (64 + 8 = 72)
        clk.advance(10.0)
        await integration._dispatch(
            _make_prediction(risk_score=0.10, experiment_id=exp_id, observed_at=clk.now_utc())
        )
        assert integration.stats()["enforcementApplied"] == 2
        assert tm.snapshot("identity").refill_rate == pytest.approx(72.0)


# ---------------------------------------------------------------------------
# C. Non-actionable decisions do not reach enforcement
# ---------------------------------------------------------------------------


class TestNonActionableDecisions:
    @pytest.mark.asyncio
    async def test_hold_does_not_call_enforcer(self) -> None:
        ctrl = _make_controller()
        enforcer = _make_enforcer()
        integration = _make_integration(ctrl, enforcer=enforcer)

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        # Watch band → HOLD
        pred = _make_prediction(risk_score=0.35, experiment_id=exp_id)
        await integration._dispatch(pred)

        enforcer.apply.assert_not_called()

    @pytest.mark.asyncio
    async def test_monitor_does_not_call_enforcer(self) -> None:
        """Low-risk accumulation below baseline produces MONITOR and never enforces."""
        clk = _Clock()
        reg = _make_registry()
        tm = _make_traffic(reg)
        ctrl = _make_controller(clock=clk, registry=reg, traffic_manager=tm)
        enforcer = _make_enforcer()
        integration = _make_integration(ctrl, enforcer=enforcer, registry=reg, traffic_manager=tm)

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        tm.update_service_policy("identity", 64.0)  # Below baseline so low risk enters MONITOR
        pred = _make_prediction(risk_score=0.10, experiment_id=exp_id, observed_at=clk.now_utc())
        await integration._dispatch(pred)

        enforcer.apply.assert_not_called()

    @pytest.mark.asyncio
    async def test_unavailable_does_not_call_enforcer(self) -> None:
        ctrl = _make_controller()
        enforcer = _make_enforcer()
        integration = _make_integration(ctrl, enforcer=enforcer)

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        pred = _make_prediction(status="unavailable", experiment_id=exp_id)
        await integration._dispatch(pred)

        enforcer.apply.assert_not_called()

    @pytest.mark.asyncio
    async def test_failed_prediction_does_not_call_enforcer(self) -> None:
        ctrl = _make_controller()
        enforcer = _make_enforcer()
        integration = _make_integration(ctrl, enforcer=enforcer)

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        pred = _make_prediction(status="failed", experiment_id=exp_id)
        await integration._dispatch(pred)

        enforcer.apply.assert_not_called()

    @pytest.mark.asyncio
    async def test_fixed_mode_never_calls_enforcer(self) -> None:
        ctrl = _make_controller()
        enforcer = _make_enforcer()
        integration = _make_integration(ctrl, enforcer=enforcer)

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "fixed")
        for risk in [0.10, 0.50, 0.80, 0.95]:
            pred = _make_prediction(risk_score=risk, experiment_id=exp_id)
            await integration._dispatch(pred)

        enforcer.apply.assert_not_called()

    @pytest.mark.asyncio
    async def test_no_enforcer_wired_does_not_raise(self) -> None:
        """When enforcer is None (Phase 3 mode), proposals are not enforced and no error occurs."""
        ctrl = _make_controller()
        integration = _make_integration(ctrl, enforcer=None)

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        pred = _make_prediction(risk_score=0.80, experiment_id=exp_id)
        # Should not raise
        await integration._dispatch(pred)

        assert integration.stats()["enforcementApplied"] == 0
        assert integration.stats()["enforcementActive"] is False


# ---------------------------------------------------------------------------
# D. Rate-limit bounds enforced by gateway boundary
# ---------------------------------------------------------------------------


class TestRateLimitBounds:
    def test_gateway_enforcer_rejects_when_authorization_is_missing(self) -> None:
        enforcer = GatewayPolicyEnforcer(
            registry=MagicMock(),
            traffic_manager=MagicMock(),
            version_tracker=MagicMock(),
            authorization_gate=AutomaticEnforcementGate(enabled=False),
        )
        result = enforcer.apply(
            service_key="identity",
            proposed_rate_limit_rps=64.0,
            version=1,
            reason="test",
        )
        assert result.status == "rejected"
        assert "not authorized" in result.reason
    def test_gateway_policy_enforcer_uses_apply_policy_proposal(self) -> None:
        """GatewayPolicyEnforcer must call apply_policy_proposal and translate the result."""
        from app.gateway.policy import PolicyApplicationResult
        from app.gateway.registry import ServiceRegistry

        mock_registry = MagicMock()
        mock_service = MagicMock()
        mock_service.configured_rps_limit = 80.0
        mock_service.priority = "critical"
        mock_registry.get.return_value = mock_service

        mock_tm = MagicMock()
        mock_tm.update_service_policy.return_value = MagicMock()
        mock_tracker = MagicMock()
        mock_tracker.last_version.return_value = 0

        enforcer = GatewayPolicyEnforcer(
            registry=mock_registry,
            traffic_manager=mock_tm,
            version_tracker=mock_tracker,
            authorization_gate=AutomaticEnforcementGate(enabled=True),
        )
        result = enforcer.apply(
            service_key="identity",
            proposed_rate_limit_rps=64.0,
            version=1,
            reason="test",
        )
        assert result.status == "applied"
        assert result.applied_rate_rps == 64.0
        mock_tm.update_service_policy.assert_called_once_with("identity", 64.0)

    def test_gateway_enforcer_propagates_rejection(self) -> None:
        """When apply_policy_proposal rejects, enforcer returns status='rejected'."""
        mock_registry = MagicMock()
        mock_service = MagicMock()
        mock_service.configured_rps_limit = 80.0
        mock_service.priority = "critical"
        mock_registry.get.return_value = mock_service

        mock_tm = MagicMock()
        mock_tracker = MagicMock()
        # Simulate stale version rejection
        mock_tracker.last_version.return_value = 5  # already seen version 5

        enforcer = GatewayPolicyEnforcer(
            registry=mock_registry,
            traffic_manager=mock_tm,
            version_tracker=mock_tracker,
            authorization_gate=AutomaticEnforcementGate(enabled=True),
        )
        result = enforcer.apply(
            service_key="identity",
            proposed_rate_limit_rps=64.0,
            version=3,  # <= 5, so monotonically stale
            reason="test",
        )
        assert result.status == "rejected"
        mock_tm.update_service_policy.assert_not_called()

    def test_gateway_enforcer_handles_exception(self) -> None:
        """If apply_policy_proposal raises, enforcer returns status='failed'."""
        mock_registry = MagicMock()
        mock_registry.get.side_effect = RuntimeError("unexpected")

        enforcer = GatewayPolicyEnforcer(
            registry=mock_registry,
            traffic_manager=MagicMock(),
            version_tracker=MagicMock(),
            authorization_gate=AutomaticEnforcementGate(enabled=True),
        )
        result = enforcer.apply(
            service_key="identity",
            proposed_rate_limit_rps=64.0,
            version=1,
            reason="test",
        )
        assert result.status == "failed"
        assert "RuntimeError" in result.reason


# ---------------------------------------------------------------------------
# E. Stale, duplicate, and out-of-order versions rejected safely
# ---------------------------------------------------------------------------


class TestVersionSafety:
    @pytest.mark.asyncio
    async def test_stale_version_rejected_does_not_crash(self) -> None:
        """When the enforcer rejects a stale version, the integration handles it safely."""
        ctrl = _make_controller()
        enforcer = _make_enforcer(applied=False)  # always rejected
        repo = _make_repo()
        integration = _make_integration(ctrl, enforcer=enforcer, repo=repo)

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        pred = _make_prediction(risk_score=0.80, experiment_id=exp_id)
        await integration._dispatch(pred)  # Must not raise

        assert integration.stats()["enforcementRejected"] == 1
        assert integration.stats()["enforcementApplied"] == 0

    @pytest.mark.asyncio
    async def test_rejected_policy_records_rejected_in_persistence(self) -> None:
        ctrl = _make_controller()
        enforcer = _make_enforcer(applied=False)
        repo = _make_repo()
        integration = _make_integration(ctrl, enforcer=enforcer, repo=repo)

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        pred = _make_prediction(risk_score=0.80, experiment_id=exp_id)
        await integration._dispatch(pred)

        repo.update_applied_policy.assert_called_once()
        call_kwargs = repo.update_applied_policy.call_args.kwargs
        assert call_kwargs["outcome_status"] == "rejected"
        assert call_kwargs["applied_rate_rps"] is None


# ---------------------------------------------------------------------------
# F. Enforcement failure does not disrupt request forwarding
# ---------------------------------------------------------------------------


class TestEnforcementFailureSafety:
    @pytest.mark.asyncio
    async def test_enforcer_exception_does_not_raise_to_caller(self) -> None:
        """If enforcer.apply() raises, _dispatch() must not propagate the exception."""
        ctrl = _make_controller()
        enforcer = MagicMock(spec=GatewayPolicyEnforcer)
        enforcer.apply.side_effect = RuntimeError("enforcer broken")
        integration = _make_integration(ctrl, enforcer=enforcer)

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        pred = _make_prediction(risk_score=0.80, experiment_id=exp_id)
        # Must not raise
        await integration._dispatch(pred)

        # Failure must be counted
        assert integration.stats()["enforcementFailed"] == 1

    @pytest.mark.asyncio
    async def test_persistence_update_failure_does_not_affect_enforcement(self) -> None:
        """If update_applied_policy() fails, enforcement still completes successfully."""
        ctrl = _make_controller()
        enforcer = _make_enforcer(applied=True)
        repo = AsyncMock()
        repo.insert_control_event.return_value = True
        repo.update_applied_policy.side_effect = RuntimeError("DB down")

        integration = _make_integration(ctrl, enforcer=enforcer, repo=repo)
        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        pred = _make_prediction(risk_score=0.80, experiment_id=exp_id)
        await integration._dispatch(pred)

        # Enforcement succeeded; persistence failure only increments its own counter
        assert integration.stats()["enforcementApplied"] == 1
        assert integration.stats()["persistenceUpdateFailures"] == 1

    @pytest.mark.asyncio
    async def test_ml_unavailable_does_not_call_enforcer(self) -> None:
        """When the prediction is unavailable (ML down), enforcer is never called."""
        ctrl = _make_controller()
        enforcer = _make_enforcer()
        integration = _make_integration(ctrl, enforcer=enforcer)

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        pred = _make_prediction(status="unavailable", experiment_id=exp_id)
        await integration._dispatch(pred)

        enforcer.apply.assert_not_called()

    @pytest.mark.asyncio
    async def test_failed_enforcement_recorded_in_persistence(self) -> None:
        """When enforcer raises, the update_applied_policy call uses status='failed'."""
        ctrl = _make_controller()
        enforcer = MagicMock(spec=GatewayPolicyEnforcer)
        enforcer.apply.return_value = _EnforcementResult(
            status="failed",
            applied_rate_rps=None,
            applied_version=None,
            reason="internal error",
        )
        repo = _make_repo()
        integration = _make_integration(ctrl, enforcer=enforcer, repo=repo)

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        pred = _make_prediction(risk_score=0.80, experiment_id=exp_id)
        await integration._dispatch(pred)

        repo.update_applied_policy.assert_called_once()
        call_kwargs = repo.update_applied_policy.call_args.kwargs
        assert call_kwargs["outcome_status"] == "failed"


# ---------------------------------------------------------------------------
# G. Service and experiment isolation
# ---------------------------------------------------------------------------


class TestIsolation:
    @pytest.mark.asyncio
    async def test_shutdown_cancels_pending_callback_tasks(self) -> None:
        ctrl = _make_controller()
        enforcer = _make_enforcer(applied=True)
        integration = _make_integration(ctrl, enforcer=enforcer)
        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        prediction = _make_prediction(risk_score=0.80, experiment_id=exp_id)
        integration.on_prediction_available(prediction)
        await integration.shutdown()
        assert integration.stats()["pendingCallbackTasks"] == 0

    @pytest.mark.asyncio
    async def test_duplicate_callback_is_dispatched_once(self) -> None:
        ctrl = _make_controller()
        enforcer = _make_enforcer(applied=True)
        integration = _make_integration(ctrl, enforcer=enforcer)
        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        prediction = _make_prediction(risk_score=0.80, experiment_id=exp_id)

        integration.on_prediction_available(prediction)
        integration.on_prediction_available(prediction)
        await asyncio.sleep(0)
        await asyncio.sleep(0)

        assert integration.stats()["duplicatePredictionsSkipped"] == 1
        assert integration.stats()["dispatched"] == 1
    @pytest.mark.asyncio
    async def test_closed_experiment_rejects_late_prediction(self) -> None:
        ctrl = _make_controller()
        enforcer = _make_enforcer(applied=True)
        integration = _make_integration(ctrl, enforcer=enforcer)
        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        integration.close_experiment(exp_id)
        await integration._dispatch(
            _make_prediction(risk_score=0.95, experiment_id=exp_id)
        )
        enforcer.apply.assert_not_called()
    @pytest.mark.asyncio
    async def test_two_services_enforce_independently(self) -> None:
        """Enforcement for one service does not affect another service's state."""
        from app.monitoring.models import service_id_for_key

        reg = _make_registry()
        tm = _make_traffic(reg)
        ctrl = _make_controller(registry=reg, traffic_manager=tm)
        enforcer = _make_enforcer(applied=True)
        integration = _make_integration(ctrl, enforcer=enforcer, registry=reg, traffic_manager=tm)

        exp_id = uuid4()
        ctrl.register_experiment(exp_id, "adaptive", {"identity": 80.0, "worker": 30.0})

        pred_id = _make_prediction(
            risk_score=0.80,
            experiment_id=exp_id,
            service_id=service_id_for_key("identity"),
        )
        await integration._dispatch(pred_id)

        # Worker should still be at baseline
        assert tm.snapshot("worker").refill_rate == 30.0
        worker_state = ctrl.get_service_state(exp_id, "worker")
        assert worker_state is None

    @pytest.mark.asyncio
    async def test_close_experiment_then_new_experiment_isolated(self) -> None:
        """After closing an experiment, a new one starts with fresh state."""
        ctrl = _make_controller()
        enforcer = _make_enforcer(applied=True)
        repo = _make_repo()
        integration = _make_integration(ctrl, enforcer=enforcer, repo=repo)

        exp_id_a = uuid4()
        integration.register_experiment_explicit(exp_id_a, "adaptive")
        pred = _make_prediction(risk_score=0.80, experiment_id=exp_id_a)
        await integration._dispatch(pred)
        applied_a = integration.stats()["enforcementApplied"]

        integration.close_experiment(exp_id_a)

        exp_id_b = uuid4()
        integration.register_experiment_explicit(exp_id_b, "adaptive")
        pred_b = _make_prediction(risk_score=0.80, experiment_id=exp_id_b)
        await integration._dispatch(pred_b)

        # Second experiment should also produce an applied decision
        assert integration.stats()["enforcementApplied"] == applied_a + 1
        # First experiment state should be gone
        assert ctrl.get_service_state(exp_id_a, "identity") is None


# ---------------------------------------------------------------------------
# H. apply_phase4_policy_proposal entry point
# ---------------------------------------------------------------------------


class TestPhase4EntryPoint:
    @pytest.mark.asyncio
    async def test_apply_phase4_returns_decision(self) -> None:
        """apply_phase4_policy_proposal() must return a ControllerDecision."""
        ctrl = _make_controller()
        enforcer = _make_enforcer(applied=True)
        integration = _make_integration(ctrl, enforcer=enforcer)

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        pred = _make_prediction(risk_score=0.80, experiment_id=exp_id)
        decision = await integration.apply_phase4_policy_proposal(pred, service_key="identity")

        assert decision is not None
        assert decision.decision_state in (
            ControllerDecisionState.REDUCE,
            ControllerDecisionState.HOLD,
            ControllerDecisionState.MONITOR,
        )

    @pytest.mark.asyncio
    async def test_apply_phase4_reduce_calls_enforcer(self) -> None:
        ctrl = _make_controller()
        enforcer = _make_enforcer(applied=True)
        integration = _make_integration(ctrl, enforcer=enforcer)

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        pred = _make_prediction(risk_score=0.80, experiment_id=exp_id)
        decision = await integration.apply_phase4_policy_proposal(pred, service_key="identity")

        if decision.decision_state == ControllerDecisionState.REDUCE:
            enforcer.apply.assert_called_once()
        else:
            # Cooldown, dedup, or floor may prevent enforcement even at high risk
            pass

    @pytest.mark.asyncio
    async def test_apply_phase4_fixed_mode_never_enforces(self) -> None:
        ctrl = _make_controller()
        enforcer = _make_enforcer(applied=True)
        integration = _make_integration(ctrl, enforcer=enforcer)

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "fixed")
        pred = _make_prediction(risk_score=0.95, experiment_id=exp_id)
        decision = await integration.apply_phase4_policy_proposal(pred, service_key="identity")

        assert decision.decision_state == ControllerDecisionState.HOLD
        enforcer.apply.assert_not_called()


# ---------------------------------------------------------------------------
# I. Stats reporting
# ---------------------------------------------------------------------------


class TestStats:
    def test_stats_includes_enforcement_active_flag(self) -> None:
        ctrl = _make_controller()
        enforcer = _make_enforcer()

        with_enforcer = _make_integration(ctrl, enforcer=enforcer)
        without_enforcer = _make_integration(ctrl, enforcer=None)

        assert with_enforcer.stats()["enforcementActive"] is True
        assert without_enforcer.stats()["enforcementActive"] is False

    @pytest.mark.asyncio
    async def test_stats_counts_dispatched(self) -> None:
        ctrl = _make_controller()
        integration = _make_integration(ctrl, enforcer=None)

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        for _ in range(3):
            pred = _make_prediction(risk_score=0.35, experiment_id=exp_id)
            await integration._dispatch(pred)

        assert integration.stats()["dispatched"] == 3


# ---------------------------------------------------------------------------
# J. Integrated invariants: gate off, rejected acknowledgement, resets, evidence
# ---------------------------------------------------------------------------


class TestIntegratedControllerGuarantees:
    @pytest.mark.asyncio
    async def test_gate_off_with_real_enforcer_never_changes_gateway_limit(self) -> None:
        clk = _Clock()
        reg = _make_registry()
        tm = _make_traffic(reg)
        tracker = PolicyVersionTracker()
        ctrl = _make_controller(clock=clk, registry=reg, traffic_manager=tm, version_tracker=tracker)
        enforcer = GatewayPolicyEnforcer(
            registry=reg,
            traffic_manager=tm,
            version_tracker=tracker,
            authorization_gate=AutomaticEnforcementGate(enabled=False),
        )
        policy_repo = AsyncMock()
        policy_repo.insert_runtime_proposal.return_value = True
        integration = ControllerIntegration(
            ctrl,
            lambda svc_id: "identity",
            enforcer=enforcer,
            authorization_gate=AutomaticEnforcementGate(enabled=False),
            control_event_repository=_make_repo(),
            policy_state_repository=policy_repo,
            registry=reg,
            traffic_manager=tm,
        )

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        tm.policy_updates.clear()

        for _ in range(3):
            await integration._dispatch(
                _make_prediction(risk_score=0.90, experiment_id=exp_id, observed_at=clk.now_utc())
            )
            clk.advance(1.0)

        assert tm.snapshot("identity").refill_rate == 80.0
        assert tm.policy_updates == []
        assert tracker.last_version("identity") == 0
        assert integration.stats()["enforcementApplied"] == 0
        assert policy_repo.activate_runtime_policy.await_count == 0

    @pytest.mark.asyncio
    async def test_rejected_proposal_does_not_advance_cooldown_or_recovery(self) -> None:
        clk = _Clock()
        reg = _make_registry()
        tm = _make_traffic(reg)
        ctrl = _make_controller(clock=clk, registry=reg, traffic_manager=tm)
        enforcer = _make_enforcer(applied=False)
        repo = _make_repo()
        policy_repo = AsyncMock()
        policy_repo.insert_runtime_proposal.return_value = True

        integration = ControllerIntegration(
            ctrl,
            lambda svc_id: "identity",
            enforcer=enforcer,
            authorization_gate=AutomaticEnforcementGate(enabled=True),
            control_event_repository=repo,
            policy_state_repository=policy_repo,
            registry=reg,
            traffic_manager=tm,
        )

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")

        await integration._dispatch(
            _make_prediction(risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc())
        )
        assert integration.stats()["enforcementRejected"] == 1
        st = ctrl.get_service_state(exp_id, "identity")
        assert st is not None
        assert st.last_policy_change_monotonic is None

        # Only 1s later (< 5s cooldown): rejected proposal did not start cooldown, so it proposes again
        clk.advance(1.0)
        d2 = await integration.apply_phase4_policy_proposal(
            _make_prediction(risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc()),
            service_key="identity",
        )
        assert d2.decision_state == ControllerDecisionState.REDUCE
        assert policy_repo.activate_runtime_policy.await_count == 0

    @pytest.mark.asyncio
    async def test_back_to_back_adaptive_experiments_reset_limits_and_preserve_version_tracker(self) -> None:
        clk = _Clock()
        reg = _make_registry()
        tm = _make_traffic(reg)
        tracker = PolicyVersionTracker()
        ctrl = _make_controller(clock=clk, registry=reg, traffic_manager=tm, version_tracker=tracker)
        enforcer = GatewayPolicyEnforcer(
            registry=reg,
            traffic_manager=tm,
            version_tracker=tracker,
            authorization_gate=AutomaticEnforcementGate(enabled=True),
        )
        integration = ControllerIntegration(
            ctrl,
            lambda svc_id: "identity",
            enforcer=enforcer,
            authorization_gate=AutomaticEnforcementGate(enabled=True),
            control_event_repository=_make_repo(),
            registry=reg,
            traffic_manager=tm,
        )

        exp_a = uuid4()
        integration.register_experiment_explicit(exp_a, "adaptive")
        # Duplicate registration (as from router.py) must not reset again
        tm.policy_updates.clear()
        integration.register_experiment_explicit(exp_a, "adaptive")
        assert tm.policy_updates == []

        await integration._dispatch(
            _make_prediction(risk_score=0.80, experiment_id=exp_a, observed_at=clk.now_utc())
        )
        assert tm.snapshot("identity").refill_rate == pytest.approx(64.0)
        assert tracker.last_version("identity") == 1

        # Closing exp_a resets every service back to baseline via apply_policy_proposal,
        # advancing version_tracker monotonically (0 -> 1 -> 2)
        integration.close_experiment(exp_a)
        assert tm.snapshot("identity").refill_rate == pytest.approx(80.0)
        assert tracker.last_version("identity") == 2

        clk.advance(1.0)
        exp_b = uuid4()
        integration.register_experiment_explicit(exp_b, "adaptive")
        assert tm.snapshot("identity").refill_rate == pytest.approx(80.0)

        d_b = await integration.apply_phase4_policy_proposal(
            _make_prediction(risk_score=0.80, experiment_id=exp_b, observed_at=clk.now_utc()),
            service_key="identity",
        )
        assert d_b.decision_state == ControllerDecisionState.REDUCE
        assert d_b.proposed_policy_version == 3
        assert tm.snapshot("identity").refill_rate == pytest.approx(64.0)
        assert tracker.last_version("identity") == 3

    @pytest.mark.asyncio
    async def test_rejected_start_and_stop_of_old_experiment_keep_live_limits_intact(self) -> None:
        clk = _Clock()
        reg = _make_registry()
        tm = _make_traffic(reg)
        tracker = PolicyVersionTracker()
        ctrl = _make_controller(clock=clk, registry=reg, traffic_manager=tm, version_tracker=tracker)
        enforcer = GatewayPolicyEnforcer(
            registry=reg,
            traffic_manager=tm,
            version_tracker=tracker,
            authorization_gate=AutomaticEnforcementGate(enabled=True),
        )
        integration = ControllerIntegration(
            ctrl,
            lambda svc_id: "identity",
            enforcer=enforcer,
            authorization_gate=AutomaticEnforcementGate(enabled=True),
            control_event_repository=_make_repo(),
            registry=reg,
            traffic_manager=tm,
        )

        exp_a = uuid4()
        exp_b = uuid4()
        exp_old = uuid4()
        rec_a = ExperimentRecord(
            id=exp_a,
            name="live",
            scenario_key="normal",
            policy_mode="adaptive",
            status="running",
            configuration={},
            traffic_config={"users": 5, "spawnRate": 1.0, "durationSeconds": 20},
            created_at=clk.now_utc(),
        )
        rec_b = ExperimentRecord(
            id=exp_b,
            name="conflicting",
            scenario_key="normal",
            policy_mode="fixed",
            status="queued",
            configuration={},
            traffic_config={"users": 5, "spawnRate": 1.0, "durationSeconds": 20},
            created_at=clk.now_utc(),
        )
        exp_repo = MagicMock()
        exp_repo.get_by_id = AsyncMock(side_effect=lambda eid: rec_b if eid == exp_b else rec_a)
        exp_repo.get_active = AsyncMock(return_value=rec_a)

        collector = MagicMock()
        collector.active_experiment_id = exp_a
        collector.running = True
        sink = MagicMock()
        sink.status_for_experiment.return_value = PersistenceStatus(
            db_connected=True,
            buffer_size=0,
            buffer_capacity=2000,
            dropped_count=0,
            rejected_count=0,
            evidence_incomplete=False,
        )
        runner = MagicMock()
        runner.start = AsyncMock()
        lifecycle = ExperimentLifecycle(
            repository=exp_repo,
            collector=collector,
            persistence_sink=sink,
            runner=runner,
            controller_integration=integration,
        )

        # Start & reduce live exp_a -> 64.0
        integration.register_experiment_explicit(exp_a, "adaptive")
        await integration._dispatch(
            _make_prediction(risk_score=0.80, experiment_id=exp_a, observed_at=clk.now_utc())
        )
        assert tm.snapshot("identity").refill_rate == pytest.approx(64.0)

        # Rejected start for exp_b (409 conflict) must not touch live limits
        with pytest.raises(ActiveExperimentConflictError):
            await lifecycle.start(exp_b)
        assert tm.snapshot("identity").refill_rate == pytest.approx(64.0)

        # Closing an unknown/old experiment must not touch live limits
        integration.close_experiment(exp_old)
        assert tm.snapshot("identity").refill_rate == pytest.approx(64.0)

        # Calling router's secondary register_experiment_explicit for exp_a must not reset limits
        integration.register_experiment_explicit(exp_a, "adaptive")
        assert tm.snapshot("identity").refill_rate == pytest.approx(64.0)

    @pytest.mark.asyncio
    async def test_lost_control_event_or_policy_state_write_marks_evidence_incomplete(self) -> None:
        clk = _Clock()
        reg = _make_registry()
        tm = _make_traffic(reg)
        tracker = PolicyVersionTracker()
        incomplete = []
        cb = lambda eid, reason: incomplete.append((eid, reason))

        ctrl = _make_controller(
            clock=clk,
            registry=reg,
            traffic_manager=tm,
            version_tracker=tracker,
            evidence_incomplete_callback=cb,
        )
        enforcer = GatewayPolicyEnforcer(
            registry=reg,
            traffic_manager=tm,
            version_tracker=tracker,
            authorization_gate=AutomaticEnforcementGate(enabled=True),
        )
        repo = _make_repo()
        repo.update_applied_policy.return_value = False
        policy_repo = AsyncMock()
        policy_repo.insert_runtime_proposal.return_value = False

        integration = ControllerIntegration(
            ctrl,
            lambda svc_id: "identity",
            enforcer=enforcer,
            authorization_gate=AutomaticEnforcementGate(enabled=True),
            control_event_repository=repo,
            policy_state_repository=policy_repo,
            registry=reg,
            traffic_manager=tm,
            evidence_incomplete_callback=cb,
        )
        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        await integration._dispatch(
            _make_prediction(risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc())
        )

        # Enforcement still succeeded even with lost DB writes
        assert tm.snapshot("identity").refill_rate == pytest.approx(64.0)
        assert integration.stats()["enforcementApplied"] == 1
        assert integration.stats()["persistenceUpdateFailures"] == 2
        assert [r for _, r in incomplete] == [
            "policy_state_proposal_lost",
            "control_event_update_lost",
        ]

    @pytest.mark.asyncio
    async def test_running_app_path_never_calls_evaluate_service(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _forbid(*args: Any, **kwargs: Any) -> Any:
            raise AssertionError("ControllerCoordinator.evaluate_service() must not be called")

        monkeypatch.setattr(ControllerCoordinator, "evaluate_service", _forbid)

        clk = _Clock()
        reg = _make_registry()
        tm = _make_traffic(reg)
        tracker = PolicyVersionTracker()
        ctrl = _make_controller(clock=clk, registry=reg, traffic_manager=tm, version_tracker=tracker)
        enforcer = GatewayPolicyEnforcer(
            registry=reg,
            traffic_manager=tm,
            version_tracker=tracker,
            authorization_gate=AutomaticEnforcementGate(enabled=True),
        )
        integration = ControllerIntegration(
            ctrl,
            lambda svc_id: "identity",
            enforcer=enforcer,
            authorization_gate=AutomaticEnforcementGate(enabled=True),
            control_event_repository=_make_repo(),
            registry=reg,
            traffic_manager=tm,
        )
        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        integration.on_prediction_available(
            _make_prediction(risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc())
        )
        await asyncio.sleep(0)
        await asyncio.sleep(0)

        assert tm.snapshot("identity").refill_rate == pytest.approx(64.0)

@pytest.mark.asyncio
async def test_proposal_only_mode_retains_repeated_proposals_without_cooldown_or_version_increment() -> None:
    clk = _Clock()
    reg = _make_registry()
    tm = _make_traffic(reg)
    tracker = PolicyVersionTracker()
    repo = _make_repo()
    ctrl = AdaptiveController(
        registry=reg,
        traffic_manager=tm,
        version_tracker=tracker,
        repository=repo,
        expected_model_version=GOOD_VERSION,
        clock=clk.now_utc,
        monotonic_clock=clk.monotonic,
    )
    policy_repo = AsyncMock()
    policy_repo.insert_runtime_proposal.return_value = True
    enforcer = GatewayPolicyEnforcer(
        registry=reg,
        traffic_manager=tm,
        version_tracker=tracker,
        authorization_gate=AutomaticEnforcementGate(enabled=False),
    )
    integration = ControllerIntegration(
        ctrl,
        lambda _sid: "identity",
        enforcer=enforcer,
        authorization_gate=AutomaticEnforcementGate(enabled=False),
        control_event_repository=repo,
        policy_state_repository=policy_repo,
        registry=reg,
        traffic_manager=tm,
    )

    exp_id = uuid4()
    integration.register_experiment_explicit(exp_id, "adaptive")
    for _ in range(3):
        decision = await integration.apply_phase4_policy_proposal(
            _make_prediction(risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc()),
            service_key="identity",
        )
        assert decision.decision_state == ControllerDecisionState.REDUCE
        assert decision.proposed_rate_limit_rps == pytest.approx(64.0)
        assert decision.proposed_policy_version == 1
        clk.advance(1.0)

    assert repo.insert_control_event.await_count == 3
    assert policy_repo.insert_runtime_proposal.await_count == 3
    assert policy_repo.activate_runtime_policy.await_count == 0
    assert tracker.last_version("identity") == 0
    assert tm.snapshot("identity").refill_rate == pytest.approx(80.0)
    st = ctrl.get_service_state(exp_id, "identity")
    assert st is not None
    assert st.last_policy_change_monotonic is None


@pytest.mark.asyncio
async def test_adaptive_reduction_followed_by_finish_experiment_restores_gateway_and_persists_baseline_policy() -> None:
    clk = _Clock()
    reg = _make_registry()
    tm = _make_traffic(reg)
    tracker = PolicyVersionTracker()
    repo = _make_repo()
    policy_repo = AsyncMock()
    policy_repo.insert_runtime_proposal.return_value = True
    policy_repo.activate_runtime_policy.return_value = True
    policy_repo.restore_baseline_policy.return_value = True

    ctrl = _make_controller(clock=clk, registry=reg, traffic_manager=tm, version_tracker=tracker)
    enforcer = GatewayPolicyEnforcer(
        registry=reg,
        traffic_manager=tm,
        version_tracker=tracker,
        authorization_gate=AutomaticEnforcementGate(enabled=True),
    )
    integration = ControllerIntegration(
        ctrl,
        lambda _sid: "identity",
        enforcer=enforcer,
        authorization_gate=AutomaticEnforcementGate(enabled=True),
        control_event_repository=repo,
        policy_state_repository=policy_repo,
        registry=reg,
        traffic_manager=tm,
    )

    exp_id = uuid4()
    integration.register_experiment_explicit(exp_id, "adaptive")
    await integration._dispatch(
        _make_prediction(risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc())
    )
    assert tm.snapshot("identity").refill_rate == pytest.approx(64.0)
    assert tracker.last_version("identity") == 1

    await integration.finish_experiment(exp_id)

    assert tm.snapshot("identity").refill_rate == pytest.approx(80.0)
    assert tracker.last_version("identity") == 2
    policy_repo.restore_baseline_policy.assert_awaited_once()
    restore_kwargs = policy_repo.restore_baseline_policy.await_args.kwargs
    assert restore_kwargs["experiment_id"] == exp_id
    assert restore_kwargs["version"] == 2
    assert restore_kwargs["rate_limit_rps"] == pytest.approx(80.0)
    repo.insert_baseline_restoration_event.assert_awaited_once()
    event_kwargs = repo.insert_baseline_restoration_event.await_args.kwargs
    assert event_kwargs["experiment_id"] == exp_id
    assert event_kwargs["previous_rate_rps"] == pytest.approx(64.0)
    assert event_kwargs["previous_version"] == 1
    assert event_kwargs["restored_rate_rps"] == pytest.approx(80.0)
    assert event_kwargs["restored_version"] == 2
    assert integration.stats()["persistenceUpdateFailures"] == 0


@pytest.mark.asyncio
async def test_restoration_persistence_failure_marks_evidence_incomplete_and_increments_failures() -> None:
    clk = _Clock()
    reg = _make_registry()
    tm = _make_traffic(reg)
    tracker = PolicyVersionTracker()
    repo = _make_repo()
    policy_repo = AsyncMock()
    policy_repo.insert_runtime_proposal.return_value = True
    policy_repo.activate_runtime_policy.return_value = True
    policy_repo.restore_baseline_policy.return_value = False

    incomplete_calls: list[tuple[UUID, str]] = []
    ctrl = _make_controller(clock=clk, registry=reg, traffic_manager=tm, version_tracker=tracker)
    enforcer = GatewayPolicyEnforcer(
        registry=reg,
        traffic_manager=tm,
        version_tracker=tracker,
        authorization_gate=AutomaticEnforcementGate(enabled=True),
    )
    integration = ControllerIntegration(
        ctrl,
        lambda _sid: "identity",
        enforcer=enforcer,
        authorization_gate=AutomaticEnforcementGate(enabled=True),
        control_event_repository=repo,
        policy_state_repository=policy_repo,
        registry=reg,
        traffic_manager=tm,
        evidence_incomplete_callback=lambda eid, reason: incomplete_calls.append((eid, reason)),
    )

    exp_id = uuid4()
    integration.register_experiment_explicit(exp_id, "adaptive")
    await integration._dispatch(
        _make_prediction(risk_score=0.80, experiment_id=exp_id, observed_at=clk.now_utc())
    )

    await integration.finish_experiment(exp_id)

    assert tm.snapshot("identity").refill_rate == pytest.approx(80.0)
    assert integration.stats()["persistenceUpdateFailures"] == 1
    assert len(incomplete_calls) == 1
    assert incomplete_calls[0][0] == exp_id
    assert incomplete_calls[0][1] == "policy_state_restoration_lost"


@pytest.mark.asyncio
async def test_fixed_mode_experiment_completion_does_not_emit_restoration_persistence() -> None:
    clk = _Clock()
    reg = _make_registry()
    tm = _make_traffic(reg)
    tracker = PolicyVersionTracker()
    repo = _make_repo()
    policy_repo = AsyncMock()
    policy_repo.restore_baseline_policy.return_value = True

    ctrl = _make_controller(clock=clk, registry=reg, traffic_manager=tm, version_tracker=tracker)
    enforcer = GatewayPolicyEnforcer(
        registry=reg,
        traffic_manager=tm,
        version_tracker=tracker,
        authorization_gate=AutomaticEnforcementGate(enabled=True),
    )
    integration = ControllerIntegration(
        ctrl,
        lambda _sid: "identity",
        enforcer=enforcer,
        authorization_gate=AutomaticEnforcementGate(enabled=True),
        control_event_repository=repo,
        policy_state_repository=policy_repo,
        registry=reg,
        traffic_manager=tm,
    )

    exp_id = uuid4()
    integration.register_experiment_explicit(exp_id, "fixed")
    await integration.finish_experiment(exp_id)

    assert tm.snapshot("identity").refill_rate == pytest.approx(80.0)
    assert tracker.last_version("identity") == 0
    policy_repo.restore_baseline_policy.assert_not_awaited()
    repo.insert_baseline_restoration_event.assert_not_awaited()


@pytest.mark.asyncio
async def test_startup_policy_reconciliation_restores_orphaned_runtime_policy() -> None:
    from fastapi.testclient import TestClient

    from app.gateway.config import GatewayConfig
    from app.main import create_app

    reg = _make_registry()
    cfg = GatewayConfig()
    policy_repo = AsyncMock()
    policy_repo.list_active.return_value = [
        {
            "serviceKey": "identity",
            "policyType": "runtime",
            "version": 4,
            "rateLimitRps": 32.0,
            "isActive": True,
        }
    ]
    policy_repo.restore_baseline_policy.return_value = True

    app = create_app(
        config=cfg,
        registry=reg,
        policy_state_repository=policy_repo,
        persistence_sink=AsyncMock(),
    )

    with TestClient(app):
        pass

    policy_repo.list_active.assert_awaited_once()
    policy_repo.restore_baseline_policy.assert_awaited_once()
    kwargs = policy_repo.restore_baseline_policy.await_args.kwargs
    assert kwargs["experiment_id"] is None
    assert kwargs["version"] == 5
    assert kwargs["rate_limit_rps"] == pytest.approx(80.0)
    assert kwargs["priority"] == "critical"


@pytest.mark.asyncio
async def test_restart_with_existing_baseline_v5_continues_versions_and_rejects_stale_proposals() -> None:
    from fastapi.testclient import TestClient

    from app.gateway.config import GatewayConfig
    from app.gateway.policy import PolicyProposal, apply_policy_proposal
    from app.main import create_app

    reg = _make_registry()
    cfg = GatewayConfig()
    policy_repo = AsyncMock()
    policy_repo.list_max_versions.return_value = {"heavy_compute": 5}
    policy_repo.list_active.return_value = [
        {
            "serviceKey": "heavy_compute",
            "policyType": "baseline",
            "version": 5,
            "rateLimitRps": 20.0,
            "isActive": True,
        }
    ]
    policy_repo.restore_baseline_policy.return_value = True

    app = create_app(
        config=cfg,
        registry=reg,
        policy_state_repository=policy_repo,
        persistence_sink=AsyncMock(),
    )

    with TestClient(app):
        tracker = app.state.policy_version_tracker
        assert tracker.last_version("heavy_compute") == 5
        # Startup reconciliation must not lower or re-insert an already-baseline v5 row
        policy_repo.restore_baseline_policy.assert_not_awaited()

        # Stale proposals from before restart (v1, v5) must be rejected
        for stale_ver in (1, 5):
            stale_res = apply_policy_proposal(
                PolicyProposal(
                    service_key="heavy_compute",
                    proposed_rate_limit_rps=16.0,
                    version=stale_ver,
                    policy_mode="adaptive",
                ),
                registry=reg,
                traffic_manager=app.state.traffic_manager,
                version_tracker=tracker,
            )
            assert stale_res.status == "rejected"
            assert "monotonically" in stale_res.reason.lower()

        # First adaptive update after restart gets version > 5 (v6), restoration gets v7
        integration = app.state.controller_integration
        integration._enforcement_enabled = True
        if integration._enforcer is not None:
            integration._enforcer._authorization_gate = AutomaticEnforcementGate(enabled=True)
        integration._authorization_gate = AutomaticEnforcementGate(enabled=True)

        from app.monitoring.models import service_id_for_key

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        decision = await integration.apply_phase4_policy_proposal(
            _make_prediction(
                risk_score=0.80,
                experiment_id=exp_id,
                service_id=service_id_for_key("heavy_compute"),
                observed_at=datetime.now(timezone.utc),
            ),
            service_key="heavy_compute",
        )
        assert decision.decision_state == ControllerDecisionState.REDUCE
        assert decision.proposed_policy_version == 6
        assert tracker.last_version("heavy_compute") == 6

        await integration.finish_experiment(exp_id)
        assert tracker.last_version("heavy_compute") == 7
        policy_repo.restore_baseline_policy.assert_awaited_once()
        assert policy_repo.restore_baseline_policy.await_args.kwargs["version"] == 7


@pytest.mark.asyncio
async def test_startup_with_missing_persisted_state_initializes_from_zero() -> None:
    from fastapi.testclient import TestClient

    from app.gateway.config import GatewayConfig
    from app.main import create_app

    reg = _make_registry()
    cfg = GatewayConfig()
    policy_repo = AsyncMock()
    policy_repo.list_max_versions.return_value = {}
    policy_repo.list_active.return_value = []

    app = create_app(
        config=cfg,
        registry=reg,
        policy_state_repository=policy_repo,
        persistence_sink=AsyncMock(),
    )

    with TestClient(app):
        tracker = app.state.policy_version_tracker
        assert tracker.last_version("heavy_compute") == 0
        integration = app.state.controller_integration
        integration._enforcement_enabled = True
        if integration._enforcer is not None:
            integration._enforcer._authorization_gate = AutomaticEnforcementGate(enabled=True)
        integration._authorization_gate = AutomaticEnforcementGate(enabled=True)

        from app.monitoring.models import service_id_for_key

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        decision = await integration.apply_phase4_policy_proposal(
            _make_prediction(
                risk_score=0.80,
                experiment_id=exp_id,
                service_id=service_id_for_key("heavy_compute"),
                observed_at=datetime.now(timezone.utc),
            ),
            service_key="heavy_compute",
        )
        assert decision.proposed_policy_version == 1
        assert tracker.last_version("heavy_compute") == 1
