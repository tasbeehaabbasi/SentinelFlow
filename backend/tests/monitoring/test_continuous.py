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
