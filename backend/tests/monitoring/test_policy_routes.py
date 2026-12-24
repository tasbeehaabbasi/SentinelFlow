from __future__ import annotations

from fastapi.testclient import TestClient

from app.gateway.config import GatewayConfig
from app.gateway.policy import PolicyVersionTracker
from app.gateway.registry import ServiceRegistry
from app.gateway.traffic import TrafficManager
from app.main import create_app


def _app() -> object:
    registry = ServiceRegistry.from_defaults()
    manager = TrafficManager.from_config(
        {record.key: record.configured_rps_limit for record in registry.list()},
    )
    app = create_app(
        config=GatewayConfig.from_env({}),
        registry=registry,
        traffic_manager=manager,
    )
    return app


def test_policies_active_reports_gateway_acknowledged_baselines(monkeypatch) -> None:
    monkeypatch.delenv("SENTINELFLOW_ADAPTIVE_ENFORCEMENT_ENABLED", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    app = _app()
    with TestClient(app) as client:
        response = client.get("/api/v1/policies/active")
        assert response.status_code == 200
        payload = response.json()
        assert payload["count"] == 5
        assert all(
            policy["gatewayAcknowledged"] is True
            for policy in payload["policies"]
        )
        assert {policy["serviceKey"] for policy in payload["policies"]} == {
            "identity",
            "core_api",
            "query",
            "worker",
            "heavy_compute",
        }


def test_policy_validate_accepts_valid_adaptive_proposal() -> None:
    app = _app()
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/policies/validate",
            json={
                "serviceKey": "identity",
                "proposedRateLimitRps": 64.0,
                "version": 1,
                "policyMode": "adaptive",
                "reason": "test",
            },
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["valid"] is True
        assert payload["proposedRateLimitRps"] == 64.0


def test_policy_validate_rejects_fixed_mode_change_and_unknown_service() -> None:
    app = _app()
    with TestClient(app) as client:
        fixed = client.post(
            "/api/v1/policies/validate",
            json={
                "serviceKey": "identity",
                "proposedRateLimitRps": 64.0,
                "version": 1,
                "policyMode": "fixed",
            },
        )
        assert fixed.status_code == 400
        assert fixed.json()["error"]["code"] == "INVALID_POLICY_PROPOSAL"

        unknown = client.post(
            "/api/v1/policies/validate",
            json={
                "serviceKey": "unknown",
                "proposedRateLimitRps": 64.0,
                "version": 1,
                "policyMode": "adaptive",
            },
        )
        assert unknown.status_code == 400
        assert unknown.json()["error"]["code"] == "INVALID_POLICY_PROPOSAL"
