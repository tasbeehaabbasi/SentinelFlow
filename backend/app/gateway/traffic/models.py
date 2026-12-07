"""Public data structures and enums for SentinelFlow traffic management."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum


class ServicePriority(IntEnum):
    """Canonical service priorities mapped to heap rank (lower value = served first)."""

    CRITICAL = 0
    NORMAL = 1
    BACKGROUND = 2

    @classmethod
    def coerce(cls, value: "ServicePriority | str") -> "ServicePriority":
        """Convert canonical priority enum or string ('critical'|'normal'|'background').

        Never infers priority from a service name.
        """
        if isinstance(value, cls):
            return value
        if isinstance(value, str):
            mapping = {
                "critical": cls.CRITICAL,
                "normal": cls.NORMAL,
                "background": cls.BACKGROUND,
            }
            if value in mapping:
                return mapping[value]
        raise ValueError(f"Invalid service priority: {value!r}")


@dataclass(frozen=True)
class RateLimitResult:
    """Result of checking a service's Token Bucket for 1-token admission."""

    allowed: bool
    remaining: float
    retry_after: float


@dataclass(frozen=True)
class BucketSnapshot:
    """Point-in-time read-only snapshot of a service's Token Bucket state."""

    service_key: str
    capacity: float
    refill_rate: float
    tokens: float
    last_refill_at: float


@dataclass(frozen=True)
class AdmissionResult:
    """Result returned to Member 1 once a request is admitted to forwarding."""

    service_key: str
    was_queued: bool
    wait_seconds: float
    remaining_tokens: float


@dataclass(frozen=True)
class QueueStats:
    """Point-in-time queue waiting depth statistics."""

    global_depth: int
    max_size: int
    per_service_depth: dict[str, int]
    max_per_service: int
