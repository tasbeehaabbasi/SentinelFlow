"""Unit tests for monitoring metric sources and unavailable record builder (Member 1)."""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from app.monitoring.models import MetricSampleRecord, service_id_for_key
from app.monitoring.sources import (
    GatewayMetricsSource,
    GatewayReading,
    ServiceFetchResult,
    ServiceMetricsSource,
    ServiceTarget,
    build_unavailable_service_record,
)
from app.monitoring.validator import validate_service_metrics
from app.services.profiles import load_service_profile
from app.services.simulation import ServiceSimulator


@dataclass(frozen=True)
class FakeTarget:
    key: str
    base_url: str
    metrics_endpoint: str = "/metrics"
    enabled: bool = True


@dataclass(frozen=True)
class FakeWindowSnapshot:
    window_start: datetime
    window_end: datetime
    sample_count: int
    latency_ms: Optional[float]
    rps: float
    error_rate: Optional[float]


class FakeRollingWindow:
    def __init__(
        self,
        snapshots: Optional[Dict[str, FakeWindowSnapshot]] = None,
        *,
        error: Optional[Exception] = None,
    ) -> None:
        self._snapshots = snapshots or {}
        self._error = error
        self.calls: List[tuple[str, Optional[datetime]]] = []

    def snapshot(self, service_key: str, now: Optional[datetime] = None) -> Any:
        self.calls.append((service_key, now))
        if self._error is not None:
            raise self._error
        return self._snapshots.get(service_key)


class _ChunkedByteStream(httpx.AsyncByteStream):
    def __init__(self, chunks: List[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self):
        for chunk in self._chunks:
            yield chunk


def _utc(offset_seconds: float = 0.0) -> datetime:
    return datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc) + timedelta(
        seconds=offset_seconds
    )


def _real_metrics_payload(service_key: str = "identity") -> Dict[str, Any]:
    now = _utc(10.0)
    mono = [100.0]
    sim = ServiceSimulator(
        load_service_profile(service_key),
        monotonic_clock=lambda: mono[0],
        utc_clock=lambda: now,
    )
    sim.complete_workload_request(duration_ms=15.5, is_error=False)
    return sim.get_metrics_snapshot()


def test_fake_target_satisfies_service_target_protocol():
    target = FakeTarget(key="identity", base_url="http://127.0.0.1:8001")
    assert isinstance(target, ServiceTarget)


def test_service_metrics_source_rejects_invalid_constructor_args():
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json={}))
    client = httpx.AsyncClient(transport=transport)
    with pytest.raises(ValueError):
        ServiceMetricsSource(None)  # type: ignore[arg-type]
    for bad_timeout in (0, -1.0, True, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            ServiceMetricsSource(client, timeout_seconds=bad_timeout)  # type: ignore[arg-type]
    for bad_max_bytes in (0, -10, True, 1.5):
        with pytest.raises(ValueError):
            ServiceMetricsSource(client, max_response_bytes=bad_max_bytes)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_fetch_success_with_real_shaped_payload_and_exact_url():
    payload = _real_metrics_payload("identity")
    seen_requests: List[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append((request.method, str(request.url)))
        return httpx.Response(200, json=payload)

    target = FakeTarget(
        key="identity",
        base_url="http://127.0.0.1:8001",
        metrics_endpoint="/custom-metrics",
        enabled=True,
    )
    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        source = ServiceMetricsSource(client)
        result = await source.fetch(target)

        assert not client.is_closed
        assert seen_requests == [("GET", "http://127.0.0.1:8001/custom-metrics")]
        assert isinstance(result, ServiceFetchResult)
        assert result.service_key == "identity"
        assert result.ok is True
        assert result.reason is None
        assert result.payload == payload
        assert result.duration_ms is not None and result.duration_ms >= 0.0

        # Also confirm the fetched payload validates cleanly into MetricSampleRecord.
        validated = validate_service_metrics(
            result.payload,
            service_id=service_id_for_key("identity"),
            experiment_id=None,
            collected_at=_utc(11.0),
        )
        assert validated.reasons == []
        assert validated.record is not None
        assert validated.record.source == "service"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exc_factory",
    [
        lambda req: httpx.ReadTimeout("secret-timeout-detail https://user:pass@host/metrics", request=req),
        lambda req: httpx.ConnectTimeout("connect timeout detail", request=req),
    ],
)
async def test_fetch_timeout_returns_sanitized_reason(exc_factory):
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc_factory(request)

    target = FakeTarget(key="core_api", base_url="http://127.0.0.1:8002")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = ServiceMetricsSource(client)
        result = await source.fetch(target)

        assert not client.is_closed
        assert result.service_key == "core_api"
        assert result.ok is False
        assert result.payload is None
        assert result.reason == "timeout"
        assert "secret" not in (result.reason or "")
        assert result.duration_ms is not None and result.duration_ms >= 0.0


@pytest.mark.asyncio
async def test_fetch_connect_error_returns_connect_error_reason():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused to 127.0.0.1:8003", request=request)

    target = FakeTarget(key="query", base_url="http://127.0.0.1:8003")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = ServiceMetricsSource(client)
        result = await source.fetch(target)

        assert not client.is_closed
        assert result.service_key == "query"
        assert result.ok is False
        assert result.payload is None
        assert result.reason == "connect_error"


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [302, 404, 500, 503])
async def test_fetch_non_200_returns_http_error_and_does_not_follow_redirects(status_code):
    requested_urls: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_urls.append(str(request.url))
        headers = {"Location": "http://evil.example/redirect"} if status_code == 302 else {}
        return httpx.Response(status_code, content=b'{"error":"sensitive body"}', headers=headers)

    target = FakeTarget(key="worker", base_url="http://127.0.0.1:8004")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        follow_redirects=True,  # Source must still pass follow_redirects=False
    ) as client:
        source = ServiceMetricsSource(client)
        result = await source.fetch(target)

        assert requested_urls == ["http://127.0.0.1:8004/metrics"]
        assert result.ok is False
        assert result.payload is None
        assert result.reason == "http_error"
        assert not client.is_closed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw_body",
    [
        b"{not valid json",
        b"",
        b"\xff\xfe\xfd",
    ],
)
async def test_fetch_invalid_json_returns_invalid_json(raw_body):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=raw_body)

    target = FakeTarget(key="heavy_compute", base_url="http://127.0.0.1:8005")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = ServiceMetricsSource(client)
        result = await source.fetch(target)

        assert result.ok is False
        assert result.payload is None
        assert result.reason == "invalid_json"


@pytest.mark.asyncio
@pytest.mark.parametrize("raw_body", [b"[1, 2, 3]", b"123", b'"hello"', b"null", b"true"])
async def test_fetch_non_object_json_returns_not_an_object(raw_body):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=raw_body)

    target = FakeTarget(key="identity", base_url="http://127.0.0.1:8001")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = ServiceMetricsSource(client)
        result = await source.fetch(target)

        assert result.ok is False
        assert result.payload is None
        assert result.reason == "not_an_object"


@pytest.mark.asyncio
async def test_fetch_oversized_body_and_exact_limit_boundary():
    limit = 64
    valid_exact = json.dumps({"k": "a" * (limit - len('{"k": ""}'))}).encode("utf-8")
    assert len(valid_exact) == limit

    oversized_stream = _ChunkedByteStream([b'{"k": "', b"a" * limit, b'"}'])

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/exact":
            return httpx.Response(200, content=valid_exact)
        if request.url.path == "/header-too-big":
            return httpx.Response(200, content=b"{}", headers={"Content-Length": str(limit + 1)})
        return httpx.Response(200, stream=oversized_stream)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = ServiceMetricsSource(client, max_response_bytes=limit)

        ok_res = await source.fetch(
            FakeTarget(key="identity", base_url="http://127.0.0.1:8001", metrics_endpoint="/exact")
        )
        assert ok_res.ok is True
        assert ok_res.reason is None

        stream_over_res = await source.fetch(
            FakeTarget(key="identity", base_url="http://127.0.0.1:8001", metrics_endpoint="/stream")
        )
        assert stream_over_res.ok is False
        assert stream_over_res.payload is None
        assert stream_over_res.reason == "payload_too_large"

        header_over_res = await source.fetch(
            FakeTarget(
                key="identity",
                base_url="http://127.0.0.1:8001",
                metrics_endpoint="/header-too-big",
            )
        )
        assert header_over_res.ok is False
        assert header_over_res.payload is None
        assert header_over_res.reason == "payload_too_large"
        assert not client.is_closed


@pytest.mark.asyncio
async def test_fetch_unexpected_exception_returns_unexpected_error_and_cancelled_propagates():
    def unexpected_handler(request: httpx.Request) -> httpx.Response:
        raise RuntimeError("secret-internal-failure")

    target = FakeTarget(key="identity", base_url="http://127.0.0.1:8001")
    async with httpx.AsyncClient(transport=httpx.MockTransport(unexpected_handler)) as client:
        source = ServiceMetricsSource(client)
        res = await source.fetch(target)
        assert res.ok is False
        assert res.payload is None
        assert res.reason == "unexpected_error"
        assert "secret-internal-failure" not in (res.reason or "")

    def cancel_handler(request: httpx.Request) -> httpx.Response:
        raise asyncio.CancelledError()

    async with httpx.AsyncClient(transport=httpx.MockTransport(cancel_handler)) as client:
        source = ServiceMetricsSource(client)
        with pytest.raises(asyncio.CancelledError):
            await source.fetch(target)


@pytest.mark.asyncio
async def test_fetch_all_skips_disabled_preserves_order_and_isolates_failures():
    first_may_finish = asyncio.Event()
    called_urls: List[str] = []
    identity_payload = _real_metrics_payload("identity")
    worker_payload = _real_metrics_payload("worker")

    async def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        called_urls.append(url)
        if url == "http://127.0.0.1:8001/metrics":
            # Force first target to finish AFTER worker sets the event (proves concurrency + order).
            await asyncio.wait_for(first_may_finish.wait(), timeout=1.0)
            return httpx.Response(200, json=identity_payload)
        if url == "http://127.0.0.1:8002/metrics":
            raise httpx.ConnectError("refused", request=request)
        if url == "http://127.0.0.1:8004/metrics":
            first_may_finish.set()
            return httpx.Response(200, json=worker_payload)
        if url == "http://127.0.0.1:8005/metrics":
            return httpx.Response(500, content=b"boom")
        raise AssertionError(f"unexpected URL requested: {url}")

    targets = [
        FakeTarget(key="identity", base_url="http://127.0.0.1:8001", enabled=True),
        FakeTarget(key="core_api", base_url="http://127.0.0.1:8002", enabled=True),
        FakeTarget(key="query", base_url="http://127.0.0.1:8003", enabled=False),
        FakeTarget(key="worker", base_url="http://127.0.0.1:8004", enabled=True),
        FakeTarget(key="heavy_compute", base_url="http://127.0.0.1:8005", enabled=True),
    ]

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = ServiceMetricsSource(client)
        results = await source.fetch_all(targets)

        assert not client.is_closed
        assert "http://127.0.0.1:8003/metrics" not in called_urls
        assert [r.service_key for r in results] == [
            "identity",
            "core_api",
            "worker",
            "heavy_compute",
        ]

        assert results[0].ok is True
        assert results[0].payload == identity_payload

        assert results[1].ok is False
        assert results[1].payload is None
        assert results[1].reason == "connect_error"

        assert results[2].ok is True
        assert results[2].payload == worker_payload

        assert results[3].ok is False
        assert results[3].payload is None
        assert results[3].reason == "http_error"

        # All disabled -> empty list
        assert await source.fetch_all([FakeTarget(key="query", base_url="http://127.0.0.1:8003", enabled=False)]) == []


def test_gateway_metrics_source_read_happy_path_and_shared_now():
    now = _utc(20.0)
    win_start = now - timedelta(seconds=10)
    snap_identity = FakeWindowSnapshot(
        window_start=win_start,
        window_end=now,
        sample_count=10,
        latency_ms=12.5,
        rps=1.0,
        error_rate=0.0,
    )
    snap_worker = FakeWindowSnapshot(
        window_start=win_start,
        window_end=now,
        sample_count=0,
        latency_ms=None,
        rps=0.0,
        error_rate=None,
    )
    window = FakeRollingWindow({"identity": snap_identity, "worker": snap_worker})
    depths = {"identity": 4, "worker": 0}
    source = GatewayMetricsSource(window, lambda key: depths[key])

    r1 = source.read("identity", now)
    r2 = source.read("worker", now)

    assert isinstance(r1, GatewayReading)
    assert r1.service_key == "identity"
    assert r1.observed_at == now
    assert r1.snapshot == snap_identity
    assert r1.queue_depth == 4
    assert r1.reason is None

    assert r2.service_key == "worker"
    assert r2.observed_at == now
    assert r2.snapshot == snap_worker
    assert r2.queue_depth == 0
    assert r2.reason is None
    assert r1.observed_at == r2.observed_at
    assert window.calls == [("identity", now), ("worker", now)]


@pytest.mark.parametrize(
    "bad_provider",
    [
        lambda _key: (_ for _ in ()).throw(RuntimeError("manager unavailable")),
        lambda _key: -1,
        lambda _key: True,
        lambda _key: False,
        lambda _key: 1.5,
        lambda _key: "2",
        lambda _key: None,
    ],
)
def test_gateway_metrics_source_bad_provider_returns_none_and_reason_without_raising(bad_provider):
    now = _utc(30.0)
    snap = FakeWindowSnapshot(
        window_start=now - timedelta(seconds=10),
        window_end=now,
        sample_count=3,
        latency_ms=20.0,
        rps=0.3,
        error_rate=0.0,
    )
    window = FakeRollingWindow({"identity": snap})
    source = GatewayMetricsSource(window, bad_provider)

    reading = source.read("identity", now)
    assert reading.snapshot == snap
    assert reading.queue_depth is None
    assert isinstance(reading.reason, str) and len(reading.reason) > 0


def test_gateway_metrics_source_snapshot_failure_never_raises():
    now = _utc(30.0)
    window = FakeRollingWindow(error=RuntimeError("window failed"))
    source = GatewayMetricsSource(window, lambda _key: 3)

    reading = source.read("identity", now)
    assert reading.snapshot is None
    assert reading.queue_depth == 3
    assert isinstance(reading.reason, str) and "snapshot_error" in reading.reason


def test_build_unavailable_service_record_validates_and_keeps_metrics_none():
    svc_id = service_id_for_key("identity")
    exp_id = uuid4()
    plus_two = timezone(timedelta(hours=2))
    observed = datetime(2026, 12, 15, 14, 0, 0, tzinfo=plus_two)

    rec = build_unavailable_service_record(
        service_id=svc_id,
        experiment_id=exp_id,
        observed_at=observed,
        reason="timeout",
    )

    assert isinstance(rec, MetricSampleRecord)
    assert rec.source == "service"
    assert rec.service_id == svc_id
    assert rec.experiment_id == exp_id
    assert rec.observed_at == observed.astimezone(timezone.utc)
    assert rec.observed_at.tzinfo == timezone.utc
    assert rec.window_start is None
    assert rec.window_end is None
    assert rec.cpu is None
    assert rec.latency_ms is None
    assert rec.rps is None
    assert rec.error_rate is None
    assert rec.queue_depth is None
    assert rec.sample_count is None
    assert rec.is_stale is True
    assert rec.metadata == {"unavailable_reason": "timeout"}

    # Experiment ID may also be None.
    rec_no_exp = build_unavailable_service_record(
        service_id=svc_id,
        experiment_id=None,
        observed_at=_utc(0.0),
        reason="connect_error",
    )
    assert rec_no_exp.experiment_id is None
    assert rec_no_exp.is_stale is True
    assert rec_no_exp.metadata == {"unavailable_reason": "connect_error"}

    # Invalid observed_at (naive) still rejected by MetricSampleRecord validation.
    with pytest.raises(ValidationError):
        build_unavailable_service_record(
            service_id=svc_id,
            experiment_id=None,
            observed_at=datetime(2026, 12, 15, 12, 0, 0),
            reason="timeout",
        )
