"""Integration boundary for Member 2's traffic package (`app.gateway.traffic`).

Imports the real TrafficManager and exception classes when `app.gateway.traffic`
is present. When Member 2 has not pushed `app.gateway.traffic` yet, only minimal
type/exception placeholders are defined here (no TrafficManager implementation).
"""
from __future__ import annotations

from enum import IntEnum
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

    class ServicePriority(IntEnum):
        CRITICAL = 0
        NORMAL = 1
        BACKGROUND = 2

        @classmethod
        def coerce(cls, value: Any) -> "ServicePriority":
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
            raise ValueError("invalid service priority: %r" % (value,))

    class QueueFullError(Exception):
        """Placeholder until Member 2 pushes app.gateway.traffic."""

        def __init__(self, message: str = "", *, scope: str = "global") -> None:
            self.scope = scope
            super().__init__(message)

    class QueueTimeoutError(Exception):
        """Placeholder until Member 2 pushes app.gateway.traffic."""

    class UnknownServiceError(Exception):
        """Placeholder until Member 2 pushes app.gateway.traffic."""

    class TrafficManagerClosedError(Exception):
        """Placeholder until Member 2 pushes app.gateway.traffic."""
