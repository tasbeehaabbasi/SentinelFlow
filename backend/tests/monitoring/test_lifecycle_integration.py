"""Integration tests for FastAPI lifespan monitoring and persistence wiring (M4)."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, List, Sequence
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.common.db import DatabaseConfig, DatabasePool
from app.gateway.config import GatewayConfig
from app.gateway.pipeline import execute_gateway_request
from app.gateway.registry import ServiceRegistry
from app.gateway.traffic.manager import TrafficManager
from app.main import create_app
from app.monitoring.models import (
    ExperimentRecord,
    MetricSampleRecord,
    service_id_for_key,
)
from app.monitoring.persistence import BufferedMetricPersistenceSink, UnavailablePersistenceSink
from app.services.factory import create_service_app
from app.services.profiles import DEFAULT_SERVICE_PROFILES


class _FakeMetricWriter:
    def __init__(self) -> None:
        self.written: List[MetricSampleRecord] = []

    async def insert_batch(self, records: Sequence[MetricSampleRecord]) -> int:
        batch = list(records)
        self.written.extend(batch)
        return len(batch)


async def _instant_sleep(_seconds: float) -> None:
    return None


def test_app_starts_without_database_url_and_reports_persistence_unavailable(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    app = create_app(config=GatewayConfig.from_env({}))

    with TestClient(app) as client:
        # Exactly one monitoring consumer attached to recorder.
        assert len(app.state.recorder._consumers) == 1
        assert app.state.db_pool is None
        assert isinstance(app.state.persistence_sink, UnavailablePersistenceSink)
        assert app.state.monitoring_collector.running is False

        health = client.get("/api/v1/health")
        assert health.status_code == 200
        body = health.json()
        assert body["status"] == "healthy"
        assert body["components"]["monitoring"] == "healthy"
        assert body["components"]["persistence"] == "unavailable"

        # Submitting active-experiment samples without DB never reports clean persistence.
        sample = MetricSampleRecord(
            experiment_id=uuid4(),
            service_id=service_id_for_key("identity"),
            source="gateway",
            observed_at=datetime.now(timezone.utc),
            rps=0.0,
            queue_depth=0,
            sample_count=0,
        )
        app.state.persistence_sink.submit([sample])
        st = app.state.persistence_sink.status()
        assert st.db_connected is False
        assert st.dropped_count == 1
        assert st.evidence_incomplete is True
        assert st.last_flush_at is None


def test_app_remains_operational_when_db_pool_create_fails(monkeypatch):
    async def failing_create(self) -> Any:
        raise OSError("connect failed postgresql://postgres:supersecret@db.example:5432/postgres")

    monkeypatch.setattr(DatabasePool, "create", failing_create)
    cfg = GatewayConfig.from_env({})
    db_cfg = DatabaseConfig(database_url="postgresql://postgres:supersecret@db.example:5432/postgres")

    def gateway_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "ok"})

    app = create_app(
        config=cfg,
        db_config=db_cfg,
        http_transport=httpx.MockTransport(gateway_handler),
    )

    with TestClient(app) as client:
        health = client.get("/api/v1/health").json()
        assert health["status"] == "healthy"
        assert health["components"]["monitoring"] == "healthy"
        assert health["components"]["persistence"] == "unavailable"

        sink_status = app.state.persistence_sink.status()
        assert sink_status.db_connected is False
        assert sink_status.last_error is not None
        assert "supersecret" not in sink_status.last_error

        # Gateway request path still works independently of DB outage.
        resp = client.post("/gateway/identity/verify", json={})
        assert resp.status_code == 200


def test_missing_experiment_id_cannot_start_collector_or_create_false_flush_evidence():
    writer = _FakeMetricWriter()
    sink = BufferedMetricPersistenceSink(writer, batch_size=1, flush_interval_seconds=0.05)

    async def scenario() -> None:
        await sink.start()
        try:
            none_exp_sample = MetricSampleRecord(
                experiment_id=None,
                service_id=service_id_for_key("identity"),
                source="gateway",
                observed_at=datetime.now(timezone.utc),
                rps=1.0,
                queue_depth=0,
                sample_count=10,
            )
            sink.submit([none_exp_sample])
            await asyncio.sleep(0.1)
            st = sink.status()
            assert writer.written == []
            assert st.db_connected is False
            assert st.last_flush_at is None
        finally:
            await sink.stop()

    asyncio.run(scenario())

    app = create_app(config=GatewayConfig.from_env({}), metric_writer=writer)
    with TestClient(app):
        with pytest.raises(ValueError, match="experiment_id"):
            asyncio.run(app.state.monitoring_collector.start(None))  # type: ignore[arg-type]


def test_lifespan_shutdown_runs_in_strict_reverse_order_even_on_error(monkeypatch):
    events: List[str] = []

    class FakePool:
        def __init__(self, cfg: DatabaseConfig) -> None:
            self.pool = object()
            self.is_initialized = True

        async def create(self) -> Any:
            events.append("db.create")
            return self.pool

        async def close(self) -> None:
            events.append("db.close")

    monkeypatch.setattr("app.main.DatabasePool", FakePool)

    app = create_app(
        config=GatewayConfig.from_env({}),
        db_config=DatabaseConfig(database_url="postgresql://postgres:pw@localhost:5432/postgres"),
    )

    with TestClient(app):
        collector = app.state.monitoring_collector
        sink = app.state.persistence_sink
        metrics_client = app.state.metrics_http_client
        tm = app.state.traffic_manager
        http_client = app.state.http_client

        orig_collector_stop = collector.stop
        orig_sink_stop = sink.stop
        orig_metrics_close = metrics_client.aclose
        orig_tm_close = tm.close
        orig_http_close = http_client.aclose

        async def wrapped_collector_stop() -> None:
            events.append("collector.stop")
            await orig_collector_stop()
            raise RuntimeError("simulated collector stop failure")

        async def wrapped_sink_stop() -> None:
            events.append("sink.stop")
            await orig_sink_stop()

        async def wrapped_metrics_close() -> None:
            events.append("metrics_client.aclose")
            await orig_metrics_close()

        async def wrapped_tm_close() -> None:
            events.append("traffic_manager.close")
            await orig_tm_close()

        async def wrapped_http_close() -> None:
            events.append("http_client.aclose")
            await orig_http_close()

        monkeypatch.setattr(collector, "stop", wrapped_collector_stop)
        monkeypatch.setattr(sink, "stop", wrapped_sink_stop)
        monkeypatch.setattr(metrics_client, "aclose", wrapped_metrics_close)
        monkeypatch.setattr(tm, "close", wrapped_tm_close)
        monkeypatch.setattr(http_client, "aclose", wrapped_http_close)

    assert events == [
        "db.create",
        "collector.stop",
        "sink.stop",
        "metrics_client.aclose",
        "db.close",
        "traffic_manager.close",
        "http_client.aclose",
    ]


def test_lifespan_gateway_monitoring_and_buffered_persistence_end_to_end():
    writer = _FakeMetricWriter()
    cfg = GatewayConfig.from_env({})
    registry = ServiceRegistry.from_config(cfg)
    registry.set_enabled("worker", False)

    service_apps = {
        key: create_service_app(DEFAULT_SERVICE_PROFILES[key], sleep_fn=_instant_sleep)
        for key in DEFAULT_SERVICE_PROFILES
    }
    service_transports = {
        key: httpx.ASGITransport(app=svc_app) for key, svc_app in service_apps.items()
    }
    port_to_key = {8001 + idx: key for idx, key in enumerate(DEFAULT_SERVICE_PROFILES)}

    async def route_to_service(request: httpx.Request) -> httpx.Response:
        key = port_to_key[request.url.port]
        return await service_transports[key].handle_async_request(request)

    app = create_app(
        config=cfg,
        registry=registry,
        http_transport=httpx.MockTransport(route_to_service),
        metrics_http_transport=httpx.MockTransport(route_to_service),
        metric_writer=writer,
    )

    exp_id = UUID("11111111-1111-4111-8111-111111111111")

    with TestClient(app) as client:
        health = client.get("/api/v1/health").json()
        assert health["components"]["monitoring"] == "healthy"
        assert health["components"]["persistence"] == "healthy"

        # Before starting an experiment, collector is idle and LifecycleRecord has experiment_id=None.
        assert app.state.monitoring_collector.running is False
        assert client.post("/gateway/identity/verify", json={}).status_code == 200
        assert app.state.recorder.list_records()[-1].experiment_id is None

        # Start collector on the TestClient event loop with a real experiment UUID,
        # send Gateway traffic, run one deterministic cycle, and let TestClient exit
        # stop the active collector and drain the persistence sink cleanly.
        async def start_and_sample() -> None:
            await app.state.monitoring_collector.start(exp_id)
            assert app.state.monitoring_collector.active_experiment_id == exp_id

        client.portal.call(start_and_sample)
        assert client.post("/gateway/identity/verify", json={}).status_code == 200
        assert app.state.recorder.list_records()[-1].experiment_id == str(exp_id)
        client.portal.call(app.state.monitoring_collector.run_cycle)

    # TestClient exit stopped the active collector and drained the sink into writer.
    assert app.state.monitoring_collector.running is False
    assert app.state.monitoring_collector.active_experiment_id is None
    assert len(writer.written) >= 8
    worker_id = service_id_for_key("worker")
    assert all(r.service_id != worker_id for r in writer.written)
    assert all(r.experiment_id == exp_id for r in writer.written)

    # Verify Option A pairing by (experiment_id, service_id, observed_at) for each cycle.
    svc_rows = [r for r in writer.written if r.source == "service"]
    gw_rows = [r for r in writer.written if r.source == "gateway"]
    assert len(svc_rows) == len(gw_rows)
    svc_keys = {(r.experiment_id, r.service_id, r.observed_at) for r in svc_rows}
    gw_keys = {(r.experiment_id, r.service_id, r.observed_at) for r in gw_rows}
    assert svc_keys == gw_keys
    assert all("service_observed_at" in r.metadata and "cycle_at" in r.metadata for r in svc_rows)
    assert all("cycle_at" in r.metadata for r in gw_rows)


@pytest.mark.asyncio
async def test_actual_queued_depth_flows_through_monitoring_persistence_and_api(
    monkeypatch: pytest.MonkeyPatch,
):
    """Carry a real app TrafficManager queue depth through the complete M3 to M4 path."""

    class FrozenClock:
        def __call__(self) -> float:
            return 0.0

    class InMemoryMetricStore:
        """Isolated persistence writer and repository used by this test only."""

        def __init__(self) -> None:
            self.records: List[MetricSampleRecord] = []
            self._lock = asyncio.Lock()

        async def insert_batch(self, records: Sequence[MetricSampleRecord]) -> int:
            batch = list(records)
            async with self._lock:
                self.records.extend(batch)
            return len(batch)

        async def list_by_experiment(
            self,
            experiment_id: UUID,
            from_: datetime | None = None,
            to: datetime | None = None,
            limit: int = 500,
            *,
            service_id: UUID | None = None,
            source: str | None = None,
        ) -> List[MetricSampleRecord]:
            async with self._lock:
                rows = [
                    row
                    for row in self.records
                    if row.experiment_id == experiment_id
                    and (service_id is None or row.service_id == service_id)
                    and (source is None or row.source == source)
                    and (from_ is None or row.observed_at >= from_)
                    and (to is None or row.observed_at <= to)
                ]
                return list(rows[:limit])

    class InMemoryExperimentRepository:
        def __init__(self, experiment: ExperimentRecord) -> None:
            self.experiment = experiment

        async def get_by_id(self, experiment_id: UUID) -> ExperimentRecord | None:
            return self.experiment if experiment_id == self.experiment.id else None

    test_clock = FrozenClock()
    original_factory = main_module.TrafficManager.from_config

    def create_manager_with_test_clock(
        cls: type[TrafficManager], **kwargs: Any
    ) -> TrafficManager:
        return original_factory(**kwargs, clock=test_clock)

    # The app still constructs the real TrafficManager through its normal factory;
    # this scoped wrapper supplies only the factory's existing clock argument.
    monkeypatch.setattr(
        main_module.TrafficManager,
        "from_config",
        classmethod(create_manager_with_test_clock),
    )

    exp_id = uuid4()
    experiment = ExperimentRecord(
        id=exp_id,
        name=f"M3-M4 queue integration {exp_id}",
        scenario_key="normal",
        policy_mode="fixed",
        status="queued",
        traffic_config={"users": 1, "spawnRate": 1, "durationSeconds": 10},
        created_at=datetime.now(timezone.utc),
    )
    store = InMemoryMetricStore()
    sink = BufferedMetricPersistenceSink(
        store,
        batch_size=1,
        flush_interval_seconds=60.0,
    )

    cfg = GatewayConfig.from_env(
        {
            "SENTINELFLOW_IDENTITY_RPS_LIMIT": "1",
            "SENTINELFLOW_QUEUE_MAX_WAIT_SECONDS": "60",
        }
    )
    registry = ServiceRegistry.from_config(cfg)
    registry.set_enabled("worker", False)

    service_apps = {
        key: create_service_app(DEFAULT_SERVICE_PROFILES[key], sleep_fn=_instant_sleep)
        for key in DEFAULT_SERVICE_PROFILES
    }
    service_transports = {
        key: httpx.ASGITransport(app=svc_app)
        for key, svc_app in service_apps.items()
    }
    port_to_key = {8001 + idx: key for idx, key in enumerate(DEFAULT_SERVICE_PROFILES)}

    async def route_to_service(request: httpx.Request) -> httpx.Response:
        key = port_to_key[request.url.port]
        return await service_transports[key].handle_async_request(request)

    app = create_app(
        config=cfg,
        registry=registry,
        http_transport=httpx.MockTransport(route_to_service),
        metrics_http_transport=httpx.MockTransport(route_to_service),
        persistence_sink=sink,
        experiment_repository=InMemoryExperimentRepository(experiment),
        metric_repository=store,
    )

    queued_task: asyncio.Task[Any] | None = None
    collector_started = False

    async def cleanup_test_state() -> None:
        nonlocal queued_task, collector_started
        if queued_task is not None:
            if not queued_task.done():
                queued_task.cancel()
            try:
                await queued_task
            except asyncio.CancelledError:
                pass
            except Exception:
                # Preserve the test failure while still releasing collector/sink.
                pass
            queued_task = None
        try:
            if collector_started:
                await app.state.monitoring_collector.stop()
                collector_started = False
        finally:
            await sink.stop()

    @asynccontextmanager
    async def app_lifespan_with_cleanup():
        async with app.router.lifespan_context(app):
            try:
                yield
            finally:
                # Runs before the application's own shutdown closes the manager
                # and clients, including when an assertion fails.
                await cleanup_test_state()

    try:
        # FastAPI/Starlette versions in the project expose this async lifespan
        # context; all app work, gateway requests, and API calls share this loop.
        async with app_lifespan_with_cleanup():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as api_client:
                manager = app.state.traffic_manager
                assert isinstance(manager, TrafficManager)
                # run_cycle(exp_id) is deterministic; do not start the periodic
                # background loop, which would add an unrelated extra sample.
                collector_started = True

                async def send_gateway_request(request_id: str) -> Any:
                    return await execute_gateway_request(
                        method="POST",
                        raw_path="/gateway/identity/verify",
                        query_string="",
                        headers={"content-type": "application/json"},
                        body=b"{}",
                        request_id=request_id,
                        config=app.state.config,
                        registry=app.state.registry,
                        traffic_manager=manager,
                        http_client=app.state.http_client,
                        recorder=app.state.recorder,
                        experiment_id=str(exp_id),
                    )

                # Consume identity's sole initial token. The frozen factory clock
                # prevents wall time from refilling it during the test.
                first_response = await send_gateway_request("queue-test-token-consumer")
                assert first_response.status_code == 200
                assert manager.snapshot("identity").tokens == pytest.approx(0.0)

                retained = asyncio.Event()

                def signal_retained(event: Any) -> None:
                    if (
                        event.experiment_id == str(exp_id)
                        and event.service_key == "identity"
                    ):
                        retained.set()

                app.state.recorder.add_queued_consumer(signal_retained)
                queued_task = asyncio.create_task(send_gateway_request("queue-test-waiter"))
                await asyncio.wait_for(retained.wait(), timeout=5.0)

                assert manager.queue_depth("identity") == 1
                reading = app.state.gateway_metrics_source.read(
                    "identity", datetime.now(timezone.utc)
                )
                assert reading.queue_depth == 1

                rows = await app.state.monitoring_collector.run_cycle(exp_id)
                identity_gateway_row = next(
                    row
                    for row in rows
                    if row.source == "gateway"
                    and row.service_id == service_id_for_key("identity")
                )
                assert identity_gateway_row.experiment_id == exp_id
                assert identity_gateway_row.queue_depth == 1

                # Cancel the held request, stop collection, and drain persistence
                # before repository/API reads. The context's finally repeats this
                # idempotent cleanup if an assertion fails above.
                await cleanup_test_state()
                sink_status = sink.status()
                assert sink_status.buffer_size == 0
                assert sink_status.evidence_incomplete is False

                persisted = await store.list_by_experiment(
                    exp_id,
                    service_id=service_id_for_key("identity"),
                    source="gateway",
                )
                assert len(persisted) == 1
                assert persisted[0].queue_depth == 1

                api_response = await api_client.get(f"/api/v1/experiments/{exp_id}/metrics")
                assert api_response.status_code == 200
                api_body = api_response.json()
                api_sample = next(
                    sample
                    for sample in api_body["samples"]
                    if sample["source"] == "gateway"
                    and sample["serviceId"] == str(service_id_for_key("identity"))
                )
                assert api_sample["queueDepth"] == 1
    finally:
        # Fallback for lifespan startup failures before the wrapped context yields.
        await cleanup_test_state()


def test_lifespan_startup_recovery_and_shutdown_cleans_up_active_runner_and_flushes_db():
    class _StubProc:
        def __init__(self, runner_id: str) -> None:
            self.runner_id = runner_id
            self.pid = 8888
            self.returncode: int | None = None
            self.terminated = False
            self._done = asyncio.Event()

        async def wait(self) -> int:
            await self._done.wait()
            return int(self.returncode or 0)

        async def terminate(self, timeout_seconds: float = 5.0) -> int:
            self.terminated = True
            self.returncode = 0
            self._done.set()
            return 0

    class _StubRunner:
        def __init__(self) -> None:
            self.procs: List[_StubProc] = []

        async def start(self, spec: Any) -> _StubProc:
            proc = _StubProc(f"locust-{8888 + len(self.procs)}")
            self.procs.append(proc)
            return proc

    class _StateRepo:
        def __init__(self, seeded: ExperimentRecord) -> None:
            self.records: dict[UUID, ExperimentRecord] = {seeded.id: seeded}

        async def create(self, payload: Any) -> ExperimentRecord:
            rec = ExperimentRecord(
                id=uuid4(),
                name=payload.name,
                scenario_key=payload.scenario_key,
                policy_mode=payload.policy_mode,
                status="queued",
                configuration=dict(payload.configuration),
                traffic_config=payload.traffic_config.model_dump(by_alias=True, exclude_none=True),
                created_at=datetime.now(timezone.utc),
            )
            self.records[rec.id] = rec
            return rec

        async def get_by_id(self, experiment_id: UUID) -> ExperimentRecord | None:
            return self.records.get(experiment_id)

        async def get_active(self) -> ExperimentRecord | None:
            for rec in self.records.values():
                if rec.status in {"starting", "running", "stopping"}:
                    return rec
            return None

        async def transition_status(
            self,
            experiment_id: UUID,
            target_status: str,
            *,
            runner_id: str | None = None,
            summary: dict[str, Any] | None = None,
            failure_reason: str | None = None,
            evidence_incomplete: bool | None = None,
            dropped_count: int = 0,
            rejected_count: int = 0,
            last_error: str | None = None,
        ) -> ExperimentRecord:
            cur = self.records[experiment_id]
            updated = cur.model_copy(
                update={
                    "status": target_status,
                    "runner_id": runner_id if runner_id is not None else cur.runner_id,
                    "started_at": datetime.now(timezone.utc) if target_status == "running" and cur.started_at is None else cur.started_at,
                    "ended_at": datetime.now(timezone.utc) if target_status in {"completed", "failed", "cancelled", "incomplete"} else cur.ended_at,
                    "failure_reason": failure_reason if failure_reason is not None else cur.failure_reason,
                }
            )
            self.records[experiment_id] = updated
            return updated

    orphan_id = uuid4()
    orphan = ExperimentRecord(
        id=orphan_id,
        name="Orphaned prior run",
        scenario_key="normal",
        policy_mode="fixed",
        status="running",
        traffic_config={"users": 5, "spawnRate": 1, "durationSeconds": 60},
        created_at=datetime.now(timezone.utc),
    )
    exp_repo = _StateRepo(orphan)
    writer = _FakeMetricWriter()
    runner = _StubRunner()

    service_apps = {
        key: create_service_app(DEFAULT_SERVICE_PROFILES[key], sleep_fn=_instant_sleep)
        for key in DEFAULT_SERVICE_PROFILES
    }
    service_transports = {
        key: httpx.ASGITransport(app=svc_app) for key, svc_app in service_apps.items()
    }
    port_to_key = {8001 + idx: key for idx, key in enumerate(DEFAULT_SERVICE_PROFILES)}

    async def route_to_service(request: httpx.Request) -> httpx.Response:
        key = port_to_key[request.url.port]
        return await service_transports[key].handle_async_request(request)

    app = create_app(
        config=GatewayConfig.from_env({}),
        http_transport=httpx.MockTransport(route_to_service),
        metrics_http_transport=httpx.MockTransport(route_to_service),
        metric_writer=writer,
        experiment_repository=exp_repo,
        locust_runner=runner,
    )

    with TestClient(app) as client:
        # Startup recovery finalized the orphaned active DB run.
        assert exp_repo.records[orphan_id].status == "failed"
        assert exp_repo.records[orphan_id].failure_reason == "application_restarted_before_experiment_finalized"

        created = client.post(
            "/api/v1/experiments",
            json={
                "name": "Shutdown cleanup test",
                "scenarioKey": "normal",
                "policyMode": "fixed",
                "trafficConfig": {"users": 5, "spawnRate": 1, "durationSeconds": 60},
            },
        ).json()
        run_id = UUID(created["id"])

        started = client.post(f"/api/v1/experiments/{run_id}/start")
        assert started.status_code == 200
        assert started.json()["status"] == "running"

        assert client.post("/gateway/identity/verify", json={}).status_code == 200
        assert app.state.recorder.list_records()[-1].experiment_id == str(run_id)
        client.portal.call(app.state.monitoring_collector.run_cycle)

    # Backend shutdown terminated child runner, stopped collector, marked run failed,
    # and drained buffered samples into writer.
    assert runner.procs[0].terminated is True
    assert app.state.monitoring_collector.running is False
    assert exp_repo.records[run_id].status == "failed"
    assert exp_repo.records[run_id].failure_reason == "application_shutdown_before_experiment_finalized"
    assert any(r.experiment_id == run_id for r in writer.written)
