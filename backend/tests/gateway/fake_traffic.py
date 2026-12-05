"""Test double for Member 2's TrafficManager (backend/tests only).

Used only because backend/app/gateway/traffic/ has not been pushed yet.
"""
from __future__ import annotations

import math
from typing import Any, Callable, Dict, Optional

from app.gateway.traffic_port import (
    QueueFullError,
    QueueTimeoutError,
    ServicePriority,
    TrafficManagerClosedError,
    UnknownServiceError,
)


class FakeTrafficManager:
    """Minimal configurable test double implementing TrafficManager v3.0 hooks."""

    def __init__(
        self,
        *,
        global_queue_capacity: int = 200,
        per_service_queue_cap: int = 50,
        queue_max_wait_seconds: float = 2.0,
    ) -> None:
        self.global_queue_capacity = global_queue_capacity
        self.per_service_queue_cap = per_service_queue_cap
        self.queue_max_wait_seconds = queue_max_wait_seconds
        self.registered_services: Dict[str, Dict[str, Any]] = {}
        self.next_acquire_action: Optional[str] = None  # "queue_then_admit", "queue_full", "queue_timeout", "closed", "unknown"
        self.acquire_calls: list[tuple[str, ServicePriority]] = []
        self.policy_updates: list[tuple[str, float]] = []
        self.closed = False

    @classmethod
    def from_config(
        cls,
        *,
        global_queue_capacity: int = 200,
        per_service_queue_cap: int = 50,
        queue_max_wait_seconds: float = 2.0,
    ) -> "FakeTrafficManager":
        return cls(
            global_queue_capacity=global_queue_capacity,
            per_service_queue_cap=per_service_queue_cap,
            queue_max_wait_seconds=queue_max_wait_seconds,
        )

    def register_service(
        self,
        service_key: str,
        rate_limit_rps: float,
        priority: Optional[ServicePriority] = None,
    ) -> None:
        self.registered_services[service_key] = {
            "rate_limit_rps": float(rate_limit_rps),
            "priority": priority,
        }

    async def acquire(
        self,
        service_key: str,
        priority: ServicePriority,
        on_queued: Optional[Callable[[], None]] = None,
    ) -> None:
        self.acquire_calls.append((service_key, priority))
        if self.closed or self.next_acquire_action == "closed":
            raise TrafficManagerClosedError("closed")
        if service_key not in self.registered_services or self.next_acquire_action == "unknown":
            raise UnknownServiceError(service_key)
        if self.next_acquire_action == "queue_full":
            raise QueueFullError("queue full")
        if self.next_acquire_action == "queue_timeout":
            if on_queued is not None:
                on_queued()
            raise QueueTimeoutError("queue timeout")
        if self.next_acquire_action == "queue_then_admit":
            if on_queued is not None:
                on_queued()

    def update_service_policy(self, service_key: str, rate_limit_rps: float) -> None:
        if self.closed:
            raise TrafficManagerClosedError("closed")
        if service_key not in self.registered_services:
            raise UnknownServiceError(service_key)
        if not math.isfinite(rate_limit_rps) or rate_limit_rps < 1.0:
            raise ValueError("rate_limit_rps must be finite and >= 1.0")
        self.registered_services[service_key]["rate_limit_rps"] = float(rate_limit_rps)
        self.policy_updates.append((service_key, float(rate_limit_rps)))

    async def close(self) -> None:
        self.closed = True
