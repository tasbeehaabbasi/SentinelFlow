"""Integrated API Gateway request execution pipeline (Member 1 + Member 2).

Connects route/registry resolution, TrafficManager token/queue admission,
single-attempt httpx forwarding, exception mapping, and non-blocking
lifecycle outcome recording.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any, Callable, Iterable, Mapping, Optional, Tuple

import httpx

from .config import GatewayConfig
from .errors import GatewayError, SERVICE_UNAVAILABLE, map_exception_to_gateway_error
from .forwarding import ForwardedResponse, forward_request
from .recorder import LifecycleRecord, LifecycleRecorder, utc_now
from .registry import ServiceRegistry
from .routing import build_target_url, resolve_route
from .traffic_port import (
    QueueFullError,
    QueueTimeoutError,
    ServicePriority,
    TrafficManagerClosedError,
    UnknownServiceError,
)


def _elapsed_ms(start: datetime, end: datetime) -> float:
    return max(0.0, (end - start).total_seconds() * 1000.0)


async def execute_gateway_request(
    *,
    method: str,
    raw_path: str,
    query_string: str,
    headers: Mapping[str, str] | Iterable[Tuple[str, str]],
    body: bytes,
    request_id: str,
    config: GatewayConfig,
    registry: ServiceRegistry,
    traffic_manager: Optional[Any],
    http_client: httpx.AsyncClient,
    recorder: LifecycleRecorder,
    experiment_id: Optional[str] = None,
    clock: Callable[[], datetime] = utc_now,
) -> ForwardedResponse:
    """Execute one request through routing, rate limit/queue admission, and forwarding."""
    started_at = clock()

    try:
        route = resolve_route(
            raw_path=raw_path,
            method=method,
            registry=registry,
            max_path_length=config.max_path_length,
            prefix=config.data_plane_prefix,
        )
    except GatewayError as exc:
        completed_at = clock()
        recorder.record_outcome(
            LifecycleRecord(
                request_id=request_id,
                service_key=exc.service_key,
                experiment_id=experiment_id,
                admission_outcome="rejected",
                final_outcome=exc.outcome,
                status_code=exc.status_code,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_elapsed_ms(started_at, completed_at),
            )
        )
        raise

    service_key = route.service.key
    if traffic_manager is None:
        err = GatewayError(SERVICE_UNAVAILABLE)
        completed_at = clock()
        recorder.record_outcome(
            LifecycleRecord(
                request_id=request_id,
                service_key=service_key,
                experiment_id=experiment_id,
                admission_outcome="rejected",
                final_outcome=err.outcome,
                status_code=err.status_code,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_elapsed_ms(started_at, completed_at),
            )
        )
        raise err

    queued_at: Optional[datetime] = None

    def _on_queued() -> None:
        nonlocal queued_at
        queued_at = clock()
        recorder.record_queued(
            request_id,
            service_key,
            experiment_id=experiment_id,
            occurred_at=queued_at,
        )

    try:
        admission = await traffic_manager.acquire(
            service_key,
            ServicePriority.coerce(route.service.priority),
            on_queued=_on_queued,
        )
    except asyncio.CancelledError:
        raise
    except (
        QueueFullError,
        QueueTimeoutError,
        TrafficManagerClosedError,
        UnknownServiceError,
    ) as exc:
        mapped = map_exception_to_gateway_error(exc)
        completed_at = clock()
        admission_outcome = "queued" if queued_at is not None else "rejected"
        queue_wait_ms = (
            _elapsed_ms(queued_at, completed_at) if queued_at is not None else None
        )
        recorder.record_outcome(
            LifecycleRecord(
                request_id=request_id,
                service_key=service_key,
                experiment_id=experiment_id,
                admission_outcome=admission_outcome,
                final_outcome=mapped.outcome,
                status_code=mapped.status_code,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_elapsed_ms(started_at, completed_at),
                queued_at=queued_at,
                queue_wait_ms=queue_wait_ms,
            )
        )
        raise mapped from exc

    was_queued = bool(getattr(admission, "was_queued", False))
    admission_outcome = "queued" if was_queued else "immediate"
    queue_wait_ms: Optional[float] = (
        float(admission.wait_seconds) * 1000.0 if was_queued else None
    )

    target_url = build_target_url(route, query_string)
    try:
        forwarded = await forward_request(
            http_client,
            method=method,
            target_url=target_url,
            headers=headers,
            body=body,
            request_id=request_id,
            request_id_header=config.request_id_header,
            include_request_id=config.request_id_header_enabled,
        )
    except GatewayError as exc:
        completed_at = clock()
        recorder.record_outcome(
            LifecycleRecord(
                request_id=request_id,
                service_key=service_key,
                experiment_id=experiment_id,
                admission_outcome=admission_outcome,
                final_outcome=exc.outcome,
                status_code=exc.status_code,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_elapsed_ms(started_at, completed_at),
                queued_at=queued_at,
                queue_wait_ms=queue_wait_ms,
            )
        )
        raise

    completed_at = clock()
    recorder.record_outcome(
        LifecycleRecord(
            request_id=request_id,
            service_key=service_key,
            experiment_id=experiment_id,
            admission_outcome=admission_outcome,
            final_outcome="forwarded",
            status_code=forwarded.status_code,
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=_elapsed_ms(started_at, completed_at),
            queued_at=queued_at,
            queue_wait_ms=queue_wait_ms,
        )
    )
    return forwarded
