"""Exceptions for SentinelFlow API Gateway traffic management."""

from __future__ import annotations


class QueueFullError(Exception):
    """Raised immediately when global or per-service queue waiting capacity is exhausted."""

    def __init__(self, message: str = "", *, scope: str = "global") -> None:
        if scope not in ("global", "service"):
            raise ValueError(f"Invalid queue-full scope: {scope!r}")
        self.scope: str = scope
        super().__init__(message or f"Priority queue is full ({scope} capacity reached).")


class QueueTimeoutError(Exception):
    """Raised when a queued request exceeds its permitted wait deadline."""


class UnknownServiceError(KeyError):
    """Raised when traffic operations target an unregistered service_key."""

    def __str__(self) -> str:
        if self.args:
            return f"Unknown service key: {self.args[0]!r}"
        return "Unknown service key"


class TrafficManagerClosedError(RuntimeError):
    """Raised when acquire is called after or interrupted by queue/manager shutdown."""
