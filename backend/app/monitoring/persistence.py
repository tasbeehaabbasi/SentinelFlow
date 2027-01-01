"""Non-blocking buffered persistence sink for monitoring samples (Member 2)."""
from __future__ import annotations

import asyncio
import logging
import math
import time
from collections import deque
from datetime import datetime, timezone
from typing import Callable, Deque, Dict, List, Optional, Protocol, Sequence, Set
from uuid import UUID

import asyncpg

from app.common.db import sanitize_db_error
from app.monitoring.models import MetricSampleRecord, PersistenceStatus

logger = logging.getLogger(__name__)

DEFAULT_BATCH_SIZE = 50
DEFAULT_FLUSH_INTERVAL_SECONDS = 1.0
DEFAULT_BUFFER_CAPACITY = 2000
DEFAULT_INITIAL_BACKOFF_SECONDS = 0.5
DEFAULT_MAX_BACKOFF_SECONDS = 30.0
DEFAULT_STOP_TIMEOUT_SECONDS = 5.0

_TRANSIENT_ASYNCPG_ERRORS = (
    asyncpg.PostgresConnectionError,
    asyncpg.InterfaceError,
    asyncpg.InternalClientError,
    asyncpg.OperatorInterventionError,
    asyncpg.InsufficientResourcesError,
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _is_transient_db_error(exc: BaseException) -> bool:
    if isinstance(exc, (ValueError, TypeError)):
        return False
    return isinstance(
        exc,
        (OSError, TimeoutError, asyncio.TimeoutError) + _TRANSIENT_ASYNCPG_ERRORS,
    )


def _experiment_id_from_sample(sample: object) -> Optional[UUID]:
    """Best-effort experiment association for a rejected raw sample."""
    if isinstance(sample, MetricSampleRecord):
        value = sample.experiment_id
    elif isinstance(sample, dict):
        value = sample.get("experiment_id")
    else:
        value = getattr(sample, "experiment_id", None)
    if isinstance(value, UUID):
        return value
    if isinstance(value, str):
        try:
            return UUID(value)
        except ValueError:
            return None
    return None


class MetricSampleWriter(Protocol):
    """Minimal async writer interface satisfied by MetricSampleRepository."""

    async def insert_batch(self, records: Sequence[MetricSampleRecord]) -> int: ...


class BufferedMetricPersistenceSink:
    """Bounded, non-blocking, batched persistence sink implementing MetricPersistenceSink."""

    def __init__(
        self,
        writer: MetricSampleWriter,
        *,
        accept_unscoped: bool = False,
        batch_size: int = DEFAULT_BATCH_SIZE,
        flush_interval_seconds: float = DEFAULT_FLUSH_INTERVAL_SECONDS,
        buffer_capacity: int = DEFAULT_BUFFER_CAPACITY,
        initial_backoff_seconds: float = DEFAULT_INITIAL_BACKOFF_SECONDS,
        max_backoff_seconds: float = DEFAULT_MAX_BACKOFF_SECONDS,
        stop_timeout_seconds: float = DEFAULT_STOP_TIMEOUT_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        if batch_size < 1:
            raise ValueError("batch_size must be >= 1")
        if not math.isfinite(flush_interval_seconds) or flush_interval_seconds <= 0:
            raise ValueError("flush_interval_seconds must be finite and > 0")
        if buffer_capacity < 1:
            raise ValueError("buffer_capacity must be >= 1")
        if not math.isfinite(initial_backoff_seconds) or initial_backoff_seconds <= 0:
            raise ValueError("initial_backoff_seconds must be finite and > 0")
        if not math.isfinite(max_backoff_seconds) or max_backoff_seconds < initial_backoff_seconds:
            raise ValueError("max_backoff_seconds must be >= initial_backoff_seconds")
        if not math.isfinite(stop_timeout_seconds) or stop_timeout_seconds <= 0:
            raise ValueError("stop_timeout_seconds must be finite and > 0")

        self._writer = writer
        self._accept_unscoped = accept_unscoped
        self._batch_size = batch_size
        self._flush_interval_seconds = flush_interval_seconds
        self._buffer_capacity = buffer_capacity
        self._initial_backoff_seconds = initial_backoff_seconds
        self._max_backoff_seconds = max_backoff_seconds
        self._stop_timeout_seconds = stop_timeout_seconds
        self._clock = clock
        self._wall_clock = wall_clock

        self._buffer: Deque[MetricSampleRecord] = deque()
        self._oldest_buffered_at: Optional[float] = None
        self._db_connected = False
        self._dropped_count = 0
        self._rejected_count = 0
        self._evidence_incomplete = False
        self._last_error: Optional[str] = None
        self._last_flush_at: Optional[datetime] = None
        self._incomplete_experiments: Set[UUID] = set()
        self._dropped_by_experiment: Dict[UUID, int] = {}
        self._rejected_by_experiment: Dict[UUID, int] = {}
        self._last_error_by_experiment: Dict[UUID, str] = {}

        self._current_backoff = 0.0
        self._next_retry_at: Optional[float] = None

        self._running = False
        self._stopping = False
        self._task: Optional[asyncio.Task[None]] = None
        self._wakeup_event: Optional[asyncio.Event] = None

    async def start(self) -> None:
        """Start the background flush loop (idempotent)."""
        if self._running and self._task is not None and not self._task.done():
            return
        self._stopping = False
        self._running = True
        self._wakeup_event = asyncio.Event()
        self._task = asyncio.create_task(self._flush_loop())

    async def stop(self) -> None:
        """Flush remaining buffered records within bounded time and stop (idempotent)."""
        task = self._task
        if not self._running and (task is None or task.done()):
            self._task = None
            return

        self._stopping = True
        self._running = False
        if self._wakeup_event is not None:
            self._wakeup_event.set()

        if task is not None and not task.done():
            try:
                await asyncio.wait_for(task, timeout=self._stop_timeout_seconds)
            except (asyncio.TimeoutError, TimeoutError):
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            except asyncio.CancelledError:
                pass
        self._task = None
        self._wakeup_event = None

    def notify(self) -> None:
        """Wake the background loop (useful for deterministic clock tests)."""
        if self._wakeup_event is not None:
            self._wakeup_event.set()

    def submit(self, samples: Sequence[MetricSampleRecord]) -> None:
        """Queue validated metric samples without blocking or raising."""
        try:
            items = list(samples)
        except Exception as exc:
            self._rejected_count += 1
            self._evidence_incomplete = True
            self._last_error = sanitize_db_error(exc)
            return

        was_empty = not self._buffer
        for sample in items:
            try:
                validated = (
                    MetricSampleRecord.model_validate(sample.model_dump())
                    if isinstance(sample, MetricSampleRecord)
                    else MetricSampleRecord.model_validate(sample)
                )
            except Exception as exc:
                self._rejected_count += 1
                self._evidence_incomplete = True
                self._last_error = sanitize_db_error(exc)
                experiment_id = _experiment_id_from_sample(sample)
                if experiment_id is not None:
                    self._rejected_by_experiment[experiment_id] = (
                        self._rejected_by_experiment.get(experiment_id, 0) + 1
                    )
                self._mark_experiment_incomplete(experiment_id, reason=self._last_error)
                logger.warning("Rejected invalid metric sample: %s", self._last_error)
                continue

            if validated.experiment_id is None and not self._accept_unscoped:
                logger.debug("Skipping metric sample with experiment_id=None")
                continue

            if len(self._buffer) >= self._buffer_capacity:
                self._dropped_count += 1
                self._evidence_incomplete = True
                if validated.experiment_id is not None:
                    self._dropped_by_experiment[validated.experiment_id] = (
                        self._dropped_by_experiment.get(validated.experiment_id, 0) + 1
                    )
                self._mark_experiment_incomplete(validated.experiment_id)
                continue

            if not self._buffer:
                self._oldest_buffered_at = self._clock()
            self._buffer.append(validated)

        # An idle worker waits indefinitely until notified. Wake it on the
        # first accepted row so the normal interval also flushes small batches.
        if (was_empty and self._buffer) or len(self._buffer) >= self._batch_size:
            self.notify()

    def mark_evidence_incomplete(
        self,
        *,
        experiment_id: Optional[UUID] = None,
        reason: Optional[str] = None,
    ) -> None:
        """Mark experiment evidence incomplete on external collector/submit failure."""
        self._evidence_incomplete = True
        if isinstance(reason, str) and reason.strip():
            self._last_error = reason.strip()[:160]
        self._mark_experiment_incomplete(experiment_id, reason=self._last_error)

    def _mark_experiment_incomplete(
        self,
        experiment_id: Optional[UUID],
        *,
        reason: Optional[str] = None,
    ) -> None:
        if experiment_id is None:
            return
        self._incomplete_experiments.add(experiment_id)
        if isinstance(reason, str) and reason.strip():
            self._last_error_by_experiment[experiment_id] = reason.strip()[:160]

    def is_experiment_incomplete(self, experiment_id: UUID) -> bool:
        """Return whether this sink observed evidence loss for one experiment."""
        return experiment_id in self._incomplete_experiments

    def status_for_experiment(self, experiment_id: UUID) -> PersistenceStatus:
        """Return this sink's evidence-loss counters scoped to one experiment."""
        return PersistenceStatus(
            db_connected=self._db_connected,
            buffer_size=sum(1 for row in self._buffer if row.experiment_id == experiment_id),
            buffer_capacity=self._buffer_capacity,
            dropped_count=self._dropped_by_experiment.get(experiment_id, 0),
            rejected_count=self._rejected_by_experiment.get(experiment_id, 0),
            evidence_incomplete=self.is_experiment_incomplete(experiment_id),
            last_error=self._last_error_by_experiment.get(experiment_id),
            last_flush_at=self._last_flush_at,
        )

    def status(self) -> PersistenceStatus:
        """Return current buffer, connection, and completeness snapshot."""
        return PersistenceStatus(
            db_connected=self._db_connected,
            buffer_size=len(self._buffer),
            buffer_capacity=self._buffer_capacity,
            dropped_count=self._dropped_count,
            rejected_count=self._rejected_count,
            evidence_incomplete=self._evidence_incomplete,
            last_error=self._last_error,
            last_flush_at=self._last_flush_at,
        )

    def _record_transient_failure(self, exc: BaseException) -> None:
        self._db_connected = False
        self._last_error = sanitize_db_error(exc)
        if self._current_backoff <= 0.0:
            self._current_backoff = self._initial_backoff_seconds
        else:
            self._current_backoff = min(
                self._max_backoff_seconds,
                self._current_backoff * 2.0,
            )
        self._next_retry_at = self._clock() + self._current_backoff
        logger.warning("Persistence flush transient error: %s", self._last_error)

    def _reset_backoff_on_success(self, *, update_flush_time: bool) -> None:
        self._db_connected = True
        self._current_backoff = 0.0
        self._next_retry_at = None
        if update_flush_time:
            self._last_flush_at = self._wall_clock()
            self._last_error = None
        if self._buffer:
            self._oldest_buffered_at = self._clock()
        else:
            self._oldest_buffered_at = None

    async def _isolate_poison_batch(self, batch_count: int) -> bool:
        """Retry a failing batch row-by-row so one bad row never blocks good rows."""
        good_written = False
        for _ in range(batch_count):
            if not self._buffer:
                break
            row = self._buffer[0]
            try:
                await self._writer.insert_batch([row])
            except Exception as exc:
                if _is_transient_db_error(exc):
                    self._record_transient_failure(exc)
                    return False
                self._buffer.popleft()
                self._rejected_count += 1
                self._evidence_incomplete = True
                self._last_error = sanitize_db_error(exc)
                if row.experiment_id is not None:
                    self._rejected_by_experiment[row.experiment_id] = (
                        self._rejected_by_experiment.get(row.experiment_id, 0) + 1
                    )
                self._mark_experiment_incomplete(row.experiment_id, reason=self._last_error)
                logger.warning("Rejected bad metric sample row: %s", self._last_error)
            else:
                self._buffer.popleft()
                good_written = True

        self._db_connected = True
        self._current_backoff = 0.0
        self._next_retry_at = None
        if good_written:
            self._last_flush_at = self._wall_clock()
        if self._buffer:
            self._oldest_buffered_at = self._clock()
        else:
            self._oldest_buffered_at = None
        return True

    async def flush_once(self) -> bool:
        """Attempt to flush one batch from the head of the buffer."""
        if not self._buffer:
            return False

        count = min(self._batch_size, len(self._buffer))
        batch: List[MetricSampleRecord] = [self._buffer[i] for i in range(count)]

        try:
            await self._writer.insert_batch(batch)
        except Exception as exc:
            if _is_transient_db_error(exc):
                self._record_transient_failure(exc)
                return False
            return await self._isolate_poison_batch(count)

        for _ in range(count):
            self._buffer.popleft()
        self._reset_backoff_on_success(update_flush_time=True)
        return True

    async def _drain_on_stop(self) -> None:
        while self._buffer:
            ok = await self.flush_once()
            if not ok:
                break

    async def _flush_loop(self) -> None:
        assert self._wakeup_event is not None
        while not self._stopping:
            self._wakeup_event.clear()
            now = self._clock()
            if self._next_retry_at is not None:
                remaining_backoff = self._next_retry_at - now
                if remaining_backoff > 0.0:
                    await self._wait_wakeup(remaining_backoff)
                    continue

            if len(self._buffer) >= self._batch_size:
                await self.flush_once()
                continue

            if self._buffer:
                oldest = self._oldest_buffered_at if self._oldest_buffered_at is not None else now
                elapsed = max(0.0, now - oldest)
                if elapsed >= self._flush_interval_seconds:
                    await self.flush_once()
                    continue
                await self._wait_wakeup(self._flush_interval_seconds - elapsed)
                continue

            await self._wait_wakeup(None)

        await self._drain_on_stop()

    async def _wait_wakeup(self, timeout: Optional[float]) -> None:
        assert self._wakeup_event is not None
        if timeout is None:
            await self._wakeup_event.wait()
            return
        try:
            await asyncio.wait_for(self._wakeup_event.wait(), timeout=max(0.0, timeout))
        except (asyncio.TimeoutError, TimeoutError):
            return


class UnavailablePersistenceSink:
    """Fallback MetricPersistenceSink when database persistence is unconfigured/unavailable.

    Never drops active-experiment samples silently: any sample submitted with an
    active experiment_id increments `dropped_count` and sets `evidence_incomplete=True`.
    """

    def __init__(self, reason: str = "Persistence unavailable: DATABASE_URL is not configured") -> None:
        self._reason = reason
        self._dropped_count = 0
        self._rejected_count = 0
        self._evidence_incomplete = False
        self._incomplete_experiments: Set[UUID] = set()
        self._dropped_by_experiment: Dict[UUID, int] = {}
        self._rejected_by_experiment: Dict[UUID, int] = {}
        self._last_error_by_experiment: Dict[UUID, str] = {}

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    def submit(self, samples: Sequence[MetricSampleRecord]) -> None:
        try:
            items = list(samples)
        except Exception as exc:
            self._rejected_count += 1
            self._evidence_incomplete = True
            self._reason = sanitize_db_error(exc)
            return

        for sample in items:
            try:
                validated = (
                    MetricSampleRecord.model_validate(sample.model_dump())
                    if isinstance(sample, MetricSampleRecord)
                    else MetricSampleRecord.model_validate(sample)
                )
            except Exception:
                self._rejected_count += 1
                self._evidence_incomplete = True
                experiment_id = _experiment_id_from_sample(sample)
                if experiment_id is not None:
                    self._rejected_by_experiment[experiment_id] = (
                        self._rejected_by_experiment.get(experiment_id, 0) + 1
                    )
                self._mark_experiment_incomplete(experiment_id)
                continue

            if validated.experiment_id is None:
                continue

            self._dropped_count += 1
            self._evidence_incomplete = True
            self._dropped_by_experiment[validated.experiment_id] = (
                self._dropped_by_experiment.get(validated.experiment_id, 0) + 1
            )
            self._mark_experiment_incomplete(validated.experiment_id)

    def mark_evidence_incomplete(
        self,
        *,
        experiment_id: Optional[UUID] = None,
        reason: Optional[str] = None,
    ) -> None:
        """Mark evidence incomplete when collector/submit loss is reported."""
        self._evidence_incomplete = True
        if isinstance(reason, str) and reason.strip():
            self._reason = reason.strip()[:160]
        self._mark_experiment_incomplete(experiment_id, reason=self._reason)

    def _mark_experiment_incomplete(
        self,
        experiment_id: Optional[UUID],
        *,
        reason: Optional[str] = None,
    ) -> None:
        if experiment_id is None:
            return
        self._incomplete_experiments.add(experiment_id)
        if isinstance(reason, str) and reason.strip():
            self._last_error_by_experiment[experiment_id] = reason.strip()[:160]

    def is_experiment_incomplete(self, experiment_id: UUID) -> bool:
        """Return whether this sink observed evidence loss for one experiment."""
        return experiment_id in self._incomplete_experiments

    def status_for_experiment(self, experiment_id: UUID) -> PersistenceStatus:
        """Return this sink's evidence-loss counters scoped to one experiment."""
        return PersistenceStatus(
            db_connected=False,
            buffer_size=0,
            buffer_capacity=0,
            dropped_count=self._dropped_by_experiment.get(experiment_id, 0),
            rejected_count=self._rejected_by_experiment.get(experiment_id, 0),
            evidence_incomplete=self.is_experiment_incomplete(experiment_id),
            last_error=self._last_error_by_experiment.get(experiment_id),
            last_flush_at=None,
        )

    def status(self) -> PersistenceStatus:
        return PersistenceStatus(
            db_connected=False,
            buffer_size=0,
            buffer_capacity=0,
            dropped_count=self._dropped_count,
            rejected_count=self._rejected_count,
            evidence_incomplete=self._evidence_incomplete,
            last_error=self._reason,
            last_flush_at=None,
        )
