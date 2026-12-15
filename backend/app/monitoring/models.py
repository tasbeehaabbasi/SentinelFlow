"""Shared monitoring and persistence interface contract (Member 1 + Member 2).

Defines the frozen DTOs, deterministic service UUID mapping, and persistence
sink protocol specified in `docs/MONITORING_INTERFACE_CONTRACT.md` section 4.
Keep this module free of database, HTTP, and gateway imports.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Dict, Literal, Optional, Protocol, Sequence, Tuple, runtime_checkable
from uuid import NAMESPACE_DNS, UUID, uuid5

from pydantic import BaseModel, Field, field_validator, model_validator

CANONICAL_SERVICE_KEYS: Tuple[str, ...] = (
    "identity",
    "core_api",
    "query",
    "worker",
    "heavy_compute",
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
