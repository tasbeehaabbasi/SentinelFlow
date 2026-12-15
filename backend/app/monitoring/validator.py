"""Metric payload and gateway snapshot validators (Member 1)."""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, List, Optional
from uuid import UUID

from pydantic import ValidationError

from app.monitoring.models import MetricSampleRecord
from app.monitoring.rolling_window import GatewayWindowSnapshot

STALE_AFTER_SECONDS: float = 3.0
FUTURE_OBSERVED_TOLERANCE_SECONDS: float = 1.0


@dataclass(frozen=True)
class ValidationResult:
    """Outcome of validating a service payload or building a gateway record."""

    record: Optional[MetricSampleRecord]
    reasons: List[str]


def _parse_uuid(
    value: Any, field_name: str, *, required: bool, reasons: List[str]
) -> Optional[UUID]:
    if value is None:
        if required:
            reasons.append(f"{field_name} is required")
        return None
    if isinstance(value, UUID):
        return value
    if isinstance(value, str):
        try:
            return UUID(value)
        except ValueError:
            reasons.append(f"{field_name} must be a valid UUID")
            return None
    reasons.append(f"{field_name} must be a UUID")
    return None


def _parse_utc_datetime(
    value: Any, field_name: str, *, required: bool, reasons: List[str]
) -> Optional[datetime]:
    if value is None:
        if required:
            reasons.append(f"{field_name} is required")
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            reasons.append(f"{field_name} must be timezone-aware")
            return None
        return value.astimezone(timezone.utc)
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            reasons.append(f"{field_name} must not be empty")
            return None
        if raw.endswith(("Z", "z")):
            raw = raw[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            reasons.append(f"{field_name} is not a valid ISO-8601 timestamp")
            return None
        if not isinstance(parsed, datetime) or parsed.tzinfo is None or parsed.utcoffset() is None:
            reasons.append(f"{field_name} must include a timezone offset or trailing Z")
            return None
        return parsed.astimezone(timezone.utc)

    reasons.append(f"{field_name} must be an ISO-8601 timestamp or timezone-aware datetime")
    return None


def _validate_optional_float(
    value: Any,
    field_name: str,
    *,
    min_value: Optional[float] = None,
    max_value: Optional[float] = None,
    reasons: List[str],
) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        reasons.append(f"{field_name} must be a number")
        return None
    num = float(value)
    if not math.isfinite(num):
        reasons.append(f"{field_name} must be finite")
        return None
    if min_value is not None and num < min_value:
        reasons.append(f"{field_name} must be >= {min_value}")
        return None
    if max_value is not None and num > max_value:
        reasons.append(f"{field_name} must be <= {max_value}")
        return None
    return num


def _validate_optional_int(
    value: Any,
    field_name: str,
    *,
    min_value: int = 0,
    reasons: List[str],
) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        reasons.append(f"{field_name} must be an integer")
        return None
    if value < min_value:
        reasons.append(f"{field_name} must be >= {min_value}")
        return None
    return value


def validate_service_metrics(
    payload: Any,
    *,
    service_id: Any,
    experiment_id: Any,
    collected_at: Any,
) -> ValidationResult:
    """Validate a service `/metrics` payload and build a `MetricSampleRecord`."""
    if not isinstance(payload, Mapping):
        return ValidationResult(record=None, reasons=["payload must be a mapping"])

    reasons: List[str] = []

    parsed_service_id = _parse_uuid(
        service_id, "service_id", required=True, reasons=reasons
    )
    parsed_experiment_id = _parse_uuid(
        experiment_id, "experiment_id", required=False, reasons=reasons
    )
    collected_utc = _parse_utc_datetime(
        collected_at, "collected_at", required=True, reasons=reasons
    )

    source_val = payload.get("source")
    if source_val is not None and source_val != "service":
        reasons.append("source must be 'service'")

    observed_at = _parse_utc_datetime(
        payload.get("observedAt"), "observedAt", required=True, reasons=reasons
    )
    window_start = _parse_utc_datetime(
        payload.get("windowStart"), "windowStart", required=False, reasons=reasons
    )
    window_end = _parse_utc_datetime(
        payload.get("windowEnd"), "windowEnd", required=False, reasons=reasons
    )
    if window_start is not None and window_end is not None and window_start > window_end:
        reasons.append("windowStart must be <= windowEnd")

    cpu = _validate_optional_float(
        payload.get("cpu"), "cpu", min_value=0.0, max_value=100.0, reasons=reasons
    )
    latency_ms = _validate_optional_float(
        payload.get("latencyMs"), "latencyMs", min_value=0.0, reasons=reasons
    )
    rps = _validate_optional_float(
        payload.get("rps"), "rps", min_value=0.0, reasons=reasons
    )
    error_rate = _validate_optional_float(
        payload.get("errorRate"),
        "errorRate",
        min_value=0.0,
        max_value=1.0,
        reasons=reasons,
    )
    sample_count = _validate_optional_int(
        payload.get("sampleCount"), "sampleCount", min_value=0, reasons=reasons
    )

    raw_queue_depth = payload.get("queueDepth")
    if raw_queue_depth is not None:
        _validate_optional_int(
            raw_queue_depth, "queueDepth", min_value=0, reasons=reasons
        )

    is_stale = False
    if observed_at is not None and collected_utc is not None:
        age_seconds = (collected_utc - observed_at).total_seconds()
        if age_seconds < -FUTURE_OBSERVED_TOLERANCE_SECONDS:
            reasons.append(
                f"observedAt is in the future by {-age_seconds:.3f}s "
                f"(tolerance {FUTURE_OBSERVED_TOLERANCE_SECONDS}s)"
            )
        else:
            is_stale = age_seconds > STALE_AFTER_SECONDS

    if reasons:
        return ValidationResult(record=None, reasons=reasons)

    assert parsed_service_id is not None
    assert observed_at is not None

    try:
        record = MetricSampleRecord(
            experiment_id=parsed_experiment_id,
            service_id=parsed_service_id,
            source="service",
            observed_at=observed_at,
            window_start=window_start,
            window_end=window_end,
            cpu=cpu,
            latency_ms=latency_ms,
            rps=rps,
            error_rate=error_rate,
            queue_depth=None,
            sample_count=sample_count,
            is_stale=is_stale,
            metadata={},
        )
    except ValidationError as exc:
        return ValidationResult(
            record=None,
            reasons=[err.get("msg", "validation error") for err in exc.errors()],
        )

    return ValidationResult(record=record, reasons=[])


def build_gateway_record(
    snapshot: Any,
    *,
    service_id: Any,
    experiment_id: Any,
    observed_at: Any,
    queue_depth: Any,
) -> ValidationResult:
    """Build and validate a `source='gateway'` `MetricSampleRecord` from a snapshot."""
    reasons: List[str] = []

    if snapshot is None:
        return ValidationResult(record=None, reasons=["snapshot is required"])

    required_attrs = (
        "window_start",
        "window_end",
        "sample_count",
        "latency_ms",
        "rps",
        "error_rate",
    )
    missing_attrs = [attr for attr in required_attrs if not hasattr(snapshot, attr)]
    if missing_attrs:
        return ValidationResult(
            record=None,
            reasons=[f"snapshot missing required attributes: {', '.join(missing_attrs)}"],
        )

    parsed_service_id = _parse_uuid(
        service_id, "service_id", required=True, reasons=reasons
    )
    parsed_experiment_id = _parse_uuid(
        experiment_id, "experiment_id", required=False, reasons=reasons
    )
    observed_utc = _parse_utc_datetime(
        observed_at, "observed_at", required=True, reasons=reasons
    )
    validated_queue_depth = _validate_optional_int(
        queue_depth, "queue_depth", min_value=0, reasons=reasons
    )

    window_start = _parse_utc_datetime(
        snapshot.window_start, "window_start", required=False, reasons=reasons
    )
    window_end = _parse_utc_datetime(
        snapshot.window_end, "window_end", required=False, reasons=reasons
    )
    if window_start is not None and window_end is not None and window_start > window_end:
        reasons.append("window_start must be <= window_end")

    latency_ms = _validate_optional_float(
        snapshot.latency_ms, "latency_ms", min_value=0.0, reasons=reasons
    )
    rps = _validate_optional_float(
        snapshot.rps, "rps", min_value=0.0, reasons=reasons
    )
    error_rate = _validate_optional_float(
        snapshot.error_rate, "error_rate", min_value=0.0, max_value=1.0, reasons=reasons
    )
    sample_count = _validate_optional_int(
        snapshot.sample_count, "sample_count", min_value=0, reasons=reasons
    )

    if reasons:
        return ValidationResult(record=None, reasons=reasons)

    assert parsed_service_id is not None
    assert observed_utc is not None

    try:
        record = MetricSampleRecord(
            experiment_id=parsed_experiment_id,
            service_id=parsed_service_id,
            source="gateway",
            observed_at=observed_utc,
            window_start=window_start,
            window_end=window_end,
            cpu=None,
            latency_ms=latency_ms,
            rps=rps,
            error_rate=error_rate,
            queue_depth=validated_queue_depth,
            sample_count=sample_count,
            is_stale=False,
            metadata={},
        )
    except ValidationError as exc:
        return ValidationResult(
            record=None,
            reasons=[err.get("msg", "validation error") for err in exc.errors()],
        )

    return ValidationResult(record=record, reasons=[])

