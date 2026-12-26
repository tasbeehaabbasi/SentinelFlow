"""Typed contracts and state models for the Adaptive Controller (M7 Phase 1).

Keep this module free of FastAPI, database, gateway, and ML-framework imports.
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
import math
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator


def _ensure_utc_datetime(value: Optional[datetime], field_name: str) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _reject_bool_and_non_finite(value: Any, field_name: str) -> Any:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be a number, not bool")
    if isinstance(value, (int, float)) and not math.isfinite(float(value)):
        raise ValueError(f"{field_name} must be finite")
    return value


def _reject_bool_for_int(value: Any, field_name: str) -> Any:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be an integer, not bool")
    if isinstance(value, float) and (not math.isfinite(value) or not value.is_integer()):
        raise ValueError(f"{field_name} must be an integer")
    return value


class DecisionAction(str, Enum):
    """Outcome classification of one per-service controller evaluation."""

    SKIPPED = "skipped"
    HOLD = "hold"
    COOLDOWN_BLOCKED = "cooldown_blocked"
    REDUCE = "reduce"
    RECOVERY_STEP = "recovery_step"
    INPUT_UNAVAILABLE = "input_unavailable"


class ControllerConfig(BaseModel):
    """Validated configuration defaults for the Adaptive Controller."""

    evaluation_interval_seconds: float = 1.0
    evaluation_jitter_tolerance_seconds: float = 0.0
    cooldown_seconds: float = 5.0
    min_rate_factor: float = 0.25
    max_rate_factor: float = 1.00
    min_absolute_rate_rps: float = 1.0
    high_risk_threshold: float = 0.70
    medium_risk_threshold: float = 0.45
    low_risk_threshold: float = 0.30
    high_risk_reduction_factor: float = 0.20
    medium_risk_reduction_factor: float = 0.10
    recovery_consecutive_samples: int = 10
    recovery_increment_factor: float = 0.10
    recovery_interval_seconds: float = 10.0

    @field_validator(
        "evaluation_interval_seconds",
        "evaluation_jitter_tolerance_seconds",
        "cooldown_seconds",
        "min_rate_factor",
        "max_rate_factor",
        "min_absolute_rate_rps",
        "high_risk_threshold",
        "medium_risk_threshold",
        "low_risk_threshold",
        "high_risk_reduction_factor",
        "medium_risk_reduction_factor",
        "recovery_increment_factor",
        "recovery_interval_seconds",
        mode="before",
    )
    @classmethod
    def _precheck_finite_floats(cls, value: Any, info: Any) -> Any:
        return _reject_bool_and_non_finite(value, info.field_name)

    @field_validator("recovery_consecutive_samples", mode="before")
    @classmethod
    def _precheck_int(cls, value: Any, info: Any) -> Any:
        return _reject_bool_for_int(value, info.field_name)

    @model_validator(mode="after")
    def _validate_ranges(self) -> "ControllerConfig":
        if self.evaluation_interval_seconds <= 0.0:
            raise ValueError("evaluation_interval_seconds must be > 0")
        if (
            self.evaluation_jitter_tolerance_seconds < 0.0
            or self.evaluation_jitter_tolerance_seconds >= self.evaluation_interval_seconds
        ):
            raise ValueError(
                "evaluation_jitter_tolerance_seconds must be in [0, evaluation_interval_seconds)"
            )
        if self.cooldown_seconds < 0.0:
            raise ValueError("cooldown_seconds must be >= 0")
        if not (0.0 < self.min_rate_factor <= self.max_rate_factor <= 1.0):
            raise ValueError("rate factors must satisfy 0 < min_rate_factor <= max_rate_factor <= 1.0")
        if self.min_absolute_rate_rps < 1.0:
            raise ValueError("min_absolute_rate_rps must be >= 1.0")
        if not (
            0.0
            < self.low_risk_threshold
            < self.medium_risk_threshold
            < self.high_risk_threshold
            <= 1.0
        ):
            raise ValueError(
                "risk thresholds must satisfy 0 < low < medium < high <= 1.0"
            )
        if not (0.0 < self.high_risk_reduction_factor < 1.0):
            raise ValueError("high_risk_reduction_factor must be in (0, 1)")
        if not (0.0 < self.medium_risk_reduction_factor < 1.0):
            raise ValueError("medium_risk_reduction_factor must be in (0, 1)")
        if self.recovery_consecutive_samples < 1:
            raise ValueError("recovery_consecutive_samples must be >= 1")
        if not (0.0 < self.recovery_increment_factor <= 1.0):
            raise ValueError("recovery_increment_factor must be in (0, 1]")
        if self.recovery_interval_seconds <= 0.0:
            raise ValueError("recovery_interval_seconds must be > 0")
        return self


class ServiceMetricsInput(BaseModel):
    """Canonical per-service metrics snapshot consumed by the controller."""

    cpu: Optional[float] = None
    latency_ms: Optional[float] = None
    rps: Optional[float] = None
    error_rate: Optional[float] = None
    queue_depth: Optional[int] = None
    observed_at: datetime
    is_stale: bool = False

    @field_validator("observed_at", mode="after")
    @classmethod
    def _validate_observed_at(cls, value: datetime) -> datetime:
        checked = _ensure_utc_datetime(value, "observed_at")
        assert checked is not None
        return checked

    @field_validator("cpu", "latency_ms", "rps", "error_rate", mode="before")
    @classmethod
    def _precheck_float_metrics(cls, value: Any, info: Any) -> Any:
        return _reject_bool_and_non_finite(value, info.field_name)

    @field_validator("cpu", mode="after")
    @classmethod
    def _validate_cpu(cls, value: Optional[float]) -> Optional[float]:
        if value is not None and not (0.0 <= value <= 100.0):
            raise ValueError("cpu must be between 0 and 100")
        return value

    @field_validator("latency_ms", mode="after")
    @classmethod
    def _validate_latency_ms(cls, value: Optional[float]) -> Optional[float]:
        if value is not None and value < 0.0:
            raise ValueError("latency_ms must be >= 0")
        return value

    @field_validator("rps", mode="after")
    @classmethod
    def _validate_rps(cls, value: Optional[float]) -> Optional[float]:
        if value is not None and value < 0.0:
            raise ValueError("rps must be >= 0")
        return value

    @field_validator("error_rate", mode="after")
    @classmethod
    def _validate_error_rate(cls, value: Optional[float]) -> Optional[float]:
        if value is not None and not (0.0 <= value <= 1.0):
            raise ValueError("error_rate must be between 0 and 1")
        return value

    @field_validator("queue_depth", mode="before")
    @classmethod
    def _precheck_queue_depth(cls, value: Any, info: Any) -> Any:
        return _reject_bool_for_int(value, info.field_name)

    @field_validator("queue_depth", mode="after")
    @classmethod
    def _validate_queue_depth(cls, value: Optional[int]) -> Optional[int]:
        if value is not None and value < 0:
            raise ValueError("queue_depth must be >= 0")
        return value

    @property
    def has_any_observation(self) -> bool:
        return any(
            v is not None
            for v in (self.cpu, self.latency_ms, self.rps, self.error_rate, self.queue_depth)
        )

    @property
    def has_complete_observations(self) -> bool:
        return all(
            v is not None
            for v in (self.cpu, self.latency_ms, self.rps, self.error_rate, self.queue_depth)
        )


class PredictionInput(BaseModel):
    """Predictor output contract consumed by the controller without ML coupling."""

    status: Literal["available", "unavailable", "failed"]
    risk_score: Optional[float] = None
    model_version: Optional[str] = None
    observation_window_start: Optional[datetime] = None
    observation_window_end: Optional[datetime] = None
    reason: Optional[str] = None

    @field_validator("risk_score", mode="before")
    @classmethod
    def _precheck_risk_score(cls, value: Any, info: Any) -> Any:
        return _reject_bool_and_non_finite(value, info.field_name)

    @field_validator("observation_window_start", "observation_window_end", mode="after")
    @classmethod
    def _validate_window_ts(cls, value: Optional[datetime], info: Any) -> Optional[datetime]:
        return _ensure_utc_datetime(value, info.field_name)

    @model_validator(mode="after")
    def _validate_prediction_contract(self) -> "PredictionInput":
        if (
            self.observation_window_start is not None
            and self.observation_window_end is not None
            and self.observation_window_start > self.observation_window_end
        ):
            raise ValueError("observation_window_start must be <= observation_window_end")

        if self.status == "available":
            if self.risk_score is None:
                raise ValueError("risk_score is required when status is 'available'")
            if not (0.0 <= self.risk_score <= 1.0):
                raise ValueError("risk_score must be between 0 and 1")
        else:
            if self.risk_score is not None:
                raise ValueError("risk_score must be None when status is not 'available'")
            if not isinstance(self.reason, str) or not self.reason.strip():
                raise ValueError("reason is required when prediction status is unavailable or failed")
        return self


class ServiceControlState(BaseModel):
    """Per-service controller state tracked across 1-second evaluation cycles."""

    service_key: str
    last_evaluated_monotonic: Optional[float] = None
    last_policy_change_monotonic: Optional[float] = None
    consecutive_low_risk_samples: int = 0
    recovery_active: bool = False
    recovery_entered_monotonic: Optional[float] = None
    last_recovery_step_monotonic: Optional[float] = None
    recovery_steps_completed: int = 0


class ControlDecision(BaseModel):
    """Structured decision returned by `AdaptiveControllerEngine.evaluate`."""

    service_key: str
    action: DecisionAction
    should_propose: bool
    previous_rate_limit_rps: float
    proposed_rate_limit_rps: Optional[float] = None
    baseline_rate_limit_rps: float
    risk_score: Optional[float] = None
    reason: str
    evaluated_at: datetime
    evaluated_monotonic: float
    cooldown_blocked: bool = False
    recovery_active: bool = False
    consecutive_low_risk_samples: int = Field(default=0, ge=0)
