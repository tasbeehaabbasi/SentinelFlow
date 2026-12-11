"""HTTP/ASGI tests for all five simulated services (no real sleeping)."""
from __future__ import annotations

import asyncio
from dataclasses import replace

import httpx
import pytest

from app.services.factory import create_service_app
from app.services.profiles import (
    CANONICAL_SERVICE_KEYS,
    DEFAULT_SERVICE_PROFILES,
    SERVICE_WORKLOAD_ROUTES,
)
from app.services.simulation import ServiceSimulator

METRICS_KEYS = {
    "serviceKey", "source", "observedAt", "windowStart", "windowEnd",
    "cpu", "latencyMs", "rps", "errorRate", "queueDepth", "sampleCount", "isStale",
}
HEALTH_KEYS = {"status", "serviceKey", "name", "priority", "timestamp"}

SERVICE_ROUTES = [
    (key, method, path)
    for key, routes in SERVICE_WORKLOAD_ROUTES.items()
    for method, path in routes
]
FOREIGN_ROUTES = [
    (key, method, path)
    for key in CANONICAL_SERVICE_KEYS
    for other, routes in SERVICE_WORKLOAD_ROUTES.items()
    if other != key
    for method, path in routes
]


async def _instant_sleep(seconds: float) -> None:
    return None


async def _yield_sleep(seconds: float) -> None:
    await asyncio.sleep(0)


def _build(key, sleep_fn=_instant_sleep, **overrides):
    values = {"latency_jitter_ms": 0.0, "base_error_rate": 0.0, "random_seed": 1}
    values.update(overrides)
    profile = replace(DEFAULT_SERVICE_PROFILES[key], **values)
    sim = ServiceSimulator(profile)
    return create_service_app(profile, simulator=sim, sleep_fn=sleep_fn), sim


def _client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


@pytest.mark.asyncio
@pytest.mark.parametrize("key", CANONICAL_SERVICE_KEYS)
async def test_common_endpoints_on_every_service(key):
    app, _ = _build(key)
    async with _client(app) as c:
        health = await c.get("/health")
        assert health.status_code == 200
        hb = health.json()
        assert set(hb) == HEALTH_KEYS
        assert hb["status"] == "healthy" and hb["serviceKey"] == key

        metrics = await c.get("/metrics")
        assert metrics.status_code == 200
        mb = metrics.json()
        assert set(mb) == METRICS_KEYS
        assert mb["source"] == "service"
        assert mb["sampleCount"] == 0
        assert mb["latencyMs"] is None and mb["errorRate"] is None
        assert mb["queueDepth"] is None and mb["isStale"] is False

        status = await c.get("/status")
        assert status.status_code == 200
        assert status.json()["serviceKey"] == key

        got = await c.get("/work")
        assert got.status_code == 200 and got.json()["route"] == "/work"
        posted = await c.post("/work", json={"anything": 1})
        assert posted.status_code == 200 and posted.json()["route"] == "/work"


@pytest.mark.asyncio
@pytest.mark.parametrize("key,method,path", SERVICE_ROUTES)
async def test_service_specific_routes_work(key, method, path):
    app, _ = _build(key)
    async with _client(app) as c:
        resp = await c.request(method, path)
    assert resp.status_code == 200
    body = resp.json()
    assert body["serviceKey"] == key
    assert body["route"] == path
    assert body["status"] == "ok"


@pytest.mark.asyncio
async def test_all_six_approved_workload_operations_return_path_only_route():
    expected_ops = [
        ("identity", "POST", "/verify"),
        ("core_api", "POST", "/process"),
        ("core_api", "GET", "/items"),
        ("query", "GET", "/search"),
        ("worker", "POST", "/jobs"),
        ("heavy_compute", "POST", "/compute"),
    ]
    for key, method, path in expected_ops:
        app, _ = _build(key)
        async with _client(app) as c:
            resp = await c.request(method, path)
        assert resp.status_code == 200
        assert resp.json()["route"] == path


@pytest.mark.asyncio
@pytest.mark.parametrize("key,method,path", FOREIGN_ROUTES)
async def test_routes_of_other_services_are_not_mounted(key, method, path):
    app, _ = _build(key)
    async with _client(app) as c:
        resp = await c.request(method, path)
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_wrong_method_on_service_route_is_405():
    app, _ = _build("identity")
    async with _client(app) as c:
        assert (await c.get("/verify")).status_code == 405


@pytest.mark.asyncio
async def test_metrics_populate_after_workload():
    app, _ = _build("query")
    async with _client(app) as c:
        for _ in range(3):
            assert (await c.get("/search")).status_code == 200
        mb = (await c.get("/metrics")).json()
    assert mb["sampleCount"] == 3
    assert mb["latencyMs"] is not None
    assert mb["errorRate"] == 0.0
    assert mb["rps"] == pytest.approx(0.3)
    assert mb["queueDepth"] is None


@pytest.mark.asyncio
async def test_request_id_is_echoed():
    app, _ = _build("identity")
    async with _client(app) as c:
        resp = await c.post("/work", headers={"X-Request-ID": "abc-123"})
    assert resp.headers["x-request-id"] == "abc-123"
    assert resp.json()["requestId"] == "abc-123"


@pytest.mark.asyncio
async def test_unready_service_reports_unavailable_with_503():
    app, _ = _build("query", ready=False)
    async with _client(app) as c:
        health = await c.get("/health")
        assert health.status_code == 503
        assert health.json()["status"] == "unavailable"
        work = await c.get("/work")
        assert work.status_code == 503
        assert work.json()["status"] == "error"
        assert (await c.get("/metrics")).json()["sampleCount"] == 0


@pytest.mark.asyncio
async def test_health_stays_healthy_while_status_reports_degradation():
    app, _ = _build("worker", degraded=True)
    async with _client(app) as c:
        assert (await c.get("/health")).json()["status"] == "healthy"
        status = (await c.get("/status")).json()
    assert status["operationalStatus"] == "degraded"
    assert status["degradationActive"] is True


@pytest.mark.asyncio
async def test_probe_endpoints_do_not_arm_the_schedule():
    app, _ = _build("heavy_compute", degrade_after_seconds=30.0, degrade_duration_seconds=10.0)
    async with _client(app) as c:
        await c.get("/health")
        await c.get("/metrics")
        assert (await c.get("/status")).json()["scheduleState"] == "armed"
        await c.post("/work")
        assert (await c.get("/status")).json()["scheduleState"] == "waiting"


@pytest.mark.asyncio
async def test_concurrent_requests_are_all_served_and_slots_released():
    app, sim = _build("identity", sleep_fn=_yield_sleep)
    async with _client(app) as c:
        responses = await asyncio.gather(*(c.post("/work") for _ in range(20)))
    assert all(r.status_code == 200 for r in responses)
    status = sim.get_status_snapshot()
    assert status["inFlight"] == 0
    assert status["totalRequests"] == 20
    assert sim.get_metrics_snapshot()["sampleCount"] == 20