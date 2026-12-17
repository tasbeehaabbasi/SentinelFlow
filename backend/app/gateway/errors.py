"""Gateway HTTP error contract and exception-to-HTTP mapping (Member 1).

Error envelope shape is defined by BACKEND_SCHEMA.md section 5.5, and error
codes follow the approved GATEWAY_ROUTE_CONTRACT.md section 8.2 catalogue.
No stack traces, internal URLs, or raw exception text are ever exposed to
clients, and no Retry-After header is added.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

import httpx

from .traffic_port import (
    QueueFullError,
    QueueTimeoutError,
    TrafficManagerClosedError,
    UnknownServiceError,
)

# Approved Gateway error codes (GATEWAY_ROUTE_CONTRACT.md section 8.2)
INVALID_REQUEST = "INVALID_REQUEST"
INVALID_ROUTE = "INVALID_ROUTE"
SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"
RATE_LIMITED = "RATE_LIMITED"
QUEUE_FULL = "QUEUE_FULL"
QUEUE_TIMEOUT = "QUEUE_TIMEOUT"
UPSTREAM_CONNECTION_FAILED = "UPSTREAM_CONNECTION_FAILED"
UPSTREAM_TIMEOUT = "UPSTREAM_TIMEOUT"
METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"
INTERNAL_ERROR = "INTERNAL_ERROR"

# Request outcomes (BACKEND_SCHEMA.md section 2.1).
OUTCOME_QUEUED = "queued"
OUTCOME_FORWARDED = "forwarded"
OUTCOME_THROTTLED = "throttled"
OUTCOME_REJECTED = "rejected"
OUTCOME_FAILED = "failed"

# code -> (HTTP status, outcome, fixed safe message)
_CATALOGUE = {
    INVALID_REQUEST: (400, OUTCOME_REJECTED, "Invalid request."),
    INVALID_ROUTE: (404, OUTCOME_REJECTED, "Route not found."),
    SERVICE_UNAVAILABLE: (503, OUTCOME_REJECTED, "Service is disabled or unavailable."),
    RATE_LIMITED: (429, OUTCOME_THROTTLED, "Rate limit exceeded."),
    QUEUE_FULL: (503, OUTCOME_REJECTED, "Request queue is full."),
    QUEUE_TIMEOUT: (429, OUTCOME_THROTTLED, "Request queue wait timed out."),
    UPSTREAM_CONNECTION_FAILED: (502, OUTCOME_FAILED, "Upstream service connection failed."),
    UPSTREAM_TIMEOUT: (504, OUTCOME_FAILED, "Upstream service timed out."),
    METHOD_NOT_ALLOWED: (405, OUTCOME_REJECTED, "HTTP method is not allowed."),
    INTERNAL_ERROR: (500, OUTCOME_FAILED, "Internal gateway error."),
}


class GatewayError(Exception):
    """A gateway-originated HTTP error. Carries status, code, and outcome."""

    def __init__(
        self,
        code: str,
        details: Optional[Dict[str, Any]] = None,
        *,
        service_key: Optional[str] = None,
    ) -> None:
        status, outcome, message = _CATALOGUE[code]  # KeyError = programming error
        super().__init__(message)
        self.code = code
        self.status_code = status
        self.outcome = outcome
        self.message = message
        self.details = dict(details) if details else {}
        self.service_key = service_key

    def to_envelope(self, request_id: str) -> Dict[str, Any]:
        return error_envelope(self.code, self.message, request_id, self.details)


def error_envelope(
    code: str,
    message: str,
    request_id: str,
    details: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build the BACKEND_SCHEMA.md section 5.5 error body (camelCase `requestId`)."""
    return {
        "error": {
            "code": code,
            "message": message,
            "requestId": request_id,
            "details": dict(details) if details else {},
        }
    }


def map_exception_to_gateway_error(exc: Exception) -> GatewayError:
    """Map traffic-manager, httpx transport, or unexpected exceptions to GatewayError.

    Never exposes raw exception text, stack traces, or internal URLs.
    """
    if isinstance(exc, GatewayError):
        return exc
    if isinstance(exc, QueueFullError):
        return GatewayError(QUEUE_FULL)
    if isinstance(exc, QueueTimeoutError):
        return GatewayError(QUEUE_TIMEOUT)
    if isinstance(exc, TrafficManagerClosedError):
        return GatewayError(SERVICE_UNAVAILABLE)
    if isinstance(exc, UnknownServiceError):
        return GatewayError(INTERNAL_ERROR)
    if isinstance(exc, httpx.TimeoutException):
        return GatewayError(UPSTREAM_TIMEOUT)
    if isinstance(exc, httpx.HTTPError):
        return GatewayError(UPSTREAM_CONNECTION_FAILED)
    return GatewayError(INTERNAL_ERROR)
