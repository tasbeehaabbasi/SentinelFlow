from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

import app.main as main
import app.read_only_gateway as readonly
import app.common.read_only_db as db
from app.monitoring.models import ExperimentRecord


ID = UUID("dcdfae02-af1e-5d75-ae61-2f00d6f07096")
NOW = datetime(2025, 1, 1, tzinfo=timezone.utc)


class FakePool:
    instances = []

    def __init__(self, config):
        self.open = AsyncMock()
        self.close = AsyncMock()
        self.instances.append(self)

    @asynccontextmanager
    async def acquire(self):
        yield SimpleNamespace(fetchval=AsyncMock(return_value=NOW))


@pytest.fixture
def isolated(monkeypatch):
    monkeypatch.setenv("SENTINELFLOW_GATEWAY_MODE", "read_only")
    monkeypatch.setenv("SENTINELFLOW_READONLY_DATABASE_URL", "postgresql://test.invalid/test")
    monkeypatch.delenv("SENTINELFLOW_ADAPTIVE_ENFORCEMENT_ENABLED", raising=False)
    monkeypatch.setattr(readonly, "ReadOnlyPool", FakePool)
    FakePool.instances.clear()
    exp = ExperimentRecord(id=ID, name="Test", scenario_key="normal", policy_mode="fixed",
                           status="completed", traffic_config={}, created_at=NOW)
    experiments = SimpleNamespace(
        list_experiments=AsyncMock(return_value=[exp]), get_by_id=AsyncMock(return_value=exp))
    metrics = SimpleNamespace(
        list_latest=AsyncMock(return_value=[]), list_by_service=AsyncMock(return_value=[]),
        list_by_experiment=AsyncMock(return_value=[]),
        summarize_by_experiment=AsyncMock(return_value={
            "total_samples": 0, "stale_samples": 0,
            "first_observed_at": None, "last_observed_at": None}))
    predictions = SimpleNamespace(list_latest=AsyncMock(return_value=[]),
                                  list_by_experiment=AsyncMock(return_value=[]))
    events = SimpleNamespace(list_latest=AsyncMock(return_value=[]),
                             list_by_experiment=AsyncMock(return_value=[]))
    services = SimpleNamespace(get_by_id=AsyncMock(return_value=SimpleNamespace(key="identity")))
    monkeypatch.setattr(readonly, "ExperimentRepository", lambda _: experiments)
    monkeypatch.setattr(readonly, "MetricSampleRepository", lambda _: metrics)
    monkeypatch.setattr(readonly, "ServiceRepository", lambda _: services)
    monkeypatch.setattr(readonly, "PredictionRepository", lambda _: predictions)
    import app.controller.repositories as controller_repos
    monkeypatch.setattr(controller_repos, "ControlEventRepository", lambda _: events)

    def forbidden(*args, **kwargs):
        pytest.fail("An operational component was constructed")

    for name in ("ExperimentLifecycle", "DegradationOrchestrator", "LoopbackServiceControlClient",
                 "BufferedMetricPersistenceSink", "PredictionCoordinator", "MonitoringCollector",
                 "SubprocessLocustRunner", "_init_traffic_manager"):
        monkeypatch.setattr(main, name, forbidden)
    import app.controller.controller as controller
    import app.controller.integration as integration
    monkeypatch.setattr(controller, "AdaptiveController", forbidden)
    monkeypatch.setattr(integration, "ControllerIntegration", forbidden)
    monkeypatch.setattr(integration, "GatewayPolicyEnforcer", forbidden)
    return experiments


def test_read_only_lifespan_and_routes(isolated):
    with TestClient(main.create_app()) as client:
        health = client.get("/api/v1/health").json()
        assert health["operatingMode"] == "READ_ONLY"
        assert health["components"]["databaseReadOnlyProtection"] == "verified"
        assert health["components"]["liveCollection"] == "disabled"
        assert health["telemetry"]["freshness"] == "stale"
        assert health["telemetry"]["live"] is False
        for path, key in [
            ("/api/v1/experiments", "experiments"),
            (f"/api/v1/experiments/{ID}", "scenarioKey"),
            (f"/api/v1/experiments/{ID}/results", "metricSummary"),
            ("/api/v1/metrics/latest", "samples"),
            (f"/api/v1/services/{ID}/metrics", "samples"),
            (f"/api/v1/experiments/{ID}/metrics", "samples"),
            ("/api/v1/predictions/latest", "predictions"),
            (f"/api/v1/experiments/{ID}/predictions", "predictions"),
            ("/api/v1/control-events", "events"),
            (f"/api/v1/experiments/{ID}/control-events", "events"),
        ]:
            response = client.get(path)
            assert response.status_code == 200, (path, response.text)
            assert key in response.json()
        for method, path in [
            ("POST", "/api/v1/experiments"),
            ("POST", f"/api/v1/experiments/{ID}/start"),
            ("POST", f"/api/v1/experiments/{ID}/stop"),
            ("POST", "/api/v1/policies/validate"),
            ("GET", "/api/v1/policies/active"),
            ("GET", "/gateway/identity/verify"),
            ("POST", "/gateway/identity/verify"),
            ("GET", "/api/v1/future"),
            ("DELETE", f"/api/v1/experiments/{ID}"),
            ("HEAD", "/api/v1/health"),
        ]:
            response = client.request(method, path)
            assert response.status_code == 403
            if method != "HEAD":
                assert response.json()["error"]["code"] == "READ_ONLY_MODE"
    FakePool.instances[0].open.assert_awaited_once()
    FakePool.instances[0].close.assert_awaited_once()


def test_mode_validation_and_no_writable_fallback(monkeypatch):
    assert readonly.gateway_mode({}) == "normal"
    with pytest.raises(ValueError):
        readonly.gateway_mode({"SENTINELFLOW_GATEWAY_MODE": "READ_ONLY"})
    monkeypatch.setenv("SENTINELFLOW_GATEWAY_MODE", "read_only")
    monkeypatch.delenv("SENTINELFLOW_READONLY_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://writable.invalid/test")
    monkeypatch.delenv("SENTINELFLOW_ADAPTIVE_ENFORCEMENT_ENABLED", raising=False)
    with pytest.raises(db.ReadOnlyDatabaseError):
        main.create_app()
    monkeypatch.setenv("SENTINELFLOW_READONLY_DATABASE_URL", "postgresql://test.invalid/test")
    monkeypatch.setenv("SENTINELFLOW_ADAPTIVE_ENFORCEMENT_ENABLED", " true ")
    with pytest.raises(db.ReadOnlyDatabaseError):
        main.create_app()
    monkeypatch.delenv("SENTINELFLOW_ADAPTIVE_ENFORCEMENT_ENABLED")
    with pytest.raises(ValueError):
        main.create_app(metric_writer=object())


class PrivilegeConnection:
    def __init__(self, protected=True, identity=True, elevated=False, writable=False, rls_ok=True,
                 rls_enabled=True, rls_active=True):
        self.values = iter([protected, identity, elevated, writable])
        self.rls_ok = rls_ok
        self.rls_enabled = rls_enabled
        self.rls_active = rls_active
        self.privilege_query = ""

    async def fetchval(self, query, *args):
        if "pg_proc" in query:
            self.privilege_query = query
        return next(self.values)

    async def fetchrow(self, *args):
        return {"readable": True, "rls": self.rls_enabled, "rls_active": self.rls_active,
                "select_policy": self.rls_ok}


@pytest.mark.asyncio
@pytest.mark.parametrize("options", [
    {"protected": False}, {"identity": False}, {"elevated": True}, {"writable": True},
    {"rls_ok": False}, {"rls_enabled": False}, {"rls_active": False},
])
async def test_privilege_verification_rejects_unsafe_roles(options):
    with pytest.raises(db.ReadOnlyDatabaseError):
        await db.verify_read_only_connection(PrivilegeConnection(**options))


@pytest.mark.asyncio
async def test_privilege_verification_accepts_protected_role():
    await db.verify_read_only_connection(PrivilegeConnection())


@pytest.mark.asyncio
async def test_privileged_function_exception_is_limited_to_named_event_trigger():
    conn = PrivilegeConnection()
    await db.verify_read_only_connection(conn)
    query = " ".join(conn.privilege_query.split())
    assert "WHERE p.prosecdef" in query
    assert "AND has_function_privilege(current_user, p.oid, 'EXECUTE')" in query
    assert "AND NOT ( n.nspname = 'public' AND p.proname = 'rls_auto_enable'" in query
    assert "p.prokind = 'f' AND p.pronargs = 0" in query
    assert "p.prorettype = 'pg_catalog.event_trigger'::pg_catalog.regtype" in query
    assert "EXISTS (SELECT 1 FROM pg_event_trigger e WHERE e.evtfoid = p.oid)" in query


@pytest.mark.asyncio
async def test_pool_rechecks_every_checkout_and_uses_readonly_transactions(monkeypatch):
    transactions = []
    checks = []

    class Connection:
        @asynccontextmanager
        async def transaction(self, *, readonly):
            transactions.append(readonly)
            yield

    class RawPool:
        @asynccontextmanager
        async def acquire(self):
            yield Connection()

        async def close(self):
            pass

    raw = RawPool()
    create = AsyncMock(return_value=raw)
    async def verify(conn):
        checks.append(conn)
    monkeypatch.setattr(db.asyncpg, "create_pool", create)
    monkeypatch.setattr(db, "verify_read_only_connection", verify)
    pool = db.ReadOnlyPool(db.ReadOnlyDatabaseConfig("postgresql://test.invalid/test"))
    await pool.open()
    async with pool.acquire():
        pass
    async with pool.acquire():
        pass
    assert transactions == [True, True, True]
    assert len(checks) == 3
    assert create.call_args.kwargs["server_settings"]["default_transaction_read_only"] == "on"
    await pool.close()
