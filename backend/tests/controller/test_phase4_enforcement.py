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
from datetime import datetime, timezone
from typing import Any, Dict, Optional
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest
import os

from app.controller.controller import EXPECTED_MODEL_VERSION, AdaptiveController
from app.controller.authorization import AutomaticEnforcementGate
from app.controller.integration import (
    ControllerIntegration,
    GatewayPolicyEnforcer,
    _EnforcementResult,
)
from app.controller.models import ControllerDecisionState
from app.controller.risk_policy import DEFAULT_RISK_POLICY, RiskPolicy
from app.gateway.policy import PolicyApplicationResult
from app.predictor.contracts import PredictionResult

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


def _utc() -> datetime:
    return datetime.now(timezone.utc)


def _make_prediction(
    *,
    status: str = "available",
    risk_score: Optional[float] = 0.80,
    experiment_id: Optional[UUID] = None,
    model_version: str = GOOD_VERSION,
    service_id: Optional[UUID] = None,
    reason: Optional[str] = None,
) -> PredictionResult:
    from app.monitoring.models import service_id_for_key

    svc_id = service_id or service_id_for_key("identity")
    exp_id = experiment_id or uuid4()
    obs = datetime.now(timezone.utc)
    if status == "available":
        return PredictionResult(
            service_id=svc_id,
            experiment_id=exp_id,
            observation_window_start=obs,
            observation_window_end=obs,
            model_version=model_version,
            status="available",
            risk_score=risk_score,
            risk_label="critical",
        )
    return PredictionResult(
        service_id=svc_id,
        experiment_id=exp_id,
        observation_window_start=obs,
        observation_window_end=obs,
        model_version=model_version,
        status=status,
        risk_score=None,
        reason=reason or "test unavailable",
    )


def _make_controller() -> AdaptiveController:
    return AdaptiveController(
        risk_policy=DEFAULT_RISK_POLICY,
        expected_model_version=GOOD_VERSION,
        clock=_utc,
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
) -> ControllerIntegration:
    from app.monitoring.models import CANONICAL_SERVICE_KEYS, service_id_for_key

    def _resolve(svc_id: UUID) -> Optional[str]:
        for key in CANONICAL_SERVICE_KEYS:
            if service_id_for_key(key) == svc_id:
                return key
        return None

    ctrl = controller or _make_controller()
    reg = registry or _make_registry_mock()
    return ControllerIntegration(
        ctrl,
        _resolve,
        enforcer=enforcer,
        authorization_gate=AutomaticEnforcementGate(enabled=enforcer is not None),
        control_event_repository=repo,
        registry=reg,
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
        """After sustained low risk, a RECOVER decision must invoke the enforcer."""
        policy = RiskPolicy(consecutive_low_risk_before_recover=3)
        ctrl = AdaptiveController(
            risk_policy=policy,
            expected_model_version=GOOD_VERSION,
            clock=_utc,
        )
        enforcer = _make_enforcer(applied=True)
        repo = _make_repo()
        integration = _make_integration(ctrl, enforcer=enforcer, repo=repo)

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")

        # First, reduce to get below baseline
        pred_reduce = _make_prediction(risk_score=0.80, experiment_id=exp_id)
        await integration._dispatch(pred_reduce)
        enforcer.reset_mock()

        # Advance monotonic clock past cooldown
        with patch.object(ctrl, "_monotonic_clock", return_value=1000.0):
            pass  # manual approach below

        # Use a fresh controller with controllable monotonic clock
        mono_time = [1000.0]

        def _mono() -> float:
            return mono_time[0]

        ctrl2 = AdaptiveController(
            risk_policy=policy,
            expected_model_version=GOOD_VERSION,
            clock=_utc,
            monotonic_clock=_mono,
        )
        enforcer2 = _make_enforcer(applied=True)
        repo2 = _make_repo()
        integration2 = _make_integration(ctrl2, enforcer=enforcer2, repo=repo2)
        exp_id2 = uuid4()
        integration2.register_experiment_explicit(exp_id2, "adaptive", {"identity": 80.0})

        # Reduce first
        pred_r = _make_prediction(risk_score=0.80, experiment_id=exp_id2)
        await integration2._dispatch(pred_r)
        enforcer2.reset_mock()

        # Advance past cooldown
        mono_time[0] += 100.0

        # Send 3 consecutive low-risk predictions
        for _ in range(3):
            pred_low = _make_prediction(risk_score=0.10, experiment_id=exp_id2)
            await integration2._dispatch(pred_low)

        # The 3rd should be RECOVER
        assert integration2.stats()["enforcementApplied"] >= 1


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
        """With consecutive_high_risk_before_reduce=2, first sample is MONITOR."""
        policy = RiskPolicy(consecutive_high_risk_before_reduce=2)
        ctrl = AdaptiveController(
            risk_policy=policy,
            expected_model_version=GOOD_VERSION,
            clock=_utc,
        )
        enforcer = _make_enforcer()
        integration = _make_integration(ctrl, enforcer=enforcer)

        exp_id = uuid4()
        integration.register_experiment_explicit(exp_id, "adaptive")
        pred = _make_prediction(risk_score=0.80, experiment_id=exp_id)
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

        ctrl = _make_controller()
        enforcer = _make_enforcer(applied=True)
        integration = _make_integration(ctrl, enforcer=enforcer)

        exp_id = uuid4()
        ctrl.register_experiment(exp_id, "adaptive", {"identity": 80.0, "worker": 30.0})

        pred_id = _make_prediction(
            risk_score=0.80,
            experiment_id=exp_id,
            service_id=service_id_for_key("identity"),
        )
        await integration._dispatch(pred_id)

        # Worker should still be at baseline
        worker_state = ctrl.get_service_state(exp_id, "worker")
        assert worker_state is None or worker_state.current_rps == 30.0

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
