"""Shared monitoring and persistence interface contract (Member 1 + Member 2).

Defines the frozen DTOs, deterministic service UUID mapping, and persistence
sink protocol specified in `docs/MONITORING_INTERFACE_CONTRACT.md` section 4.
Keep this module free of database, HTTP, and gateway imports.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Dict, FrozenSet, Literal, Mapping, Optional, Protocol, Sequence, Tuple, runtime_checkable
from uuid import NAMESPACE_DNS, UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CANONICAL_SERVICE_KEYS: Tuple[str, ...] = (
    "identity",
    "core_api",
    "query",
    "worker",
    "heavy_compute",
)

VALID_PRIORITIES: FrozenSet[str] = frozenset({"critical", "normal", "background"})
VALID_SCENARIO_KEYS: Tuple[str, ...] = (
    "normal",
    "ramp_up",
    "burst",
    "sustained_load",
    "degraded_service",
    "recovery",
)
VALID_POLICY_MODES: Tuple[str, ...] = ("fixed", "adaptive")
VALID_EXPERIMENT_STATUSES: Tuple[str, ...] = (
    "queued",
    "starting",
    "running",
    "stopping",
    "completed",
    "failed",
    "cancelled",
    "incomplete",
)
ACTIVE_EXPERIMENT_STATUSES: FrozenSet[str] = frozenset({"starting", "running", "stopping"})
TERMINAL_EXPERIMENT_STATUSES: FrozenSet[str] = frozenset(
    {"completed", "failed", "cancelled", "incomplete"}
)
VALID_EXPERIMENT_TRANSITIONS: Dict[str, FrozenSet[str]] = {
    "queued": frozenset({"starting"}),
    "starting": frozenset({"running", "failed", "cancelled", "incomplete"}),
    "running": frozenset({"stopping", "completed", "failed", "cancelled", "incomplete"}),
    "stopping": frozenset({"completed", "failed", "cancelled", "incomplete"}),
    "completed": frozenset(),
    "failed": frozenset(),
    "cancelled": frozenset(),
    "incomplete": frozenset(),
}

MAX_EXPERIMENT_NAME_LENGTH = 200
MAX_TRAFFIC_USERS = 1000
MAX_TRAFFIC_SPAWN_RATE = 500.0
MAX_TRAFFIC_DURATION_SECONDS = 3600
MIN_RECOVERY_DURATION_SECONDS = 20
DEFAULT_DEGRADATION_TARGET_SERVICE = "heavy_compute"
DEFAULT_DEGRADED_AFTER_SECONDS = 5.0
MAX_CONFIG_KEYS = 20
_FORBIDDEN_CONFIG_KEYS = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "token",
        "api_key",
        "apikey",
        "authorization",
        "database_url",
        "service_role_key",
        "anon_key",
    }
)


def service_id_for_key(key: str) -> UUID:
    """Return the deterministic UUID v5 for a service key."""
    if not isinstance(key, str) or not key.strip():
        raise ValueError("service key must be a non-empty string")
    return uuid5(NAMESPACE_DNS, f"sentinelflow.service.{key}")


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


class MetricSampleRecord(BaseModel):
    """Canonical metric sample record aligned with `metric_samples` columns."""

    experiment_id: Optional[UUID] = None
    service_id: Optional[UUID] = None
    source: Literal["gateway", "service"]
    observed_at: datetime
    window_start: Optional[datetime] = None
    window_end: Optional[datetime] = None
    cpu: Optional[float] = None
    latency_ms: Optional[float] = None
    rps: Optional[float] = None
    error_rate: Optional[float] = None
    queue_depth: Optional[int] = None
    sample_count: Optional[int] = None
    is_stale: bool = False
    metadata: Dict[str, Any] = Field(default_factory=dict)

    @field_validator("observed_at", mode="after")
    @classmethod
    def _validate_observed_at(cls, value: datetime) -> datetime:
        checked = _ensure_utc_datetime(value, "observed_at")
        assert checked is not None
        return checked

    @field_validator("window_start", mode="after")
    @classmethod
    def _validate_window_start(cls, value: Optional[datetime]) -> Optional[datetime]:
        return _ensure_utc_datetime(value, "window_start")

    @field_validator("window_end", mode="after")
    @classmethod
    def _validate_window_end(cls, value: Optional[datetime]) -> Optional[datetime]:
        return _ensure_utc_datetime(value, "window_end")

    @field_validator("cpu", "latency_ms", "rps", "error_rate", mode="before")
    @classmethod
    def _precheck_float_metrics(cls, value: Any, info: Any) -> Any:
        return _reject_bool_and_non_finite(value, info.field_name)

    @field_validator("cpu", mode="after")
    @classmethod
    def _validate_cpu(cls, value: Optional[float]) -> Optional[float]:
        if value is not None and (not math.isfinite(value) or not (0.0 <= value <= 100.0)):
            raise ValueError("cpu must be between 0 and 100")
        return value

    @field_validator("latency_ms", mode="after")
    @classmethod
    def _validate_latency_ms(cls, value: Optional[float]) -> Optional[float]:
        if value is not None and (not math.isfinite(value) or value < 0.0):
            raise ValueError("latency_ms must be >= 0")
        return value

    @field_validator("rps", mode="after")
    @classmethod
    def _validate_rps(cls, value: Optional[float]) -> Optional[float]:
        if value is not None and (not math.isfinite(value) or value < 0.0):
            raise ValueError("rps must be >= 0")
        return value

    @field_validator("error_rate", mode="after")
    @classmethod
    def _validate_error_rate(cls, value: Optional[float]) -> Optional[float]:
        if value is not None and (not math.isfinite(value) or not (0.0 <= value <= 1.0)):
            raise ValueError("error_rate must be between 0 and 1")
        return value

    @field_validator("queue_depth", "sample_count", mode="before")
    @classmethod
    def _precheck_int_metrics(cls, value: Any, info: Any) -> Any:
        return _reject_bool_for_int(value, info.field_name)

    @field_validator("queue_depth", mode="after")
    @classmethod
    def _validate_queue_depth(cls, value: Optional[int]) -> Optional[int]:
        if value is not None and value < 0:
            raise ValueError("queue_depth must be >= 0")
        return value

    @field_validator("sample_count", mode="after")
    @classmethod
    def _validate_sample_count(cls, value: Optional[int]) -> Optional[int]:
        if value is not None and value < 0:
            raise ValueError("sample_count must be >= 0")
        return value

    @model_validator(mode="after")
    def _validate_cross_field_rules(self) -> "MetricSampleRecord":
        if (
            self.window_start is not None
            and self.window_end is not None
            and self.window_start > self.window_end
        ):
            raise ValueError("window_start must be <= window_end")
        if self.source == "service" and self.service_id is None:
            raise ValueError("service_id is required when source == 'service'")
        return self


class PersistenceStatus(BaseModel):
    """Health, buffer, and data-loss snapshot reported by a MetricPersistenceSink."""

    db_connected: bool
    buffer_size: int
    buffer_capacity: int
    dropped_count: int
    rejected_count: int
    evidence_incomplete: bool
    last_error: Optional[str] = None
    last_flush_at: Optional[datetime] = None

    @field_validator("last_flush_at", mode="after")
    @classmethod
    def _validate_last_flush_at(cls, value: Optional[datetime]) -> Optional[datetime]:
        return _ensure_utc_datetime(value, "last_flush_at")


@runtime_checkable
class MetricPersistenceSink(Protocol):
    """Non-blocking persistence sink interface implemented by Member 2."""

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    def submit(self, samples: Sequence[MetricSampleRecord]) -> None: ...

    def status(self) -> PersistenceStatus: ...


class PersistedService(BaseModel):
    """Service row mapped from `public.services` (`BACKEND_SCHEMA.md` §3.1)."""

    id: UUID
    key: str
    name: str
    base_url: str
    health_endpoint: str = "/health"
    metrics_endpoint: str = "/metrics"
    priority: Literal["critical", "normal", "background"]
    configured_rps_limit: float
    enabled: bool = True
    profile_description: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    @field_validator("created_at", "updated_at", mode="after")
    @classmethod
    def _validate_service_timestamps(cls, value: datetime) -> datetime:
        checked = _ensure_utc_datetime(value, "timestamp")
        assert checked is not None
        return checked

    @field_validator("configured_rps_limit", mode="before")
    @classmethod
    def _precheck_rps_limit(cls, value: Any) -> Any:
        return _reject_bool_and_non_finite(value, "configured_rps_limit")

    @field_validator("configured_rps_limit", mode="after")
    @classmethod
    def _validate_rps_limit(cls, value: float) -> float:
        if value <= 0.0:
            raise ValueError("configured_rps_limit must be > 0")
        return value


class ExperimentTrafficConfig(BaseModel):
    """Validated Locust traffic settings for an experiment (`BACKEND_SCHEMA.md` §3.2, §4.3)."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    users: int
    spawn_rate: float = Field(alias="spawnRate")
    duration_seconds: int = Field(alias="durationSeconds")
    target_service: Optional[
        Literal["identity", "core_api", "query", "worker", "heavy_compute"]
    ] = Field(default=None, alias="targetService")
    degrade_after_seconds: Optional[float] = Field(default=None, alias="degradeAfterSeconds")
    degrade_duration_seconds: Optional[float] = Field(
        default=None, alias="degradeDurationSeconds"
    )

    @field_validator("users", "duration_seconds", mode="before")
    @classmethod
    def _precheck_traffic_ints(cls, value: Any, info: Any) -> Any:
        return _reject_bool_for_int(value, info.field_name)

    @field_validator("users", mode="after")
    @classmethod
    def _validate_users(cls, value: int) -> int:
        if not (1 <= value <= MAX_TRAFFIC_USERS):
            raise ValueError(f"users must be between 1 and {MAX_TRAFFIC_USERS}")
        return value

    @field_validator("duration_seconds", mode="after")
    @classmethod
    def _validate_duration(cls, value: int) -> int:
        if not (1 <= value <= MAX_TRAFFIC_DURATION_SECONDS):
            raise ValueError(
                f"durationSeconds must be between 1 and {MAX_TRAFFIC_DURATION_SECONDS}"
            )
        return value

    @field_validator(
        "spawn_rate", "degrade_after_seconds", "degrade_duration_seconds", mode="before"
    )
    @classmethod
    def _precheck_traffic_floats(cls, value: Any, info: Any) -> Any:
        return _reject_bool_and_non_finite(value, info.field_name)

    @field_validator("spawn_rate", mode="after")
    @classmethod
    def _validate_spawn_rate(cls, value: float) -> float:
        if value <= 0.0 or value > MAX_TRAFFIC_SPAWN_RATE:
            raise ValueError(f"spawnRate must be > 0 and <= {MAX_TRAFFIC_SPAWN_RATE}")
        return value

    @field_validator("degrade_after_seconds", mode="after")
    @classmethod
    def _validate_degrade_after(cls, value: Optional[float]) -> Optional[float]:
        if value is not None and value < 0.0:
            raise ValueError("degradeAfterSeconds must be >= 0")
        return value

    @field_validator("degrade_duration_seconds", mode="after")
    @classmethod
    def _validate_degrade_duration(cls, value: Optional[float]) -> Optional[float]:
        if value is not None and value <= 0.0:
            raise ValueError("degradeDurationSeconds must be > 0")
        return value


class ExperimentCreateInput(BaseModel):
    """Validated experiment creation payload (`BACKEND_SCHEMA.md` §4.3)."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    name: str
    scenario_key: Literal[
        "normal",
        "ramp_up",
        "burst",
        "sustained_load",
        "degraded_service",
        "recovery",
    ] = Field(alias="scenarioKey")
    policy_mode: Literal["fixed", "adaptive"] = Field(alias="policyMode")
    traffic_config: ExperimentTrafficConfig = Field(alias="trafficConfig")
    configuration: Dict[str, Any] = Field(default_factory=dict)

    @field_validator("name", mode="after")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("name must be non-empty")
        if len(stripped) > MAX_EXPERIMENT_NAME_LENGTH:
            raise ValueError(f"name must be <= {MAX_EXPERIMENT_NAME_LENGTH} characters")
        return stripped

    @model_validator(mode="after")
    def _validate_scenario_timing(self) -> "ExperimentCreateInput":
        tc = self.traffic_config
        duration = float(tc.duration_seconds)
        if self.scenario_key not in {"degraded_service", "recovery"}:
            if (
                tc.degrade_after_seconds is not None
                or tc.degrade_duration_seconds is not None
            ):
                raise ValueError(
                    "degradeAfterSeconds and degradeDurationSeconds are supported only for "
                    "'degraded_service' and 'recovery' scenarios."
                )
            return self

        if self.scenario_key == "degraded_service":
            effective_after = (
                DEFAULT_DEGRADED_AFTER_SECONDS
                if tc.degrade_after_seconds is None
                else float(tc.degrade_after_seconds)
            )
            if effective_after >= duration:
                raise ValueError(
                    f"degradeAfterSeconds ({effective_after}s) must be < durationSeconds ({tc.duration_seconds}s) "
                    "for 'degraded_service' experiments."
                )
            return self

        # recovery scenario
        if tc.duration_seconds < MIN_RECOVERY_DURATION_SECONDS:
            raise ValueError(
                f"recovery experiments require durationSeconds >= {MIN_RECOVERY_DURATION_SECONDS} "
                "to capture meaningful baseline, degraded, and recovery observation windows."
            )
        effective_after = (
            round(duration * 0.25, 3)
            if tc.degrade_after_seconds is None
            else float(tc.degrade_after_seconds)
        )
        effective_duration = (
            round(duration * 0.55, 3)
            if tc.degrade_duration_seconds is None
            else float(tc.degrade_duration_seconds)
        )
        if effective_after <= 0.0:
            raise ValueError(
                "recovery experiments require degradeAfterSeconds > 0 so a baseline window precedes degradation."
            )
        if effective_after + effective_duration >= duration:
            raise ValueError(
                "recovery experiments require degradeAfterSeconds + degradeDurationSeconds < durationSeconds "
                "so a post-degradation recovery observation window remains."
            )
        return self

    @field_validator("configuration", mode="after")
    @classmethod
    def _validate_configuration(cls, value: Dict[str, Any]) -> Dict[str, Any]:
        if len(value) > MAX_CONFIG_KEYS:
            raise ValueError(f"configuration must contain at most {MAX_CONFIG_KEYS} keys")
        for key, item in value.items():
            if not isinstance(key, str) or not key.strip():
                raise ValueError("configuration keys must be non-empty strings")
            if key.strip().lower() in _FORBIDDEN_CONFIG_KEYS:
                raise ValueError(f"configuration key {key!r} is not permitted")
            if isinstance(item, Mapping):
                raise ValueError("configuration values must not contain nested objects")
            if isinstance(item, str) and len(item) > 500:
                raise ValueError("configuration string values must be <= 500 characters")
        return dict(value)


class ExperimentRecord(BaseModel):
    """Experiment row mapped from `public.experiments` (`BACKEND_SCHEMA.md` §3.2)."""

    id: UUID
    name: str
    scenario_key: Literal[
        "normal",
        "ramp_up",
        "burst",
        "sustained_load",
        "degraded_service",
        "recovery",
    ]
    policy_mode: Literal["fixed", "adaptive"]
    status: Literal[
        "queued",
        "starting",
        "running",
        "stopping",
        "completed",
        "failed",
        "cancelled",
        "incomplete",
    ]
    configuration: Dict[str, Any] = Field(default_factory=dict)
    traffic_config: Dict[str, Any]
    runner_id: Optional[str] = None
    started_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None
    created_at: datetime
    summary: Optional[Dict[str, Any]] = None
    failure_reason: Optional[str] = None

    @field_validator("created_at", mode="after")
    @classmethod
    def _validate_created_at(cls, value: datetime) -> datetime:
        checked = _ensure_utc_datetime(value, "created_at")
        assert checked is not None
        return checked

    @field_validator("started_at", "ended_at", mode="after")
    @classmethod
    def _validate_optional_timestamps(
        cls, value: Optional[datetime], info: Any
    ) -> Optional[datetime]:
        return _ensure_utc_datetime(value, info.field_name)
