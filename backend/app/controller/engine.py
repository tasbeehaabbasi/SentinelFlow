"""Pure deterministic decision engine for the SentinelFlow Adaptive Controller (M7 Phase 1)."""
from __future__ import annotations

from datetime import datetime, timezone
import math
import time
from typing import Callable, Dict, Optional

from pydantic import ValidationError

from .engine_models import (
    ControlDecision,
    ControllerConfig,
    DecisionAction,
    PredictionInput,
    ServiceControlState,
    ServiceMetricsInput,
)

_FLOAT_EPSILON = 1e-9


def _validate_positive_finite(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number > 0")
    num = float(value)
    if not math.isfinite(num) or num <= 0.0:
        raise ValueError(f"{name} must be a finite number > 0")
    return num


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("evaluated_at timestamp must be timezone-aware")
    return dt.astimezone(timezone.utc)


class AdaptiveControllerEngine:
    """Pure per-service adaptive rate-limit decision engine.

    Maintains independent evaluation, cooldown, and gradual-recovery state per
    service key without performing I/O or directly modifying Token Buckets.
    """

    def __init__(
        self,
        config: Optional[ControllerConfig] = None,
        *,
        monotonic_clock: Callable[[], float] = time.monotonic,
        utc_clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._config = config or ControllerConfig()
        self._monotonic_clock = monotonic_clock
        self._utc_clock = utc_clock
        self._states: Dict[str, ServiceControlState] = {}

    @property
    def config(self) -> ControllerConfig:
        return self._config

    def get_state(self, service_key: str) -> Optional[ServiceControlState]:
        """Return a copy of the current control state for `service_key`, if any."""
        state = self._states.get(service_key)
        return state.model_copy(deep=True) if state is not None else None

    def reset_service(self, service_key: str) -> None:
        """Clear tracked controller state for `service_key`."""
        self._states.pop(service_key, None)

    def reset_all(self) -> None:
        """Clear tracked controller state for all services."""
        self._states.clear()

    def interrupt_recovery(self, service_key: str) -> None:
        """Reset low-risk streak and recovery tracking while preserving cooldown."""
        state = self._states.get(service_key)
        if state is not None:
            self._stop_recovery(state)

    def _compute_bounds(self, baseline_rate_limit_rps: float) -> tuple[float, float]:
        if baseline_rate_limit_rps < self._config.min_absolute_rate_rps:
            raise ValueError(
                f"baseline_rate_limit_rps ({baseline_rate_limit_rps}) must be >= "
                f"min_absolute_rate_rps ({self._config.min_absolute_rate_rps})"
            )
        min_allowed = max(
            self._config.min_absolute_rate_rps,
            baseline_rate_limit_rps * self._config.min_rate_factor,
        )
        max_allowed = baseline_rate_limit_rps * self._config.max_rate_factor
        return min_allowed, max_allowed

    @staticmethod
    def _clamp_rate(candidate: float, min_allowed: float, max_allowed: float) -> float:
        rounded = round(candidate, 6)
        if abs(rounded - min_allowed) <= _FLOAT_EPSILON or rounded < min_allowed:
            return min_allowed
        if abs(rounded - max_allowed) <= _FLOAT_EPSILON or rounded > max_allowed:
            return max_allowed
        return rounded

    @staticmethod
    def _stop_recovery(state: ServiceControlState) -> None:
        state.consecutive_low_risk_samples = 0
        state.recovery_active = False
        state.recovery_entered_monotonic = None
        state.last_recovery_step_monotonic = None
        state.recovery_steps_completed = 0

    def record_application_result(
        self,
        decision: ControlDecision,
        *,
        applied: bool,
        applied_at_monotonic: Optional[float] = None,
    ) -> None:
        """Record whether a proposed policy change was actually applied by the gateway.

        Phase 2 (coordinator) must call this after `apply_policy_proposal()` returns.
        Rejected or failed proposals never start cooldown or advance recovery progress.
        """
        if not decision.should_propose or not applied:
            return

        applied_mono = float(
            decision.evaluated_monotonic
            if applied_at_monotonic is None
            else applied_at_monotonic
        )
        if not math.isfinite(applied_mono):
            raise ValueError("applied_at_monotonic must be finite")

        state = self._states.get(decision.service_key)
        if state is None:
            state = ServiceControlState(service_key=decision.service_key)
            self._states[decision.service_key] = state

        state.last_policy_change_monotonic = applied_mono

        if decision.action == DecisionAction.RECOVERY_STEP and state.recovery_active:
            state.last_recovery_step_monotonic = applied_mono
            state.recovery_steps_completed += 1
            _, max_allowed = self._compute_bounds(decision.baseline_rate_limit_rps)
            if (
                decision.proposed_rate_limit_rps is not None
                and decision.proposed_rate_limit_rps >= max_allowed - _FLOAT_EPSILON
            ):
                self._stop_recovery(state)

    def _cooldown_remaining(self, state: ServiceControlState, now_mono: float) -> float:
        if state.last_policy_change_monotonic is None:
            return 0.0
        elapsed = now_mono - state.last_policy_change_monotonic
        remaining = self._config.cooldown_seconds - elapsed
        return remaining if remaining > _FLOAT_EPSILON else 0.0

    @staticmethod
    def _validate_inputs(
        metrics: Optional[ServiceMetricsInput | object],
        prediction: Optional[PredictionInput | object],
    ) -> tuple[Optional[ServiceMetricsInput], Optional[PredictionInput], Optional[str]]:
        if metrics is None:
            return None, None, "Missing service metrics input."
        if not isinstance(metrics, ServiceMetricsInput):
            try:
                metrics = ServiceMetricsInput.model_validate(metrics)
            except (ValidationError, ValueError, TypeError) as exc:
                return None, None, f"Invalid service metrics input: {exc}"
        if metrics.is_stale:
            return None, None, "Service metrics are marked stale."
        if not metrics.has_complete_observations:
            return None, None, "Service metrics are missing one or more required observations."

        if prediction is None:
            return None, None, "Missing prediction input."
        if not isinstance(prediction, PredictionInput):
            try:
                prediction = PredictionInput.model_validate(prediction)
            except (ValidationError, ValueError, TypeError) as exc:
                return None, None, f"Invalid prediction input: {exc}"
        if prediction.status != "available":
            return None, None, f"Prediction is {prediction.status}: {prediction.reason}"
        if prediction.risk_score is None or not math.isfinite(prediction.risk_score):
            return None, None, "Prediction risk_score is missing or non-finite."

        return metrics, prediction, None

    def _build_decision(
        self,
        *,
        state: ServiceControlState,
        action: DecisionAction,
        should_propose: bool,
        active_rate_limit_rps: float,
        proposed_rate_limit_rps: Optional[float],
        baseline_rate_limit_rps: float,
        risk_score: Optional[float],
        reason: str,
        evaluated_at: datetime,
        evaluated_monotonic: float,
        cooldown_blocked: bool = False,
    ) -> ControlDecision:
        return ControlDecision(
            service_key=state.service_key,
            action=action,
            should_propose=should_propose,
            previous_rate_limit_rps=active_rate_limit_rps,
            proposed_rate_limit_rps=proposed_rate_limit_rps,
            baseline_rate_limit_rps=baseline_rate_limit_rps,
            risk_score=risk_score,
            reason=reason,
            evaluated_at=evaluated_at,
            evaluated_monotonic=evaluated_monotonic,
            cooldown_blocked=cooldown_blocked,
            recovery_active=state.recovery_active,
            consecutive_low_risk_samples=state.consecutive_low_risk_samples,
        )

    def evaluate(
        self,
        *,
        service_key: str,
        baseline_rate_limit_rps: float,
        active_rate_limit_rps: float,
        metrics: Optional[ServiceMetricsInput | object],
        prediction: Optional[PredictionInput | object],
        now_monotonic: Optional[float] = None,
        now_utc: Optional[datetime] = None,
    ) -> ControlDecision:
        """Evaluate one service cycle and return a bounded policy decision."""
        if not isinstance(service_key, str) or not service_key.strip():
            raise ValueError("service_key must be a non-empty string")
        baseline = _validate_positive_finite(baseline_rate_limit_rps, "baseline_rate_limit_rps")
        active = _validate_positive_finite(active_rate_limit_rps, "active_rate_limit_rps")

        mono = float(self._monotonic_clock() if now_monotonic is None else now_monotonic)
        if not math.isfinite(mono):
            raise ValueError("now_monotonic must be finite")
        utc = _ensure_utc(self._utc_clock() if now_utc is None else now_utc)

        state = self._states.get(service_key)
        if state is None:
            state = ServiceControlState(service_key=service_key)
            self._states[service_key] = state

        # 1. Per-service evaluation interval gate (<= 1/s by default, minus optional jitter tolerance)
        if state.last_evaluated_monotonic is not None:
            elapsed_since_eval = mono - state.last_evaluated_monotonic
            min_eval_interval = (
                self._config.evaluation_interval_seconds
                - self._config.evaluation_jitter_tolerance_seconds
            )
            if elapsed_since_eval < min_eval_interval - _FLOAT_EPSILON:
                return self._build_decision(
                    state=state,
                    action=DecisionAction.SKIPPED,
                    should_propose=False,
                    active_rate_limit_rps=active,
                    proposed_rate_limit_rps=None,
                    baseline_rate_limit_rps=baseline,
                    risk_score=None,
                    reason=(
                        f"Skipped evaluation: {elapsed_since_eval:.3f}s < "
                        f"{self._config.evaluation_interval_seconds:.1f}s interval."
                    ),
                    evaluated_at=utc,
                    evaluated_monotonic=mono,
                )

        state.last_evaluated_monotonic = mono

        # 2. Validate metrics and prediction inputs
        valid_metrics, valid_pred, invalid_reason = self._validate_inputs(metrics, prediction)
        if invalid_reason is not None or valid_metrics is None or valid_pred is None:
            self._stop_recovery(state)
            return self._build_decision(
                state=state,
                action=DecisionAction.INPUT_UNAVAILABLE,
                should_propose=False,
                active_rate_limit_rps=active,
                proposed_rate_limit_rps=None,
                baseline_rate_limit_rps=baseline,
                risk_score=None,
                reason=invalid_reason or "Unavailable inputs.",
                evaluated_at=utc,
                evaluated_monotonic=mono,
            )

        risk = float(valid_pred.risk_score)  # type: ignore[arg-type]
        min_allowed, max_allowed = self._compute_bounds(baseline)

        # 3. High/medium risk reductions (from current active RPS)
        if risk >= self._config.medium_risk_threshold:
            self._stop_recovery(state)
            if risk >= self._config.high_risk_threshold:
                reduction_factor = self._config.high_risk_reduction_factor
                band_label = "high"
            else:
                reduction_factor = self._config.medium_risk_reduction_factor
                band_label = "medium"

            target = self._clamp_rate(active * (1.0 - reduction_factor), min_allowed, max_allowed)
            if abs(target - active) <= _FLOAT_EPSILON or target >= active:
                return self._build_decision(
                    state=state,
                    action=DecisionAction.HOLD,
                    should_propose=False,
                    active_rate_limit_rps=active,
                    proposed_rate_limit_rps=None,
                    baseline_rate_limit_rps=baseline,
                    risk_score=risk,
                    reason=(
                        f"{band_label.capitalize()} risk ({risk:.4f}) observed, but active limit "
                        f"({active:.2f} RPS) is already at adaptive minimum ({min_allowed:.2f} RPS)."
                    ),
                    evaluated_at=utc,
                    evaluated_monotonic=mono,
                )

            cooldown_rem = self._cooldown_remaining(state, mono)
            if cooldown_rem > 0.0:
                return self._build_decision(
                    state=state,
                    action=DecisionAction.COOLDOWN_BLOCKED,
                    should_propose=False,
                    active_rate_limit_rps=active,
                    proposed_rate_limit_rps=target,
                    baseline_rate_limit_rps=baseline,
                    risk_score=risk,
                    reason=(
                        f"{band_label.capitalize()} risk ({risk:.4f}) reduction to {target:.2f} RPS "
                        f"blocked by cooldown ({cooldown_rem:.2f}s remaining)."
                    ),
                    evaluated_at=utc,
                    evaluated_monotonic=mono,
                    cooldown_blocked=True,
                )

            return self._build_decision(
                state=state,
                action=DecisionAction.REDUCE,
                should_propose=True,
                active_rate_limit_rps=active,
                proposed_rate_limit_rps=target,
                baseline_rate_limit_rps=baseline,
                risk_score=risk,
                reason=(
                    f"{band_label.capitalize()} risk ({risk:.4f}) triggered "
                    f"{int(reduction_factor * 100)}% reduction from {active:.2f} to {target:.2f} RPS."
                ),
                evaluated_at=utc,
                evaluated_monotonic=mono,
            )

        # 4. Moderate risk hold band [0.30, 0.45)
        if risk >= self._config.low_risk_threshold:
            self._stop_recovery(state)
            return self._build_decision(
                state=state,
                action=DecisionAction.HOLD,
                should_propose=False,
                active_rate_limit_rps=active,
                proposed_rate_limit_rps=None,
                baseline_rate_limit_rps=baseline,
                risk_score=risk,
                reason=f"Moderate risk ({risk:.4f}) in hold band; maintaining {active:.2f} RPS.",
                evaluated_at=utc,
                evaluated_monotonic=mono,
            )

        # 5. Low risk (< 0.30): streak tracking & gradual recovery
        if active >= max_allowed - _FLOAT_EPSILON:
            if state.recovery_active or state.consecutive_low_risk_samples > 0:
                self._stop_recovery(state)
            return self._build_decision(
                state=state,
                action=DecisionAction.HOLD,
                should_propose=False,
                active_rate_limit_rps=active,
                proposed_rate_limit_rps=None,
                baseline_rate_limit_rps=baseline,
                risk_score=risk,
                reason=(
                    f"Low risk ({risk:.4f}); active limit ({active:.2f} RPS) "
                    f"is at baseline ({max_allowed:.2f} RPS)."
                ),
                evaluated_at=utc,
                evaluated_monotonic=mono,
            )

        state.consecutive_low_risk_samples += 1

        if not state.recovery_active:
            if state.consecutive_low_risk_samples < self._config.recovery_consecutive_samples:
                return self._build_decision(
                    state=state,
                    action=DecisionAction.HOLD,
                    should_propose=False,
                    active_rate_limit_rps=active,
                    proposed_rate_limit_rps=None,
                    baseline_rate_limit_rps=baseline,
                    risk_score=risk,
                    reason=(
                        f"Low risk ({risk:.4f}); streak "
                        f"{state.consecutive_low_risk_samples}/{self._config.recovery_consecutive_samples}."
                    ),
                    evaluated_at=utc,
                    evaluated_monotonic=mono,
                )

            state.recovery_active = True
            state.recovery_entered_monotonic = mono
            state.last_recovery_step_monotonic = None
            state.recovery_steps_completed = 0
            return self._build_decision(
                state=state,
                action=DecisionAction.HOLD,
                should_propose=False,
                active_rate_limit_rps=active,
                proposed_rate_limit_rps=None,
                baseline_rate_limit_rps=baseline,
                risk_score=risk,
                reason=(
                    f"Entered recovery after {self._config.recovery_consecutive_samples} "
                    f"consecutive low-risk samples; waiting {self._config.recovery_interval_seconds:.1f}s "
                    "before first increment."
                ),
                evaluated_at=utc,
                evaluated_monotonic=mono,
            )

        ref_mono = (
            state.last_recovery_step_monotonic
            if state.last_recovery_step_monotonic is not None
            else state.recovery_entered_monotonic
        )
        assert ref_mono is not None
        elapsed_recovery = mono - ref_mono
        if elapsed_recovery < self._config.recovery_interval_seconds - _FLOAT_EPSILON:
            return self._build_decision(
                state=state,
                action=DecisionAction.HOLD,
                should_propose=False,
                active_rate_limit_rps=active,
                proposed_rate_limit_rps=None,
                baseline_rate_limit_rps=baseline,
                risk_score=risk,
                reason=(
                    f"Recovery active ({elapsed_recovery:.1f}s/"
                    f"{self._config.recovery_interval_seconds:.1f}s); holding {active:.2f} RPS."
                ),
                evaluated_at=utc,
                evaluated_monotonic=mono,
            )

        increment = baseline * self._config.recovery_increment_factor
        target = self._clamp_rate(active + increment, min_allowed, max_allowed)
        cooldown_rem = self._cooldown_remaining(state, mono)
        if cooldown_rem > 0.0:
            return self._build_decision(
                state=state,
                action=DecisionAction.COOLDOWN_BLOCKED,
                should_propose=False,
                active_rate_limit_rps=active,
                proposed_rate_limit_rps=target,
                baseline_rate_limit_rps=baseline,
                risk_score=risk,
                reason=(
                    f"Recovery step to {target:.2f} RPS blocked by cooldown "
                    f"({cooldown_rem:.2f}s remaining)."
                ),
                evaluated_at=utc,
                evaluated_monotonic=mono,
                cooldown_blocked=True,
            )

        return self._build_decision(
            state=state,
            action=DecisionAction.RECOVERY_STEP,
            should_propose=True,
            active_rate_limit_rps=active,
            proposed_rate_limit_rps=target,
            baseline_rate_limit_rps=baseline,
            risk_score=risk,
            reason=(
                f"Recovery step {state.recovery_steps_completed + 1}: propose increasing by "
                f"{int(self._config.recovery_increment_factor * 100)}% of baseline "
                f"from {active:.2f} to {target:.2f} RPS."
            ),
            evaluated_at=utc,
            evaluated_monotonic=mono,
        )
