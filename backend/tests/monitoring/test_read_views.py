"""Read-view contract tests using isolated repositories."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from app.monitoring.models import MetricSampleRecord, PersistedService, service_id_for_key
from app.monitoring.router import MonitoringApiError, create_monitoring_router


def test_service_and_overview_views():
    now = datetime.now(timezone.utc)
    sid = service_id_for_key("identity")
    service = PersistedService(id=sid, key="identity", name="Identity Service",
        base_url="http://127.0.0.1:8001", priority="critical", configured_rps_limit=80,
        created_at=now, updated_at=now)
    sample = MetricSampleRecord(service_id=sid, source="gateway", observed_at=now,
                                rps=12, is_stale=False)

    class Services:
        async def list_all(self): return [service]
        async def get_by_id(self, value): return service if value == sid else None

    class Metrics:
        async def list_latest(self, **kwargs): return [sample]

    class Experiments:
        async def get_active(self): return None

    class Events:
        async def list_latest(self, **kwargs): return []

    app = FastAPI()
    app.include_router(create_monitoring_router())
    app.state.service_repository = Services()
    app.state.metric_repository = Metrics()
    app.state.experiment_repository = Experiments()
    app.state.control_event_repository = Events()

    @app.exception_handler(MonitoringApiError)
    async def handle_error(request, exc):
        return JSONResponse(status_code=exc.status_code, content={"error": {"code": exc.code}})

    with TestClient(app) as client:
        rows = client.get("/api/v1/services").json()["services"]
        assert rows[0]["id"] == str(sid)
        assert rows[0]["activeRpsLimit"] is None
        assert rows[0]["healthStatus"] == "unknown"
        assert rows[0]["lastObservedAt"] is not None
        assert client.get(f"/api/v1/services/{sid}").json() == rows[0]
        assert client.get(f"/api/v1/services/{uuid4()}").status_code == 404
        assert client.get("/api/v1/services/invalid").status_code == 400
        overview = client.get("/api/v1/overview").json()
        assert overview["services"] == rows
        assert overview["activePolicies"] is None
        assert overview["currentExperiment"] is None
        assert overview["latestMetrics"][0]["rps"] == 12
        # The overview and service views must agree with the gateway's live snapshot.
        app.state.registry = SimpleNamespace(get=lambda key: service if key == service.key else None,
                                             list=lambda: [service])
        app.state.traffic_manager = SimpleNamespace(
            snapshot=lambda key: SimpleNamespace(refill_rate=64.0),
            queue_stats=lambda: SimpleNamespace(max_size=200),
        )
        app.state.policy_version_tracker = SimpleNamespace(last_version=lambda key: 1)
        live = client.get("/api/v1/overview").json()
        assert live["services"][0]["activeRpsLimit"] == 64
        assert live["activePolicies"][0]["rateLimitRps"] == 64
        assert live["activePolicies"][0]["gatewayAcknowledged"] is True
        sample.observed_at = now - timedelta(seconds=10)
        assert client.get(f"/api/v1/services/{sid}").json()["metricsStale"] is True


def test_read_views_require_persistence():
    app = FastAPI()
    app.include_router(create_monitoring_router())

    @app.exception_handler(MonitoringApiError)
    async def handle_error(request, exc):
        return JSONResponse(status_code=exc.status_code, content={"error": {"code": exc.code}})

    with TestClient(app) as client:
        assert client.get("/api/v1/services").status_code == 503
        assert client.get("/api/v1/overview").status_code == 503
