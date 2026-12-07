"""Public interface for SentinelFlow API Gateway traffic management."""

from __future__ import annotations

from app.gateway.traffic.errors import (
    QueueFullError,
    QueueTimeoutError,
    TrafficManagerClosedError,
    UnknownServiceError,
)
from app.gateway.traffic.models import (
    AdmissionResult,
    BucketSnapshot,
    QueueStats,
    RateLimitResult,
    ServicePriority,
)
from app.gateway.traffic.priority_queue import BoundedPriorityQueue
from app.gateway.traffic.rate_limiter import TokenBucketRateLimiter
from app.gateway.traffic.manager import TrafficManager

__all__ = [
    "AdmissionResult",
    "BoundedPriorityQueue",
    "BucketSnapshot",
    "QueueFullError",
    "QueueStats",
    "QueueTimeoutError",
    "RateLimitResult",
    "ServicePriority",
    "TokenBucketRateLimiter",
    "TrafficManager",
    "TrafficManagerClosedError",
    "UnknownServiceError",
]
