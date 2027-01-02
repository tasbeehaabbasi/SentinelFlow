"""Isolated tests for the standalone worker. No network or database connections."""
import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.monitoring.collector import MonitoringCollector
from app.monitoring.continuous import ContinuousMetricSink, collect_continuously, run_worker, WRITER_URL_ENV
from app.monitoring.models import MetricSampleRecord, service_id_for_key
from app.monitoring.sources import ServiceFetchResult


class MemoryWriter:
    def __init__(self):
        self.rows = []

    async def insert_batch(self, rows):
        self.rows.extend(rows)
        return len(rows)


def sample(**changes):
    return MetricSampleRecord(
        source="service", service_id=service_id_for_key("identity"),
        observed_at=datetime.now(timezone.utc), cpu=12, rps=0, **changes,
    )


@pytest.mark.asyncio
async def test_continuous_sink_tags_unscoped_samples_and_preserves_observation():
    writer = MemoryWriter()
    sink = ContinuousMetricSink(writer)
    observed = "2026-01-01T00:00:00+00:00"
    sink.submit([sample(metadata={"service_observed_at": observed})])
    assert await sink.flush_once()
    assert writer.rows[0].experiment_id is None
    assert writer.rows[0].observed_at == datetime.fromisoformat(observed)
    assert writer.rows[0].metadata["collection_mode"] == "continuous"
    with pytest.raises(ValueError):
        sink.submit([sample(experiment_id=uuid4())])


@pytest.mark.asyncio
async def test_collector_reuses_service_validation_without_gateway_or_experiment():
    now = datetime.now(timezone.utc)
    target = SimpleNamespace(key="identity", enabled=True)

    class Source:
        async def fetch_all(self, targets):
            return [ServiceFetchResult(
                service_key="identity", ok=True, reason=None, duration_ms=1,
                payload={"serviceKey": "identity", "source": "service",
                         "observedAt": now.isoformat(), "windowStart": None,
                         "windowEnd": None, "cpu": 12, "rps": 0,
                         "latencyMs": None, "errorRate": None,
                         "queueDepth": None, "sampleCount": 0, "isStale": False},
            )]

    writer = MemoryWriter()
    sink = ContinuousMetricSink(writer)
    collector = MonitoringCollector(service_source=Source(), gateway_source=None, service_only=True,
                                   sink=sink, targets_provider=lambda: [target])
    rows = await collector.run_cycle()
    assert len(rows) == 1 and rows[0].experiment_id is None
    assert rows[0].latency_ms is None and rows[0].queue_depth is None
    assert await sink.flush_once()
    assert writer.rows[0].metadata["collection_mode"] == "continuous"


@pytest.mark.asyncio
async def test_unavailable_source_stays_null():
    class Source:
        async def fetch_all(self, targets):
            return []

    writer = MemoryWriter()
    sink = ContinuousMetricSink(writer)
    collector = MonitoringCollector(
        service_source=Source(), gateway_source=None, service_only=True, sink=sink,
        targets_provider=lambda: [SimpleNamespace(key="identity", enabled=True)],
    )
    await collector.run_cycle()
    await sink.flush_once()
    row = writer.rows[0]
    assert row.is_stale and row.rps is None and row.cpu is None
    assert "unavailable_reason" in row.metadata


@pytest.mark.asyncio
async def test_mismatched_service_identity_is_not_attributed_to_target():
    class Source:
        async def fetch_all(self, targets):
            return [ServiceFetchResult(
                service_key="identity", ok=True, payload={"serviceKey": "worker", "rps": 50},
            )]

    writer = MemoryWriter()
    sink = ContinuousMetricSink(writer)
    collector = MonitoringCollector(
        service_source=Source(), gateway_source=None, service_only=True, sink=sink,
        targets_provider=lambda: [SimpleNamespace(key="identity", enabled=True)],
    )
    await collector.run_cycle()
    await sink.flush_once()
    assert writer.rows[0].rps is None
    assert writer.rows[0].metadata["unavailable_reason"] == "service_identity_mismatch"


@pytest.mark.asyncio
async def test_worker_requires_dedicated_configuration(monkeypatch):
    monkeypatch.delenv(WRITER_URL_ENV, raising=False)
    with pytest.raises(RuntimeError, match="configuration is unavailable"):
        await run_worker(asyncio.Event())


@pytest.mark.asyncio
async def test_duplicate_worker_releases_session_without_collecting(monkeypatch):
    class FakeConnection:
        closed = False

        async def fetchval(self, *args):
            return False

        async def close(self):
            self.closed = True

    connection = FakeConnection()

    async def connect(*args, **kwargs):
        return connection

    monkeypatch.setenv(WRITER_URL_ENV, "test-only")
    monkeypatch.setattr("app.monitoring.continuous.asyncpg.connect", connect)
    with pytest.raises(RuntimeError, match="already running"):
        await run_worker(asyncio.Event())
    assert connection.closed


@pytest.mark.asyncio
async def test_collection_stops_and_rejects_lost_session():
    stop = asyncio.Event()

    class Collector:
        async def run_cycle(self):
            stop.set()

    await collect_continuously(Collector(), stop, SimpleNamespace(is_closed=lambda: False))
    stop.clear()
    with pytest.raises(RuntimeError, match="session closed"):
        await collect_continuously(Collector(), stop, SimpleNamespace(is_closed=lambda: True))


@pytest.mark.asyncio
async def test_collection_stops_on_persistence_failure():
    sink = SimpleNamespace(status=lambda: SimpleNamespace(
        last_error="write failed", rejected_count=0, dropped_count=0,
    ))
    with pytest.raises(RuntimeError, match="persistence reported a failure"):
        await collect_continuously(None, asyncio.Event(), SimpleNamespace(is_closed=lambda: False), sink=sink)


@pytest.mark.asyncio
async def test_repository_scope_isolates_continuous_and_experiment_samples():
    from app.monitoring.repositories import MetricSampleRepository

    captured = []

    class FakeConn:
        async def fetch(self, sql, *args):
            captured.append((sql, args))
            return []

    class FakePool:
        def acquire(self):
            from contextlib import asynccontextmanager

            @asynccontextmanager
            async def _ctx():
                yield FakeConn()

            return _ctx()

    repo = MetricSampleRepository(FakePool())
    svc_id = service_id_for_key("identity")
    await repo.list_by_service(svc_id, scope="continuous")
    await repo.list_by_service(svc_id, scope="experiment")
    await repo.list_latest(scope="continuous")
    await repo.list_latest(scope="experiment")

    assert "experiment_id IS NULL" in captured[0][0]
    assert "experiment_id IS NOT NULL" in captured[1][0]
    assert "experiment_id IS NULL" in captured[2][0]
    assert "experiment_id IS NOT NULL" in captured[3][0]

    with pytest.raises(ValueError, match="scope must be one of"):
        await repo.list_by_service(svc_id, scope="invalid")
    with pytest.raises(ValueError, match="scope must be one of"):
        await repo.list_latest(scope="invalid")


@pytest.mark.asyncio
async def test_list_by_column_queries_newest_desc_and_returns_ascending():
    from datetime import timedelta
    from app.monitoring.repositories import MetricSampleRepository

    t0 = datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)
    svc_id = service_id_for_key("identity")
    # Simulate DB rows returned in DESC order (newest first, capped at limit=2)
    db_rows_desc = [
        {
            "id": 3,
            "experiment_id": None,
            "service_id": svc_id,
            "source": "service",
            "observed_at": t0 + timedelta(seconds=20),
            "window_start": None,
            "window_end": None,
            "cpu": 15.0,
            "latency_ms": None,
            "rps": 0.0,
            "error_rate": None,
            "queue_depth": None,
            "sample_count": 0,
            "is_stale": False,
            "metadata": {"collection_mode": "continuous"},
        },
        {
            "id": 2,
            "experiment_id": None,
            "service_id": svc_id,
            "source": "service",
            "observed_at": t0 + timedelta(seconds=10),
            "window_start": None,
            "window_end": None,
            "cpu": 12.0,
            "latency_ms": None,
            "rps": 0.0,
            "error_rate": None,
            "queue_depth": None,
            "sample_count": 0,
            "is_stale": False,
            "metadata": {"collection_mode": "continuous"},
        },
    ]
    captured_sql = []

    class FakeConn:
        async def fetch(self, sql, *args):
            captured_sql.append((sql, args))
            return db_rows_desc

    class FakePool:
        def acquire(self):
            from contextlib import asynccontextmanager

            @asynccontextmanager
            async def _ctx():
                yield FakeConn()

            return _ctx()

    repo = MetricSampleRepository(FakePool())
    result = await repo.list_by_service(svc_id, limit=2, scope="continuous")

    assert "ORDER BY observed_at DESC, id DESC" in captured_sql[0][0]
    assert [r.observed_at for r in result] == [
        t0 + timedelta(seconds=10),
        t0 + timedelta(seconds=20),
    ]
