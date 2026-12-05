import uuid

from fastapi.testclient import TestClient

from app.gateway.config import GatewayConfig
from app.gateway.registry import ServiceRegistry
from app.gateway.traffic_port import ServicePriority
from app.main import create_app
from tests.gateway.fake_traffic import FakeTrafficManager


def test_app_health_and_lifespan_closes_traffic_manager():
    reg = ServiceRegistry.from_defaults()
    tm = FakeTrafficManager.from_config()
    for rec in reg.list():
        tm.register_service(
            rec.key, rec.configured_rps_limit, ServicePriority.coerce(rec.priority)
        )

    app = create_app(config=GatewayConfig.from_env({}), registry=reg, traffic_manager=tm)
    with TestClient(app) as client:
        resp = client.get("/api/v1/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "healthy"
        assert body["components"]["trafficManager"] == "healthy"
        assert body["serviceCount"] == 5
        assert body["dataPlaneRouteMounted"] is False
    assert tm.closed is True


def test_app_health_reports_degraded_when_traffic_package_absent():
    app = create_app(config=GatewayConfig.from_env({}), traffic_manager=None)
    with TestClient(app) as client:
        resp = client.get("/api/v1/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "degraded"
        assert body["components"]["trafficManager"] == "unavailable"


def test_unknown_paths_return_schema_5_5_404_and_builtins_untouched():
    tm = FakeTrafficManager.from_config()
    app = create_app(config=GatewayConfig.from_env({}), traffic_manager=tm)
    with TestClient(app) as client:
        for path in ("/unknown", "/gateway/identity/items"):
            resp = client.get(path)
            assert resp.status_code == 404
            assert "Retry-After" not in resp.headers
            body = resp.json()
            assert body["error"]["code"] == "ROUTE_NOT_FOUND"
            assert str(uuid.UUID(body["error"]["requestId"])) == body["error"]["requestId"]

        openapi = client.get("/openapi.json")
        assert openapi.status_code == 200
