"""Integration bridge between PredictionCoordinator and AdaptiveController.

Connects per-(experiment, service) serialized decision evaluation, event/policy
proposal persistence, authorization-gated synchronous Gateway application via
`execute_policy_application`, engine acknowledgement, and lifecycle limit resets.
"""

from __future__ import annotations

import asyncio
import logging
import math
from typing import Any, Callable, Dict, Optional
from uuid import UUID

from app.controller.authorization import AutomaticEnforcementGate
from app.controller.controller import AdaptiveController
from app.controller.coordinator import execute_policy_application
from app.controller.engine_models import ControlDecision
from app.controller.models import ControllerDecision, ControllerDecisionState
from app.gateway.policy import PolicyProposal, PolicyVersionTracker, apply_policy_proposal
from app.monitoring.models import service_id_for_key
from app.predictor.contracts import PredictionResult

logger = logging.getLogger(__name__)


class _EnforcementResult:
    """Lightweight result returned by `GatewayPolicyEnforcer.apply()`."""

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
    """Adapter calling the single `execute_policy_application` boundary."""

    def __init__(
        self,
        *,
        registry: Any,
        traffic_manager: Any,
        version_tracker: PolicyVersionTracker,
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
        """Validate authorization gate and apply via `execute_policy_application`."""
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
        status, application, msg = execute_policy_application(
            proposal,
            registry=self._registry,
            traffic_manager=self._traffic_manager,
            version_tracker=self._version_tracker,
        )
        if status == "applied" and application is not None:
            return _EnforcementResult(
                status="applied",
                applied_rate_rps=application.applied_rate_limit_rps,
                applied_version=application.version,
                reason=msg or application.reason,
            )
        if status == "rejected":
            return _EnforcementResult(
                status="rejected",
                applied_rate_rps=None,
                applied_version=None,
                reason=msg or "Policy proposal was rejected by Gateway.",
            )
        return _EnforcementResult(
            status="failed",
            applied_rate_rps=None,
            applied_version=None,
            reason=msg or "Gateway reported policy application failure.",
        )


class ControllerIntegration:
    """Orchestrates serialized decide -> persist -> apply -> acknowledge -> persist cycles."""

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
        traffic_manager: Optional[Any] = None,
        evidence_incomplete_callback: Optional[Callable[[UUID, str], None]] = None,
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
        self._registry = (
            registry if registry is not None else getattr(enforcer, "_registry", None)
        )
        self._traffic_manager = (
            traffic_manager
            if traffic_manager is not None
            else getattr(enforcer, "_traffic_manager", None)
        )
        self._evidence_incomplete_callback = evidence_incomplete_callback

        self._dispatch_errors: int = 0
        self._dispatched: int = 0
        self._enforcement_applied: int = 0
        self._enforcement_rejected: int = 0
        self._enforcement_failed: int = 0
        self._persistence_update_failures: int = 0
        self._duplicate_predictions_skipped: int = 0

        self._started_reset_ids: set[UUID] = set()
        self._latest_reset_experiment_id: Optional[UUID] = None
        self._closed_experiment_ids: set[UUID] = set()
        self._finalizing_experiment_ids: set[UUID] = set()
        self._seen_prediction_ids: set[UUID] = set()
        self._pending_tasks: dict[UUID, set[asyncio.Task[Any]]] = {}
        self._applied_services_by_experiment: dict[UUID, set[str]] = {}
        self._pending_restorations: dict[UUID, list[tuple[str, float, float, int, int]]] = {}
        self._restoration_persisted_ids: set[UUID] = set()

    def _get_version_tracker(self) -> Optional[PolicyVersionTracker]:
        tracker = getattr(self._enforcer, "_version_tracker", None)
        if tracker is None:
            tracker = getattr(self._controller, "_version_tracker", None)
        return tracker

    # ------------------------------------------------------------------ #
    # Experiment lifecycle & baseline rate resets                          #
    # ------------------------------------------------------------------ #

    def _reset_gateway_limits_to_baseline(
        self,
        service_baselines: Optional[Dict[str, float]] = None,
        *,
        experiment_id: Optional[UUID] = None,
        track_restoration: bool = False,
    ) -> None:
        """Reset every service's Token Bucket limit to baseline."""
        tm = self._traffic_manager
        reg = self._registry
        if tm is None or reg is None:
            return
        update_fn = getattr(tm, "update_service_policy", None)
        list_fn = getattr(reg, "list", None)
        if not callable(update_fn) or not callable(list_fn):
            return

        tracker = self._get_version_tracker()
        snapshot_fn = getattr(tm, "snapshot", None)
        applied_keys = (
            self._applied_services_by_experiment.get(experiment_id, set())
            if experiment_id is not None
            else set()
        )
        baselines = service_baselines or {}
        restorations: list[tuple[str, float, float, int, int]] = []

        for svc in list_fn():
            key = getattr(svc, "key", None)
            if not isinstance(key, str) or not key:
                continue
            target_rate = baselines.get(key, getattr(svc, "configured_rps_limit", None))
            if target_rate is None:
                continue
            target_float = float(target_rate)

            prev_rate = target_float
            if callable(snapshot_fn):
                try:
                    snap = snapshot_fn(key)
                    raw_rate = getattr(snap, "refill_rate", None)
                    if isinstance(raw_rate, (int, float)) and not isinstance(raw_rate, bool) and math.isfinite(float(raw_rate)):
                        prev_rate = float(raw_rate)
                except Exception:
                    pass

            needs_tracked_restore = track_restoration and (
                key in applied_keys
                or not math.isclose(prev_rate, target_float, rel_tol=1e-9, abs_tol=1e-9)
            )
            if needs_tracked_restore and tracker is not None:
                prev_ver = tracker.last_version(key)
                next_ver = prev_ver + 1
                try:
                    res = apply_policy_proposal(
                        PolicyProposal(
                            service_key=key,
                            proposed_rate_limit_rps=target_float,
                            version=next_ver,
                            policy_mode="adaptive",
                            reason="Experiment finalized: baseline policy restored.",
                        ),
                        registry=reg,
                        traffic_manager=tm,
                        version_tracker=tracker,
                    )
                    if res.status == "applied":
                        restorations.append((key, prev_rate, target_float, prev_ver, res.version))
                        continue
                except Exception as exc:
                    logger.warning(
                        "Failed tracked baseline restoration for service=%s: %s",
                        key,
                        type(exc).__name__,
                    )

            try:
                update_fn(key, target_float)
                if needs_tracked_restore:
                    prev_ver = tracker.last_version(key) if tracker is not None else 0
                    restorations.append((key, prev_rate, target_float, prev_ver, max(1, prev_ver)))
            except Exception as exc:
                logger.warning(
                    "Failed resetting Gateway rate limit for service=%s: %s",
                    key,
                    type(exc).__name__,
                )

        if track_restoration and experiment_id is not None and restorations:
            self._pending_restorations[experiment_id] = restorations

    def register_experiment_explicit(
        self,
        experiment_id: UUID,
        policy_mode: str,
        service_baselines: Optional[Dict[str, float]] = None,
    ) -> None:
        """Register an experiment once and reset Gateway limits at initial start."""
        if experiment_id in self._closed_experiment_ids:
            return

        if service_baselines is None:
            service_baselines = {}
            if self._registry is not None and callable(getattr(self._registry, "list", None)):
                for svc in self._registry.list():
                    service_baselines[svc.key] = svc.configured_rps_limit

        self._controller.register_experiment(experiment_id, policy_mode, service_baselines)

        # Reset at most once per started experiment (router.py secondary call is a no-op).
        if experiment_id not in self._started_reset_ids:
            self._started_reset_ids.add(experiment_id)
            self._latest_reset_experiment_id = experiment_id
            self._reset_gateway_limits_to_baseline(service_baselines)

    def begin_finalization(self, experiment_id: UUID) -> None:
        """Fence off late enforcement and reset live limits immediately."""
        if experiment_id in self._closed_experiment_ids:
            return
        self._closed_experiment_ids.add(experiment_id)
        self._finalizing_experiment_ids.add(experiment_id)
        if self._latest_reset_experiment_id == experiment_id:
            self._latest_reset_experiment_id = None
            self._reset_gateway_limits_to_baseline(
                experiment_id=experiment_id,
                track_restoration=True,
            )

    def close_experiment(self, experiment_id: UUID) -> None:
        """Close controller state and cancel outstanding work on abort/cleanup."""
        self.begin_finalization(experiment_id)
        if experiment_id not in self._finalizing_experiment_ids:
            return
        self._finalizing_experiment_ids.discard(experiment_id)
        self._applied_services_by_experiment.pop(experiment_id, None)
        self._controller.close_experiment(experiment_id)
        for task in tuple(self._pending_tasks.pop(experiment_id, ())):
            if not task.done():
                task.cancel()

    async def finish_experiment(self, experiment_id: UUID) -> None:
        """Let already-started evidence writes finish and persist baseline restoration."""
        self.begin_finalization(experiment_id)
        try:
            tasks = tuple(self._pending_tasks.get(experiment_id, ()))
            if tasks:
                done, pending = await asyncio.wait(tasks, timeout=5.0)
                if pending or any(
                    task.cancelled() or task.exception() is not None for task in done
                ):
                    self._mark_evidence_incomplete(
                        experiment_id, "Controller evidence finalization did not finish."
                    )
            await self._persist_restorations(experiment_id)
        except asyncio.CancelledError:
            self._mark_evidence_incomplete(
                experiment_id, "Controller evidence finalization was interrupted."
            )
            raise
        finally:
            self.close_experiment(experiment_id)

    async def _persist_restorations(self, experiment_id: UUID) -> None:
        """Persist restored baseline policy_states and control_events after in-flight writes settle."""
        if experiment_id in self._restoration_persisted_ids:
            return
        restorations = self._pending_restorations.pop(experiment_id, [])
        if not restorations:
            return
        self._restoration_persisted_ids.add(experiment_id)
        queue_capacity = 200
        if self._traffic_manager is not None and callable(getattr(self._traffic_manager, "queue_stats", None)):
            try:
                qmax = self._traffic_manager.queue_stats().max_size
                if isinstance(qmax, int) and qmax > 0:
                    queue_capacity = qmax
            except Exception:
                pass

        for service_key, prev_rate, baseline_rate, prev_ver, restored_ver in restorations:
            try:
                service_id = service_id_for_key(service_key)
            except Exception:
                continue
            priority = "normal"
            if self._registry is not None:
                svc = self._registry.get(service_key)
                if svc is not None:
                    priority = str(svc.priority)

            if self._policy_state_repo is not None and callable(
                getattr(self._policy_state_repo, "restore_baseline_policy", None)
            ):
                try:
                    ok = await self._policy_state_repo.restore_baseline_policy(
                        service_id=service_id,
                        experiment_id=experiment_id,
                        version=restored_ver,
                        rate_limit_rps=baseline_rate,
                        priority=priority,
                        queue_capacity=queue_capacity,
                    )
                    if ok is not True:
                        self._persistence_update_failures += 1
                        self._mark_evidence_incomplete(
                            experiment_id, "policy_state_restoration_lost"
                        )
                except Exception as exc:
                    self._persistence_update_failures += 1
                    self._mark_evidence_incomplete(
                        experiment_id,
                        f"policy_state_restoration_failed: {type(exc).__name__}",
                    )
                    logger.warning(
                        "Failed to persist baseline restoration for service=%s: %s",
                        service_key,
                        type(exc).__name__,
                    )

            if self._control_event_repo is not None and callable(
                getattr(self._control_event_repo, "insert_baseline_restoration_event", None)
            ):
                try:
                    ok_evt = await self._control_event_repo.insert_baseline_restoration_event(
                        experiment_id=experiment_id,
                        service_id=service_id,
                        previous_rate_rps=prev_rate,
                        previous_version=prev_ver,
                        restored_rate_rps=baseline_rate,
                        restored_version=restored_ver,
                    )
                    if ok_evt is not True:
                        self._persistence_update_failures += 1
                        self._mark_evidence_incomplete(
                            experiment_id, "control_event_restoration_lost"
                        )
                except Exception as exc:
                    self._persistence_update_failures += 1
                    self._mark_evidence_incomplete(
                        experiment_id,
                        f"control_event_restoration_failed: {type(exc).__name__}",
                    )
                    logger.warning(
                        "Failed to persist restoration control_event for service=%s: %s",
                        service_key,
                        type(exc).__name__,
                    )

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
            self._dispatch_errors += 1

    # ------------------------------------------------------------------ #
    # Serialized decide -> persist -> apply -> acknowledge -> persist      #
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

        await self._run_cycle(prediction, service_key=service_key, count_dispatch=True)

    async def apply_phase4_policy_proposal(
        self,
        prediction: PredictionResult,
        *,
        service_key: str,
        policy_applier: Any = None,
    ) -> ControllerDecision:
        """Evaluate and enforce a prediction synchronously under the per-service lock."""
        return await self._run_cycle(
            prediction,
            service_key=service_key,
            count_dispatch=False,
        )

    async def _run_cycle(
        self,
        prediction: PredictionResult,
        *,
        service_key: str,
        count_dispatch: bool,
    ) -> ControllerDecision:
        exp_id = prediction.experiment_id
        if isinstance(exp_id, UUID):
            async with self._controller.get_service_lock(exp_id, service_key):
                return await self._run_cycle_locked(
                    prediction,
                    service_key=service_key,
                    count_dispatch=count_dispatch,
                )
        return await self._run_cycle_locked(
            prediction,
            service_key=service_key,
            count_dispatch=count_dispatch,
        )

    async def _run_cycle_locked(
        self,
        prediction: PredictionResult,
        *,
        service_key: str,
        count_dispatch: bool,
    ) -> ControllerDecision:
        exp_id = prediction.experiment_id
        if exp_id is not None and exp_id in self._closed_experiment_ids:
            return self._controller._make_decision(
                prediction=prediction,
                service_key=service_key,
                decision_state=ControllerDecisionState.UNAVAILABLE,
                reason="Experiment is closed; late prediction cannot change policy.",
            )

        try:
            decision, engine_decision, _ = await self._controller.evaluate_prediction_locked(
                prediction,
                service_key=service_key,
            )
            if count_dispatch:
                self._dispatched += 1
        except Exception as exc:
            if count_dispatch:
                self._dispatch_errors += 1
            logger.error(
                "Controller dispatch error for service=%s: %s",
                service_key,
                type(exc).__name__,
            )
            return self._controller._make_decision(
                prediction=prediction,
                service_key=service_key,
                decision_state=ControllerDecisionState.FAILED,
                reason=f"Controller processing error: {type(exc).__name__}",
            )

        if decision.skipped:
            return decision

        try:
            await self._maybe_enforce_locked(decision, engine_decision=engine_decision)
        except Exception as exc:
            self._enforcement_failed += 1
            logger.error(
                "Enforcement error for service=%s decision=%s: %s",
                service_key,
                str(decision.id),
                type(exc).__name__,
            )
        return decision

    async def _maybe_enforce_locked(
        self,
        decision: ControllerDecision,
        *,
        engine_decision: Optional[ControlDecision] = None,
    ) -> None:
        exp_id = decision.experiment_id
        if exp_id is not None and exp_id in self._closed_experiment_ids:
            return
        if decision.decision_state not in (
            ControllerDecisionState.REDUCE,
            ControllerDecisionState.RECOVER,
        ):
            return
        if decision.proposed_rate_limit_rps is None or decision.proposed_policy_version is None:
            logger.warning(
                "REDUCE/RECOVER decision %s has no proposed rate; skipping enforcement.",
                str(decision.id),
            )
            return

        await self._record_policy_proposal(decision)

        if self._enforcer is None or not self._authorization_gate.enabled:
            return

        # Recheck experiment open state synchronously immediately before applying (no await between).
        if exp_id is not None and (
            exp_id in self._closed_experiment_ids
            or not self._controller.is_experiment_open(exp_id)
        ):
            return

        try:
            result = self._enforcer.apply(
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
            if exp_id is not None:
                self._controller.acknowledge_decision(
                    exp_id, engine_decision, applied=False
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

        if result.status == "applied":
            self._enforcement_applied += 1
            if exp_id is not None:
                self._applied_services_by_experiment.setdefault(exp_id, set()).add(
                    decision.service_key
                )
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

        if exp_id is not None:
            self._controller.acknowledge_decision(
                exp_id, engine_decision, applied=(result.status == "applied")
            )

        await self._record_enforcement_outcome(decision, result)

    # ------------------------------------------------------------------ #
    # Persistence & incomplete-evidence marking                            #
    # ------------------------------------------------------------------ #

    def _mark_evidence_incomplete(self, experiment_id: Optional[UUID], reason: str) -> None:
        if experiment_id is None or self._evidence_incomplete_callback is None:
            return
        try:
            self._evidence_incomplete_callback(experiment_id, reason)
        except Exception:
            pass

    async def _record_enforcement_outcome(
        self,
        decision: ControllerDecision,
        result: _EnforcementResult,
    ) -> None:
        """Update persisted control_event outcome and activate policy_states only if applied."""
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
                self._mark_evidence_incomplete(
                    decision.experiment_id,
                    f"control_event_update_failed: {type(exc).__name__}",
                )
                logger.warning(
                    "Failed to update control_event applied_policy (%s, decision=%s): %s",
                    type(exc).__name__,
                    str(decision.id),
                    str(exc)[:120],
                )
            else:
                if control_event_updated is not True:
                    control_event_updated = False
                    self._persistence_update_failures += 1
                    self._mark_evidence_incomplete(
                        decision.experiment_id,
                        "control_event_update_lost",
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
            inserted = await self._policy_state_repo.insert_runtime_proposal(
                service_id=decision.service_id,
                experiment_id=decision.experiment_id,
                version=decision.proposed_policy_version,
                rate_limit_rps=decision.proposed_rate_limit_rps,
                priority=priority,
            )
        except Exception as exc:
            self._persistence_update_failures += 1
            self._mark_evidence_incomplete(
                decision.experiment_id,
                f"policy_state_proposal_failed: {type(exc).__name__}",
            )
            logger.warning(
                "Failed to persist proposed policy_state (%s, decision=%s): %s",
                type(exc).__name__,
                str(decision.id),
                str(exc)[:120],
            )
            return

        if inserted is not True:
            self._persistence_update_failures += 1
            self._mark_evidence_incomplete(
                decision.experiment_id,
                "policy_state_proposal_lost",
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
            activated = await self._policy_state_repo.activate_runtime_policy(
                service_id=decision.service_id,
                experiment_id=decision.experiment_id,
                version=result.applied_version,
                rate_limit_rps=result.applied_rate_rps,
                priority=priority,
            )
        except Exception as exc:
            self._persistence_update_failures += 1
            self._mark_evidence_incomplete(
                decision.experiment_id,
                f"policy_state_activation_failed: {type(exc).__name__}",
            )
            logger.warning(
                "Failed to persist applied policy_state (%s, decision=%s): %s",
                type(exc).__name__,
                str(decision.id),
                str(exc)[:120],
            )
            return

        if activated is not True:
            self._persistence_update_failures += 1
            self._mark_evidence_incomplete(
                decision.experiment_id,
                "policy_state_activation_lost",
            )

    async def shutdown(self) -> None:
        """Cancel outstanding callback dispatch tasks during application shutdown."""
        for exp_id in tuple(self._pending_tasks):
            for task in tuple(self._pending_tasks.pop(exp_id, ())):
                if not task.done():
                    task.cancel()
            await asyncio.sleep(0)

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
