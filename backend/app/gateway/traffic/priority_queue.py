"""Bounded global priority queue with per-service caps and head-of-line prevention."""

from __future__ import annotations

import asyncio
import heapq
import inspect
import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from app.gateway.traffic.errors import (
    QueueFullError,
    QueueTimeoutError,
    TrafficManagerClosedError,
)
from app.gateway.traffic.models import QueueStats, ServicePriority


@dataclass(order=True)
class _QueueEntry:
    priority_value: int
    seq: int
    service_key: str = field(compare=False)
    enqueued_at: float = field(compare=False)
    deadline: float = field(compare=False)
    timeout: float = field(compare=False)
    future: asyncio.Future[float] = field(compare=False)
    active: bool = field(default=True, compare=False)
    admitted: bool = field(default=False, compare=False)
    refunded: bool = field(default=False, compare=False)


def _validate_positive_int(name: str, value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be an integer >= 1, got {value!r}")
    return value


def _validate_positive_float(name: str, value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number > 0, got {value!r}")
    num = float(value)
    if not math.isfinite(num) or num <= 0.0:
        raise ValueError(f"{name} must be a finite number > 0, got {value!r}")
    return num


class BoundedPriorityQueue:
    """Single-event-loop asyncio bounded priority queue with per-service caps.

    Prevents head-of-line blocking across services by skipping services whose
    `try_admit` callback returns False while preserving strict `(priority, seq)`
    FIFO ordering within each priority and within each service.
    """

    def __init__(
        self,
        max_size: int,
        max_per_service: int,
        default_timeout: float,
        try_admit: Callable[[str], bool],
        next_ready_delay: Callable[[str], float],
        clock: Callable[[], float] = time.monotonic,
        refund_token: Callable[[str], None] | None = None,
    ) -> None:
        self._max_size = _validate_positive_int("max_size", max_size)
        self._max_per_service = _validate_positive_int("max_per_service", max_per_service)
        self._default_timeout = _validate_positive_float("default_timeout", default_timeout)
        if not callable(try_admit):
            raise ValueError("try_admit must be callable")
        if not callable(next_ready_delay):
            raise ValueError("next_ready_delay must be callable")
        if not callable(clock):
            raise ValueError("clock must be callable")
        if refund_token is not None and not callable(refund_token):
            raise ValueError("refund_token must be callable when provided")

        self._try_admit = try_admit
        self._next_ready_delay = next_ready_delay
        self._clock = clock
        self._refund_token = refund_token

        self._seq_counter = 0
        self._global_depth = 0
        self._service_depths: dict[str, int] = {}
        self._service_heaps: dict[str, list[_QueueEntry]] = {}

        self._wakeup_event: asyncio.Event | None = None
        self._dispatcher_task: asyncio.Task[None] | None = None
        self._closed = False

    @property
    def is_closed(self) -> bool:
        return self._closed

    def _get_wakeup_event(self) -> asyncio.Event:
        if self._wakeup_event is None:
            self._wakeup_event = asyncio.Event()
        return self._wakeup_event

    def _ensure_dispatcher(self) -> None:
        if self._closed:
            return
        if self._dispatcher_task is None or self._dispatcher_task.done():
            loop = asyncio.get_running_loop()
            self._dispatcher_task = loop.create_task(self._dispatcher_loop())

    def _deactivate_entry(self, entry: _QueueEntry) -> None:
        if not entry.active:
            return
        entry.active = False
        self._global_depth = max(0, self._global_depth - 1)
        svc = entry.service_key
        current = self._service_depths.get(svc, 0)
        if current <= 1:
            self._service_depths.pop(svc, None)
        else:
            self._service_depths[svc] = current - 1

    def _purge_dead_head(self, service_key: str) -> _QueueEntry | None:
        heap = self._service_heaps.get(service_key)
        if not heap:
            self._service_heaps.pop(service_key, None)
            return None
        while heap:
            head = heap[0]
            if not head.active or head.future.done():
                heapq.heappop(heap)
                self._deactivate_entry(head)
                continue
            return head
        self._service_heaps.pop(service_key, None)
        return None

    def _cleanup_entry(self, entry: _QueueEntry) -> None:
        was_active = entry.active
        self._deactivate_entry(entry)
        if was_active:
            self._purge_dead_head(entry.service_key)

    async def enqueue_and_wait(
        self,
        service_key: str,
        priority: ServicePriority | str,
        timeout: float | None = None,
        on_queued: Callable[[], Awaitable[None] | None] | None = None,
    ) -> float:
        """Retain a request in the bounded priority queue until admitted or expired."""
        if not isinstance(service_key, str) or not service_key:
            raise ValueError(f"service_key must be a non-empty string, got {service_key!r}")
        coerced_priority = ServicePriority.coerce(priority)
        effective_timeout = (
            self._default_timeout
            if timeout is None
            else _validate_positive_float("timeout", timeout)
        )

        if self._closed:
            raise TrafficManagerClosedError("BoundedPriorityQueue is closed.")

        if self._global_depth >= self._max_size:
            raise QueueFullError(
                f"Global queue capacity ({self._max_size}) reached.",
                scope="global",
            )
        service_depth = self._service_depths.get(service_key, 0)
        if service_depth >= self._max_per_service:
            raise QueueFullError(
                f"Per-service queue capacity ({self._max_per_service}) reached for {service_key!r}.",
                scope="service",
            )

        loop = asyncio.get_running_loop()
        now = float(self._clock())
        seq = self._seq_counter
        self._seq_counter += 1

        entry = _QueueEntry(
            priority_value=int(coerced_priority),
            seq=seq,
            service_key=service_key,
            enqueued_at=now,
            deadline=now + effective_timeout,
            timeout=effective_timeout,
            future=loop.create_future(),
        )

        heap = self._service_heaps.setdefault(service_key, [])
        heapq.heappush(heap, entry)
        self._global_depth += 1
        self._service_depths[service_key] = service_depth + 1

        try:
            if on_queued is not None:
                maybe_awaitable = on_queued()
                if inspect.isawaitable(maybe_awaitable):
                    await maybe_awaitable

            if self._closed:
                raise TrafficManagerClosedError("BoundedPriorityQueue is closed.")

            self._ensure_dispatcher()
            self._get_wakeup_event().set()
            return await entry.future
        except BaseException:
            if entry.admitted and self._refund_token is not None and not entry.refunded:
                entry.refunded = True
                self._refund_token(service_key)
            raise
        finally:
            self._cleanup_entry(entry)

    def _run_cycle(self) -> float | None:
        """Run one deterministic dispatch + expiry cycle and return next wakeup delay."""
        if self._closed:
            return None

        now = float(self._clock())

        # Phase 1: Admissions before expiries in (priority, seq) order,
        # skipping services with unavailable tokens so other services are not blocked.
        candidate_heads: list[tuple[int, int, str]] = []
        for svc in list(self._service_heaps):
            head = self._purge_dead_head(svc)
            if head is not None:
                heapq.heappush(candidate_heads, (head.priority_value, head.seq, svc))

        blocked_services: set[str] = set()
        while candidate_heads:
            _, _, svc = heapq.heappop(candidate_heads)
            if svc in blocked_services:
                continue

            head = self._purge_dead_head(svc)
            if head is None:
                continue

            if self._try_admit(svc):
                heapq.heappop(self._service_heaps[svc])
                self._deactivate_entry(head)
                head.admitted = True
                if not self._service_heaps[svc]:
                    self._service_heaps.pop(svc, None)

                if head.future.done():
                    if self._refund_token is not None and not head.refunded:
                        head.refunded = True
                        self._refund_token(svc)
                else:
                    head.future.set_result(max(0.0, now - head.enqueued_at))

                next_head = self._purge_dead_head(svc)
                if next_head is not None:
                    heapq.heappush(
                        candidate_heads,
                        (next_head.priority_value, next_head.seq, svc),
                    )
            else:
                blocked_services.add(svc)

        # Phase 2: Expire any remaining waiters whose deadline has arrived.
        earliest_deadline: float | None = None
        for svc in list(self._service_heaps):
            heap = self._service_heaps[svc]
            surviving: list[_QueueEntry] = []
            removed_any = False

            for entry in heap:
                if not entry.active or entry.future.done():
                    self._deactivate_entry(entry)
                    removed_any = True
                    continue
                if now >= entry.deadline:
                    self._deactivate_entry(entry)
                    entry.future.set_exception(
                        QueueTimeoutError(
                            f"Queue wait timed out after {entry.timeout:.3f}s for service {svc!r}."
                        )
                    )
                    removed_any = True
                else:
                    surviving.append(entry)
                    if earliest_deadline is None or entry.deadline < earliest_deadline:
                        earliest_deadline = entry.deadline

            if not surviving:
                self._service_heaps.pop(svc, None)
            elif removed_any:
                heapq.heapify(surviving)
                self._service_heaps[svc] = surviving

        if earliest_deadline is None:
            return None

        # Phase 3: Compute earliest next wakeup from token refill delays & deadlines.
        min_delay = max(0.0, earliest_deadline - now)
        for svc in self._service_heaps:
            token_delay = max(0.0, float(self._next_ready_delay(svc)))
            # Guard against mocked next_ready_delay returning 0.0 when try_admit just rejected.
            if svc in blocked_services and token_delay <= 0.0:
                continue
            if token_delay < min_delay:
                min_delay = token_delay

        return min_delay

    async def _dispatcher_loop(self) -> None:
        wakeup = self._get_wakeup_event()
        try:
            while not self._closed:
                wakeup.clear()
                next_delay = self._run_cycle()
                if self._closed:
                    break
                if self._global_depth == 0 or next_delay is None:
                    await wakeup.wait()
                elif next_delay <= 0.0:
                    await asyncio.sleep(0)
                else:
                    try:
                        await asyncio.wait_for(wakeup.wait(), timeout=next_delay)
                    except asyncio.TimeoutError:
                        pass
        except asyncio.CancelledError:
            return

    def notify_capacity_change(self, service_key: str | None = None) -> None:
        """Wake the dispatcher so queued waiters re-evaluate eligibility."""
        if self._closed:
            return
        if self._wakeup_event is not None:
            self._wakeup_event.set()

    def queue_depth(self, service_key: str) -> int:
        """Return active waiting requests for `service_key` (0 if none waiting)."""
        return self._service_depths.get(service_key, 0)

    def all_queue_depths(self) -> dict[str, int]:
        """Return a copy of active per-service waiting counts."""
        return dict(self._service_depths)

    def stats(self) -> QueueStats:
        """Return current global and per-service queue statistics."""
        return QueueStats(
            global_depth=self._global_depth,
            max_size=self._max_size,
            per_service_depth=dict(self._service_depths),
            max_per_service=self._max_per_service,
        )

    async def close(self) -> None:
        """Idempotently shut down the queue and reject all pending waiters."""
        self._closed = True

        for heap in list(self._service_heaps.values()):
            for entry in heap:
                entry.active = False
                if not entry.future.done():
                    entry.future.set_exception(
                        TrafficManagerClosedError("BoundedPriorityQueue closed.")
                    )

        self._service_heaps.clear()
        self._service_depths.clear()
        self._global_depth = 0

        if self._wakeup_event is not None:
            self._wakeup_event.set()

        task = self._dispatcher_task
        self._dispatcher_task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
