"""Integration boundary for Member 2's traffic package (`app.gateway.traffic`).

Imports the real TrafficManager and exception classes when `app.gateway.traffic`
is present. When Member 2 has not pushed `app.gateway.traffic` yet, only minimal
type/exception placeholders are defined here (no TrafficManager implementation).
"""
from __future__ import annotations

from enum import Enum
from typing import Any

try:
    from app.gateway.traffic import (  # type: ignore[import-not-found]
        QueueFullError,
        QueueTimeoutError,
        ServicePriority,
        TrafficManager,
        TrafficManagerClosedError,
        UnknownServiceError,
    )

    TRAFFIC_PACKAGE_AVAILABLE = True
except ImportError:
    TRAFFIC_PACKAGE_AVAILABLE = False
    TrafficManager = None  # type: ignore[assignment,misc]

    class ServicePriority(str, Enum):
        CRITICAL = "critical"
        NORMAL = "normal"
        BACKGROUND = "background"

        @classmethod
        def coerce(cls, value: Any) -> "ServicePriority":
            if isinstance(value, cls):
                return value
            if isinstance(value, str):
                return cls(value.strip().lower())
            raise ValueError("invalid service priority: %r" % (value,))

    class QueueFullError(Exception):
        """Placeholder until Member 2 pushes app.gateway.traffic."""

    class QueueTimeoutError(Exception):
        """Placeholder until Member 2 pushes app.gateway.traffic."""

    class UnknownServiceError(Exception):
        """Placeholder until Member 2 pushes app.gateway.traffic."""

    class TrafficManagerClosedError(Exception):
        """Placeholder until Member 2 pushes app.gateway.traffic."""
