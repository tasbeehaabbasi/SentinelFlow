"""Service HTTP and gateway in-memory metric sources (Member 1).

Provides non-raising metric acquisition primitives used by the monitoring
collector:
- `ServiceMetricsSource`: direct `GET` probes against service `/metrics`
  endpoints using a caller-owned `httpx.AsyncClient`.
- `GatewayMetricsSource`: synchronized reads of a gateway rolling window and
  queue-depth provider at a shared `observed_at` timestamp.
- `build_unavailable_service_record`: helper to build a stale, all-null
  `MetricSampleRecord` when a service probe fails.
"""
from __future__ import annotations

import asyncio
import json
import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import (
    Any,
    Callable,
    Dict,
    Iterable,
    List,
    Literal,
    Optional,
    Protocol,
    runtime_checkable,
)
from uuid import UUID

import httpx

from app.monitoring.models import MetricSampleRecord

DEFAULT_TIMEOUT_SECONDS: float = 1.0
DEFAULT_MAX_RESPONSE_BYTES: int = 65_536

FetchFailureReason = Literal[
    "timeout",
    "connect_error",
    "http_error",
    "invalid_json",
    "payload_too_large",
    "not_an_object",
    "unexpected_error",
]

VALID_FETCH_FAILURE_REASONS = frozenset(
    {
        "timeout",
        "connect_error",
        "http_error",
        "invalid_json",
        "payload_too_large",
        "not_an_object",
        "unexpected_error",
    }
)


@runtime_checkable
class ServiceTarget(Protocol):
    """Minimal service descriptor required to probe a service's `/metrics` endpoint."""

    key: str
    base_url: str
    metrics_endpoint: str
    enabled: bool


@runtime_checkable
class RollingWindowSource(Protocol):
    """Minimal rolling-window interface required by `GatewayMetricsSource`."""

    def snapshot(self, service_key: str, now: Optional[datetime] = None) -> Any: ...


@dataclass(frozen=True)
class ServiceFetchResult:
    """Outcome of probing one service's `/metrics` endpoint."""

    service_key: str
    ok: bool
    payload: Optional[Dict[str, Any]] = None
    reason: Optional[FetchFailureReason] = None
    duration_ms: Optional[float] = None


@dataclass(frozen=True)
class GatewayReading:
    """Single-service gateway observation pairing window snapshot and queue depth."""

    service_key: str
    observed_at: datetime
    snapshot: Optional[Any]
    queue_depth: Optional[int]
    reason: Optional[str] = None
    experiment_window_complete: bool = True


def _elapsed_ms(started_mono: float) -> float:
    return round(max(0.0, (time.monotonic() - started_mono) * 1000.0), 3)


def _normalize_observed_at(now: datetime) -> datetime:
    if isinstance(now, datetime) and now.tzinfo is not None and now.utcoffset() is not None:
        return now.astimezone(timezone.utc)
    return now


class ServiceMetricsSource:
    """Fetches `/metrics` JSON payloads directly from simulated services."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
    ) -> None:
        if client is None:
            raise ValueError("client must not be None")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(float(timeout_seconds))
            or float(timeout_seconds) <= 0.0
        ):
            raise ValueError("timeout_seconds must be a positive finite number")
        if (
            isinstance(max_response_bytes, bool)
            or not isinstance(max_response_bytes, int)
            or max_response_bytes <= 0
        ):
            raise ValueError("max_response_bytes must be a positive integer")

        self._client = client
        self._timeout_seconds = float(timeout_seconds)
        self._max_response_bytes = max_response_bytes

    async def fetch(self, target: ServiceTarget) -> ServiceFetchResult:
        """Probe one service's `base_url + metrics_endpoint` without raising."""
        started_mono = time.monotonic()
        raw_key = getattr(target, "key", "")
        service_key = raw_key if isinstance(raw_key, str) else ""

        def _fail(reason: FetchFailureReason) -> ServiceFetchResult:
            return ServiceFetchResult(
                service_key=service_key,
                ok=False,
                payload=None,
                reason=reason,
                duration_ms=_elapsed_ms(started_mono),
            )

        base_url = getattr(target, "base_url", None)
        metrics_endpoint = getattr(target, "metrics_endpoint", None)
        if (
            not service_key
            or not isinstance(base_url, str)
            or not isinstance(metrics_endpoint, str)
        ):
            return _fail("unexpected_error")

        url = f"{base_url}{metrics_endpoint}"

        try:
            async with self._client.stream(
                "GET",
                url,
                timeout=self._timeout_seconds,
                follow_redirects=False,
            ) as response:
                if response.status_code != 200:
                    return _fail("http_error")

                raw_content_length = response.headers.get("content-length")
                if raw_content_length is not None:
                    try:
                        if int(raw_content_length) > self._max_response_bytes:
                            return _fail("payload_too_large")
                    except ValueError:
                        pass

                buffer = bytearray()
                async for chunk in response.aiter_bytes():
                    buffer.extend(chunk)
                    if len(buffer) > self._max_response_bytes:
                        return _fail("payload_too_large")
        except asyncio.CancelledError:
            raise
        except httpx.TimeoutException:
            return _fail("timeout")
        except httpx.ConnectError:
            return _fail("connect_error")
        except Exception:
            return _fail("unexpected_error")

        try:
            decoded = bytes(buffer).decode("utf-8")
            parsed = json.loads(decoded)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return _fail("invalid_json")

        if not isinstance(parsed, dict):
            return _fail("not_an_object")

        return ServiceFetchResult(
            service_key=service_key,
            ok=True,
            payload=parsed,
            reason=None,
            duration_ms=_elapsed_ms(started_mono),
        )

    async def fetch_all(self, targets: Iterable[ServiceTarget]) -> List[ServiceFetchResult]:
        """Concurrently fetch all enabled targets, preserving input order."""
        enabled_targets = [
            target for target in targets if getattr(target, "enabled", False) is True
        ]
        if not enabled_targets:
            return []
        results = await asyncio.gather(*(self.fetch(target) for target in enabled_targets))
        return list(results)


class GatewayMetricsSource:
    """Reads per-service gateway rolling-window snapshots and queue depths."""

    def __init__(
        self,
        rolling_window: RollingWindowSource,
        queue_depth_provider: Callable[[str], int],
    ) -> None:
        if rolling_window is None:
            raise ValueError("rolling_window must not be None")
        if not callable(queue_depth_provider):
            raise ValueError("queue_depth_provider must be callable")
        self._rolling_window = rolling_window
        self._queue_depth_provider = queue_depth_provider

    def begin_experiment(self, experiment_id: UUID, started_at: datetime) -> None:
        begin = getattr(self._rolling_window, "begin_experiment", None)
        if not callable(begin):
            raise RuntimeError("Rolling window does not support experiment isolation")
        begin(experiment_id, started_at)

    def end_experiment(self, experiment_id: UUID) -> None:
        end = getattr(self._rolling_window, "end_experiment", None)
        if not callable(end):
            raise RuntimeError("Rolling window does not support experiment isolation")
        end(experiment_id)

    def read(self, service_key: str, now: datetime) -> GatewayReading:
        """Read gateway snapshot and queue depth for `service_key` at `now`."""
        return self._read(service_key, now, experiment_id=None)

    def read_for_experiment(
        self,
        service_key: str,
        now: datetime,
        experiment_id: UUID,
    ) -> GatewayReading:
        """Read only request evidence tagged with the active experiment."""
        return self._read(service_key, now, experiment_id=experiment_id)

    def _read(
        self,
        service_key: str,
        now: datetime,
        *,
        experiment_id: Optional[UUID],
    ) -> GatewayReading:
        observed_at = _normalize_observed_at(now)
        reasons: List[str] = []

        snapshot: Optional[Any] = None
        try:
            if experiment_id is None:
                snapshot = self._rolling_window.snapshot(service_key, now=now)
            else:
                snapshot = self._rolling_window.snapshot(
                    service_key,
                    now=now,
                    experiment_id=experiment_id,
                )
        except Exception:
            snapshot = None
            reasons.append("snapshot_error")
        else:
            if snapshot is None:
                reasons.append("missing_snapshot")

        queue_depth: Optional[int] = None
        try:
            raw_depth = self._queue_depth_provider(service_key)
        except Exception:
            queue_depth = None
            reasons.append("queue_depth_error")
        else:
            if isinstance(raw_depth, bool) or not isinstance(raw_depth, int):
                queue_depth = None
                reasons.append("invalid_queue_depth_type")
            elif raw_depth < 0:
                queue_depth = None
                reasons.append("negative_queue_depth")
            else:
                queue_depth = raw_depth

        reason = "; ".join(reasons) if reasons else None
        window_complete = (
            bool(getattr(snapshot, "experiment_window_complete", False))
            if experiment_id is not None
            else True
        )
        return GatewayReading(
            service_key=service_key,
            observed_at=observed_at,
            snapshot=snapshot,
            queue_depth=queue_depth,
            reason=reason,
            experiment_window_complete=window_complete,
        )


def build_unavailable_service_record(
    *,
    service_id: UUID,
    experiment_id: Optional[UUID],
    observed_at: datetime,
    reason: str,
) -> MetricSampleRecord:
    """Build a stale, all-null `MetricSampleRecord` for an unavailable service."""
    return MetricSampleRecord(
        experiment_id=experiment_id,
        service_id=service_id,
        source="service",
        observed_at=observed_at,
        window_start=None,
        window_end=None,
        cpu=None,
        latency_ms=None,
        rps=None,
        error_rate=None,
        queue_depth=None,
        sample_count=None,
        is_stale=True,
        metadata={"unavailable_reason": reason},
    )
