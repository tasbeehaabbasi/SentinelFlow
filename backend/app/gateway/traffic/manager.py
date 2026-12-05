"""TrafficManager facade coordinating TokenBucketRateLimiter and BoundedPriorityQueue."""

from __future__ import annotations

import math
import time
from collections.abc import Awaitable, Callable, Mapping

from app.gateway.traffic.errors import TrafficManagerClosedError
from app.gateway.traffic.models import (
    AdmissionResult,
    BucketSnapshot,
    QueueStats,
    ServicePriority,
)
from app.gateway.traffic.priority_queue import BoundedPriorityQueue
from app.gateway.traffic.rate_limiter import TokenBucketRateLimiter


class TrafficManager:
    """Facade used by Gateway Core to admit requests and update active policies."""

    def __init__(
        self,
        rate_limiter: TokenBucketRateLimiter,
        priority_queue: BoundedPriorityQueue,
    ) -> None:
        self._limiter = rate_limiter
        self._queue = priority_queue
        if self._queue._refund_token is None:
            self._queue._refund_token = self._limiter._refund
        self._closed = False

    @classmethod
    def from_config(
        cls,
        service_limits: Mapping[str, float],
        max_queue_size: int = 200,
        max_per_service_queue: int = 50,
        max_queue_wait_seconds: float = 2.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> "TrafficManager":
        """Construct a wired TrafficManager from injected gateway configuration."""
        limiter = TokenBucketRateLimiter(service_limits=service_limits, clock=clock)
        queue = BoundedPriorityQueue(
            max_size=max_queue_size,
            max_per_service=max_per_service_queue,
            default_timeout=max_queue_wait_seconds,
            try_admit=lambda key: limiter.check(key).allowed,
            next_ready_delay=limiter.time_until_available,
            clock=clock,
            refund_token=limiter._refund,
        )
        return cls(rate_limiter=limiter, priority_queue=queue)

    async def acquire(
        self,
        service_key: str,
        priority: ServicePriority | str,
        timeout: float | None = None,
        on_queued: Callable[[], Awaitable[None] | None] | None = None,
    ) -> AdmissionResult:
        """Admit a request immediately if unqueued with an available token, or queue it."""
        if self._closed or self._queue.is_closed:
            raise TrafficManagerClosedError("TrafficManager is closed.")

        coerced_priority = ServicePriority.coerce(priority)
        if timeout is not None:
            if (
                isinstance(timeout, bool)
                or not isinstance(timeout, (int, float))
                or not math.isfinite(float(timeout))
                or float(timeout) <= 0.0
            ):
                raise ValueError(f"timeout must be a finite number > 0, got {timeout!r}")

        # Validate service_key & attempt immediate path only when no waiters are queued.
        if self._queue.queue_depth(service_key) == 0:
            rate_result = self._limiter.check(service_key)
            if rate_result.allowed:
                return AdmissionResult(
                    service_key=service_key,
                    was_queued=False,
                    wait_seconds=0.0,
                    remaining_tokens=rate_result.remaining,
                )
        else:
            # Ensure unregistered service keys still raise UnknownServiceError.
            self._limiter.get_snapshot(service_key)

        wait_seconds = await self._queue.enqueue_and_wait(
            service_key=service_key,
            priority=coerced_priority,
            timeout=timeout,
            on_queued=on_queued,
        )
        snapshot = self._limiter.get_snapshot(service_key)
        return AdmissionResult(
            service_key=service_key,
            was_queued=True,
            wait_seconds=wait_seconds,
            remaining_tokens=snapshot.tokens,
        )

    def register_service(self, service_key: str, rps_limit: float) -> BucketSnapshot:
        """Register a new service in the underlying rate limiter."""
        return self._limiter.register_service(service_key, rps_limit)

    def update_service_policy(self, service_key: str, rps_limit: float) -> BucketSnapshot:
        """Atomically update a service's RPS policy and wake queued waiters."""
        snapshot = self._limiter.update_rate_limit(service_key, rps_limit)
        self._queue.notify_capacity_change(service_key)
        return snapshot

    def snapshot(self, service_key: str) -> BucketSnapshot:
        """Return the current Token Bucket snapshot for `service_key`."""
        return self._limiter.get_snapshot(service_key)

    def queue_depth(self, service_key: str) -> int:
        """Return active queue depth for a registered service, or raise UnknownServiceError."""
        self._limiter.get_snapshot(service_key)
        return self._queue.queue_depth(service_key)

    def queue_stats(self) -> QueueStats:
        """Return current global and per-service queue waiting counts."""
        return self._queue.stats()

    async def close(self) -> None:
        """Shut down the traffic manager and reject any waiting requests."""
        self._closed = True
        await self._queue.close()
