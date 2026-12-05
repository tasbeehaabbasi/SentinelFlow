"""Non-blocking request lifecycle outcome recorder (Member 1).

Records admission outcome, final outcome, HTTP status, timing, and timestamps
without waiting on the database and without ever storing request bodies,
query strings, Authorization headers, or secrets.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Deque, List, Optional, Protocol

VALID_FINAL_OUTCOMES = frozenset({"forwarded", "throttled", "rejected", "failed"})
VALID_ADMISSION_OUTCOMES = frozenset({"immediate", "queued", "rejected"})


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class QueuedEvent:
    request_id: str
    service_key: str
    experiment_id: Optional[str]
    outcome: str
    occurred_at: datetime


@dataclass(frozen=True)
class LifecycleRecord:
    request_id: str
    service_key: Optional[str]
    experiment_id: Optional[str]
    admission_outcome: str
    final_outcome: str
    status_code: int
    started_at: datetime
    completed_at: datetime
    duration_ms: float
    queued_at: Optional[datetime] = None
    queue_wait_ms: Optional[float] = None

    def __post_init__(self) -> None:
        if self.admission_outcome not in VALID_ADMISSION_OUTCOMES:
            raise ValueError("invalid admission_outcome: %r" % (self.admission_outcome,))
        if self.final_outcome not in VALID_FINAL_OUTCOMES:
            raise ValueError("invalid final_outcome: %r" % (self.final_outcome,))
        if self.duration_ms < 0:
            raise ValueError("duration_ms must be non-negative")
        if self.queue_wait_ms is not None and self.queue_wait_ms < 0:
            raise ValueError("queue_wait_ms must be non-negative")


class LifecycleRecorder(Protocol):
    """Injected recorder interface; implementations must remain non-blocking."""

    def record_queued(
        self,
        request_id: str,
        service_key: str,
        *,
        experiment_id: Optional[str] = None,
        occurred_at: Optional[datetime] = None,
    ) -> None: ...

    def record_outcome(self, record: LifecycleRecord) -> None: ...


class InMemoryLifecycleRecorder:
    """Bounded in-memory recorder with synchronous consumer hook for Member 3."""

    def __init__(
        self,
        max_records: int = 10000,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        if max_records <= 0:
            raise ValueError("max_records must be > 0")
        self._clock = clock
        self._queued_events: Deque[QueuedEvent] = deque(maxlen=max_records)
        self._records: Deque[LifecycleRecord] = deque(maxlen=max_records)
        self._consumers: List[Callable[[LifecycleRecord], None]] = []
        self._queued_consumers: List[Callable[[QueuedEvent], None]] = []

    def add_consumer(self, consumer: Callable[[LifecycleRecord], None]) -> None:
        """Register a hook so Member 3's metrics collector can consume outcomes."""
        self._consumers.append(consumer)

    def add_queued_consumer(self, consumer: Callable[[QueuedEvent], None]) -> None:
        """Register a hook for intermediate `queued` retention events."""
        self._queued_consumers.append(consumer)

    def record_queued(
        self,
        request_id: str,
        service_key: str,
        *,
        experiment_id: Optional[str] = None,
        occurred_at: Optional[datetime] = None,
    ) -> None:
        event = QueuedEvent(
            request_id=request_id,
            service_key=service_key,
            experiment_id=experiment_id,
            outcome="queued",
            occurred_at=occurred_at or self._clock(),
        )
        self._queued_events.append(event)
        for consumer in self._queued_consumers:
            consumer(event)

    def record_outcome(self, record: LifecycleRecord) -> None:
        self._records.append(record)
        for consumer in self._consumers:
            consumer(record)

    def list_records(self) -> List[LifecycleRecord]:
        return list(self._records)

    def list_queued_events(self) -> List[QueuedEvent]:
        return list(self._queued_events)
