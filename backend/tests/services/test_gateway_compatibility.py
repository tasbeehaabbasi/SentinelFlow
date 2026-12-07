"""Compatibility with the Api-Gateway contract (ServiceRecord fields, 3.0s timeout)."""
from __future__ import annotations

from dataclasses import replace

import httpx
import pytest

from app.services.factory import create_service_app
from app.services.profiles import (
    CANONICAL_SERVICE_KEYS,
    DEFAULT_SERVICE_PROFILES,
    export_registry_records,
)
from app.services.simulation import ServiceSimulator

# Documented in origin/Api-Gateway backend/app/gateway/forwarding.py
GATEWAY_TIMEOUT_SECONDS = 3.0
GATEWAY_RECORD_FIELDS = {
    "key", "name", "base_url", "priority", "configured_rps_limit",
    "enabled", "health_endpoint", "metrics_endpoint",
}


def test_registry_records_match_gateway_service_record_fields():
    records = export_registry_records(env={})
    assert [r.key for r in records] == list(CANONICAL_SERVICE_KEYS)
    for record in records:
        assert set(record.to_dict()) == GATEWAY_RECORD_FIELDS
        assert record.health_endpoint == "/health"
        assert record.metrics_endpoint == "/metrics"


def test_default_ports_and_urls_match_gateway_defaults():
    records = {r.key: r for r in export_registry_records(env={})}
    for offset, key in enumerate(CANONICAL_SERVICE_KEYS):
        assert records[key].base_url == f"http://localhost:{8001 + offset}"


@pytest.mark.parametrize("key", CANONICAL_SERVICE_KEYS)
def test_normal_latency_is_well_below_gateway_timeout(key):
    sim = ServiceSimulator(replace(DEFAULT_SERVICE_PROFILES[key], random_seed=1))
    plan = sim.begin_workload_request()
    assert plan.latency_ms / 1000.0 < GATEWAY_TIMEOUT_SECONDS


@pytest.mark.asyncio
async def test_degraded_service_exceeds_gateway_timeout_without_real_waiting():
    slept = []

    async def recording_sleep(seconds: float) -> None:
        slept.append(seconds)

    profile = replace(
        DEFAULT_SERVICE_PROFILES["identity"],
        latency_jitter_ms=0.0,
        base_error_rate=0.0,
        degraded=True,
        degraded_extra_latency_ms=4000.0,
        degraded_error_rate=0.0,
        random_seed=1,
    )
    app = create_service_app(profile, sleep_fn=recording_sleep)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        resp = await c.post("/work")
    assert resp.status_code == 200
    assert len(slept) == 1
    assert slept[0] > GATEWAY_TIMEOUT_SECONDS