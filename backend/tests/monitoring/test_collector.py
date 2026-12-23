"""Unit tests for MonitoringCollector (Member 1)."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence
from uuid import uuid4

import pytest

from app.monitoring.collector import CollectorStats, MonitoringCollector
from app.monitoring.persistence import BufferedMetricPersistenceSink
from app.monitoring.models import (
    CANONICAL_SERVICE_KEYS,
    MetricPersistenceSink,
    MetricSampleRecord,
    PersistenceStatus,
    service_id_for_key,
)
from app.monitoring.rolling_window import GatewayWindowSnapshot
from app.monitoring.sources import (
    GatewayMetricsSource,
    GatewayReading,
    ServiceFetchResult,
    ServiceTarget,
)


def _utc(offset_seconds: float = 0.0) -> datetime:
    return datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc) + timedelta(
        seconds=offset_seconds
    )


def _iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class FakeTarget:
    key: str
    base_url: str
    metrics_endpoint: str = "/metrics"
    enabled: bool = True


def _make_targets(
    *, disabled_keys: Iterable[str] = ()
) -> List[FakeTarget]:
    disabled = set(disabled_keys)
    return [
        FakeTarget(
            key=key,
            base_url=f"http://127.0.0.1:{8001 + idx}",
            metrics_endpoint="/metrics",
            enabled=key not in disabled,
        )
        for idx, key in enumerate(CANONICAL_SERVICE_KEYS)
    ]


def _make_service_payload(
    service_key: str,
    *,
    observed_at: datetime,
    cpu: Optional[float] = 25.0,
    latency_ms: Optional[float] = 14.2,
    rps: Optional[float] = 30.0,
    error_rate: Optional[float] = 0.02,
    sample_count: Optional[int] = 300,
) -> Dict[str, Any]:
    return {
        "serviceKey": service_key,
        "source": "service",
        "observedAt": _iso_z(observed_at),
        "windowStart": _iso_z(observed_at - timedelta(seconds=10)),
        "windowEnd": _iso_z(observed_at),
        "cpu": cpu,
        "latencyMs": latency_ms,
        "rps": rps,
        "errorRate": error_rate,
        "queueDepth": None,
        "sampleCount": sample_count,
        "isStale": False,
    }


def _make_gateway_snapshot(
    now: datetime,
    *,
    sample_count: int = 120,
    latency_ms: Optional[float] = 18.5,
    rps: float = 12.0,
    error_rate: Optional[float] = 0.01,
) -> GatewayWindowSnapshot:
    return GatewayWindowSnapshot(
        window_start=now - timedelta(seconds=10),
        window_end=now,
        sample_count=sample_count,
        latency_ms=latency_ms,
        rps=rps,
        error_rate=error_rate,
    )


class FakeServiceSource:
    def __init__(
        self,
        handler: Optional[
            Callable[[ServiceTarget], ServiceFetchResult]
        ] = None,
        *,
        observed_at: Optional[datetime] = None,
        wait_forever: bool = False,
        started_event: Optional[asyncio.Event] = None,
        raise_error: Optional[Exception] = None,
    ) -> None:
        self._handler = handler
        self._observed_at = observed_at or _utc(0.0)
        self._wait_forever = wait_forever
        self._started_event = started_event
        self._raise_error = raise_error
        self.fetched_target_batches: List[List[str]] = []

    async def fetch_all(
        self, targets: Iterable[ServiceTarget]
    ) -> List[ServiceFetchResult]:
        target_list = list(targets)
        self.fetched_target_batches.append([t.key for t in target_list])

        if self._wait_forever:
            if self._started_event is not None:
                self._started_event.set()
            await asyncio.Future()

        if self._raise_error is not None:
            raise self._raise_error

        results: List[ServiceFetchResult] = []
        for target in target_list:
            if self._handler is not None:
                results.append(self._handler(target))
            else:
                results.append(
                    ServiceFetchResult(
                        service_key=target.key,
                        ok=True,
                        payload=_make_service_payload(
                            target.key, observed_at=self._observed_at
                        ),
                        reason=None,
                        duration_ms=2.5,
                    )
                )
        return results


class FakeRollingWindow:
    def __init__(
        self,
        snapshot_factory: Optional[
            Callable[[str, datetime], Optional[GatewayWindowSnapshot]]
        ] = None,
    ) -> None:
        self._snapshot_factory = snapshot_factory
        self.calls: List[tuple[str, Optional[datetime]]] = []

    def snapshot(
        self,
        service_key: str,
        now: Optional[datetime] = None,
        *,
        experiment_id=None,
    ) -> Optional[GatewayWindowSnapshot]:
        self.calls.append((service_key, now))
        effective_now = now or _utc(0.0)
        if self._snapshot_factory is not None:
            return self._snapshot_factory(service_key, effective_now)
        return _make_gateway_snapshot(effective_now)

    def begin_experiment(self, _experiment_id, _started_at):
        return None

    def end_experiment(self, _experiment_id):
        return None


class FakeSink:
    def __init__(
        self,
        *,
        error_on_calls: Optional[Sequence[int]] = None,
        error_factory: Optional[Callable[[], Exception]] = None,
        notify_after_submits: Optional[int] = None,
        done_event: Optional[asyncio.Event] = None,
    ) -> None:
        self.batches: List[List[MetricSampleRecord]] = []
        self.total_submit_calls = 0
        self.start_calls = 0
        self.stop_calls = 0
        self._error_on_calls = set(error_on_calls or ())
        self._error_factory = error_factory or (
            lambda: RuntimeError("sink failed")
        )
        self._notify_after_submits = notify_after_submits
        self._done_event = done_event

    async def start(self) -> None:
        self.start_calls += 1

    async def stop(self) -> None:
        self.stop_calls += 1

    def submit(self, samples: Sequence[MetricSampleRecord]) -> None:
        self.total_submit_calls += 1
        call_num = self.total_submit_calls
        if call_num in self._error_on_calls:
            if (
                self._done_event is not None
                and self._notify_after_submits is not None
                and call_num >= self._notify_after_submits
            ):
                self._done_event.set()
            raise self._error_factory()

        self.batches.append(list(samples))
        if (
            self._done_event is not None
            and self._notify_after_submits is not None
            and call_num >= self._notify_after_submits
        ):
            self._done_event.set()

    def status(self) -> PersistenceStatus:
        return PersistenceStatus(
            db_connected=True,
            buffer_size=0,
            buffer_capacity=100,
            dropped_count=0,
            rejected_count=0,
            evidence_incomplete=False,
            last_error=None,
            last_flush_at=None,
        )


def _make_collector(
    *,
    service_source: Optional[Any] = None,
    gateway_source: Optional[Any] = None,
    sink: Optional[Any] = None,
    targets_provider: Optional[Callable[[], Iterable[ServiceTarget]]] = None,
    interval_seconds: float = 1.0,
    clock: Optional[Callable[[], datetime]] = None,
    cycle_observer: Optional[Any] = None,
) -> MonitoringCollector:
    return MonitoringCollector(
        service_source=service_source or FakeServiceSource(),
        gateway_source=gateway_source
        or GatewayMetricsSource(FakeRollingWindow(), lambda _k: 0),
        sink=sink or FakeSink(),
        targets_provider=targets_provider or _make_targets,
        interval_seconds=interval_seconds,
        clock=clock or (lambda: _utc(1.0)),
        cycle_observer=cycle_observer,
    )


def test_fake_sink_satisfies_protocol():
    assert isinstance(FakeSink(), MetricPersistenceSink)


def test_collector_dispatches_shared_experiment_cycle_to_observer():
    experiment_id = uuid4()
    observed = asyncio.Event()
    dispatched: list[dict[str, Any]] = []

    class Observer:
        def start_experiment(self, exp_id, started_at):
            dispatched.append({"start": exp_id, "started_at": started_at})

        def submit_cycle(self, **kwargs):
            dispatched.append(kwargs)
            observed.set()

        def stop_experiment(self, exp_id):
            dispatched.append({"stop": exp_id})

    async def scenario() -> None:
        collector = _make_collector(
            cycle_observer=Observer(),
            clock=lambda: _utc(20),
        )
        await collector.start(experiment_id)
        await asyncio.wait_for(observed.wait(), timeout=1.0)
        await collector.stop()
        cycle = dispatched[1]
        assert cycle["experiment_id"] == experiment_id
        assert cycle["cycle_at"] == _utc(20)
        assert len(cycle["records"]) == 10
        assert all(record.experiment_id == experiment_id for record in cycle["records"])
        assert dispatched[-1] == {"stop": experiment_id}

    asyncio.run(scenario())


def test_constructor_rejects_invalid_arguments():
    valid_service = FakeServiceSource()
    valid_gateway = GatewayMetricsSource(FakeRollingWindow(), lambda _k: 0)
    valid_sink = FakeSink()

    with pytest.raises(ValueError):
        MonitoringCollector(
            service_source=None,  # type: ignore[arg-type]
            gateway_source=valid_gateway,
            sink=valid_sink,
            targets_provider=_make_targets,
        )
    with pytest.raises(ValueError):
        MonitoringCollector(
            service_source=valid_service,
            gateway_source=None,  # type: ignore[arg-type]
            sink=valid_sink,
            targets_provider=_make_targets,
        )
    with pytest.raises(ValueError):
        MonitoringCollector(
            service_source=valid_service,
            gateway_source=valid_gateway,
            sink=None,  # type: ignore[arg-type]
            targets_provider=_make_targets,
        )
    with pytest.raises(ValueError):
        MonitoringCollector(
            service_source=valid_service,
            gateway_source=valid_gateway,
            sink=valid_sink,
            targets_provider=None,  # type: ignore[arg-type]
        )
    for bad_interval in (0, 0.0, -1.0, True, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            MonitoringCollector(
                service_source=valid_service,
                gateway_source=valid_gateway,
                sink=valid_sink,
                targets_provider=_make_targets,
                interval_seconds=bad_interval,  # type: ignore[arg-type]
            )
    with pytest.raises(ValueError):
        MonitoringCollector(
            service_source=valid_service,
            gateway_source=valid_gateway,
            sink=valid_sink,
            targets_provider=_make_targets,
            clock="not-callable",  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError):
        MonitoringCollector(
            service_source=valid_service,
            gateway_source=valid_gateway,
            sink=valid_sink,
            targets_provider=_make_targets,
            service_id_resolver=None,  # type: ignore[arg-type]
        )


@pytest.mark.asyncio
async def test_single_cycle_five_services_produces_ten_rows_in_one_submit():
    exp_id = uuid4()
    cycle_now = _utc(10.0)
    service_obs = _utc(9.5)

    service_source = FakeServiceSource(observed_at=service_obs)
    gateway_source = GatewayMetricsSource(
        FakeRollingWindow(),
        lambda key: 3 if key == "identity" else 0,
    )
    sink = FakeSink()
    collector = _make_collector(
        service_source=service_source,
        gateway_source=gateway_source,
        sink=sink,
        clock=lambda: cycle_now,
    )

    rows = await collector.run_cycle(exp_id)

    assert len(rows) == 10
    assert sink.total_submit_calls == 1
    assert len(sink.batches) == 1
    assert sink.batches[0] == rows

    service_rows = [r for r in rows if r.source == "service"]
    gateway_rows = [r for r in rows if r.source == "gateway"]
    assert len(service_rows) == 5
    assert len(gateway_rows) == 5

    expected_cycle_at = cycle_now.isoformat()
    expected_ids = {service_id_for_key(k) for k in CANONICAL_SERVICE_KEYS}
    assert {r.service_id for r in service_rows} == expected_ids
    assert {r.service_id for r in gateway_rows} == expected_ids

    for row in rows:
        assert row.experiment_id == exp_id
        assert row.metadata["cycle_at"] == expected_cycle_at

    for row in service_rows:
        assert row.queue_depth is None
        assert row.cpu == 25.0
        assert row.observed_at == cycle_now
        assert row.observed_at.tzinfo == timezone.utc
        assert row.metadata["service_observed_at"] == service_obs.isoformat()

    for row in gateway_rows:
        assert row.cpu is None
        assert row.service_id is not None
        assert row.observed_at == cycle_now
        assert row.observed_at.tzinfo == timezone.utc
        if row.service_id == service_id_for_key("identity"):
            assert row.queue_depth == 3
        else:
            assert row.queue_depth == 0

    # Canonical Option A pair key matches 1:1 across service and gateway rows.
    service_by_pair = {(r.experiment_id, r.service_id, r.observed_at): r for r in service_rows}
    gateway_by_pair = {(r.experiment_id, r.service_id, r.observed_at): r for r in gateway_rows}
    assert set(service_by_pair) == set(gateway_by_pair)
    assert len(service_by_pair) == 5

    stats = collector.stats()
    assert isinstance(stats, CollectorStats)
    assert stats.cycles_completed == 1
    assert stats.rows_submitted == 10
    assert stats.unavailable_rows == 0
    assert stats.validation_rejections == 0
    assert stats.submit_errors == 0
    assert stats.last_cycle_at == cycle_now
    assert stats.last_error is None


@pytest.mark.asyncio
async def test_run_cycle_can_be_called_with_no_arguments():
    cycle_now = _utc(3.0)
    sink = FakeSink()
    collector = _make_collector(
        service_source=FakeServiceSource(observed_at=cycle_now),
        sink=sink,
        clock=lambda: cycle_now,
    )

    rows = await collector.run_cycle()

    assert len(rows) == 10
    assert all(row.experiment_id is None for row in rows)
    assert sink.total_submit_calls == 1


@pytest.mark.asyncio
async def test_disabled_target_produces_no_rows_and_is_not_fetched():
    exp_id = uuid4()
    cycle_now = _utc(5.0)
    service_source = FakeServiceSource(observed_at=cycle_now)
    sink = FakeSink()
    collector = _make_collector(
        service_source=service_source,
        sink=sink,
        targets_provider=lambda: _make_targets(disabled_keys={"worker", "heavy_compute"}),
        clock=lambda: cycle_now,
    )

    rows = await collector.run_cycle(exp_id)

    assert service_source.fetched_target_batches == [
        ["identity", "core_api", "query"]
    ]
    assert len(rows) == 6
    returned_service_ids = {r.service_id for r in rows}
    assert service_id_for_key("worker") not in returned_service_ids
    assert service_id_for_key("heavy_compute") not in returned_service_ids


@pytest.mark.asyncio
async def test_fetch_failure_builds_unavailable_row_without_affecting_gateway_or_others():
    exp_id = uuid4()
    cycle_now = _utc(20.0)
    service_obs = _utc(19.0)

    def handler(target: ServiceTarget) -> ServiceFetchResult:
        if target.key == "query":
            return ServiceFetchResult(
                service_key=target.key,
                ok=False,
                payload=None,
                reason="timeout",
                duration_ms=1000.0,
            )
        return ServiceFetchResult(
            service_key=target.key,
            ok=True,
            payload=_make_service_payload(target.key, observed_at=service_obs),
            reason=None,
            duration_ms=4.0,
        )

    collector = _make_collector(
        service_source=FakeServiceSource(handler),
        sink=FakeSink(),
        clock=lambda: cycle_now,
    )

    rows = await collector.run_cycle(exp_id)
    assert len(rows) == 10

    query_id = service_id_for_key("query")
    query_svc = next(
        r for r in rows if r.service_id == query_id and r.source == "service"
    )
    query_gw = next(
        r for r in rows if r.service_id == query_id and r.source == "gateway"
    )

    assert query_svc.is_stale is True
    assert query_svc.cpu is None
    assert query_svc.latency_ms is None
    assert query_svc.rps is None
    assert query_svc.error_rate is None
    assert query_svc.queue_depth is None
    assert query_svc.sample_count is None
    assert query_svc.observed_at == cycle_now
    assert query_svc.metadata == {
        "unavailable_reason": "timeout",
        "cycle_at": cycle_now.isoformat(),
    }

    assert query_gw.source == "gateway"
    assert query_gw.is_stale is False
    assert query_gw.metadata == {
        "cycle_at": cycle_now.isoformat(),
        "experiment_window_complete": True,
    }

    other_svc = next(
        r
        for r in rows
        if r.service_id == service_id_for_key("identity") and r.source == "service"
    )
    assert other_svc.is_stale is False
    assert other_svc.cpu == 25.0

    stats = collector.stats()
    assert stats.unavailable_rows == 1
    assert stats.validation_rejections == 0


@pytest.mark.asyncio
async def test_invalid_payload_builds_unavailable_row_and_increments_validation_rejections():
    exp_id = uuid4()
    cycle_now = _utc(30.0)

    def handler(target: ServiceTarget) -> ServiceFetchResult:
        if target.key == "core_api":
            bad_payload = _make_service_payload(
                "core_api", observed_at=cycle_now, cpu=150.0
            )
            return ServiceFetchResult(
                service_key="core_api",
                ok=True,
                payload=bad_payload,
                reason=None,
                duration_ms=3.0,
            )
        return ServiceFetchResult(
            service_key=target.key,
            ok=True,
            payload=_make_service_payload(target.key, observed_at=cycle_now),
            reason=None,
            duration_ms=3.0,
        )

    collector = _make_collector(
        service_source=FakeServiceSource(handler),
        sink=FakeSink(),
        clock=lambda: cycle_now,
    )

    rows = await collector.run_cycle(exp_id)
    assert len(rows) == 10

    core_svc = next(
        r
        for r in rows
        if r.service_id == service_id_for_key("core_api")
        and r.source == "service"
    )
    assert core_svc.is_stale is True
    assert core_svc.cpu is None
    assert core_svc.metadata["unavailable_reason"] == "invalid_payload"
    assert core_svc.metadata["cycle_at"] == cycle_now.isoformat()

    stats = collector.stats()
    assert stats.validation_rejections == 1
    assert stats.unavailable_rows == 0


@pytest.mark.asyncio
async def test_gateway_provider_failure_keeps_queue_depth_none_and_never_zero_fills():
    exp_id = uuid4()
    cycle_now = _utc(40.0)

    def bad_queue_depth(key: str) -> int:
        if key == "identity":
            raise RuntimeError("queue manager down")
        return 2

    def empty_window_snapshot(_key: str, now: datetime) -> GatewayWindowSnapshot:
        return GatewayWindowSnapshot(
            window_start=now - timedelta(seconds=10),
            window_end=now,
            sample_count=0,
            latency_ms=None,
            rps=0.0,
            error_rate=None,
        )

    def service_handler(target: ServiceTarget) -> ServiceFetchResult:
        return ServiceFetchResult(
            service_key=target.key,
            ok=True,
            payload=_make_service_payload(
                target.key,
                observed_at=cycle_now,
                latency_ms=None,
                rps=0.0,
                error_rate=None,
                sample_count=0,
            ),
            reason=None,
            duration_ms=1.0,
        )

    gateway_source = GatewayMetricsSource(
        FakeRollingWindow(empty_window_snapshot),
        bad_queue_depth,
    )
    collector = _make_collector(
        service_source=FakeServiceSource(service_handler),
        gateway_source=gateway_source,
        sink=FakeSink(),
        clock=lambda: cycle_now,
    )

    rows = await collector.run_cycle(exp_id)
    assert len(rows) == 10

    identity_gw = next(
        r
        for r in rows
        if r.service_id == service_id_for_key("identity")
        and r.source == "gateway"
    )
    assert identity_gw.queue_depth is None
    assert identity_gw.cpu is None
    assert identity_gw.latency_ms is None
    assert identity_gw.error_rate is None
    assert identity_gw.rps == 0.0
    assert identity_gw.sample_count == 0

    identity_svc = next(
        r
        for r in rows
        if r.service_id == service_id_for_key("identity")
        and r.source == "service"
    )
    assert identity_svc.queue_depth is None
    assert identity_svc.latency_ms is None
    assert identity_svc.error_rate is None
    assert identity_svc.rps == 0.0


@pytest.mark.asyncio
async def test_gateway_invalid_snapshot_skips_gateway_row_and_increments_rejection():
    exp_id = uuid4()
    cycle_now = _utc(45.0)

    class BadGatewaySource:
        def read(self, service_key: str, now: datetime) -> GatewayReading:
            snap = None if service_key == "worker" else _make_gateway_snapshot(now)
            return GatewayReading(
                service_key=service_key,
                observed_at=now,
                snapshot=snap,
                queue_depth=0,
            )

    collector = _make_collector(
        gateway_source=BadGatewaySource(),
        sink=FakeSink(),
        clock=lambda: cycle_now,
    )

    rows = await collector.run_cycle(exp_id)
    assert len(rows) == 9
    worker_id = service_id_for_key("worker")
    assert not any(
        r.service_id == worker_id and r.source == "gateway" for r in rows
    )
    assert collector.stats().validation_rejections == 1


@pytest.mark.asyncio
async def test_service_fetch_all_exception_builds_unavailable_rows_and_keeps_gateway_rows():
    exp_id = uuid4()
    cycle_now = _utc(47.0)
    sink = FakeSink()
    collector = _make_collector(
        service_source=FakeServiceSource(
            raise_error=RuntimeError("boom at https://user:pw@127.0.0.1:8001/metrics")
        ),
        sink=sink,
        clock=lambda: cycle_now,
    )

    rows = await collector.run_cycle(exp_id)

    assert len(rows) == 10
    service_rows = [r for r in rows if r.source == "service"]
    gateway_rows = [r for r in rows if r.source == "gateway"]
    assert len(service_rows) == 5
    assert len(gateway_rows) == 5
    assert all(r.is_stale is True and r.cpu is None for r in service_rows)
    assert all(
        r.metadata["unavailable_reason"] == "unexpected_error" for r in service_rows
    )

    stats = collector.stats()
    assert stats.unavailable_rows == 5
    assert stats.last_error == "service_fetch_failed: RuntimeError"


@pytest.mark.asyncio
async def test_sink_submit_error_increments_counter_sanitizes_last_error_and_loop_continues():
    exp_id = uuid4()
    done = asyncio.Event()
    secret_url = "https://admin:topsecret@127.0.0.1:8001/internal?token=abc"
    raw_msg = f"connection boom at {secret_url}"

    sink = FakeSink(
        error_on_calls=(1,),
        error_factory=lambda: RuntimeError(raw_msg),
        notify_after_submits=3,
        done_event=done,
    )
    collector = _make_collector(
        sink=sink,
        interval_seconds=0.005,
    )

    await collector.start(exp_id)
    try:
        await asyncio.wait_for(done.wait(), timeout=2.0)
    finally:
        await collector.stop()

    stats = collector.stats()
    assert stats.submit_errors == 1
    assert stats.cycles_completed >= 3
    assert stats.rows_submitted >= 20
    assert stats.last_error is not None
    assert "http" not in stats.last_error.lower()
    assert "topsecret" not in stats.last_error
    assert "connection boom" not in stats.last_error
    assert "RuntimeError" in stats.last_error


@pytest.mark.asyncio
async def test_start_stop_lifecycle_and_cancellation():
    collector = _make_collector()

    # stop before start is safe
    await collector.stop()
    assert collector.running is False

    # bad experiment_id rejected
    with pytest.raises(ValueError):
        await collector.start(None)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        await collector.start("not-a-uuid")  # type: ignore[arg-type]

    started_fetch = asyncio.Event()
    sink = FakeSink()
    hanging_collector = _make_collector(
        service_source=FakeServiceSource(
            wait_forever=True, started_event=started_fetch
        ),
        sink=sink,
        interval_seconds=0.01,
    )

    exp_id = uuid4()
    await hanging_collector.start(exp_id)
    assert hanging_collector.running is True

    with pytest.raises(RuntimeError):
        await hanging_collector.start(exp_id)

    await asyncio.wait_for(started_fetch.wait(), timeout=1.0)
    await hanging_collector.stop()
    assert hanging_collector.running is False

    # idempotent stop
    await hanging_collector.stop()
    assert hanging_collector.running is False

    # collector does not manage sink lifecycle
    assert sink.start_calls == 0
    assert sink.stop_calls == 0


@pytest.mark.asyncio
async def test_loop_runs_multiple_cycles_and_picks_up_registry_changes():
    exp_id = uuid4()
    done = asyncio.Event()
    current_targets: List[FakeTarget] = _make_targets()
    provider_calls = 0

    def targets_provider() -> List[FakeTarget]:
        nonlocal provider_calls
        provider_calls += 1
        return list(current_targets)

    tick = 0

    def advancing_clock() -> datetime:
        nonlocal tick
        tick += 1
        return _utc(float(tick))

    class UpdatingSink(FakeSink):
        def submit(self, samples: Sequence[MetricSampleRecord]) -> None:
            super().submit(samples)
            if self.total_submit_calls == 1:
                # Disable two services before cycle 2.
                current_targets[:] = _make_targets(
                    disabled_keys={"worker", "heavy_compute"}
                )

    sink = UpdatingSink(notify_after_submits=3, done_event=done)
    collector = _make_collector(
        sink=sink,
        targets_provider=targets_provider,
        interval_seconds=0.005,
        clock=advancing_clock,
    )

    await collector.start(exp_id)
    try:
        await asyncio.wait_for(done.wait(), timeout=2.0)
    finally:
        await collector.stop()

    assert provider_calls >= 3
    assert len(sink.batches[0]) == 10
    assert len(sink.batches[1]) == 6
    assert len(sink.batches[2]) == 6
    assert all(r.experiment_id == exp_id for batch in sink.batches for r in batch)


@pytest.mark.asyncio
async def test_cycle_exception_is_caught_sanitized_and_loop_continues():
    exp_id = uuid4()
    done = asyncio.Event()
    call_count = 0

    def flaky_targets_provider() -> List[FakeTarget]:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise ValueError(
                "bad registry at http://127.0.0.1:8000/secret?k=123"
            )
        return _make_targets()

    sink = FakeSink(notify_after_submits=2, done_event=done)
    collector = _make_collector(
        sink=sink,
        targets_provider=flaky_targets_provider,
        interval_seconds=0.005,
    )

    await collector.start(exp_id)
    try:
        await asyncio.wait_for(done.wait(), timeout=2.0)
    finally:
        await collector.stop()

    stats = collector.stats()
    assert stats.cycles_completed >= 2
    assert stats.last_error is not None
    assert "ValueError" in stats.last_error
    assert "http://" not in stats.last_error
    assert "secret" not in stats.last_error


@pytest.mark.asyncio
async def test_overrunning_cycle_never_overlaps():
    exp_id = uuid4()
    done = asyncio.Event()
    in_flight = 0
    max_in_flight = 0

    class SlowNonOverlappingServiceSource(FakeServiceSource):
        async def fetch_all(
            self, targets: Iterable[ServiceTarget]
        ) -> List[ServiceFetchResult]:
            nonlocal in_flight, max_in_flight
            in_flight += 1
            max_in_flight = max(max_in_flight, in_flight)
            try:
                await asyncio.sleep(0.015)
                return await super().fetch_all(targets)
            finally:
                in_flight -= 1

    sink = FakeSink(notify_after_submits=3, done_event=done)
    collector = _make_collector(
        service_source=SlowNonOverlappingServiceSource(),
        sink=sink,
        interval_seconds=0.005,
    )

    await collector.start(exp_id)
    try:
        await asyncio.wait_for(done.wait(), timeout=2.0)
    finally:
        await collector.stop()

    assert max_in_flight == 1
    assert collector.stats().cycles_completed >= 3


@pytest.mark.asyncio
async def test_stale_service_payload_aligns_observed_at_and_preserves_service_timestamp():
    exp_id = uuid4()
    cycle_now = _utc(20.0)
    stale_service_obs = _utc(16.0)  # 4.0s old -> > 3.0s stale threshold

    sink = FakeSink()
    collector = _make_collector(
        service_source=FakeServiceSource(observed_at=stale_service_obs),
        sink=sink,
        clock=lambda: cycle_now,
    )

    rows = await collector.run_cycle(exp_id)
    assert len(rows) == 10
    for svc_row in (r for r in rows if r.source == "service"):
        assert svc_row.is_stale is True
        assert svc_row.observed_at == cycle_now
        assert svc_row.metadata["service_observed_at"] == stale_service_obs.isoformat()
        assert svc_row.metadata["cycle_at"] == cycle_now.isoformat()

    service_keys = {(r.experiment_id, r.service_id, r.observed_at) for r in rows if r.source == "service"}
    gateway_keys = {(r.experiment_id, r.service_id, r.observed_at) for r in rows if r.source == "gateway"}
    assert service_keys == gateway_keys
    assert len(service_keys) == 5


@pytest.mark.asyncio
async def test_future_beyond_tolerance_service_payload_builds_paired_unavailable_row():
    exp_id = uuid4()
    cycle_now = _utc(20.0)
    too_far_future = _utc(22.0)  # +2.0s > 1.0s future tolerance

    sink = FakeSink()
    collector = _make_collector(
        service_source=FakeServiceSource(observed_at=too_far_future),
        sink=sink,
        clock=lambda: cycle_now,
    )

    rows = await collector.run_cycle(exp_id)
    assert len(rows) == 10
    svc_rows = [r for r in rows if r.source == "service"]
    assert all(r.is_stale is True and r.observed_at == cycle_now for r in svc_rows)
    assert all(r.metadata["unavailable_reason"] == "invalid_payload" for r in svc_rows)
    assert all("service_observed_at" not in r.metadata for r in svc_rows)
    assert collector.stats().validation_rejections == 5


class _RecordingWriter:
    def __init__(self) -> None:
        self.written: List[MetricSampleRecord] = []

    async def insert_batch(self, records: Sequence[MetricSampleRecord]) -> int:
        batch = list(records)
        self.written.extend(batch)
        return len(batch)


@pytest.mark.asyncio
async def test_gateway_read_failure_marks_incomplete_without_double_counting_or_zero_fill():
    exp_id = uuid4()
    cycle_now = _utc(50.0)
    writer = _RecordingWriter()
    sink = BufferedMetricPersistenceSink(writer, batch_size=20, flush_interval_seconds=60.0)

    class RaisingGatewaySource:
        def read(self, service_key: str, now: datetime) -> GatewayReading:
            if service_key == "identity":
                raise RuntimeError("window lock poisoned")
            return GatewayReading(
                service_key=service_key,
                observed_at=now,
                snapshot=_make_gateway_snapshot(now),
                queue_depth=0,
            )

    collector = _make_collector(
        gateway_source=RaisingGatewaySource(),
        sink=sink,
        clock=lambda: cycle_now,
    )

    rows = await collector.run_cycle(exp_id)
    # 5 service rows + 4 non-failing gateway rows (identity gateway omitted rather than zero-filled).
    assert len(rows) == 9
    assert not any(
        r.service_id == service_id_for_key("identity") and r.source == "gateway"
        for r in rows
    )

    stats = collector.stats()
    assert stats.gateway_read_errors == 1
    assert stats.validation_rejections == 0
    assert stats.submit_errors == 0
    assert stats.evidence_incomplete is True
    assert stats.last_error == "gateway_read_failed: RuntimeError"
    assert collector.is_experiment_incomplete(exp_id) is True

    sink_status = sink.status()
    assert sink_status.evidence_incomplete is True
    assert sink_status.dropped_count == 0
    assert sink_status.rejected_count == 0


@pytest.mark.asyncio
async def test_gateway_source_snapshot_and_queue_depth_errors_count_once_each():
    exp_id = uuid4()
    cycle_now = _utc(55.0)

    def flaky_snapshot(key: str, now: datetime) -> GatewayWindowSnapshot:
        if key == "identity":
            raise RuntimeError("snapshot broken")
        return _make_gateway_snapshot(now)

    def flaky_depth(key: str) -> int:
        if key == "query":
            raise RuntimeError("queue manager broken")
        return 1

    collector = _make_collector(
        gateway_source=GatewayMetricsSource(
            FakeRollingWindow(flaky_snapshot),
            flaky_depth,
        ),
        sink=FakeSink(),
        clock=lambda: cycle_now,
    )

    rows = await collector.run_cycle(exp_id)
    # identity gateway omitted (snapshot failed); query gateway kept with queue_depth=None.
    assert len(rows) == 9
    query_gw = next(
        r for r in rows if r.service_id == service_id_for_key("query") and r.source == "gateway"
    )
    assert query_gw.queue_depth is None

    stats = collector.stats()
    assert stats.gateway_read_errors == 2
    assert stats.validation_rejections == 0
    assert stats.evidence_incomplete is True
    assert collector.is_experiment_incomplete(exp_id) is True


@pytest.mark.asyncio
async def test_validation_rejection_and_submit_failure_persist_incomplete_after_healthy_cycles():
    exp_id = uuid4()
    writer = _RecordingWriter()
    sink = BufferedMetricPersistenceSink(writer, batch_size=5, flush_interval_seconds=60.0)

    bad_payload = True

    def service_handler(target: ServiceTarget) -> ServiceFetchResult:
        if bad_payload and target.key == "identity":
            return ServiceFetchResult(
                service_key="identity",
                ok=True,
                payload={"observedAt": "not-a-timestamp", "cpu": -5},
                reason=None,
                duration_ms=1.0,
            )
        return ServiceFetchResult(
            service_key=target.key,
            ok=True,
            payload=_make_service_payload(target.key, observed_at=_utc(60.0)),
            reason=None,
            duration_ms=1.0,
        )

    collector = _make_collector(
        service_source=FakeServiceSource(service_handler),
        sink=sink,
        clock=lambda: _utc(60.0),
    )

    await collector.run_cycle(exp_id)
    assert collector.stats().validation_rejections == 1
    assert collector.stats().evidence_incomplete is True
    assert collector.is_experiment_incomplete(exp_id) is True
    assert sink.status().evidence_incomplete is True
    assert sink.status().rejected_count == 0

    # Later healthy cycle + real flush must NOT reset completeness back to complete.
    bad_payload = False
    await collector.run_cycle(exp_id)
    await sink.flush_once()

    assert collector.stats().cycles_completed == 2
    assert collector.stats().validation_rejections == 1
    assert collector.stats().evidence_incomplete is True
    assert collector.is_experiment_incomplete(exp_id) is True
    assert sink.status().evidence_incomplete is True

    # Submission error also marks collector & experiment incomplete permanently.
    failing_sink = FakeSink(error_on_calls=(1,))
    exp2_id = uuid4()
    sub_collector = _make_collector(sink=failing_sink, clock=lambda: _utc(70.0))
    await sub_collector.run_cycle(exp2_id)
    await sub_collector.run_cycle(exp2_id)
    sub_stats = sub_collector.stats()
    assert sub_stats.submit_errors == 1
    assert sub_stats.evidence_incomplete is True
    assert sub_collector.is_experiment_incomplete(exp2_id) is True


@pytest.mark.asyncio
async def test_post_fetch_validation_accepts_service_timestamp_plus_2s_when_current_at_validation():
    exp_id = uuid4()
    cycle_start = _utc(100.0)
    validation_time = cycle_start + timedelta(seconds=2.5)
    service_obs = cycle_start + timedelta(seconds=2.0)

    clock_ticks = iter([cycle_start, validation_time])

    def service_handler(target: ServiceTarget) -> ServiceFetchResult:
        return ServiceFetchResult(
            service_key=target.key,
            ok=True,
            payload=_make_service_payload(target.key, observed_at=service_obs),
            reason=None,
            duration_ms=2500.0,
        )

    collector = _make_collector(
        service_source=FakeServiceSource(service_handler),
        sink=FakeSink(),
        clock=lambda: next(clock_ticks),
    )

    rows = await collector.run_cycle(exp_id)
    assert len(rows) == 10
    assert collector.stats().validation_rejections == 0
    assert collector.stats().last_cycle_at == cycle_start

    for r in rows:
        assert r.observed_at == cycle_start
        assert r.metadata["cycle_at"] == cycle_start.isoformat()
        if r.source == "service":
            assert r.is_stale is False
            assert r.metadata["service_observed_at"] == service_obs.isoformat()


@pytest.mark.asyncio
async def test_post_fetch_validation_rejects_future_beyond_1s_and_marks_stale_beyond_3s():
    exp_id = uuid4()
    cycle_start = _utc(200.0)
    validation_time = cycle_start + timedelta(seconds=2.0)
    future_obs = validation_time + timedelta(seconds=1.5)  # +1.5s ahead of validation (> 1s tolerance)
    stale_obs = validation_time - timedelta(seconds=3.5)   # 3.5s old at validation (> 3s threshold)
    current_obs = validation_time

    clock_ticks = iter([cycle_start, validation_time])

    def service_handler(target: ServiceTarget) -> ServiceFetchResult:
        if target.key == "identity":
            obs = future_obs
        elif target.key == "worker":
            obs = stale_obs
        else:
            obs = current_obs
        return ServiceFetchResult(
            service_key=target.key,
            ok=True,
            payload=_make_service_payload(target.key, observed_at=obs),
            reason=None,
            duration_ms=2000.0,
        )

    collector = _make_collector(
        service_source=FakeServiceSource(service_handler),
        sink=FakeSink(),
        clock=lambda: next(clock_ticks),
    )

    rows = await collector.run_cycle(exp_id)
    assert len(rows) == 10
    assert collector.stats().validation_rejections == 1
    assert collector.stats().last_cycle_at == cycle_start

    identity_svc = next(
        r for r in rows if r.service_id == service_id_for_key("identity") and r.source == "service"
    )
    assert identity_svc.is_stale is True
    assert identity_svc.cpu is None
    assert identity_svc.observed_at == cycle_start
    assert identity_svc.metadata["unavailable_reason"] == "invalid_payload"
    assert identity_svc.metadata["cycle_at"] == cycle_start.isoformat()

    worker_svc = next(
        r for r in rows if r.service_id == service_id_for_key("worker") and r.source == "service"
    )
    assert worker_svc.is_stale is True
    assert worker_svc.observed_at == cycle_start
    assert worker_svc.metadata["service_observed_at"] == stale_obs.isoformat()
    assert worker_svc.metadata["cycle_at"] == cycle_start.isoformat()

    worker_gw = next(
        r for r in rows if r.service_id == service_id_for_key("worker") and r.source == "gateway"
    )
    assert worker_gw.observed_at == cycle_start
    assert worker_gw.metadata["cycle_at"] == cycle_start.isoformat()
