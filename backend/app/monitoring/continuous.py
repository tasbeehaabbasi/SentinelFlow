"""Standalone service telemetry worker. Never started by either gateway mode.

Run only after the separate writer has been provisioned and configured.
The gateway's in-memory request and queue windows are not available here.
"""
from __future__ import annotations

import asyncio
import math
import os
import signal
import sys
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, Sequence

import asyncpg
import httpx

from app.gateway.registry import ServiceRegistry
from app.monitoring.collector import MonitoringCollector
from app.monitoring.models import MetricSampleRecord
from app.monitoring.persistence import BufferedMetricPersistenceSink
from app.monitoring.repositories import MetricSampleRepository
from app.monitoring.sources import ServiceMetricsSource

WRITER_URL_ENV = "SENTINELFLOW_TELEMETRY_DATABASE_URL"
# A fixed, database-scoped session lock for the standalone worker.
WORKER_LOCK_ID = 739105204861


class ContinuousMetricSink(BufferedMetricPersistenceSink):
    """Accept only standalone service samples, with explicit provenance."""

    def __init__(self, writer: MetricSampleRepository) -> None:
        super().__init__(writer, accept_unscoped=True)

    def submit(self, samples: Sequence[MetricSampleRecord]) -> None:
        if any(row.experiment_id is not None or row.source != "service" for row in samples):
            raise ValueError("Continuous telemetry accepts only unscoped service samples")
        tagged = []
        for row in samples:
            observed_at = row.observed_at
            if isinstance(row.metadata.get("service_observed_at"), str):
                observed_at = datetime.fromisoformat(row.metadata["service_observed_at"])
            tagged.append(row.model_copy(update={
                "observed_at": observed_at,
                "metadata": {**row.metadata, "collection_mode": "continuous"},
            }))
        super().submit(tagged)


class _SessionPool:
    """Keep writes on the same session that owns the worker lock."""

    def __init__(self, connection: Any) -> None:
        self.connection = connection

    @asynccontextmanager
    async def acquire(self):
        yield self.connection


async def collect_continuously(collector: MonitoringCollector, stop: asyncio.Event,
                               connection: Any, interval: float = 1.0,
                               sink: ContinuousMetricSink | None = None) -> None:
    """Collect without an experiment; stop if the owning session is lost."""
    if not math.isfinite(interval) or interval <= 0:
        raise ValueError("Collection interval must be finite and positive")
    while not stop.is_set():
        if connection.is_closed():
            raise RuntimeError("Telemetry writer session closed")
        if sink is not None:
            status = sink.status()
            if status.last_error or status.rejected_count or status.dropped_count:
                raise RuntimeError("Telemetry persistence reported a failure")
        started = asyncio.get_running_loop().time()
        await collector.run_cycle()
        delay = max(0.0, interval - (asyncio.get_running_loop().time() - started))
        try:
            await asyncio.wait_for(stop.wait(), timeout=delay)
        except TimeoutError:
            pass


async def run_worker(stop: asyncio.Event) -> None:
    """Open the explicitly configured writer and own its lifetime."""
    url = os.environ.get(WRITER_URL_ENV, "").strip()
    if not url:
        raise RuntimeError("Telemetry writer configuration is unavailable")
    connection = await asyncpg.connect(url, timeout=10)
    try:
        if not await connection.fetchval("SELECT pg_try_advisory_lock($1)", WORKER_LOCK_ID):
            raise RuntimeError("A continuous telemetry worker is already running")
        registry = ServiceRegistry.from_defaults(os.environ)
        sink = ContinuousMetricSink(MetricSampleRepository(_SessionPool(connection)))
        async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
            collector = MonitoringCollector(
                service_source=ServiceMetricsSource(client),
                gateway_source=None,
                service_only=True,
                sink=sink,
                targets_provider=registry.list,
            )
            await sink.start()
            try:
                await collect_continuously(collector, stop, connection, sink=sink)
            finally:
                await sink.stop()
    finally:
        await connection.close()


async def serve() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    previous = {}
    try:
        for sig in (signal.SIGINT, signal.SIGTERM):
            previous[sig] = signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))
        await run_worker(stop)
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def main() -> int:
    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        return 0
    except Exception:
        # Driver exceptions can contain connection details. Never print them.
        print("Continuous telemetry worker stopped or could not initialize.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
