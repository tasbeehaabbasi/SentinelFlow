"""Adaptive Controller — interprets prediction evidence and produces bounded policy proposals.

RESPONSIBILITY BOUNDARY (Phase 3):
- Receives PredictionResult evidence from the PredictionCoordinator.
- Evaluates calibrated risk scores against the configured risk policy.
- Applies hysteresis, stability, cooldown, and recovery rules.
- Produces ControllerDecision objects with proposed rate-limit changes.
- Persists decisions as control_events in the database.
- Does NOT apply policy to the Gateway. That is Phase 4.
- Does NOT forward requests. Does NOT modify admission behavior.
- Fixed-mode experiments do not generate REDUCE or RECOVER proposals.

Approval status: Policy proposals are generated but NOT automatically enforced.
Phase 4 will connect apply_policy_proposal() after formal approval.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional, Set
from uuid import UUID, uuid4

from app.controller.models import (
    ControllerDecision,
    ControllerDecisionState,
    PolicySnapshot,
    ServiceControllerState,
)
from app.controller.risk_policy import DEFAULT_RISK_POLICY, RiskPolicy
from app.predictor.contracts import PredictionResult

logger = logging.getLogger(__name__)

EXPECTED_MODEL_VERSION = (
    "sf-degradation-gradient_boosting-f888a052b6-calibrated-sigmoid-81fd296c9e"
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class AdaptiveController:
    """Interprets calibrated prediction evidence and produces bounded, versioned policy proposals.

    One instance is wired into the application lifespan. It maintains per-service,
    per-experiment state to enforce hysteresis, cooldown, and recovery rules.
    It never modifies the Gateway's active request-admission behavior directly.
    """

    def __init__(
        self,
        *,
        risk_policy: Optional[RiskPolicy] = None,
        repository: Optional[Any] = None,
        expected_model_version: str = EXPECTED_MODEL_VERSION,
        clock: Callable[[], datetime] = _utc_now,
        monotonic_clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._risk_policy = risk_policy or DEFAULT_RISK_POLICY
        self._repository = repository
        self._expected_model_version = expected_model_version
        self._clock = clock
        self._monotonic_clock = monotonic_clock

        # Per-experiment, per-service state: {experiment_id: {service_key: state}}
        self._state: Dict[UUID, Dict[str, ServiceControllerState]] = {}
        # Per-experiment policy_mode: {experiment_id: 'fixed' | 'adaptive'}
        self._policy_modes: Dict[UUID, str] = {}
        # Per-experiment service baseline rates: {experiment_id: {service_key: baseline_rps}}
        self._baselines: Dict[UUID, Dict[str, float]] = {}
        # Serialization lock per (experiment_id, service_key)
        self._locks: Dict[tuple, asyncio.Lock] = {}
        # Persistence counters
        self._persistence_failures: int = 0
        self._decisions_produced: int = 0

    # ------------------------------------------------------------------ #
    # Lifecycle                                                            #
    # ------------------------------------------------------------------ #

    def register_experiment(
        self,
        experiment_id: UUID,
        policy_mode: str,
        service_baselines: Dict[str, float],
    ) -> None:
        """Register a new experiment and its service baseline rates.

        Must be called before process_prediction() for this experiment.
        policy_mode: 'fixed' or 'adaptive'.
        service_baselines: {service_key: configured_rps_limit}
        """
        if not isinstance(experiment_id, UUID):
            raise ValueError("experiment_id must be a UUID")
        if policy_mode not in ("fixed", "adaptive"):
            raise ValueError("policy_mode must be 'fixed' or 'adaptive'")
        if experiment_id in self._state:
            return  # idempotent
        self._policy_modes[experiment_id] = policy_mode
        self._baselines[experiment_id] = dict(service_baselines)
        self._state[experiment_id] = {}

    def close_experiment(self, experiment_id: UUID) -> None:
        """Release all state for a completed/cancelled/failed experiment."""
        self._state.pop(experiment_id, None)
        self._policy_modes.pop(experiment_id, None)
        self._baselines.pop(experiment_id, None)
        # Clean up locks
        to_remove = [k for k in self._locks if k[0] == experiment_id]
        for k in to_remove:
            del self._locks[k]

    # ------------------------------------------------------------------ #
    # Main evaluation entry point                                          #
    # ------------------------------------------------------------------ #

    async def process_prediction(
        self,
        prediction: PredictionResult,
        *,
        service_key: str,
    ) -> ControllerDecision:
        """Evaluate one prediction and return a decision (never raises).

        Does NOT apply the decision to the Gateway. That is Phase 4.
        """
        try:
            return await self._process_prediction_safe(prediction, service_key=service_key)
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
                state=None,
                decision_state=ControllerDecisionState.FAILED,
                reason=f"Controller processing error: {type(exc).__name__}",
            )
            await self._persist_decision_safe(decision)
            return decision

    async def _process_prediction_safe(
        self,
        prediction: PredictionResult,
        *,
        service_key: str,
    ) -> ControllerDecision:
        exp_id = prediction.experiment_id

        # --- Identity and mode validation ---
        if exp_id is None:
            return self._make_decision(
                prediction=prediction,
                service_key=service_key,
                state=None,
                decision_state=ControllerDecisionState.UNAVAILABLE,
                reason="Prediction has no experiment association.",
            )

        if exp_id not in self._state:
            return self._make_decision(
                prediction=prediction,
                service_key=service_key,
                state=None,
                decision_state=ControllerDecisionState.UNAVAILABLE,
                reason="Experiment not registered with the controller.",
            )

        policy_mode = self._policy_modes.get(exp_id, "fixed")

        # Fixed-mode experiments: never produce REDUCE or RECOVER
        if policy_mode == "fixed":
            return self._make_decision(
                prediction=prediction,
                service_key=service_key,
                state=None,
                decision_state=ControllerDecisionState.HOLD,
                reason="Fixed-mode experiment: adaptive policy changes are not applied.",
            )

        # --- Model version check ---
        if prediction.model_version != self._expected_model_version:
            return self._make_decision(
                prediction=prediction,
                service_key=service_key,
                state=None,
                decision_state=ControllerDecisionState.UNAVAILABLE,
                reason=f"Unexpected model version: {prediction.model_version!r}.",
            )

        # --- Acquire per-service lock to prevent concurrent duplicates ---
        lock_key = (exp_id, service_key)
        if lock_key not in self._locks:
            self._locks[lock_key] = asyncio.Lock()
        async with self._locks[lock_key]:
            return await self._evaluate_locked(prediction, service_key=service_key, exp_id=exp_id)

    async def _evaluate_locked(
        self,
        prediction: PredictionResult,
        *,
        service_key: str,
        exp_id: UUID,
    ) -> ControllerDecision:
        baselines = self._baselines.get(exp_id, {})
        baseline_rps = baselines.get(service_key)
        if baseline_rps is None or not math.isfinite(baseline_rps) or baseline_rps <= 0:
            decision = self._make_decision(
                prediction=prediction,
                service_key=service_key,
                state=None,
                decision_state=ControllerDecisionState.UNAVAILABLE,
                reason="Service baseline rate is unavailable.",
            )
            await self._persist_decision_safe(decision)
            return decision

        # Initialise per-service state if first cycle
        if service_key not in self._state[exp_id]:
            self._state[exp_id][service_key] = ServiceControllerState(
                service_key=service_key,
                experiment_id=exp_id,
                baseline_rps=baseline_rps,
                current_rps=baseline_rps,
            )
        state = self._state[exp_id][service_key]

        # --- Handle unavailable/failed prediction ---
        if prediction.status in ("unavailable", "failed"):
            # Reset hysteresis counters; hold policy
            state.consecutive_low_risk_samples = 0
            state.consecutive_high_risk_samples = 0
            state.in_recovery = False
            decision = self._make_decision(
                prediction=prediction,
                service_key=service_key,
                state=state,
                decision_state=ControllerDecisionState.UNAVAILABLE,
                reason=f"Prediction unavailable: {prediction.reason or 'no reason'}",
            )
            await self._persist_decision_safe(decision)
            return decision

        # --- Available prediction: validate score ---
        risk_score = prediction.risk_score
        if (
            risk_score is None
            or isinstance(risk_score, bool)
            or not math.isfinite(risk_score)
            or risk_score < 0.0
            or risk_score > 1.0
        ):
            state.consecutive_low_risk_samples = 0
            state.consecutive_high_risk_samples = 0
            state.in_recovery = False
            decision = self._make_decision(
                prediction=prediction,
                service_key=service_key,
                state=state,
                decision_state=ControllerDecisionState.UNAVAILABLE,
                reason="Prediction risk score is invalid or missing.",
            )
            await self._persist_decision_safe(decision)
            return decision

        # --- Risk interpretation ---
        action = self._risk_policy.get_action_for_score(risk_score)
        now_mono = self._monotonic_clock()
        decision = self._apply_risk_action(
            prediction=prediction,
            service_key=service_key,
            state=state,
            action=action,
            risk_score=risk_score,
            now_mono=now_mono,
            baseline_rps=baseline_rps,
        )
        self._decisions_produced += 1
        await self._persist_decision_safe(decision)
        return decision

    def _apply_risk_action(
        self,
        *,
        prediction: PredictionResult,
        service_key: str,
        state: ServiceControllerState,
        action: str,
        risk_score: float,
        now_mono: float,
        baseline_rps: float,
    ) -> ControllerDecision:
        policy = self._risk_policy
        cooldown = policy.cooldown_seconds

        if action in ("reduce_high", "reduce_low"):
            state.consecutive_low_risk_samples = 0
            state.in_recovery = False
            state.consecutive_high_risk_samples += 1

            if state.consecutive_high_risk_samples < policy.consecutive_high_risk_before_reduce:
                return self._make_decision(
                    prediction=prediction,
                    service_key=service_key,
                    state=state,
                    decision_state=ControllerDecisionState.MONITOR,
                    reason=f"Risk score {risk_score:.3f} in reduction band; waiting for stability ({state.consecutive_high_risk_samples}/{policy.consecutive_high_risk_before_reduce}).",
                    risk_score=risk_score,
                )

            # Cooldown check
            time_since_last = now_mono - state.last_policy_change_monotonic
            if state.last_policy_change_monotonic > 0 and time_since_last < cooldown:
                remaining = cooldown - time_since_last
                return self._make_decision(
                    prediction=prediction,
                    service_key=service_key,
                    state=state,
                    decision_state=ControllerDecisionState.HOLD,
                    reason=f"Risk score {risk_score:.3f} warrants reduction but cooldown active ({remaining:.1f}s remaining).",
                    risk_score=risk_score,
                )

            new_rps = policy.compute_reduced_rate(state.current_rps, action, baseline_rps)

            # Dedup: don't re-propose the identical rate
            if (
                state.last_proposed_rps is not None
                and abs(new_rps - state.last_proposed_rps) < 0.001
            ):
                return self._make_decision(
                    prediction=prediction,
                    service_key=service_key,
                    state=state,
                    decision_state=ControllerDecisionState.HOLD,
                    reason=f"Risk score {risk_score:.3f}: proposed rate {new_rps:.2f} RPS is identical to last proposal; holding.",
                    risk_score=risk_score,
                )

            # Also skip if rate would not actually change
            if abs(new_rps - state.current_rps) < 0.001:
                return self._make_decision(
                    prediction=prediction,
                    service_key=service_key,
                    state=state,
                    decision_state=ControllerDecisionState.HOLD,
                    reason=f"Risk score {risk_score:.3f}: rate already at minimum floor ({state.current_rps:.2f} RPS); holding.",
                    risk_score=risk_score,
                )

            new_version = state.current_version + 1
            prev_snapshot = PolicySnapshot(
                service_key=service_key,
                rate_limit_rps=state.current_rps,
                version=state.current_version,
            )
            # Update tracking state
            state.last_proposed_rps = new_rps
            state.last_proposed_version = new_version
            state.current_rps = new_rps
            state.current_version = new_version
            state.last_policy_change_monotonic = now_mono

            reduction_pct = policy.high_reduction_pct if action == "reduce_high" else policy.low_reduction_pct
            return self._make_decision(
                prediction=prediction,
                service_key=service_key,
                state=state,
                decision_state=ControllerDecisionState.REDUCE,
                reason=f"Risk score {risk_score:.3f} >= {policy.band_critical if action == 'reduce_high' else policy.band_elevated} threshold: proposing {reduction_pct*100:.0f}% reduction to {new_rps:.2f} RPS.",
                risk_score=risk_score,
                proposed_rate=new_rps,
                proposed_version=new_version,
                previous_snapshot=prev_snapshot,
            )

        elif action == "hold":
            state.consecutive_high_risk_samples = 0
            state.consecutive_low_risk_samples = 0
            state.in_recovery = False
            return self._make_decision(
                prediction=prediction,
                service_key=service_key,
                state=state,
                decision_state=ControllerDecisionState.HOLD,
                reason=f"Risk score {risk_score:.3f} in watch band ({policy.band_watch}–{policy.band_elevated}): holding policy.",
                risk_score=risk_score,
            )

        else:  # recover_candidate
            state.consecutive_high_risk_samples = 0
            state.consecutive_low_risk_samples += 1

            if state.consecutive_low_risk_samples < policy.consecutive_low_risk_before_recover:
                return self._make_decision(
                    prediction=prediction,
                    service_key=service_key,
                    state=state,
                    decision_state=ControllerDecisionState.MONITOR,
                    reason=f"Risk score {risk_score:.3f} below recovery threshold; waiting for stability ({state.consecutive_low_risk_samples}/{policy.consecutive_low_risk_before_recover}).",
                    risk_score=risk_score,
                )

            # Already at baseline
            if abs(state.current_rps - baseline_rps) < 0.001:
                state.in_recovery = False
                return self._make_decision(
                    prediction=prediction,
                    service_key=service_key,
                    state=state,
                    decision_state=ControllerDecisionState.HOLD,
                    reason=f"Risk score {risk_score:.3f}: already at baseline ({baseline_rps:.2f} RPS).",
                    risk_score=risk_score,
                )

            # Recovery interval check
            time_since_recovery = now_mono - state.last_recovery_step_monotonic
            if state.last_recovery_step_monotonic > 0 and time_since_recovery < policy.recovery_interval_seconds:
                remaining = policy.recovery_interval_seconds - time_since_recovery
                return self._make_decision(
                    prediction=prediction,
                    service_key=service_key,
                    state=state,
                    decision_state=ControllerDecisionState.MONITOR,
                    reason=f"Risk score {risk_score:.3f}: recovery interval not elapsed ({remaining:.1f}s remaining).",
                    risk_score=risk_score,
                )

            # Cooldown check for recovery
            time_since_last = now_mono - state.last_policy_change_monotonic
            if state.last_policy_change_monotonic > 0 and time_since_last < cooldown:
                remaining = cooldown - time_since_last
                return self._make_decision(
                    prediction=prediction,
                    service_key=service_key,
                    state=state,
                    decision_state=ControllerDecisionState.MONITOR,
                    reason=f"Risk score {risk_score:.3f}: cooldown active ({remaining:.1f}s remaining); deferring recovery.",
                    risk_score=risk_score,
                )

            new_rps = policy.compute_recovery_rate(state.current_rps, baseline_rps)

            new_version = state.current_version + 1
            prev_snapshot = PolicySnapshot(
                service_key=service_key,
                rate_limit_rps=state.current_rps,
                version=state.current_version,
            )
            state.in_recovery = True
            state.last_proposed_rps = new_rps
            state.last_proposed_version = new_version
            state.current_rps = new_rps
            state.current_version = new_version
            state.last_policy_change_monotonic = now_mono
            state.last_recovery_step_monotonic = now_mono

            return self._make_decision(
                prediction=prediction,
                service_key=service_key,
                state=state,
                decision_state=ControllerDecisionState.RECOVER,
                reason=f"Risk score {risk_score:.3f} sustained below threshold: proposing recovery step to {new_rps:.2f} RPS.",
                risk_score=risk_score,
                proposed_rate=new_rps,
                proposed_version=new_version,
                previous_snapshot=prev_snapshot,
            )

    def _make_decision(
        self,
        *,
        prediction: PredictionResult,
        service_key: str,
        state: Optional[ServiceControllerState],
        decision_state: ControllerDecisionState,
        reason: str,
        risk_score: Optional[float] = None,
        proposed_rate: Optional[float] = None,
        proposed_version: Optional[int] = None,
        previous_snapshot: Optional[PolicySnapshot] = None,
    ) -> ControllerDecision:
        exp_id = prediction.experiment_id
        if exp_id is None:
            # Create a placeholder UUID for no-experiment predictions
            exp_id = UUID("00000000-0000-0000-0000-000000000000")

        if previous_snapshot is None and state is not None:
            previous_snapshot = PolicySnapshot(
                service_key=service_key,
                rate_limit_rps=state.current_rps,
                version=state.current_version,
            )

        return ControllerDecision(
            id=uuid4(),
            experiment_id=exp_id,
            service_id=prediction.service_id,
            service_key=service_key,
            prediction_id=prediction.id,
            model_version=prediction.model_version,
            risk_policy_version=self._risk_policy.version,
            previous_policy=previous_snapshot,
            decision_state=decision_state,
            reason=reason,
            created_at=self._clock(),
            proposed_rate_limit_rps=proposed_rate,
            proposed_policy_version=proposed_version,
            risk_score_used=risk_score,
        )

    # ------------------------------------------------------------------ #
    # Persistence                                                          #
    # ------------------------------------------------------------------ #

    async def _persist_decision_safe(self, decision: ControllerDecision) -> None:
        if self._repository is None:
            return
        try:
            await self._repository.insert_control_event(decision)
        except Exception as exc:
            self._persistence_failures += 1
            logger.warning(
                "Controller persistence failed (%s, decision=%s): %s",
                type(exc).__name__,
                str(decision.id),
                str(exc)[:120],
            )

    # ------------------------------------------------------------------ #
    # Introspection                                                        #
    # ------------------------------------------------------------------ #

    def get_service_state(
        self, experiment_id: UUID, service_key: str
    ) -> Optional[ServiceControllerState]:
        return self._state.get(experiment_id, {}).get(service_key)

    def stats(self) -> Dict[str, Any]:
        return {
            "decisionsProduced": self._decisions_produced,
            "persistenceFailures": self._persistence_failures,
            "activeExperiments": list(str(e) for e in self._state),
            "riskPolicyVersion": self._risk_policy.version,
            "expectedModelVersion": self._expected_model_version,
        }
