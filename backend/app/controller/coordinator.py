"""Orchestration between the adaptive decision engine and gateway policy boundary."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Iterable, Literal, Optional, Protocol

from app.gateway.policy import (
    PolicyApplicationResult,
    PolicyProposal,
    PolicyVersionTracker,
    apply_policy_proposal,
)
from app.gateway.registry import ServiceRegistry
from app.gateway.traffic.models import BucketSnapshot

from .engine import AdaptiveControllerEngine
from .engine_models import ControlDecision, DecisionAction, PredictionInput, ServiceMetricsInput

OutcomeStatus = Literal["no_proposal", "applied", "rejected", "failed", "input_unavailable"]
StepStatus = Literal["proposed", "no_proposal", "failed", "input_unavailable"]
UNKNOWN_SERVICE_KEY = "<unknown-service>"
_RATE_MATCH_TOLERANCE = 1e-9


class CoordinatorTrafficManager(Protocol):
    """Read-only active-policy snapshot plus the gateway's existing update boundary."""

    def snapshot(self, service_key: str) -> BucketSnapshot: ...

    def update_service_policy(self, service_key: str, rps_limit: float) -> object: ...


@dataclass(frozen=True)
class CoordinatorDecisionStep:
    """Result of `ControllerCoordinator.decide` prior to gateway application."""

    service_key: str
    status: StepStatus
    decision: Optional[ControlDecision]
    proposal: Optional[PolicyProposal] = None
    reason: Optional[str] = None


@dataclass(frozen=True)
class CoordinatorOutcome:
    """One service's decision and, when requested, gateway application result."""

    service_key: str
    status: OutcomeStatus
    decision: Optional[ControlDecision]
    application: Optional[PolicyApplicationResult] = None
    reason: Optional[str] = None


def execute_policy_application(
    proposal: PolicyProposal,
    *,
    registry: ServiceRegistry,
    traffic_manager: CoordinatorTrafficManager,
    version_tracker: PolicyVersionTracker,
    apply_proposal: Callable[..., PolicyApplicationResult] = apply_policy_proposal,
) -> tuple[OutcomeStatus, Optional[PolicyApplicationResult], Optional[str]]:
    """Submit a proposal to the Gateway policy boundary and validate the response."""
    try:
        application = apply_proposal(
            proposal,
            registry=registry,
            traffic_manager=traffic_manager,
            version_tracker=version_tracker,
        )
    except Exception as exc:
        return (
            "failed",
            None,
            f"Gateway policy application raised {type(exc).__name__}.",
        )

    if not isinstance(application, PolicyApplicationResult):
        return (
            "failed",
            None,
            "Gateway returned an invalid policy application result.",
        )

    invalid_reason = ControllerCoordinator._validate_application_result(
        application, proposal
    )
    if invalid_reason is not None:
        return ("failed", application, invalid_reason)

    if application.status == "applied":
        return ("applied", application, application.reason)
    if application.status == "rejected":
        return ("rejected", application, application.reason)
    return (
        "failed",
        application,
        application.reason or "Gateway reported policy application failure.",
    )


class ControllerCoordinator:
    """Evaluate services from gateway snapshots and submit eligible proposals.

    The caller must serialize evaluations for the same service. Concurrent
    same-service evaluation is unsupported because snapshot, decision, version
    selection, and application are not one atomic compare-and-apply operation.
    """

    def __init__(
        self,
        *,
        engine: AdaptiveControllerEngine,
        registry: ServiceRegistry,
        traffic_manager: CoordinatorTrafficManager,
        version_tracker: Optional[PolicyVersionTracker] = None,
        apply_proposal: Callable[..., PolicyApplicationResult] = apply_policy_proposal,
    ) -> None:
        self._engine = engine
        self._registry = registry
        self._traffic_manager = traffic_manager
        self._version_tracker = (
            version_tracker if version_tracker is not None else PolicyVersionTracker()
        )
        self._apply_proposal = apply_proposal

    def decide(
        self,
        *,
        service_key: str,
        metrics: Optional[ServiceMetricsInput],
        prediction: Optional[PredictionInput],
    ) -> CoordinatorDecisionStep:
        """Read the gateway limit, run the decision engine, and prepare any proposal."""
        if not isinstance(service_key, str) or not service_key.strip():
            return CoordinatorDecisionStep(
                service_key=UNKNOWN_SERVICE_KEY,
                status="failed",
                decision=None,
                reason="Service key must be a non-empty string.",
            )

        service = self._registry.get(service_key)
        if service is None:
            return CoordinatorDecisionStep(
                service_key=service_key,
                status="input_unavailable",
                decision=None,
                reason="Service is not present in the gateway registry.",
            )

        try:
            snapshot = self._traffic_manager.snapshot(service_key)
        except Exception as exc:
            return CoordinatorDecisionStep(
                service_key=service_key,
                status="failed",
                decision=None,
                reason=f"Gateway active-policy snapshot failed: {type(exc).__name__}.",
            )
        if snapshot is None:
            return CoordinatorDecisionStep(
                service_key=service_key,
                status="input_unavailable",
                decision=None,
                reason="Gateway active-policy snapshot is unavailable.",
            )
        active_rate = getattr(snapshot, "refill_rate", None)
        if (
            getattr(snapshot, "service_key", None) != service_key
            or isinstance(active_rate, bool)
            or not isinstance(active_rate, (int, float))
            or not math.isfinite(float(active_rate))
            or float(active_rate) <= 0.0
        ):
            return CoordinatorDecisionStep(
                service_key=service_key,
                status="input_unavailable",
                decision=None,
                reason="Gateway active-policy snapshot is missing or has an invalid rate.",
            )

        try:
            decision = self._engine.evaluate(
                service_key=service_key,
                baseline_rate_limit_rps=service.configured_rps_limit,
                active_rate_limit_rps=float(active_rate),
                metrics=metrics,
                prediction=prediction,
            )
        except Exception as exc:
            return CoordinatorDecisionStep(
                service_key=service_key,
                status="failed",
                decision=None,
                reason=f"Controller evaluation failed: {type(exc).__name__}.",
            )

        if not decision.should_propose:
            status: StepStatus = (
                "input_unavailable"
                if decision.action == DecisionAction.INPUT_UNAVAILABLE
                else "no_proposal"
            )
            return CoordinatorDecisionStep(
                service_key=service_key,
                status=status,
                decision=decision,
                reason=decision.reason,
            )

        proposed_rate = decision.proposed_rate_limit_rps
        if (
            isinstance(proposed_rate, bool)
            or not isinstance(proposed_rate, (int, float))
            or not math.isfinite(float(proposed_rate))
            or float(proposed_rate) <= 0.0
        ):
            return CoordinatorDecisionStep(
                service_key=service_key,
                status="failed",
                decision=decision,
                reason="Controller requested a proposal without a valid proposed rate.",
            )

        version = self._version_tracker.last_version(service_key) + 1
        proposal = PolicyProposal(
            service_key=service_key,
            proposed_rate_limit_rps=float(proposed_rate),
            version=version,
            reason=decision.reason,
        )
        return CoordinatorDecisionStep(
            service_key=service_key,
            status="proposed",
            decision=decision,
            proposal=proposal,
            reason=decision.reason,
        )

    def apply(
        self, proposal: PolicyProposal
    ) -> tuple[OutcomeStatus, Optional[PolicyApplicationResult], Optional[str]]:
        """Submit a prepared proposal to the gateway policy boundary and validate result."""
        return execute_policy_application(
            proposal,
            registry=self._registry,
            traffic_manager=self._traffic_manager,
            version_tracker=self._version_tracker,
            apply_proposal=self._apply_proposal,
        )

    def acknowledge(
        self,
        decision: ControlDecision,
        *,
        applied: bool,
        applied_at_monotonic: Optional[float] = None,
    ) -> Optional[str]:
        """Record the gateway application outcome in the controller engine."""
        return self._acknowledgement_warning(
            decision, applied=applied, applied_at_monotonic=applied_at_monotonic
        )

    def evaluate_service(
        self,
        *,
        service_key: str,
        metrics: Optional[ServiceMetricsInput],
        prediction: Optional[PredictionInput],
    ) -> CoordinatorOutcome:
        """Read the gateway limit, evaluate, and apply a proposal if requested.

        Calls for the same service must be serialized by the caller; concurrent
        same-service evaluation is not currently supported.
        """
        step = self.decide(service_key=service_key, metrics=metrics, prediction=prediction)
        if step.proposal is None or step.decision is None:
            step_status: OutcomeStatus = (
                "no_proposal" if step.status == "proposed" else step.status
            )
            return CoordinatorOutcome(
                service_key=step.service_key,
                status=step_status,
                decision=step.decision,
                reason=step.reason,
            )

        status, application, reason = self.apply(step.proposal)
        warning = self.acknowledge(step.decision, applied=(status == "applied"))
        return CoordinatorOutcome(
            service_key=step.service_key,
            status=status,
            decision=step.decision,
            application=application,
            reason=self._append_warning(reason, warning),
        )

    def _acknowledgement_warning(
        self,
        decision: ControlDecision,
        *,
        applied: bool,
        applied_at_monotonic: Optional[float] = None,
    ) -> Optional[str]:
        """Record an outcome once, without allowing bookkeeping to mask the gateway."""
        try:
            if applied_at_monotonic is None:
                self._engine.record_application_result(
                    decision,
                    applied=applied,
                )
            else:
                self._engine.record_application_result(
                    decision,
                    applied=applied,
                    applied_at_monotonic=applied_at_monotonic,
                )
        except Exception as exc:
            return (
                "Controller bookkeeping warning: record_application_result failed "
                f"({type(exc).__name__})."
            )
        return None

    @staticmethod
    def _append_warning(reason: Optional[str], warning: Optional[str]) -> Optional[str]:
        if warning is None:
            return reason
        return f"{reason}; {warning}" if reason else warning

    @staticmethod
    def _validate_application_result(
        application: PolicyApplicationResult, proposal: PolicyProposal
    ) -> Optional[str]:
        if application.service_key != proposal.service_key:
            return "Gateway returned a policy result for a different service."
        if (
            isinstance(application.version, bool)
            or not isinstance(application.version, int)
            or application.version != proposal.version
        ):
            return "Gateway returned a policy result with a mismatched version."
        if application.status not in {"applied", "rejected", "failed"}:
            return f"Gateway returned unsupported application status {application.status!r}."
        if application.status != "applied":
            return None

        rate = application.applied_rate_limit_rps
        if isinstance(rate, bool) or not isinstance(rate, (int, float)):
            return "Gateway reported an applied result without a numeric applied rate."
        if not math.isfinite(float(rate)) or float(rate) <= 0.0:
            return "Gateway reported an applied result with a non-finite or non-positive rate."
        if not math.isclose(
            float(rate),
            float(proposal.proposed_rate_limit_rps),
            rel_tol=_RATE_MATCH_TOLERANCE,
            abs_tol=_RATE_MATCH_TOLERANCE,
        ):
            return "Gateway applied rate does not match the proposed rate."
        return None

    def evaluate_services(
        self,
        evaluations: Iterable[object],
    ) -> list[CoordinatorOutcome]:
        """Evaluate `(service_key, metrics, prediction)` entries independently.

        Malformed entries produce a failed result under their identifiable service key,
        or `UNKNOWN_SERVICE_KEY` when the entry does not provide one.
        """
        outcomes: list[CoordinatorOutcome] = []
        for entry in evaluations:
            service_key = (
                entry[0]
                if isinstance(entry, tuple)
                and entry
                and isinstance(entry[0], str)
                and entry[0].strip()
                else UNKNOWN_SERVICE_KEY
            )
            if not isinstance(entry, tuple) or len(entry) != 3:
                outcomes.append(
                    CoordinatorOutcome(
                        service_key=service_key,
                        status="failed",
                        decision=None,
                        reason="Malformed evaluation entry; expected (service_key, metrics, prediction).",
                    )
                )
                continue
            try:
                key, metrics, prediction = entry
                outcomes.append(
                    self.evaluate_service(
                        service_key=key,
                        metrics=metrics,
                        prediction=prediction,
                    )
                )
            except Exception as exc:
                outcomes.append(
                    CoordinatorOutcome(
                        service_key=service_key,
                        status="failed",
                        decision=None,
                        reason=f"Service evaluation failed: {type(exc).__name__}.",
                    )
                )
        return outcomes
