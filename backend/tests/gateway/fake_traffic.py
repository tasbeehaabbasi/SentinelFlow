"""Test double for Member 2's TrafficManager matching Contract v3.0 (backend/tests only)."""
from __future__ import annotations

import math
from typing import Awaitable, Callable, Dict, Mapping, Optional

from app.gateway.traffic import (
    AdmissionResult,
    BucketSnapshot,
    QueueFullError,
    QueueStats,
    QueueTimeoutError,
    ServicePriority,
    TrafficManagerClosedError,
    UnknownServiceError,
)


class FakeTrafficManager:
    """Configurable test double implementing the exact TrafficManager v3.0 interface."""

    def __init__(
        self,
        service_limits: Optional[Mapping[str, float]] = None,
        *,
        max_queue_size: int = 200,
        max_per_service_queue: int = 50,
        max_queue_wait_seconds: float = 2.0,
    ) -> None:
        self.max_queue_size = max_queue_size
        self.max_per_service_queue = max_per_service_queue
        self.max_queue_wait_seconds = max_queue_wait_seconds
        self.registered_services: Dict[str, float] = {}
        if service_limits is not None:
            for key, rps in service_limits.items():
                self.register_service(key, rps)
        self.next_acquire_action: Optional[str] = None
        self.acquire_calls: list[tuple[str, ServicePriority]] = []
        self.policy_updates: list[tuple[str, float]] = []
        self.closed = False

    @classmethod
    def from_config(
        cls,
        service_limits: Mapping[str, float],
        max_queue_size: int = 200,
        max_per_service_queue: int = 50,
        max_queue_wait_seconds: float = 2.0,
    ) -> "FakeTrafficManager":
        return cls(
            service_limits=service_limits,
            max_queue_size=max_queue_size,
            max_per_service_queue=max_per_service_queue,
            max_queue_wait_seconds=max_queue_wait_seconds,
        )

    def register_service(self, service_key: str, rps_limit: float) -> BucketSnapshot:
        if service_key in self.registered_services:
            raise ValueError(f"Service {service_key!r} is already registered")
        self.registered_services[service_key] = float(rps_limit)
        return self.snapshot(service_key)

    async def acquire(
        self,
        service_key: str,
        priority: ServicePriority | str,
        timeout: Optional[float] = None,
        on_queued: Optional[Callable[[], Awaitable[None] | None]] = None,
    ) -> AdmissionResult:
        coerced = ServicePriority.coerce(priority)
        self.acquire_calls.append((service_key, coerced))
        if self.closed or self.next_acquire_action == "closed":
            raise TrafficManagerClosedError("closed")
        if service_key not in self.registered_services or self.next_acquire_action == "unknown":
            raise UnknownServiceError(service_key)
        if self.next_acquire_action == "queue_full":
            raise QueueFullError("queue full", scope="service")
        if self.next_acquire_action == "queue_timeout":
            if on_queued is not None:
                res = on_queued()
                if res is not None:
                    await res
            raise QueueTimeoutError("queue timeout")
        if self.next_acquire_action == "queue_then_admit":
            if on_queued is not None:
                res = on_queued()
                if res is not None:
                    await res
            return AdmissionResult(
                service_key=service_key,
                was_queued=True,
                wait_seconds=0.05,
                remaining_tokens=self.registered_services[service_key],
            )
        return AdmissionResult(
            service_key=service_key,
            was_queued=False,
            wait_seconds=0.0,
            remaining_tokens=max(0.0, self.registered_services[service_key] - 1.0),
        )

    def update_service_policy(self, service_key: str, rps_limit: float) -> BucketSnapshot:
        if self.closed:
            raise TrafficManagerClosedError("closed")
        if service_key not in self.registered_services:
            raise UnknownServiceError(service_key)
        if not math.isfinite(rps_limit) or rps_limit < 1.0:
            raise ValueError("rps_limit must be finite and >= 1.0")
        self.registered_services[service_key] = float(rps_limit)
        self.policy_updates.append((service_key, float(rps_limit)))
        return self.snapshot(service_key)

    def snapshot(self, service_key: str) -> BucketSnapshot:
        if service_key not in self.registered_services:
            raise UnknownServiceError(service_key)
        rate = self.registered_services[service_key]
        return BucketSnapshot(
            service_key=service_key,
            capacity=rate,
            refill_rate=rate,
            tokens=rate,
            last_refill_at=0.0,
        )

    def queue_depth(self, service_key: str) -> int:
        if service_key not in self.registered_services:
            raise UnknownServiceError(service_key)
        return 0

    def queue_stats(self) -> QueueStats:
        return QueueStats(
            global_depth=0,
            max_size=self.max_queue_size,
            per_service_depth={},
            max_per_service=self.max_per_service_queue,
        )

    async def close(self) -> None:
        self.closed = True
