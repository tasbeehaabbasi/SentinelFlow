"""Integration bridge between PredictionCoordinator and AdaptiveController.

Phase 4: connects valid REDUCE and RECOVER controller decisions to the existing
Gateway policy-application boundary (``apply_policy_proposal`` in
``app.gateway.policy``).

Responsibility boundaries (preserved from Phase 3):
- HOLD, MONITOR, UNAVAILABLE, and FAILED decisions never reach the Gateway.
- Fixed-mode experiments never produce REDUCE/RECOVER; the controller enforces
  this upstream, so the integration never needs to filter them separately.
- The existing ``apply_policy_proposal()`` validates bounds (25–100% of baseline),
  monotonic version, rate floor (≥1 RPS), service existence, and policy mode; this
  integration relies on that validation rather than duplicating it.
- Gateway enforcement failures are logged, counted, and recorded in the control
  event (``status='failed'``); they never raise and never disrupt request forwarding.
- Persistence failures are caught and counted but never disrupt enforcement.

Approval status of risk thresholds:
  Risk bands (0.30/0.45/0.70) and step sizes (20%/10%/+10%) are TRD §9 / PRD §6.3
  defaults, implemented per the M7 implementation plan requirement to "apply policy
  atomically at gateway". The ``RiskPolicy.version`` string remains
  ``'v1-trd-defaults-proposed'`` to document that experimental calibration is still
  pending, as noted in AGENTS.md §11.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable, Dict, Optional, Protocol, runtime_checkable
from uuid import UUID

from app.controller.controller import AdaptiveController
from app.controller.models import ControllerDecision, ControllerDecisionState
from app.controller.authorization import AutomaticEnforcementGate
from app.predictor.contracts import PredictionResult

logger = logging.getLogger(__name__)


@runtime_checkable
class PolicyApplierTarget(Protocol):
    """Minimal interface the enforcement path requires from the gateway policy module."""

    def apply(
        self,
        *,
        service_key: str,
        proposed_rate_limit_rps: float,
        version: int,
        reason: str,
    ) -> "_EnforcementResult": ...


class _EnforcementResult:
    """Lightweight result returned by ``EnforcementTarget.apply()``."""

    def __init__(
        self,
        *,
        status: str,  # 'applied' | 'rejected' | 'failed'
        applied_rate_rps: Optional[float],
        applied_version: Optional[int],
        reason: str,
    ) -> None:
        self.status = status
        self.applied_rate_rps = applied_rate_rps
        self.applied_version = applied_version
        self.reason = reason


class GatewayPolicyEnforcer:
    """Thin adapter from ``apply_policy_proposal()`` to the enforcement interface.

    Constructed with the live gateway registry, traffic manager, and version tracker;
    called by ``ControllerIntegration`` when a REDUCE or RECOVER decision should be
    forwarded to the Gateway policy boundary.
    """

    def __init__(
        self,
        *,
        registry: Any,
        traffic_manager: Any,
        version_tracker: Any,
        authorization_gate: Optional[AutomaticEnforcementGate] = None,
    ) -> None:
        self._registry = registry
        self._traffic_manager = traffic_manager
        self._version_tracker = version_tracker
        self._authorization_gate = authorization_gate or AutomaticEnforcementGate()

    def apply(
        self,
        *,
        service_key: str,
        proposed_rate_limit_rps: float,
        version: int,
        reason: str,
    ) -> _EnforcementResult:
        """Call apply_policy_proposal() and translate the result to an _EnforcementResult."""
        from app.gateway.policy import PolicyProposal, apply_policy_proposal

        if not self._authorization_gate.enabled:
            return _EnforcementResult(
                status="rejected",
                applied_rate_rps=None,
                applied_version=None,
                reason="Automatic Gateway enforcement is not authorized.",
            )

        proposal = PolicyProposal(
            service_key=service_key,
            proposed_rate_limit_rps=proposed_rate_limit_rps,
            version=version,
            policy_mode="adaptive",
            reason=reason,
        )
        try:
            result = apply_policy_proposal(
                proposal,
                registry=self._registry,
                traffic_manager=self._traffic_manager,
                version_tracker=self._version_tracker,
            )
        except Exception as exc:
            return _EnforcementResult(
                status="failed",
                applied_rate_rps=None,
                applied_version=None,
                reason=f"apply_policy_proposal raised {type(exc).__name__}",
            )

        if result.status == "applied":
            return _EnforcementResult(
                status="applied",
                applied_rate_rps=result.applied_rate_limit_rps,
                applied_version=version,
                reason=result.reason,
            )
        return _EnforcementResult(
            status="rejected",
            applied_rate_rps=None,
            applied_version=None,
            reason=result.reason,
        )


class ControllerIntegration:
    """Receives PredictionResult objects, evaluates them through the AdaptiveController,
    and — for REDUCE or RECOVER decisions in adaptive experiments — forwards the proposal
    to the Gateway policy-application boundary.

    Phase 4 enforcement requires BOTH:
    1. ``enforcer`` is not None (the GatewayPolicyEnforcer is wired)
    2. ``enforcement_enabled`` is True (explicit authorization gate)

    Default: ``enforcement_enabled=False`` (proposal-only mode).
    Missing configuration always means disabled.
    """

    def __init__(
        self,
        controller: AdaptiveController,
        service_key_resolver: Callable[[UUID], Optional[str]],
        *,
        enforcer: Optional[GatewayPolicyEnforcer] = None,
        enforcement_enabled: bool = False,
        authorization_gate: Optional[AutomaticEnforcementGate] = None,
        control_event_repository: Optional[Any] = None,
        policy_state_repository: Optional[Any] = None,
        registry: Optional[Any] = None,
    ) -> None:
        gate = authorization_gate or AutomaticEnforcementGate(
            enabled=bool(enforcement_enabled)
        )
        self._controller = controller
        self._service_key_resolver = service_key_resolver
        self._enforcer = enforcer
        self._authorization_gate = gate
        self._enforcement_enabled = gate.enabled
        self._control_event_repo = control_event_repository
        self._policy_state_repo = policy_state_repository
        self._registry = registry  # ServiceRegistry for auto-registering experiments
        self._dispatch_errors: int = 0
        self._dispatched: int = 0
        self._enforcement_applied: int = 0
        self._enforcement_rejected: int = 0
        self._enforcement_failed: int = 0
        self._persistence_update_failures: int = 0
        self._duplicate_predictions_skipped: int = 0
        self._closed_experiment_ids: set[UUID] = set()
        self._seen_prediction_ids: set[UUID] = set()
        self._pending_tasks: dict[UUID, set[asyncio.Task[Any]]] = {}

    def register_experiment_explicit(
        self,
        experiment_id: UUID,
        policy_mode: str,
        service_baselines: Optional[Dict[str, float]] = None,
    ) -> None:
        """Register an experiment with its known policy_mode before predictions arrive.

        This is the preferred call path; it avoids the auto-detect approximation
        in ``_auto_register_experiment()``.  Called from the monitoring router
        or lifecycle hook when an experiment transitions to 'running'.
        """
        if service_baselines is None:
            service_baselines = {}
            if self._registry is not None:
                for svc in self._registry.list():
                    service_baselines[svc.key] = svc.configured_rps_limit
        self._controller.register_experiment(experiment_id, policy_mode, service_baselines)

    def close_experiment(self, experiment_id: UUID) -> None:
        """Release all controller state for a finished experiment."""
        self._closed_experiment_ids.add(experiment_id)
        self._controller.close_experiment(experiment_id)
        for task in tuple(self._pending_tasks.pop(experiment_id, ())):
            if not task.done():
                task.cancel()

    # ------------------------------------------------------------------ #
    # Non-blocking callback (called from prediction coordinator)           #
    # ------------------------------------------------------------------ #

    def on_prediction_available(self, prediction: PredictionResult) -> None:
        """Non-blocking callback: schedule controller evaluation on the event loop."""
        exp_id = prediction.experiment_id
        if exp_id is not None and exp_id in self._closed_experiment_ids:
            return
        if prediction.id in self._seen_prediction_ids:
            self._duplicate_predictions_skipped += 1
            return
        self._seen_prediction_ids.add(prediction.id)
        try:
            loop = asyncio.get_running_loop()
            task = loop.create_task(self._dispatch(prediction))
            if exp_id is not None:
                self._pending_tasks.setdefault(exp_id, set()).add(task)

            def _discard(done: asyncio.Task[Any]) -> None:
                if exp_id is not None:
                    tasks = self._pending_tasks.get(exp_id)
                    if tasks is not None:
                        tasks.discard(done)
                        if not tasks:
                            self._pending_tasks.pop(exp_id, None)
                if not done.cancelled():
                    try:
                        done.exception()
                    except Exception:
                        pass

            task.add_done_callback(_discard)
        except RuntimeError:
            # No running event loop (e.g. during tests with sync code)
            self._dispatch_errors += 1

    # ------------------------------------------------------------------ #
    # Internal async dispatch and enforcement                              #
    # ------------------------------------------------------------------ #

    async def _dispatch(self, prediction: PredictionResult) -> None:
        exp_id = prediction.experiment_id
        if exp_id is not None and exp_id in self._closed_experiment_ids:
            return
        service_key = self._service_key_resolver(prediction.service_id)
        if service_key is None:
            self._dispatch_errors += 1
            logger.warning(
                "Cannot resolve service_key for service_id=%s; skipping controller evaluation.",
                str(prediction.service_id),
            )
            return

        # No policy mode is inferred here. Lifecycle registration is required
        # before prediction dispatch; an unregistered experiment fails closed.

        try:
            decision = await self._controller.process_prediction(
                prediction, service_key=service_key
            )
            self._dispatched += 1
        except Exception as exc:
            self._dispatch_errors += 1
            logger.error(
                "Controller dispatch error for service=%s: %s",
                service_key,
                type(exc).__name__,
            )
            return

        try:
            await self._maybe_enforce(decision)
        except Exception as exc:
            self._enforcement_failed += 1
            logger.error(
                "Enforcement error for service=%s decision=%s: %s",
                service_key,
                str(decision.id),
                type(exc).__name__,
            )
    async def _maybe_enforce(self, decision: ControllerDecision) -> None:
        """Forward REDUCE or RECOVER decisions to the Gateway, if authorized.

        Two conditions BOTH required:
        1. self._enforcer is not None (GatewayPolicyEnforcer is wired)
        2. self._enforcement_enabled is True (explicit authorization gate)

        HOLD, MONITOR, UNAVAILABLE, and FAILED decisions are never enforced
        regardless of the authorization state.
        """
        if decision.experiment_id is not None and (
            decision.experiment_id in self._closed_experiment_ids
        ):
            return
        if decision.decision_state not in (
            ControllerDecisionState.REDUCE,
            ControllerDecisionState.RECOVER,
        ):
            return  # Not an actionable proposal

        if decision.proposed_rate_limit_rps is None or decision.proposed_policy_version is None:
            # Should not happen for REDUCE/RECOVER, but guard defensively
            logger.warning(
                "REDUCE/RECOVER decision %s has no proposed rate; skipping enforcement.",
                str(decision.id),
            )
            return

        await self._record_policy_proposal(decision)

        # Authorization gate: proposal persistence is allowed, application is not.
        if self._enforcer is None or not self._authorization_gate.enabled:
            return

        # --- Enforce via the Gateway policy boundary (sync, runs in executor) ---
        try:
            result = await asyncio.to_thread(
                self._enforcer.apply,
                service_key=decision.service_key,
                proposed_rate_limit_rps=decision.proposed_rate_limit_rps,
                version=decision.proposed_policy_version,
                reason=decision.reason,
            )
        except Exception as exc:
            self._enforcement_failed += 1
            logger.error(
                "Enforcer raised unexpectedly for service=%s decision=%s: %s",
                decision.service_key,
                str(decision.id),
                type(exc).__name__,
            )
            await self._record_enforcement_outcome(
                decision,
                _EnforcementResult(
                    status="failed",
                    applied_rate_rps=None,
                    applied_version=None,
                    reason=f"Enforcer raised unexpectedly: {type(exc).__name__}",
                ),
            )
            return

        # --- Count outcomes ---
        if result.status == "applied":
            self._enforcement_applied += 1
            logger.info(
                "Policy applied: service=%s rate=%.2f RPS version=%s (decision=%s)",
                decision.service_key,
                result.applied_rate_rps,
                result.applied_version,
                str(decision.id),
            )
        elif result.status == "rejected":
            self._enforcement_rejected += 1
            logger.warning(
                "Policy rejected by gateway: service=%s reason=%r (decision=%s)",
                decision.service_key,
                result.reason,
                str(decision.id),
            )
        else:
            self._enforcement_failed += 1
            logger.error(
                "Policy enforcement failed: service=%s reason=%r (decision=%s)",
                decision.service_key,
                result.reason,
                str(decision.id),
            )

        # --- Persist the enforcement outcome into the existing control_event row ---
        await self._record_enforcement_outcome(decision, result)

    async def _record_enforcement_outcome(
        self,
        decision: ControllerDecision,
        result: _EnforcementResult,
    ) -> None:
        """Update the persisted control_event row's status and applied_policy fields.

        A database row alone is never treated as proof that enforcement succeeded;
        this call just records what actually happened to the existing proposed row.
        Persistence failures here are counted and logged but never re-raised.
        """
        if self._control_event_repo is None:
            control_event_updated = True
        else:
            try:
                control_event_updated = await self._control_event_repo.update_applied_policy(
                    decision.id,
                    applied_rate_rps=result.applied_rate_rps,
                    applied_version=result.applied_version,
                    outcome_status=result.status,
                )
            except Exception as exc:
                control_event_updated = False
                self._persistence_update_failures += 1
                logger.warning(
                    "Failed to update control_event applied_policy (%s, decision=%s): %s",
                    type(exc).__name__,
                    str(decision.id),
                    str(exc)[:120],
                )

        if result.status == "applied" and control_event_updated:
            await self._activate_policy_state(decision, result)

    async def _record_policy_proposal(self, decision: ControllerDecision) -> None:
        if self._policy_state_repo is None:
            return
        if decision.proposed_rate_limit_rps is None or decision.proposed_policy_version is None:
            return
        try:
            priority = "normal"
            if self._registry is not None:
                service = self._registry.get(decision.service_key)
                if service is not None:
                    priority = str(service.priority)
            await self._policy_state_repo.insert_runtime_proposal(
                service_id=decision.service_id,
                experiment_id=decision.experiment_id,
                version=decision.proposed_policy_version,
                rate_limit_rps=decision.proposed_rate_limit_rps,
                priority=priority,
            )
        except Exception as exc:
            self._persistence_update_failures += 1
            logger.warning(
                "Failed to persist proposed policy_state (%s, decision=%s): %s",
                type(exc).__name__,
                str(decision.id),
                str(exc)[:120],
            )

    async def _activate_policy_state(
        self,
        decision: ControllerDecision,
        result: _EnforcementResult,
    ) -> None:
        if self._policy_state_repo is None:
            return
        if result.applied_rate_rps is None or result.applied_version is None:
            return
        try:
            priority = "normal"
            if self._registry is not None:
                service = self._registry.get(decision.service_key)
                if service is not None:
                    priority = str(service.priority)
            await self._policy_state_repo.activate_runtime_policy(
                service_id=decision.service_id,
                experiment_id=decision.experiment_id,
                version=result.applied_version,
                rate_limit_rps=result.applied_rate_rps,
                priority=priority,
            )
        except Exception as exc:
            self._persistence_update_failures += 1
            logger.warning(
                "Failed to persist applied policy_state (%s, decision=%s): %s",
                type(exc).__name__,
                str(decision.id),
                str(exc)[:120],
            )

    # ------------------------------------------------------------------ #
    # Phase 4 enforcement interface (now real, guard removed)              #
    # ------------------------------------------------------------------ #

    async def apply_phase4_policy_proposal(
        self,
        prediction: PredictionResult,
        *,
        service_key: str,
        policy_applier: Any = None,
    ) -> ControllerDecision:
        """Evaluate a prediction and enforce the resulting proposal if appropriate.

        This is the formally activated Phase 4 entry point. When ``self._enforcer``
        is set, REDUCE and RECOVER decisions are forwarded to the Gateway policy
        boundary. When it is None, the method behaves as a pure Phase 3 observer
        (proposal only, no enforcement).

        ``policy_applier`` is accepted for backwards-compatibility with any existing
        callers but is ignored; enforcement is handled by ``self._enforcer``.
        """
        if prediction.experiment_id is not None and (
            prediction.experiment_id in self._closed_experiment_ids
        ):
            return self._controller._make_decision(
                prediction=prediction,
                service_key=service_key,
                state=None,
                decision_state=ControllerDecisionState.UNAVAILABLE,
                reason="Experiment is closed; late prediction cannot change policy.",
            )
        decision = await self._controller.process_prediction(
            prediction, service_key=service_key
        )
        await self._maybe_enforce(decision)
        return decision

    async def shutdown(self) -> None:
        """Cancel outstanding callback dispatch tasks during application shutdown."""
        for exp_id in tuple(self._pending_tasks):
            for task in tuple(self._pending_tasks.pop(exp_id, ())):
                if not task.done():
                    task.cancel()
            await asyncio.sleep(0)

    # ------------------------------------------------------------------ #
    # Introspection                                                        #
    # ------------------------------------------------------------------ #

    def stats(self) -> Dict[str, Any]:
        return {
            "dispatched": self._dispatched,
            "dispatchErrors": self._dispatch_errors,
            "enforcementEnabled": self._enforcement_enabled,
            "enforcerWired": self._enforcer is not None,
            "enforcementActive": self._enforcer is not None and self._enforcement_enabled,
            "enforcementApplied": self._enforcement_applied,
            "enforcementRejected": self._enforcement_rejected,
            "enforcementFailed": self._enforcement_failed,
            "persistenceUpdateFailures": self._persistence_update_failures,
            "authorization": self._authorization_gate.diagnostics(),
            "pendingCallbackTasks": sum(
                len(tasks) for tasks in self._pending_tasks.values()
            ),
            "closedExperiments": len(self._closed_experiment_ids),
            "duplicatePredictionsSkipped": self._duplicate_predictions_skipped,
        }
