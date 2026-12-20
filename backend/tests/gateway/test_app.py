import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.gateway.config import GatewayConfig
from app.gateway.registry import ServiceRegistry
from app.gateway.traffic import TrafficManager
from app.main import create_app
from app.monitoring.persistence import UnavailablePersistenceSink
from tests.gateway.fake_traffic import FakeTrafficManager


def test_app_health_and_lifespan_closes_real_traffic_manager():
    app = create_app(config=GatewayConfig.from_env({}))
    with TestClient(app) as client:
        resp = client.get("/api/v1/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "healthy"
        assert body["components"]["trafficManager"] == "healthy"
        assert body["serviceCount"] == 5
        assert body["dataPlaneRouteMounted"] is True
        assert isinstance(app.state.traffic_manager, TrafficManager)
        assert app.state.traffic_manager.snapshot("identity").capacity == 80.0
        assert app.state.traffic_manager.snapshot("heavy_compute").capacity == 20.0
    assert app.state.traffic_manager._closed is True


def test_app_health_and_lifespan_closes_injected_traffic_manager():
    reg = ServiceRegistry.from_defaults()
    tm = FakeTrafficManager.from_config(
        {rec.key: rec.configured_rps_limit for rec in reg.list()}
    )

    app = create_app(config=GatewayConfig.from_env({}), registry=reg, traffic_manager=tm)
    with TestClient(app) as client:
        resp = client.get("/api/v1/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "healthy"
        assert body["components"]["trafficManager"] == "healthy"
        assert body["serviceCount"] == 5
        assert body["dataPlaneRouteMounted"] is True
    assert tm.closed is True


def test_app_health_reports_degraded_when_traffic_package_absent(monkeypatch):
    monkeypatch.setattr(main_module, "TRAFFIC_PACKAGE_AVAILABLE", False)
    app = create_app(config=GatewayConfig.from_env({}), traffic_manager=None)
    with TestClient(app) as client:
        resp = client.get("/api/v1/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "degraded"
        assert body["components"]["trafficManager"] == "unavailable"



def test_unknown_paths_return_schema_5_5_404_and_builtins_untouched():
    reg = ServiceRegistry.from_defaults()
    tm = FakeTrafficManager.from_config(
        {rec.key: rec.configured_rps_limit for rec in reg.list()}
    )
    app = create_app(config=GatewayConfig.from_env({}), registry=reg, traffic_manager=tm)

    with TestClient(app) as client:
        # Unknown application route must remain a 404.
        resp = client.get("/unknown")
        assert resp.status_code == 404
        assert "Retry-After" not in resp.headers
        body = resp.json()
        assert body["error"]["code"] == "INVALID_ROUTE"
        assert str(uuid.UUID(body["error"]["requestId"])) == body["error"]["requestId"]

        # Valid Gateway route reaches the downstream service.
        # With no service running, the expected result is 502.
        resp = client.get("/gateway/identity/items")
        assert resp.status_code == 502
        assert "Retry-After" not in resp.headers
        body = resp.json()
        assert body["error"]["code"] == "UPSTREAM_CONNECTION_FAILED"
        assert str(uuid.UUID(body["error"]["requestId"])) == body["error"]["requestId"]

        # The canonical data-plane namespace is mounted; other prefixes are not.
        assert client.get("/custom/identity/items").status_code == 404

        # Built-in FastAPI route remains accessible.
        openapi = client.get("/openapi.json")
        assert openapi.status_code == 200

def test_default_app_generates_request_id_for_gateway_errors():
    app = create_app(config=GatewayConfig.from_env({}))

    with TestClient(app) as client:
        resp = client.get("/gateway/unknown/verify")

        assert resp.status_code == 404
        assert resp.headers.get("X-Request-ID") is not None

        header_id = resp.headers["X-Request-ID"]
        body_id = resp.json()["error"]["requestId"]

        assert str(uuid.UUID(header_id)) == header_id
        assert header_id == body_id


@pytest.mark.parametrize(
    ("incoming_id", "expected_id"),
    [
        (None, None),
        ("ABCDEFAB-CDEF-4ABC-8DEF-ABCDEFABCDEF", "abcdefab-cdef-4abc-8def-abcdefabcdef"),
        ("not-a-uuid", None),
    ],
)
def test_gateway_request_id_is_canonical_propagated_and_independent_of_database(
    monkeypatch, incoming_id, expected_id
):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    downstream_ids = []

    def handler(request: httpx.Request) -> httpx.Response:
        downstream_ids.append(request.headers.get("x-request-id"))
        return httpx.Response(200, content=b"ok")

    app = create_app(
        config=GatewayConfig.from_env({}),
        http_transport=httpx.MockTransport(handler),
        persistence_sink=UnavailablePersistenceSink(),
    )
    headers = {"X-Request-ID": incoming_id} if incoming_id is not None else {}

    with TestClient(app) as client:
        response = client.get("/gateway/identity/verify", headers=headers)
        assert app.state.db_pool is None

    assert response.status_code == 200
    response_id = response.headers["X-Request-ID"]
    assert str(uuid.UUID(response_id)) == response_id
    if expected_id is not None:
        assert response_id == expected_id
    assert downstream_ids == [response_id]


def test_gateway_internal_error_envelope_is_correlated_and_sanitized():
    secret_detail = "do-not-expose-this-internal-failure"

    def handler(_request: httpx.Request) -> httpx.Response:
        raise RuntimeError(secret_detail)

    request_id = "22222222-2222-4222-8222-222222222222"
    app = create_app(
        config=GatewayConfig.from_env({}),
        http_transport=httpx.MockTransport(handler),
        persistence_sink=UnavailablePersistenceSink(),
    )

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get(
            "/gateway/identity/verify", headers={"X-Request-ID": request_id}
        )

    assert response.status_code == 500
    assert response.headers["X-Request-ID"] == request_id
    assert response.json() == {
        "error": {
            "code": "INTERNAL_ERROR",
            "message": "Internal gateway error.",
            "requestId": request_id,
            "details": {},
        }
    }
    assert secret_detail not in response.text


def test_default_app_rejects_connect_and_custom_methods_with_405_and_no_http_error():
    app = create_app(config=GatewayConfig.from_env({}))

    with TestClient(app) as client:
        for method in ("CONNECT", "CUSTOM"):
            resp = client.request(method, "/gateway/identity/verify")
            assert resp.status_code == 405
            header_id = resp.headers.get("X-Request-ID")
            assert header_id is not None
            assert str(uuid.UUID(header_id)) == header_id
            body = resp.json()
            assert body["error"]["code"] == "METHOD_NOT_ALLOWED"
            assert body["error"]["requestId"] == header_id

        # Starlette HTTP 405 on non-data-plane routes also maps to METHOD_NOT_ALLOWED (never HTTP_ERROR).
        health_post = client.post("/api/v1/health")
        assert health_post.status_code == 405
        assert health_post.json()["error"]["code"] == "METHOD_NOT_ALLOWED"
        assert health_post.json()["error"]["requestId"] == health_post.headers["X-Request-ID"]

        # Health and OpenAPI remain accessible.
        assert client.get("/api/v1/health").status_code == 200
        assert client.get("/openapi.json").status_code == 200

    records = app.state.recorder.list_records()
    assert len(records) == 2
    assert all(
        r.service_key == "identity"
        and r.admission_outcome == "rejected"
        and r.final_outcome == "rejected"
        and r.status_code == 405
        for r in records
    )
