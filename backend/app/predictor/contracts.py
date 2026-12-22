"""Prediction contracts matching BACKEND_SCHEMA.md §3.4 and §5.3."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Dict, Literal, Optional
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, field_validator, model_validator

PredictionStatus = Literal["available", "unavailable", "failed"]

CANONICAL_SNAKE_FEATURES: tuple[str, ...] = (
    "cpu",
    "latency_ms",
    "rps",
    "error_rate",
    "queue_depth",
)

CANONICAL_API_FEATURES: tuple[str, ...] = (
    "cpu",
    "latencyMs",
    "rps",
    "errorRate",
    "queueDepth",
)


def utc_now() -> datetime:
    """Return current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def _ensure_utc(value: Optional[datetime], field_name: str) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware UTC")
    return value.astimezone(timezone.utc)


def _format_utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def classify_risk_label(risk_score: float) -> str:
    """Optional advisory UI risk category aligned with controller bands (0.30, 0.45, 0.70)."""
    if risk_score >= 0.70:
        return "critical"
    if risk_score >= 0.45:
        return "elevated"
    if risk_score >= 0.30:
        return "watch"
    return "low"


class PredictionInput(BaseModel):
    """Input observation passed to `PredictorService.predict()`.

    Allows nullable/stale fields so `PredictorService` can return an explicit
    `status='unavailable'` result rather than rejecting or zero-filling.
    """

    service_id: UUID
    experiment_id: Optional[UUID] = None
    observation_window_start: datetime
    observation_window_end: datetime
    observed_at: Optional[datetime] = None
    is_stale: bool = False
    cpu: Optional[float] = None
    latency_ms: Optional[float] = None
    rps: Optional[float] = None
    error_rate: Optional[float] = None
    queue_depth: Optional[Any] = None

    @field_validator("observation_window_start", "observation_window_end", "observed_at", mode="after")
    @classmethod
    def _validate_datetimes(cls, value: Optional[datetime], info: Any) -> Optional[datetime]:
        return _ensure_utc(value, info.field_name)

    @model_validator(mode="after")
    def _validate_window_order(self) -> "PredictionInput":
        if self.observation_window_start > self.observation_window_end:
            raise ValueError("observation_window_start must be <= observation_window_end")
        return self

    def to_input_features_dict(self) -> Dict[str, Any]:
        """Return non-sensitive feature snapshot using canonical camelCase API keys."""
        return {
            "cpu": self.cpu,
            "latencyMs": self.latency_ms,
            "rps": self.rps,
            "errorRate": self.error_rate,
            "queueDepth": self.queue_depth,
        }

    @classmethod
    def from_monitoring_records(
        cls,
        service_record: Any,
        gateway_record: Any,
    ) -> "PredictionInput":
        """Build a `PredictionInput` from paired `service` and `gateway` records."""
        if getattr(service_record, "source", None) != "service":
            raise ValueError("service_record must have source='service'")
        if getattr(gateway_record, "source", None) != "gateway":
            raise ValueError("gateway_record must have source='gateway'")

        svc_id = getattr(service_record, "service_id", None)
        gw_id = getattr(gateway_record, "service_id", None)
        if svc_id is None or gw_id is None or svc_id != gw_id:
            raise ValueError("service_record and gateway_record must share the same service_id")

        svc_exp = getattr(service_record, "experiment_id", None)
        gw_exp = getattr(gateway_record, "experiment_id", None)
        if svc_exp != gw_exp:
            raise ValueError("service_record and gateway_record must share the same experiment_id")

        win_start = (
            getattr(gateway_record, "window_start", None)
            or getattr(service_record, "window_start", None)
            or getattr(gateway_record, "observed_at")
        )
        win_end = (
            getattr(gateway_record, "window_end", None)
            or getattr(service_record, "window_end", None)
            or getattr(gateway_record, "observed_at")
        )
        observed_candidates = [
            dt
            for dt in (
                getattr(service_record, "observed_at", None),
                getattr(gateway_record, "observed_at", None),
            )
            if dt is not None
        ]
        oldest_observed = min(observed_candidates) if observed_candidates else None
        is_stale = bool(getattr(service_record, "is_stale", False)) or bool(
            getattr(gateway_record, "is_stale", False)
        )

        return cls(
            service_id=svc_id,
            experiment_id=gw_exp,
            observation_window_start=win_start,
            observation_window_end=win_end,
            observed_at=oldest_observed,
            is_stale=is_stale,
            cpu=getattr(service_record, "cpu", None),
            latency_ms=getattr(gateway_record, "latency_ms", None),
            rps=getattr(gateway_record, "rps", None),
            error_rate=getattr(gateway_record, "error_rate", None),
            queue_depth=getattr(gateway_record, "queue_depth", None),
        )


class PredictionResult(BaseModel):
    """Canonical prediction output aligned with BACKEND_SCHEMA.md §3.4 and §5.3."""

    id: UUID = Field(default_factory=uuid4)
    experiment_id: Optional[UUID] = None
    service_id: UUID
    created_at: datetime = Field(default_factory=utc_now)
    observation_window_start: datetime
    observation_window_end: datetime
    model_version: Optional[str] = None
    status: PredictionStatus
    risk_score: Optional[float] = None
    risk_label: Optional[str] = None
    input_features: Dict[str, Any] = Field(default_factory=dict)
    reason: Optional[str] = None

    @field_validator("created_at", "observation_window_start", "observation_window_end", mode="after")
    @classmethod
    def _validate_timestamps(cls, value: datetime, info: Any) -> datetime:
        checked = _ensure_utc(value, info.field_name)
        assert checked is not None
        return checked

    @model_validator(mode="after")
    def _validate_status_invariants(self) -> "PredictionResult":
        if self.observation_window_start > self.observation_window_end:
            raise ValueError("observation_window_start must be <= observation_window_end")
        if self.status == "available":
            if (
                self.risk_score is None
                or isinstance(self.risk_score, bool)
                or not math.isfinite(self.risk_score)
                or not (0.0 <= self.risk_score <= 1.0)
            ):
                raise ValueError("risk_score must be finite in [0.0, 1.0] when status='available'")
        else:
            if self.risk_score is not None:
                raise ValueError("risk_score must be None when status is 'unavailable' or 'failed'")
            if not self.reason or not self.reason.strip():
                raise ValueError("reason is required when status is 'unavailable' or 'failed'")
        return self

    def to_api_dict(self) -> Dict[str, Any]:
        """Serialize to the exact camelCase JSON shape in BACKEND_SCHEMA.md §5.3."""
        return {
            "id": str(self.id),
            "experimentId": str(self.experiment_id) if self.experiment_id is not None else None,
            "serviceId": str(self.service_id),
            "createdAt": _format_utc_iso(self.created_at),
            "observationWindowStart": _format_utc_iso(self.observation_window_start),
            "observationWindowEnd": _format_utc_iso(self.observation_window_end),
            "modelVersion": self.model_version,
            "status": self.status,
            "riskScore": self.risk_score,
            "riskLabel": self.risk_label,
            "reason": self.reason,
        }
