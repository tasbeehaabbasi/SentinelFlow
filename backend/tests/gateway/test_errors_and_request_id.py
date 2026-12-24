import uuid

import httpx
import pytest

from app.gateway import errors
from app.gateway.errors import (
    GatewayError,
    error_envelope,
    map_exception_to_gateway_error,
)
from app.gateway.request_id import resolve_request_id
from app.gateway.traffic_port import (
    QueueFullError,
    QueueTimeoutError,
    TrafficManagerClosedError,
    UnknownServiceError,
)


@pytest.mark.parametrize(
    "code,status,outcome",
    [
        (errors.INVALID_REQUEST, 400, "rejected"),
        (errors.INVALID_ROUTE, 404, "rejected"),
        (errors.METHOD_NOT_ALLOWED, 405, "rejected"),
        (errors.SERVICE_UNAVAILABLE, 503, "rejected"),
        (errors.RATE_LIMITED, 429, "throttled"),
        (errors.QUEUE_FULL, 503, "rejected"),
        (errors.QUEUE_TIMEOUT, 429, "throttled"),
        (errors.UPSTREAM_CONNECTION_FAILED, 502, "failed"),
        (errors.UPSTREAM_TIMEOUT, 504, "failed"),
        (errors.INTERNAL_ERROR, 500, "failed"),
    ],
)
def test_catalogue(code, status, outcome):
    e = GatewayError(code)
    assert (e.status_code, e.outcome, e.code) == (status, outcome, code)
    attributed = GatewayError(code, service_key="identity")
    assert attributed.service_key == "identity"


def test_catalogue_contains_only_the_approved_gateway_error_codes():
    assert set(errors._CATALOGUE) == {
        "INVALID_REQUEST",
        "INVALID_ROUTE",
        "METHOD_NOT_ALLOWED",
        "RATE_LIMITED",
        "QUEUE_FULL",
        "QUEUE_TIMEOUT",
        "SERVICE_UNAVAILABLE",
        "UPSTREAM_CONNECTION_FAILED",
        "UPSTREAM_TIMEOUT",
        "INTERNAL_ERROR",
    }


def test_envelope_shape_matches_schema_5_5():
    rid = str(uuid.uuid4())
    body = GatewayError(errors.RATE_LIMITED).to_envelope(rid)
    assert body == {
        "error": {
            "code": "RATE_LIMITED",
            "message": "Rate limit exceeded.",
            "requestId": rid,
            "details": {},
        }
    }
    assert "request_id" not in body["error"]
    assert error_envelope("X", "m", rid, {"a": 1})["error"]["details"] == {"a": 1}


@pytest.mark.parametrize(
    "exc,expected_status,expected_code,expected_outcome",
    [
        (QueueFullError("secret internal queue info"), 503, errors.QUEUE_FULL, "rejected"),
        (QueueTimeoutError("waited 2.0s"), 429, errors.QUEUE_TIMEOUT, "throttled"),
        (TrafficManagerClosedError("closed"), 503, errors.SERVICE_UNAVAILABLE, "rejected"),
        (UnknownServiceError("identity"), 500, errors.INTERNAL_ERROR, "failed"),
        (httpx.ReadTimeout("http://localhost:8001/secret"), 504, errors.UPSTREAM_TIMEOUT, "failed"),
        (httpx.ConnectError("http://localhost:8001/secret"), 502, errors.UPSTREAM_CONNECTION_FAILED, "failed"),
        (RuntimeError("http://internal:8001 traceback secret"), 500, errors.INTERNAL_ERROR, "failed"),
    ],
)
def test_exception_to_http_mapping_hides_internals(
    exc, expected_status, expected_code, expected_outcome
):
    mapped = map_exception_to_gateway_error(exc)
    assert (mapped.status_code, mapped.code, mapped.outcome) == (
        expected_status,
        expected_code,
        expected_outcome,
    )
    assert "http://" not in mapped.message
    assert "secret" not in mapped.message
    assert mapped.details == {}


def test_request_id_propagated_and_normalised():
    u = uuid.uuid4()
    assert resolve_request_id(str(u).upper()) == str(u)


@pytest.mark.parametrize("bad", [None, "", "not-a-uuid", "123", " "])
def test_request_id_generated_when_invalid(bad):
    out = resolve_request_id(bad)
    assert str(uuid.UUID(out)) == out
