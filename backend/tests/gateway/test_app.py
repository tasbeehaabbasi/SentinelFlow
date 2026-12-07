import uuid

from fastapi.testclient import TestClient

import app.main as main_module
from app.gateway.config import GatewayConfig
from app.gateway.registry import ServiceRegistry
from app.gateway.traffic import TrafficManager
from app.main import create_app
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
        assert body["dataPlaneRouteMounted"] is False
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
        assert body["dataPlaneRouteMounted"] is False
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
        for path in ("/unknown", "/gateway/identity/items"):
            resp = client.get(path)
            assert resp.status_code == 404
            assert "Retry-After" not in resp.headers
            body = resp.json()
            assert body["error"]["code"] == "ROUTE_NOT_FOUND"
            assert str(uuid.UUID(body["error"]["requestId"])) == body["error"]["requestId"]

        openapi = client.get("/openapi.json")
        assert openapi.status_code == 200
