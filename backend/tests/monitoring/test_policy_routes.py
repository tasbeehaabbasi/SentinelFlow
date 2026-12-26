from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4
from types import SimpleNamespace

import pytest

from fastapi.testclient import TestClient

from app.gateway.config import GatewayConfig
from app.gateway.policy import PolicyApplicationResult, PolicyProposal, PolicyVersionTracker, apply_policy_proposal
from app.gateway.registry import ServiceRegistry
from app.gateway.traffic import TrafficManager
from app.main import create_app
from app.monitoring.models import service_id_for_key


def _app(**kwargs: object) -> object:
    registry = kwargs.pop("registry", None) or ServiceRegistry.from_defaults()
    manager = kwargs.pop("traffic_manager", None) or TrafficManager.from_config(
        {record.key: record.configured_rps_limit for record in registry.list()},
    )
    cfg = kwargs.pop("config", None) or GatewayConfig.from_env({})
    app = create_app(
        config=cfg,
        registry=registry,
        traffic_manager=manager,
        **kwargs,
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


class _StubPolicyStateRepo:
    def __init__(self, rows: list[dict[str, object]], *, error: Exception | None = None) -> None:
        self._rows = rows
        self._error = error

    async def list_active(self) -> list[dict[str, object]]:
        if self._error is not None:
            raise self._error
        return list(self._rows)


def test_policies_active_prefers_live_gateway_limits_over_stale_persisted_row(
    monkeypatch,
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    exp_id = uuid4()
    stale_row = {
        "id": str(uuid4()),
        "serviceId": str(service_id_for_key("identity")),
        "serviceKey": "identity",
        "experimentId": str(exp_id),
        "policyType": "runtime",
        "version": 1,
        "rateLimitRps": 64.0,
        "queueCapacity": 200,
        "priority": "critical",
        "configuration": {},
        "createdAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "createdBy": "controller",
        "isActive": True,
        "gatewayAcknowledged": True,
    }
    registry = ServiceRegistry.from_defaults()
    manager = TrafficManager.from_config(
        {record.key: record.configured_rps_limit for record in registry.list()},
        max_queue_size=250,
    )
    cfg = GatewayConfig.from_env({"SENTINELFLOW_QUEUE_GLOBAL_CAPACITY": "250"})
    repo = _StubPolicyStateRepo([stale_row])
    app = _app(
        config=cfg,
        registry=registry,
        traffic_manager=manager,
        policy_state_repository=repo,
    )

    with TestClient(app) as client:
        # Simulate that an earlier experiment reduced identity to 64.0 (version=1),
        # then closed and reset Gateway limits back to baseline 80.0 while tracker stays at 1.
        app.state.policy_version_tracker.record_applied("identity", 1)
        resp = client.get("/api/v1/policies/active")
        assert resp.status_code == 200
        payload = resp.json()
        assert payload["count"] == 5
        by_key = {p["serviceKey"]: p for p in payload["policies"]}
        assert set(by_key.keys()) == {"identity", "core_api", "query", "worker", "heavy_compute"}
        assert by_key["identity"]["rateLimitRps"] == 80.0
        assert by_key["identity"]["queueCapacity"] == 250
        assert by_key["identity"]["version"] == 1
        assert by_key["identity"]["gatewayAcknowledged"] is True
        assert by_key["identity"]["isActive"] is True
        assert app.state.policy_version_tracker.last_version("identity") == 1


def test_policies_active_reuses_consistent_persisted_metadata_for_matching_service(
    monkeypatch,
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    exp_id = uuid4()
    row_id = str(uuid4())
    created_at = "2026-12-25T12:00:00Z"
    matching_identity = {
        "id": row_id,
        "serviceId": str(service_id_for_key("identity")),
        "serviceKey": "identity",
        "experimentId": str(exp_id),
        "policyType": "runtime",
        "version": 1,
        "rateLimitRps": 64.0,
        "queueCapacity": 200,
        "priority": "critical",
        "configuration": {"source": "controller"},
        "createdAt": created_at,
        "createdBy": "controller",
        "isActive": True,
        "gatewayAcknowledged": True,
    }
    stale_worker = {
        "id": str(uuid4()),
        "serviceId": str(service_id_for_key("worker")),
        "serviceKey": "worker",
        "experimentId": str(exp_id),
        "policyType": "runtime",
        "version": 1,
        "rateLimitRps": 24.0,
        "queueCapacity": 200,
        "priority": "background",
        "configuration": {},
        "createdAt": created_at,
        "createdBy": "controller",
        "isActive": True,
        "gatewayAcknowledged": True,
    }
    registry = ServiceRegistry.from_defaults()
    manager = TrafficManager.from_config(
        {record.key: record.configured_rps_limit for record in registry.list()},
    )
    repo = _StubPolicyStateRepo([matching_identity, stale_worker])
    app = _app(registry=registry, traffic_manager=manager, policy_state_repository=repo)

    with TestClient(app) as client:
        # Apply live Gateway reduction on identity so DB row (64.0, v=1) matches live state.
        app.state.traffic_manager.update_service_policy("identity", 64.0)
        app.state.policy_version_tracker.record_applied("identity", 1)

        resp = client.get("/api/v1/policies/active")
        assert resp.status_code == 200
        payload = resp.json()
        assert payload["count"] == 5
        by_key = {p["serviceKey"]: p for p in payload["policies"]}
        assert by_key["identity"]["id"] == row_id
        assert by_key["identity"]["experimentId"] == str(exp_id)
        assert by_key["identity"]["rateLimitRps"] == 64.0
        assert by_key["identity"]["policyType"] == "runtime"
        assert by_key["identity"]["createdAt"] == created_at
        assert by_key["worker"]["rateLimitRps"] == 30.0
        assert "id" not in by_key["worker"]


def test_policies_active_preserves_503_on_repository_error(monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    repo = _StubPolicyStateRepo([], error=RuntimeError("db down"))
    app = _app(policy_state_repository=repo)
    with TestClient(app) as client:
        resp = client.get("/api/v1/policies/active")
        assert resp.status_code == 503
        assert resp.json()["error"]["code"] == "PERSISTENCE_UNAVAILABLE"


def _identity_runtime_policy(
    *, rate: float = 64.0, queue_capacity: int = 200, priority: str = "critical",
) -> dict[str, object]:
    return {
        "id": str(uuid4()),
        "serviceId": str(service_id_for_key("identity")),
        "serviceKey": "identity",
        "experimentId": str(uuid4()),
        "policyType": "runtime",
        "version": 1,
        "rateLimitRps": rate,
        "queueCapacity": queue_capacity,
        "priority": priority,
        "configuration": {},
        "createdAt": "2026-12-25T12:00:00Z",
        "createdBy": "controller",
        "isActive": True,
        "gatewayAcknowledged": True,
    }


@pytest.mark.parametrize("component", ["registry", "traffic_manager", "policy_version_tracker"])
def test_policies_active_rejects_missing_live_gateway_component(monkeypatch, component) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    repo = _StubPolicyStateRepo([_identity_runtime_policy()])
    app = _app(policy_state_repository=repo)
    with TestClient(app) as client:
        with monkeypatch.context() as patch:
            patch.setattr(app.state, component, None)
            response = client.get("/api/v1/policies/active")
        assert response.status_code == 500
        assert response.json()["error"]["code"] == "INTERNAL_ERROR"
        assert "policies" not in response.json()


def test_policies_active_rejects_failed_live_gateway_snapshot(monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    app = _app(policy_state_repository=_StubPolicyStateRepo([_identity_runtime_policy()]))
    with TestClient(app) as client:
        manager = app.state.traffic_manager
        manager.update_service_policy("identity", 64.0)
        app.state.policy_version_tracker.record_applied("identity", 1)
        original_snapshot = manager.snapshot

        def broken_snapshot(service_key):
            # Fail after at least one service could already have been read.
            if service_key == "worker":
                raise RuntimeError("private diagnostic test message")
            return original_snapshot(service_key)

        with monkeypatch.context() as patch:
            patch.setattr(manager, "snapshot", broken_snapshot)
            response = client.get("/api/v1/policies/active")
        assert response.status_code == 500
        assert response.json()["error"]["code"] == "INTERNAL_ERROR"
        assert "policies" not in response.json()
        assert "private diagnostic test message" not in response.text


@pytest.mark.parametrize("bad_rate", [None, True, 0.0, -1.0, float("nan"), float("inf")])
def test_policies_active_rejects_invalid_live_rate(monkeypatch, bad_rate) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    app = _app()
    with TestClient(app) as client:
        manager = app.state.traffic_manager
        original_snapshot = manager.snapshot

        def bad_snapshot(service_key):
            if service_key == "identity":
                return SimpleNamespace(refill_rate=bad_rate)
            return original_snapshot(service_key)

        with monkeypatch.context() as patch:
            patch.setattr(manager, "snapshot", bad_snapshot)
            response = client.get("/api/v1/policies/active")
        assert response.status_code == 500
        assert response.json()["error"]["code"] == "INTERNAL_ERROR"
        assert "policies" not in response.json()


def test_policies_active_rejects_failed_live_queue_snapshot(monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    app = _app()
    with TestClient(app) as client:
        def broken_queue_stats():
            raise RuntimeError("private diagnostic test message")

        with monkeypatch.context() as patch:
            patch.setattr(app.state.traffic_manager, "queue_stats", broken_queue_stats)
            response = client.get("/api/v1/policies/active")
        assert response.status_code == 500
        assert response.json()["error"]["code"] == "INTERNAL_ERROR"
        assert "policies" not in response.json()


@pytest.mark.parametrize(
    "stale_queue_capacity,stale_priority", [(200, "critical"), (250, "normal")],
)
def test_policies_active_rejects_stale_metadata_despite_matching_rate_and_version(
    monkeypatch, stale_queue_capacity, stale_priority,
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    registry = ServiceRegistry.from_defaults()
    manager = TrafficManager.from_config(
        {record.key: record.configured_rps_limit for record in registry.list()},
        max_queue_size=250,
    )
    row = _identity_runtime_policy(
        queue_capacity=stale_queue_capacity, priority=stale_priority,
    )
    app = _app(
        registry=registry,
        traffic_manager=manager,
        policy_state_repository=_StubPolicyStateRepo([row]),
    )
    with TestClient(app) as client:
        manager.update_service_policy("identity", 64.0)
        app.state.policy_version_tracker.record_applied("identity", 1)
        response = client.get("/api/v1/policies/active")
        assert response.status_code == 200
        policies = response.json()["policies"]
        assert len(policies) == 5
        identity = next(p for p in policies if p["serviceKey"] == "identity")
        assert identity["rateLimitRps"] == 64.0
        assert identity["version"] == 1
        assert identity["queueCapacity"] == 250
        assert identity["priority"] == "critical"
        assert identity["gatewayAcknowledged"] is True
        assert "id" not in identity
        assert identity["experimentId"] is None
        assert all(p["queueCapacity"] == 250 for p in policies)


def test_policies_active_does_not_reuse_closed_runtime_metadata_at_baseline(monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    row = _identity_runtime_policy(rate=80.0)
    app = _app(policy_state_repository=_StubPolicyStateRepo([row]))
    with TestClient(app) as client:
        # A recovered runtime snapshot can match the reset baseline and tracker version.
        # Without an active matching experiment, its provenance is historical.
        app.state.policy_version_tracker.record_applied("identity", 1)
        response = client.get("/api/v1/policies/active")
        assert response.status_code == 200
        identity = next(
            p for p in response.json()["policies"] if p["serviceKey"] == "identity"
        )
        assert identity["rateLimitRps"] == 80.0
        assert identity["version"] == 1
        assert identity["policyType"] == "baseline"
        assert identity["gatewayAcknowledged"] is True
        assert "id" not in identity
        assert identity["experimentId"] is None


def test_policies_active_keeps_matching_recovered_metadata_in_active_experiment(monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    row = _identity_runtime_policy(rate=80.0)
    app = _app(policy_state_repository=_StubPolicyStateRepo([row]))
    with TestClient(app) as client:
        app.state.policy_version_tracker.record_applied("identity", 1)
        with monkeypatch.context() as patch:
            patch.setattr(
                app.state, "experiment_lifecycle",
                SimpleNamespace(active_experiment_id=row["experimentId"]),
            )
            response = client.get("/api/v1/policies/active")
        assert response.status_code == 200
        identity = next(
            p for p in response.json()["policies"] if p["serviceKey"] == "identity"
        )
        assert identity["rateLimitRps"] == 80.0
        assert identity["version"] == 1
        assert identity["policyType"] == "runtime"
        assert identity["id"] == row["id"]
        assert identity["experimentId"] == row["experimentId"]
