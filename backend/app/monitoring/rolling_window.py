"""Per-service trailing 10-second gateway rolling window (Member 1)."""
from __future__ import annotations

import math
import threading
from bisect import bisect_right
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Callable, Deque, Dict, List, Optional

if TYPE_CHECKING:
    from app.gateway.recorder import LifecycleRecord

WINDOW_SECONDS: float = 10.0
DEFAULT_MAX_RECORDS_PER_SERVICE: int = 10_000
COMPLETED_OUTCOMES = frozenset({"forwarded", "failed"})
EXCLUDED_OUTCOMES = frozenset({"throttled", "rejected"})


def utc_now() -> datetime:
    """Return current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def _to_utc(dt: Any, field_name: str) -> datetime:
    if not isinstance(dt, datetime):
        raise ValueError(f"{field_name} must be a datetime")
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")
    return dt.astimezone(timezone.utc)


def _is_valid_duration(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and float(value) >= 0.0
    )


def _is_valid_status_code(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _nearest_rank_p95(durations: List[float]) -> float:
    ordered = sorted(durations)
    n = len(ordered)
    # Exact integer equivalent of math.ceil(0.95 * n) - 1 without float drift.
    index = (95 * n + 99) // 100 - 1
    index = max(0, min(n - 1, index))
    return float(ordered[index])


@dataclass(frozen=True)
class GatewayWindowSnapshot:
    """Computed trailing-window metrics for one service at the Gateway."""

    window_start: datetime
    window_end: datetime
    sample_count: int
    latency_ms: Optional[float]
    rps: float
    error_rate: Optional[float]


@dataclass(frozen=True)
class _WindowEntry:
    completed_at: datetime
    duration_ms: float
    is_error: bool


class GatewayRollingWindow:
    """Bounded per-service trailing 10-second rolling window over LifecycleRecords."""

    WINDOW_SECONDS = WINDOW_SECONDS

    def __init__(
        self,
        *,
        window_seconds: float = WINDOW_SECONDS,
        max_records_per_service: int = DEFAULT_MAX_RECORDS_PER_SERVICE,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        if (
            isinstance(window_seconds, bool)
            or not isinstance(window_seconds, (int, float))
            or not math.isfinite(float(window_seconds))
            or float(window_seconds) <= 0.0
        ):
            raise ValueError("window_seconds must be a positive finite number")
        if (
            isinstance(max_records_per_service, bool)
            or not isinstance(max_records_per_service, int)
            or max_records_per_service <= 0
        ):
            raise ValueError("max_records_per_service must be a positive integer")

        self._window_seconds = float(window_seconds)
        self._max_records_per_service = max_records_per_service
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets: Dict[str, Deque[_WindowEntry]] = {}
        self._skipped_invalid: int = 0

    @property
    def skipped_invalid(self) -> int:
        """Number of malformed or incomplete records skipped."""
        with self._lock:
            return self._skipped_invalid

    def _prune_bucket_locked(self, bucket: Deque[_WindowEntry], cutoff: datetime) -> None:
        while bucket and bucket[0].completed_at < cutoff:
            bucket.popleft()

    def _insert_entry_locked(
        self, bucket: Deque[_WindowEntry], entry: _WindowEntry
    ) -> None:
        if not bucket or entry.completed_at >= bucket[-1].completed_at:
            bucket.append(entry)
        else:
            items = list(bucket)
            timestamps = [item.completed_at for item in items]
            pos = bisect_right(timestamps, entry.completed_at)
            items.insert(pos, entry)
            bucket.clear()
            bucket.extend(items)

        while len(bucket) > self._max_records_per_service:
            bucket.popleft()

    def on_record(self, record: LifecycleRecord) -> None:
        """Consumer hook compatible with `InMemoryLifecycleRecorder.add_consumer`."""
        final_outcome = getattr(record, "final_outcome", None)
        if final_outcome in EXCLUDED_OUTCOMES:
            return

        if final_outcome not in COMPLETED_OUTCOMES:
            with self._lock:
                self._skipped_invalid += 1
            return

        service_key = getattr(record, "service_key", None)
        if not isinstance(service_key, str) or not service_key.strip():
            with self._lock:
                self._skipped_invalid += 1
            return

        raw_completed_at = getattr(record, "completed_at", None)
        try:
            completed_at = _to_utc(raw_completed_at, "completed_at")
        except ValueError:
            with self._lock:
                self._skipped_invalid += 1
            return

        duration_ms = getattr(record, "duration_ms", None)
        if not _is_valid_duration(duration_ms):
            with self._lock:
                self._skipped_invalid += 1
            return

        status_code = getattr(record, "status_code", None)
        if not _is_valid_status_code(status_code):
            with self._lock:
                self._skipped_invalid += 1
            return

        is_error = (final_outcome == "failed") or (
            final_outcome == "forwarded" and status_code >= 500
        )
        entry = _WindowEntry(
            completed_at=completed_at,
            duration_ms=float(duration_ms),
            is_error=is_error,
        )

        with self._lock:
            now_utc = _to_utc(self._clock(), "clock")
            cutoff = now_utc - timedelta(seconds=self._window_seconds)
            bucket = self._buckets.get(service_key)
            if bucket is None:
                bucket = deque()
                self._buckets[service_key] = bucket
            else:
                self._prune_bucket_locked(bucket, cutoff)

            if entry.completed_at >= cutoff:
                self._insert_entry_locked(bucket, entry)
            elif not bucket:
                self._buckets.pop(service_key, None)

    def snapshot(
        self, service_key: str, now: Optional[datetime] = None
    ) -> GatewayWindowSnapshot:
        """Compute trailing 10-second metrics snapshot for `service_key`."""
        window_end = _to_utc(self._clock() if now is None else now, "now")
        window_start = window_end - timedelta(seconds=self._window_seconds)

        with self._lock:
            bucket = self._buckets.get(service_key)
            if bucket is not None:
                self._prune_bucket_locked(bucket, window_start)
                if not bucket:
                    self._buckets.pop(service_key, None)
                    entries: List[_WindowEntry] = []
                else:
                    entries = [
                        entry for entry in bucket if entry.completed_at <= window_end
                    ]
            else:
                entries = []

        sample_count = len(entries)
        if sample_count == 0:
            return GatewayWindowSnapshot(
                window_start=window_start,
                window_end=window_end,
                sample_count=0,
                latency_ms=None,
                rps=0.0,
                error_rate=None,
            )

        durations = [entry.duration_ms for entry in entries]
        errors = sum(1 for entry in entries if entry.is_error)
        return GatewayWindowSnapshot(
            window_start=window_start,
            window_end=window_end,
            sample_count=sample_count,
            latency_ms=_nearest_rank_p95(durations),
            rps=sample_count / self._window_seconds,
            error_rate=errors / sample_count,
        )

