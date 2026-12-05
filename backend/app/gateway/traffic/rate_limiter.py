"""Per-service Token Bucket rate limiter with atomic runtime policy updates."""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from app.gateway.traffic.errors import UnknownServiceError
from app.gateway.traffic.models import BucketSnapshot, RateLimitResult

_TOKEN_EPSILON = 1e-9
_MIN_RPS_LIMIT = 1.0


@dataclass
class _BucketState:
    capacity: float
    refill_rate: float
    tokens: float
    last_refill_at: float


def _validate_service_key(service_key: str) -> str:
    if not isinstance(service_key, str) or not service_key:
        raise ValueError(f"service_key must be a non-empty string, got {service_key!r}")
    return service_key


def _validate_rps_limit(rps_limit: float) -> float:
    if isinstance(rps_limit, bool) or not isinstance(rps_limit, (int, float)):
        raise ValueError(f"rps_limit must be a finite number >= {_MIN_RPS_LIMIT}, got {rps_limit!r}")
    value = float(rps_limit)
    if not math.isfinite(value) or value < _MIN_RPS_LIMIT:
        raise ValueError(f"rps_limit must be finite and >= {_MIN_RPS_LIMIT}, got {rps_limit!r}")
    return value


class TokenBucketRateLimiter:
    """Thread-safe per-service Token Bucket rate limiter.

    Each registered service receives an independent bucket whose capacity and
    refill rate both equal its active requests-per-second limit.
    """

    def __init__(
        self,
        service_limits: Mapping[str, float] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not callable(clock):
            raise ValueError("clock must be callable")
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets: dict[str, _BucketState] = {}

        if service_limits is not None:
            for service_key, rps_limit in service_limits.items():
                self.register_service(service_key, rps_limit)

    def _get_bucket_locked(self, service_key: str) -> _BucketState:
        _validate_service_key(service_key)
        bucket = self._buckets.get(service_key)
        if bucket is None:
            raise UnknownServiceError(service_key)
        return bucket

    def _refill_locked(self, bucket: _BucketState, now: float) -> None:
        elapsed = max(0.0, now - bucket.last_refill_at)
        if now > bucket.last_refill_at:
            bucket.last_refill_at = now
        if elapsed > 0.0:
            bucket.tokens = min(
                bucket.capacity,
                bucket.tokens + elapsed * bucket.refill_rate,
            )

    @staticmethod
    def _to_snapshot(service_key: str, bucket: _BucketState) -> BucketSnapshot:
        return BucketSnapshot(
            service_key=service_key,
            capacity=bucket.capacity,
            refill_rate=bucket.refill_rate,
            tokens=bucket.tokens,
            last_refill_at=bucket.last_refill_at,
        )

    def register_service(self, service_key: str, rps_limit: float) -> BucketSnapshot:
        """Register a new service bucket starting full at the configured RPS limit."""
        key = _validate_service_key(service_key)
        limit = _validate_rps_limit(rps_limit)
        with self._lock:
            if key in self._buckets:
                raise ValueError(f"Service {key!r} is already registered; use update_rate_limit.")
            now = float(self._clock())
            bucket = _BucketState(
                capacity=limit,
                refill_rate=limit,
                tokens=limit,
                last_refill_at=now,
            )
            self._buckets[key] = bucket
            return self._to_snapshot(key, bucket)

    def update_rate_limit(self, service_key: str, rps_limit: float) -> BucketSnapshot:
        """Atomically update refill_rate and capacity, clamping current tokens to new capacity."""
        limit = _validate_rps_limit(rps_limit)
        with self._lock:
            bucket = self._get_bucket_locked(service_key)
            now = float(self._clock())
            self._refill_locked(bucket, now)
            bucket.capacity = limit
            bucket.refill_rate = limit
            bucket.tokens = max(0.0, min(bucket.tokens, limit))
            return self._to_snapshot(service_key, bucket)

    def check(self, service_key: str) -> RateLimitResult:
        """Attempt to consume 1 token for `service_key` without blocking."""
        with self._lock:
            bucket = self._get_bucket_locked(service_key)
            now = float(self._clock())
            self._refill_locked(bucket, now)
            if bucket.tokens >= 1.0 - _TOKEN_EPSILON:
                bucket.tokens = max(0.0, bucket.tokens - 1.0)
                return RateLimitResult(
                    allowed=True,
                    remaining=bucket.tokens,
                    retry_after=0.0,
                )
            retry_after = max(0.0, (1.0 - bucket.tokens) / bucket.refill_rate)
            return RateLimitResult(
                allowed=False,
                remaining=max(0.0, bucket.tokens),
                retry_after=retry_after,
            )

    def time_until_available(self, service_key: str) -> float:
        """Return seconds until 1 token is available without consuming tokens."""
        with self._lock:
            bucket = self._get_bucket_locked(service_key)
            now = float(self._clock())
            self._refill_locked(bucket, now)
            if bucket.tokens >= 1.0 - _TOKEN_EPSILON:
                return 0.0
            return max(0.0, (1.0 - bucket.tokens) / bucket.refill_rate)

    def get_snapshot(self, service_key: str) -> BucketSnapshot:
        """Return a refilled read-only snapshot of a service bucket."""
        with self._lock:
            bucket = self._get_bucket_locked(service_key)
            now = float(self._clock())
            self._refill_locked(bucket, now)
            return self._to_snapshot(service_key, bucket)

    def list_snapshots(self) -> dict[str, BucketSnapshot]:
        """Return refilled snapshots for all registered services."""
        with self._lock:
            now = float(self._clock())
            snapshots: dict[str, BucketSnapshot] = {}
            for key, bucket in self._buckets.items():
                self._refill_locked(bucket, now)
                snapshots[key] = self._to_snapshot(key, bucket)
            return snapshots

    def _refund(self, service_key: str) -> None:
        """Return 1 token to `service_key`, clamped to capacity.

        Internal helper for TrafficManager cancellation recovery.
        """
        with self._lock:
            bucket = self._get_bucket_locked(service_key)
            now = float(self._clock())
            self._refill_locked(bucket, now)
            bucket.tokens = min(bucket.capacity, bucket.tokens + 1.0)
