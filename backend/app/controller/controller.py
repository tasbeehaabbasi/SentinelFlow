"""Experiment-scoped Adaptive Controller wrapping the deterministic engine and coordinator."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
import math
import time
from typing import Any, Callable, Dict, Optional, Tuple
from uuid import UUID, uuid4

from app.controller.coordinator import (
    ControllerCoordinator,
    CoordinatorDecisionStep,
)
from app.controller.engine import AdaptiveControllerEngine
from app.controller.engine_models import (
    ControlDecision,
    ControllerConfig,
    DecisionAction,
    PredictionInput,
    ServiceControlState,
    ServiceMetricsInput,
)
from app.controller.models import (
    ControllerDecision,
    ControllerDecisionState,
    PolicySnapshot,
)
from app.gateway.config import DEFAULT_SERVICE_PROFILES
from app.gateway.policy import PolicyProposal, PolicyVersionTracker
from app.gateway.registry import ServiceRecord, ServiceRegistry
from app.predictor.contracts import PredictionResult

logger = logging.getLogger(__name__)

# Version of the calibrated gradient-boosting model pinned for M7.
EXPECTED_MODEL_VERSION = (
    "sf-degradation-gradient_boosting-f888a052b6-calibrated-sigmoid-81fd296c9e"
)
RISK_POLICY_VERSION = "v1-trd-defaults-proposed"
DEFAULT_METRIC_STALENESS_SECONDS = 3.0
_PLACEHOLDER_EXPERIMENT_ID = UUID("00000000-0000-0000-0000-000000000000")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _build_experiment_registry(
    base_registry: Optional[Any],
    service_baselines: Dict[str, float],
) -> ServiceRegistry:
    """Construct an experiment-scoped read-only ServiceRegistry from configured baselines."""
    records_by_key: Dict[str, ServiceRecord] = {}
    if base_registry is not None and callable(getattr(base_registry, "list", None)):
        for svc in base_registry.list():
            key = str(getattr(svc, "key", "")).strip()
            if not key:
                continue
            limit = service_baselines.get(key, getattr(svc, "configured_rps_limit", 1.0))
            records_by_key[key] = ServiceRecord(
                key=key,
                name=str(getattr(svc, "name", key)),
                base_url=str(getattr(svc, "base_url", "http://127.0.0.1:8000")),
                priority=str(getattr(svc, "priority", "normal")),
                configured_rps_limit=float(limit),
                enabled=bool(getattr(svc, "enabled", True)),
                health_endpoint=str(getattr(svc, "health_endpoint", "/health")),
                metrics_endpoint=str(getattr(svc, "metrics_endpoint", "/metrics")),
            )

    for key, raw_limit in service_baselines.items():
        if key in records_by_key:
            continue
        if key in DEFAULT_SERVICE_PROFILES:
            name, priority, _, default_port = DEFAULT_SERVICE_PROFILES[key]
            base_url = f"http://127.0.0.1:{default_port}"
        else:
            name = key
            priority = "normal"
            base_url = "http://127.0.0.1:8000"
        records_by_key[key] = ServiceRecord(
            key=key,
            name=name,
            base_url=base_url,
            priority=priority,
            configured_rps_limit=float(raw_limit),
        )

    return ServiceRegistry(list(records_by_key.values()))


def _build_metrics_input(
    input_features: Any,
    *,
    observed_at: datetime,
    now_utc: datetime,
    max_staleness_seconds: float = DEFAULT_METRIC_STALENESS_SECONDS,
) -> Optional[ServiceMetricsInput]:
    """Build `ServiceMetricsInput` from `PredictionResult.input_features` without zero-filling."""
    if not isinstance(input_features, dict) or not input_features:
        return None

    obs = (
        observed_at.astimezone(timezone.utc)
        if observed_at.tzinfo is not None
        else observed_at.replace(tzinfo=timezone.utc)
    )
    now = (
        now_utc.astimezone(timezone.utc)
        if now_utc.tzinfo is not None
        else now_utc.replace(tzinfo=timezone.utc)
    )
    is_stale = (now - obs).total_seconds() > max_staleness_seconds

    latency = (
        input_features["latencyMs"]
        if "latencyMs" in input_features
        else input_features.get("latency_ms")
    )
    error_rate = (
        input_features["errorRate"]
        if "errorRate" in input_features
        else input_features.get("error_rate")
    )
    queue_depth = (
        input_features["queueDepth"]
        if "queueDepth" in input_features
        else input_features.get("queue_depth")
    )

    try:
        return ServiceMetricsInput(
            cpu=input_features.get("cpu"),
            latency_ms=latency,
            rps=input_features.get("rps"),
            error_rate=error_rate,
            queue_depth=queue_depth,
            observed_at=obs,
            is_stale=is_stale,
        )
    except Exception:
        return None


def _build_prediction_input(prediction: PredictionResult) -> PredictionInput:
    """Convert `PredictionResult` into the engine's `PredictionInput` contract."""
    if prediction.status in ("unavailable", "failed"):
        reason = (prediction.reason or "").strip() or f"Prediction {prediction.status}."
        return PredictionInput(
            status=prediction.status,
            risk_score=None,
            model_version=prediction.model_version,
            observation_window_start=prediction.observation_window_start,
            observation_window_end=prediction.observation_window_end,
            reason=reason,
        )

    score = prediction.risk_score
    if (
        score is None
        or isinstance(score, bool)
        or not math.isfinite(float(score))
        or float(score) < 0.0
        or float(score) > 1.0
    ):
        return PredictionInput(
            status="unavailable",
            risk_score=None,
            model_version=prediction.model_version,
            observation_window_start=prediction.observation_window_start,
            observation_window_end=prediction.observation_window_end,
            reason="Prediction risk score is invalid or missing.",
        )

    return PredictionInput(
        status="available",
        risk_score=float(score),
        model_version=prediction.model_version,
        observation_window_start=prediction.observation_window_start,
        observation_window_end=prediction.observation_window_end,
        reason=None,
    )


class AdaptiveController:
    """Experiment-scoped controller delegating decisions to `AdaptiveControllerEngine` & `ControllerCoordinator`."""

    def __init__(
        self,
        *,
        config: Optional[ControllerConfig] = None,
        risk_policy_version: str = RISK_POLICY_VERSION,
        registry: Optional[Any] = None,
        traffic_manager: Optional[Any] = None,
        version_tracker: Optional[PolicyVersionTracker] = None,
        repository: Optional[Any] = None,
        evidence_incomplete_callback: Optional[Callable[[UUID, str], None]] = None,
        expected_model_version: str = EXPECTED_MODEL_VERSION,
        clock: Callable[[], datetime] = _utc_now,
        monotonic_clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._config = config or ControllerConfig()
        self._risk_policy_version = risk_policy_version

        self._registry = registry
        self._traffic_manager = traffic_manager
        self._version_tracker = version_tracker or PolicyVersionTracker()
        self._repository = repository
        self._evidence_incomplete_callback = evidence_incomplete_callback
        self._expected_model_version = expected_model_version
        self._clock = clock
        self._monotonic_clock = monotonic_clock

        self._policy_modes: Dict[UUID, str] = {}
        self._baselines: Dict[UUID, Dict[str, float]] = {}
        self._engines: Dict[UUID, AdaptiveControllerEngine] = {}
        self._coordinators: Dict[UUID, Optional[ControllerCoordinator]] = {}
        self._locks: Dict[Tuple[UUID, str], asyncio.Lock] = {}

        self._persistence_failures: int = 0
        self._decisions_produced: int = 0

    # ------------------------------------------------------------------ #
    # Lifecycle & concurrency primitives                                   #
    # ------------------------------------------------------------------ #

    def register_experiment(
        self,
        experiment_id: UUID,
        policy_mode: str,
        service_baselines: Dict[str, float],
    ) -> None:
        """Register an experiment with its own isolated engine and coordinator."""
        if not isinstance(experiment_id, UUID):
            raise ValueError("experiment_id must be a UUID")
        if policy_mode not in ("fixed", "adaptive"):
            raise ValueError("policy_mode must be 'fixed' or 'adaptive'")
        if experiment_id in self._policy_modes:
            return

        cleaned_baselines = {str(k): float(v) for k, v in service_baselines.items()}
        engine = AdaptiveControllerEngine(
            self._config,
            monotonic_clock=self._monotonic_clock,
            utc_clock=self._clock,
        )
        coordinator: Optional[ControllerCoordinator] = None
        if self._traffic_manager is not None:
            exp_registry = _build_experiment_registry(self._registry, cleaned_baselines)
            coordinator = ControllerCoordinator(
                engine=engine,
                registry=exp_registry,
                traffic_manager=self._traffic_manager,
                version_tracker=self._version_tracker,
            )

        self._policy_modes[experiment_id] = policy_mode
        self._baselines[experiment_id] = cleaned_baselines
        self._engines[experiment_id] = engine
        self._coordinators[experiment_id] = coordinator

    def close_experiment(self, experiment_id: UUID) -> None:
        """Release all controller state, engines, coordinators, and locks for a run."""
        self._policy_modes.pop(experiment_id, None)
        self._baselines.pop(experiment_id, None)
        self._engines.pop(experiment_id, None)
        self._coordinators.pop(experiment_id, None)
        to_remove = [k for k in self._locks if k[0] == experiment_id]
        for k in to_remove:
            del self._locks[k]

    def is_experiment_open(self, experiment_id: UUID) -> bool:
        """Return True while `experiment_id` is currently registered and active."""
        return experiment_id in self._policy_modes

    def get_service_lock(self, experiment_id: UUID, service_key: str) -> asyncio.Lock:
        """Return the serialization lock covering decide, apply, and acknowledge."""
        lock_key = (experiment_id, service_key)
        lock = self._locks.get(lock_key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[lock_key] = lock
        return lock

    # ------------------------------------------------------------------ #
    # Evaluation entry points                                              #
    # ------------------------------------------------------------------ #

    async def process_prediction(
        self,
        prediction: PredictionResult,
        *,
        service_key: str,
    ) -> ControllerDecision:
        """Evaluate one prediction and persist its event (never raises)."""
        exp_id = getattr(prediction, "experiment_id", None)
        if isinstance(exp_id, UUID):
            async with self.get_service_lock(exp_id, service_key):
                decision, _, _ = await self.evaluate_prediction_locked(
                    prediction, service_key=service_key
                )
                return decision
        decision, _, _ = await self.evaluate_prediction_locked(
            prediction, service_key=service_key
        )
        return decision

    async def evaluate_prediction_locked(
        self,
        prediction: PredictionResult,
        *,
        service_key: str,
    ) -> Tuple[ControllerDecision, Optional[ControlDecision], Optional[PolicyProposal]]:
        """Evaluate one prediction while caller holds `(experiment_id, service_key)` lock."""
        try:
            return await self._evaluate_locked_safe(prediction, service_key=service_key)
        except Exception as exc:
            logger.error(
                "Controller internal error for service=%s experiment=%s: %s",
                service_key,
                str(getattr(prediction, "experiment_id", None)),
                type(exc).__name__,
            )
            decision = self._make_decision(
                prediction=prediction,
                service_key=service_key,
                decision_state=ControllerDecisionState.FAILED,
                reason=f"Controller processing error: {type(exc).__name__}",
            )
            await self._persist_decision_safe(decision)
            return decision, None, None

    async def _evaluate_locked_safe(
        self,
        prediction: PredictionResult,
        *,
        service_key: str,
    ) -> Tuple[ControllerDecision, Optional[ControlDecision], Optional[PolicyProposal]]:
        exp_id = prediction.experiment_id
        if exp_id is None:
            decision = self._make_decision(
                prediction=prediction,
                service_key=service_key,
                decision_state=ControllerDecisionState.UNAVAILABLE,
                reason="Prediction has no experiment association.",
            )
            await self._persist_decision_safe(decision)
            return decision, None, None

        if exp_id not in self._policy_modes:
            decision = self._make_decision(
                prediction=prediction,
                service_key=service_key,
                decision_state=ControllerDecisionState.UNAVAILABLE,
                reason="Experiment not registered with the controller.",
            )
            await self._persist_decision_safe(decision)
            return decision, None, None

        policy_mode = self._policy_modes[exp_id]
        if policy_mode == "fixed":
            return (
                self._make_decision(
                    prediction=prediction,
                    service_key=service_key,
                    decision_state=ControllerDecisionState.HOLD,
                    reason="Fixed-mode experiment: adaptive policy changes are not applied.",
                ),
                None,
                None,
            )

        if prediction.model_version != self._expected_model_version:
            engine = self._engines.get(exp_id)
            if engine is not None:
                engine.interrupt_recovery(service_key)
            decision = self._make_decision(
                prediction=prediction,
                service_key=service_key,
                decision_state=ControllerDecisionState.UNAVAILABLE,
                reason=f"Unexpected model version: {prediction.model_version!r}.",
            )
            await self._persist_decision_safe(decision)
            return decision, None, None

        baselines = self._baselines.get(exp_id, {})
        baseline_rps = baselines.get(service_key)
        if baseline_rps is None or not math.isfinite(baseline_rps) or baseline_rps <= 0.0:
            decision = self._make_decision(
                prediction=prediction,
                service_key=service_key,
                decision_state=ControllerDecisionState.UNAVAILABLE,
                reason="Service baseline rate is unavailable.",
            )
            await self._persist_decision_safe(decision)
            return decision, None, None

        coordinator = self._coordinators.get(exp_id)
        if coordinator is None:
            # Never fabricate active rate limits from baseline when TrafficManager is missing.
            decision = self._make_decision(
                prediction=prediction,
                service_key=service_key,
                decision_state=ControllerDecisionState.HOLD,
                reason="Gateway traffic manager is unavailable; holding policy.",
            )
            await self._persist_decision_safe(decision)
            return decision, None, None

        metrics_input = _build_metrics_input(
            prediction.input_features,
            observed_at=prediction.observation_window_end,
            now_utc=self._clock(),
        )
        pred_input = _build_prediction_input(prediction)

        step: CoordinatorDecisionStep = coordinator.decide(
            service_key=service_key,
            metrics=metrics_input,
            prediction=pred_input,
        )

        engine_decision = step.decision
        if engine_decision is None:
            # Missing/invalid Gateway snapshot or registry lookup holds without changing limits.
            hold_state = (
                ControllerDecisionState.FAILED
                if step.status == "failed" and not (step.reason or "").startswith("Gateway ")
                else ControllerDecisionState.HOLD
            )
            decision = self._make_decision(
                prediction=prediction,
                service_key=service_key,
                decision_state=hold_state,
                reason=step.reason or "Gateway active-policy snapshot unavailable; holding.",
            )
            await self._persist_decision_safe(decision)
            return decision, None, None

        if engine_decision.action == DecisionAction.SKIPPED:
            return (
                self._make_decision(
                    prediction=prediction,
                    service_key=service_key,
                    decision_state=ControllerDecisionState.HOLD,
                    reason=engine_decision.reason,
                    skipped=True,
                ),
                engine_decision,
                None,
            )

        decision_state = self._map_decision_state(engine_decision)
        prev_version = self._version_tracker.last_version(service_key)
        prev_snapshot = PolicySnapshot(
            service_key=service_key,
            rate_limit_rps=engine_decision.previous_rate_limit_rps,
            version=prev_version,
        )

        proposal = step.proposal if engine_decision.should_propose else None
        if step.status == "failed" and proposal is None and engine_decision.should_propose:
            decision_state = ControllerDecisionState.FAILED

        proposed_rate = (
            proposal.proposed_rate_limit_rps if proposal is not None else None
        )
        proposed_version = proposal.version if proposal is not None else None

        decision = self._make_decision(
            prediction=prediction,
            service_key=service_key,
            decision_state=decision_state,
            reason=step.reason or engine_decision.reason,
            risk_score=engine_decision.risk_score,
            proposed_rate=proposed_rate,
            proposed_version=proposed_version,
            previous_snapshot=prev_snapshot,
        )
        self._decisions_produced += 1
        await self._persist_decision_safe(decision)
        return decision, engine_decision, proposal

    @staticmethod
    def _map_decision_state(engine_decision: ControlDecision) -> ControllerDecisionState:
        action = engine_decision.action
        if action == DecisionAction.REDUCE:
            return ControllerDecisionState.REDUCE
        if action == DecisionAction.RECOVERY_STEP:
            return ControllerDecisionState.RECOVER
        if action == DecisionAction.HOLD:
            if (
                engine_decision.recovery_active
                or engine_decision.consecutive_low_risk_samples > 0
            ):
                return ControllerDecisionState.MONITOR
            return ControllerDecisionState.HOLD
        if action == DecisionAction.COOLDOWN_BLOCKED:
            return ControllerDecisionState.HOLD
        if action == DecisionAction.INPUT_UNAVAILABLE:
            return ControllerDecisionState.UNAVAILABLE
        return ControllerDecisionState.HOLD

    def acknowledge_decision(
        self,
        experiment_id: UUID,
        engine_decision: Optional[ControlDecision],
        *,
        applied: bool,
    ) -> Optional[str]:
        """Forward the Gateway application outcome to the experiment's coordinator."""
        if engine_decision is None:
            return None
        coordinator = self._coordinators.get(experiment_id)
        if coordinator is None:
            return None
        return coordinator.acknowledge(engine_decision, applied=applied)

    def _make_decision(
        self,
        *,
        prediction: PredictionResult,
        service_key: str,
        decision_state: ControllerDecisionState,
        reason: str,
        risk_score: Optional[float] = None,
        proposed_rate: Optional[float] = None,
        proposed_version: Optional[int] = None,
        previous_snapshot: Optional[PolicySnapshot] = None,
        skipped: bool = False,
    ) -> ControllerDecision:
        exp_id = prediction.experiment_id or _PLACEHOLDER_EXPERIMENT_ID
        return ControllerDecision(
            id=uuid4(),
            experiment_id=exp_id,
            service_id=prediction.service_id,
            service_key=service_key,
            prediction_id=prediction.id,
            model_version=prediction.model_version,
            risk_policy_version=self._risk_policy_version,
            previous_policy=previous_snapshot,
            decision_state=decision_state,
            reason=reason,
            created_at=self._clock(),
            proposed_rate_limit_rps=proposed_rate,
            proposed_policy_version=proposed_version,
            risk_score_used=risk_score,
            skipped=skipped,
        )

    # ------------------------------------------------------------------ #
    # Persistence                                                          #
    # ------------------------------------------------------------------ #

    def _mark_evidence_incomplete(self, experiment_id: UUID, reason: str) -> None:
        if experiment_id == _PLACEHOLDER_EXPERIMENT_ID:
            return
        if self._evidence_incomplete_callback is None:
            return
        try:
            self._evidence_incomplete_callback(experiment_id, reason)
        except Exception:
            pass

    async def _persist_decision_safe(self, decision: ControllerDecision) -> None:
        if self._repository is None:
            return
        try:
            inserted = await self._repository.insert_control_event(decision)
        except Exception as exc:
            self._persistence_failures += 1
            self._mark_evidence_incomplete(
                decision.experiment_id,
                f"control_event_persist_failed: {type(exc).__name__}",
            )
            logger.warning(
                "Controller persistence failed (%s, decision=%s): %s",
                type(exc).__name__,
                str(decision.id),
                str(exc)[:120],
            )
            return

        if inserted is not True:
            self._persistence_failures += 1
            self._mark_evidence_incomplete(
                decision.experiment_id,
                "control_event_insert_rejected_or_lost",
            )

    # ------------------------------------------------------------------ #
    # Introspection                                                        #
    # ------------------------------------------------------------------ #

    def get_service_state(
        self, experiment_id: UUID, service_key: str
    ) -> Optional[ServiceControlState]:
        engine = self._engines.get(experiment_id)
        if engine is None:
            return None
        return engine.get_state(service_key)

    def stats(self) -> Dict[str, Any]:
        return {
            "decisionsProduced": self._decisions_produced,
            "persistenceFailures": self._persistence_failures,
            "activeExperiments": [str(e) for e in self._policy_modes],
            "riskPolicyVersion": self._risk_policy_version,
            "expectedModelVersion": self._expected_model_version,
        }
