from dataclasses import replace
from datetime import datetime, timezone

import pytest

from app.controller.coordinator import ControllerCoordinator, UNKNOWN_SERVICE_KEY
from app.controller.engine import AdaptiveControllerEngine
from app.controller.engine_models import ControlDecision, DecisionAction, PredictionInput, ServiceMetricsInput
from app.gateway.policy import PolicyApplicationResult, PolicyVersionTracker
from app.gateway.registry import ServiceRegistry
from tests.gateway.fake_traffic import FakeTrafficManager


class Clock:
    def __init__(self):
        self.value = 0.0

    def monotonic(self):
        return self.value

    def now(self):
        return datetime(2026, 1, 1, tzinfo=timezone.utc)


def _inputs(risk=0.8):
    metrics = ServiceMetricsInput(
        cpu=40, latency_ms=20, rps=5, error_rate=0, queue_depth=0,
        observed_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    return metrics, PredictionInput(status="available", risk_score=risk)


def _setup(*, traffic=None, engine=None, apply_proposal=None, tracker=None):
    clock = Clock()
    registry = ServiceRegistry.from_defaults()
    manager = traffic or FakeTrafficManager.from_config(
        {service.key: service.configured_rps_limit for service in registry.list()}
    )
    decision_engine = engine or AdaptiveControllerEngine(
        monotonic_clock=clock.monotonic, utc_clock=clock.now
    )
    kwargs = {} if apply_proposal is None else {"apply_proposal": apply_proposal}
    coordinator = ControllerCoordinator(
        engine=decision_engine,
        registry=registry,
        traffic_manager=manager,
        version_tracker=tracker,
        **kwargs,
    )
    return clock, registry, manager, decision_engine, coordinator


def _evaluate(coordinator, service_key="identity", *, risk=0.8):
    metrics, prediction = _inputs(risk)
    return coordinator.evaluate_service(
        service_key=service_key, metrics=metrics, prediction=prediction
    )


def _result(status, proposal, reason=None):
    return PolicyApplicationResult(
        status=status,
        service_key=proposal.service_key,
        version=proposal.version,
        applied_rate_limit_rps=(proposal.proposed_rate_limit_rps if status == "applied" else None),
        reason=reason or status,
    )


def test_hold_does_not_submit_proposal_or_acknowledge_application():
    calls = []

    def apply(*args, **kwargs):
        calls.append(args)

    _, _, _, engine, coordinator = _setup(apply_proposal=apply)
    result = _evaluate(coordinator, risk=0.4)
    assert result.status == "no_proposal"
    assert calls == []
    assert engine.get_state("identity").last_policy_change_monotonic is None


def test_valid_proposal_uses_gateway_and_acknowledges_only_applied_result():
    _, _, traffic, engine, coordinator = _setup()
    result = _evaluate(coordinator)
    assert result.status == "applied"
    assert result.application.status == "applied"
    assert result.application.version == 1
    assert result.application.applied_rate_limit_rps == 64
    assert traffic.policy_updates == [("identity", 64.0)]
    assert engine.get_state("identity").last_policy_change_monotonic == 0


def test_gateway_rejection_is_recorded_as_not_applied_and_does_not_advance_version():
    proposals = []

    def reject(proposal, **kwargs):
        proposals.append(proposal)
        return _result("rejected", proposal, "gateway rejected")

    tracker = PolicyVersionTracker()
    _, _, _, engine, coordinator = _setup(apply_proposal=reject, tracker=tracker)
    result = _evaluate(coordinator)
    assert result.status == "rejected"
    assert result.application.status == "rejected"
    assert engine.get_state("identity").last_policy_change_monotonic is None
    assert tracker.last_version("identity") == 0
    assert proposals[0].version == 1


@pytest.mark.parametrize("gateway_status,expected", [("failed", "failed"), ("mystery", "failed")])
def test_gateway_returned_failure_or_unknown_status_is_failed(gateway_status, expected):
    def respond(proposal, **kwargs):
        return _result(gateway_status, proposal, "gateway response")

    _, _, _, engine, coordinator = _setup(apply_proposal=respond)
    result = _evaluate(coordinator)
    assert result.status == expected
    assert result.application.status == gateway_status
    assert result.reason == (
        "gateway response" if gateway_status == "failed"
        else "Gateway returned unsupported application status 'mystery'."
    )
    assert engine.get_state("identity").last_policy_change_monotonic is None


@pytest.mark.parametrize(
    "gateway_status,expected_status,expected_applied",
    [("applied", "applied", True), ("rejected", "rejected", False), ("failed", "failed", False)],
)
def test_acknowledgement_exception_preserves_gateway_outcome(
    gateway_status, expected_status, expected_applied
):
    class AcknowledgementRaisesEngine:
        def __init__(self, delegate):
            self.delegate = delegate
            self.acknowledgements = []

        def evaluate(self, **kwargs):
            return self.delegate.evaluate(**kwargs)

        def record_application_result(self, decision, *, applied):
            self.acknowledgements.append(applied)
            raise RuntimeError("bookkeeping failure")

        def __getattr__(self, name):
            return getattr(self.delegate, name)

    returned_application = None

    def respond(proposal, **kwargs):
        nonlocal returned_application
        returned_application = _result(gateway_status, proposal, "gateway outcome")
        return returned_application

    _, _, _, engine, coordinator = _setup(
        engine=AcknowledgementRaisesEngine(
            AdaptiveControllerEngine(monotonic_clock=lambda: 0, utc_clock=lambda: datetime(2026, 1, 1, tzinfo=timezone.utc))
        ),
        apply_proposal=respond,
    )
    outcome = _evaluate(coordinator)
    assert outcome.status == expected_status
    assert outcome.application is returned_application
    assert "bookkeeping warning" in outcome.reason.lower()
    assert engine.acknowledgements == [expected_applied]


@pytest.mark.parametrize(
    "mutation,reason_fragment",
    [
        (lambda result: replace(result, service_key="query"), "different service"),
        (lambda result: replace(result, version=result.version + 1), "mismatched version"),
        (lambda result: replace(result, status="unknown"), "unsupported application status"),
        (lambda result: replace(result, applied_rate_limit_rps=None), "without a numeric"),
        (lambda result: replace(result, applied_rate_limit_rps=float("nan")), "non-finite"),
        (lambda result: replace(result, applied_rate_limit_rps=0), "non-finite"),
        (lambda result: replace(result, applied_rate_limit_rps=-1), "non-finite"),
        (lambda result: replace(result, applied_rate_limit_rps=float("inf")), "non-finite"),
        (lambda result: replace(result, applied_rate_limit_rps=True), "without a numeric"),
        (lambda result: replace(result, applied_rate_limit_rps=63.0), "does not match"),
    ],
)
def test_invalid_gateway_application_result_fails_without_success_acknowledgement(
    mutation, reason_fragment
):
    def respond(proposal, **kwargs):
        return mutation(_result("applied", proposal))

    _, _, _, engine, coordinator = _setup(apply_proposal=respond)
    outcome = _evaluate(coordinator)
    state = engine.get_state("identity")
    assert outcome.status == "failed"
    assert isinstance(outcome.application, PolicyApplicationResult)
    assert reason_fragment in outcome.reason.lower()
    assert state.last_policy_change_monotonic is None
    assert state.recovery_steps_completed == 0

def test_invalid_gateway_result_does_not_advance_recovery_progress():
    clock, _, traffic, engine, _ = _setup()
    traffic.update_service_policy("identity", 40)
    metrics, low_prediction = _inputs(0.1)
    for _ in range(10):
        coordinator = ControllerCoordinator(
            engine=engine,
            registry=ServiceRegistry.from_defaults(),
            traffic_manager=traffic,
            apply_proposal=lambda proposal, **kwargs: _result("rejected", proposal),
        )
        coordinator.evaluate_service(
            service_key="identity", metrics=metrics, prediction=low_prediction
        )
        clock.value += 1
    clock.value += 10

    def wrong_rate(proposal, **kwargs):
        return replace(_result("applied", proposal), applied_rate_limit_rps=proposal.proposed_rate_limit_rps + 1)

    coordinator = ControllerCoordinator(
        engine=engine,
        registry=ServiceRegistry.from_defaults(),
        traffic_manager=traffic,
        apply_proposal=wrong_rate,
    )
    outcome = coordinator.evaluate_service(
        service_key="identity", metrics=metrics, prediction=low_prediction
    )
    state = engine.get_state("identity")
    assert outcome.status == "failed"
    assert state.recovery_active is True
    assert state.recovery_steps_completed == 0
    assert state.last_recovery_step_monotonic is None
    assert state.last_policy_change_monotonic is None


def test_gateway_application_exception_is_failed_and_does_not_acknowledge_success():
    def raise_error(*args, **kwargs):
        raise RuntimeError("integration failure")

    _, _, _, engine, coordinator = _setup(apply_proposal=raise_error)
    result = _evaluate(coordinator)
    assert result.status == "failed"
    assert result.application is None
    assert engine.get_state("identity").last_policy_change_monotonic is None


def test_unavailable_prediction_and_missing_metrics_never_raise_limit():
    clock, _, traffic, _, coordinator = _setup()
    metrics, _ = _inputs()
    unavailable = PredictionInput(status="unavailable", reason="no model output")
    first = coordinator.evaluate_service(
        service_key="identity", metrics=metrics, prediction=unavailable
    )
    clock.value += 1
    second = coordinator.evaluate_service(
        service_key="identity", metrics=None, prediction=_inputs()[1]
    )
    assert first.status == second.status == "input_unavailable"
    assert not first.decision.should_propose
    assert not second.decision.should_propose
    assert traffic.policy_updates == []


@pytest.mark.parametrize("rate", [0, -1, float("nan"), float("inf"), True])
def test_missing_or_invalid_gateway_snapshot_rate_never_proposes(rate):
    class InvalidSnapshotTraffic(FakeTrafficManager):
        def snapshot(self, service_key):
            snap = super().snapshot(service_key)
            return replace(snap, refill_rate=rate)

    traffic = InvalidSnapshotTraffic.from_config({"identity": 80})
    _, _, _, engine, coordinator = _setup(traffic=traffic)
    result = _evaluate(coordinator)
    assert result.status == "input_unavailable"
    assert result.decision is None
    assert traffic.policy_updates == []
    assert engine.get_state("identity") is None


def test_missing_snapshot_does_not_fall_back_to_registry_baseline():
    class MissingSnapshotTraffic(FakeTrafficManager):
        def snapshot(self, service_key):
            return None

    traffic = MissingSnapshotTraffic.from_config({"identity": 80})
    _, _, _, engine, coordinator = _setup(traffic=traffic)
    result = _evaluate(coordinator)
    assert result.status == "input_unavailable"
    assert result.decision is None
    assert traffic.policy_updates == []
    assert engine.get_state("identity") is None


def test_gateway_snapshot_active_rate_is_used_and_next_changed_rate_is_observed():
    clock, _, traffic, _, coordinator = _setup()
    traffic.update_service_policy("identity", 50)
    first = _evaluate(coordinator)
    assert first.decision.previous_rate_limit_rps == 50
    assert first.decision.proposed_rate_limit_rps == 40

    traffic.update_service_policy("identity", 30)
    clock.value += 1
    second = _evaluate(coordinator)
    assert second.decision.previous_rate_limit_rps == 30
    assert second.decision.proposed_rate_limit_rps == 24


def test_gateway_version_tracker_advances_only_after_successful_application():
    from app.gateway.policy import apply_policy_proposal

    clock, _, _, _, _ = _setup()
    registry = ServiceRegistry.from_defaults()
    traffic = FakeTrafficManager.from_config(
        {service.key: service.configured_rps_limit for service in registry.list()}
    )
    tracker = PolicyVersionTracker()
    calls = []

    def reject_once(proposal, **kwargs):
        calls.append(proposal.version)
        if len(calls) == 1:
            return _result("rejected", proposal)
        return apply_policy_proposal(proposal, **kwargs)

    engine = AdaptiveControllerEngine(monotonic_clock=clock.monotonic, utc_clock=clock.now)
    coordinator = ControllerCoordinator(
        engine=engine, registry=registry, traffic_manager=traffic,
        version_tracker=tracker, apply_proposal=reject_once,
    )
    assert _evaluate(coordinator).status == "rejected"
    assert tracker.last_version("identity") == 0
    clock.value += 1
    assert _evaluate(coordinator).status == "applied"
    assert tracker.last_version("identity") == 1
    assert calls == [1, 1]
    clock.value += 5
    assert _evaluate(coordinator).status == "applied"
    assert tracker.last_version("identity") == 2
    assert calls == [1, 1, 2]


def test_unexpected_controller_exception_is_failed_and_submits_no_gateway_proposal():
    class RaisingEngine:
        def evaluate(self, **kwargs):
            raise RuntimeError("engine defect")

    calls = []

    def apply(*args, **kwargs):
        calls.append(args)

    _, _, _, _, coordinator = _setup(engine=RaisingEngine(), apply_proposal=apply)
    result = _evaluate(coordinator)
    assert result.status == "failed"
    assert result.decision is None
    assert "RuntimeError" in result.reason
    assert calls == []


def test_snapshot_exception_is_failed_without_evaluating_or_applying():
    class BrokenSnapshotTraffic(FakeTrafficManager):
        def __init__(self, *args, **kwargs):
            self.snapshot_broken = False
            super().__init__(*args, **kwargs)
            self.snapshot_broken = True

        def snapshot(self, service_key):
            if self.snapshot_broken:
                raise RuntimeError("snapshot unavailable")
            return super().snapshot(service_key)

    traffic = BrokenSnapshotTraffic.from_config({"identity": 80})
    _, _, _, engine, coordinator = _setup(traffic=traffic)
    result = _evaluate(coordinator)
    assert result.status == "failed"
    assert result.decision is None
    assert traffic.policy_updates == []
    assert engine.get_state("identity") is None


def test_proposal_requested_without_rate_fails_without_gateway_call_or_acknowledgement():
    class InvalidDecisionEngine:
        def evaluate(self, **kwargs):
            return ControlDecision(
                service_key=kwargs["service_key"], action=DecisionAction.REDUCE,
                should_propose=True, previous_rate_limit_rps=80,
                proposed_rate_limit_rps=None, baseline_rate_limit_rps=80,
                reason="invalid decision", evaluated_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                evaluated_monotonic=0,
            )

        def record_application_result(self, decision, *, applied):
            raise AssertionError("must not acknowledge an invalid decision")

    calls = []
    _, _, _, _, coordinator = _setup(
        engine=InvalidDecisionEngine(), apply_proposal=lambda *a, **kw: calls.append(a)
    )
    result = _evaluate(coordinator)
    assert result.status == "failed"
    assert result.decision is not None
    assert calls == []


def test_service_failure_does_not_block_other_service_or_share_state():
    class FailsIdentityOnce:
        def __init__(self):
            self.failed = False

        def __call__(self, proposal, **kwargs):
            if proposal.service_key == "identity" and not self.failed:
                self.failed = True
                raise RuntimeError("one service failed")
            from app.gateway.policy import apply_policy_proposal
            return apply_policy_proposal(proposal, **kwargs)

    _, _, _, engine, coordinator = _setup(apply_proposal=FailsIdentityOnce())
    metrics, prediction = _inputs()
    outcomes = coordinator.evaluate_services([
        ("identity", metrics, prediction), ("query", metrics, prediction),
    ])
    assert [item.status for item in outcomes] == ["failed", "applied"]
    assert engine.get_state("identity").last_policy_change_monotonic is None
    assert engine.get_state("query").last_policy_change_monotonic == 0


def test_malformed_batch_entries_are_reported_and_later_valid_entry_is_evaluated():
    _, _, _, engine, coordinator = _setup()
    metrics, prediction = _inputs()
    outcomes = coordinator.evaluate_services([
        ("identity", metrics),
        object(),
        ("identity", metrics, prediction),
    ])
    assert [item.status for item in outcomes] == ["failed", "failed", "applied"]
    assert outcomes[0].service_key == "identity"
    assert outcomes[1].service_key == UNKNOWN_SERVICE_KEY
    assert engine.get_state("identity").last_policy_change_monotonic == 0


def test_unknown_service_does_not_affect_valid_service():
    _, _, _, engine, coordinator = _setup()
    metrics, prediction = _inputs()
    outcomes = coordinator.evaluate_services([
        ("missing", metrics, prediction), ("identity", metrics, prediction),
    ])
    assert [item.status for item in outcomes] == ["input_unavailable", "applied"]
    assert engine.get_state("identity").last_policy_change_monotonic == 0
    assert engine.get_state("missing") is None
