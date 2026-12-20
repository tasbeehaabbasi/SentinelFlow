"""Real TCP/HTTP Gateway-to-five-services integration tests (R13 / Module 3 DoD).

Runs all five actual SentinelFlow simulated microservice FastAPI apps and the
real FastAPI Gateway app over real loopback Uvicorn TCP sockets.
"""
from __future__ import annotations

import asyncio
import contextlib
import uuid
from dataclasses import replace
from typing import Dict

import httpx
import pytest

from app.gateway.config import GatewayConfig
from app.gateway.recorder import InMemoryLifecycleRecorder
from app.gateway.registry import ServiceRegistry
from app.main import create_app
from app.services.factory import create_service_app
from app.services.profiles import CANONICAL_SERVICE_KEYS, DEFAULT_SERVICE_PROFILES
from tests.gateway.test_real_http_path_preservation import RunningUvicornServer


async def _instant_sleep(seconds: float) -> None:
    return None


@pytest.fixture
def live_five_services_and_gateway():
    """Start all 5 simulated services + Gateway on isolated ephemeral loopback ports."""
    with contextlib.ExitStack() as stack:
        service_servers: Dict[str, RunningUvicornServer] = {}
        env: Dict[str, str] = {}

        for key in CANONICAL_SERVICE_KEYS:
            profile = replace(
                DEFAULT_SERVICE_PROFILES[key],
                latency_jitter_ms=0.0,
                base_error_rate=0.0,
                random_seed=1,
            )
            svc_app = create_service_app(profile, sleep_fn=_instant_sleep)
            server = stack.enter_context(
                RunningUvicornServer(svc_app, readiness_path="/health")
            )
            service_servers[key] = server
            env[f"SENTINELFLOW_{key.upper()}_URL"] = f"http://127.0.0.1:{server.port}"

        cfg = GatewayConfig.from_env(env)
        registry = ServiceRegistry.from_config(cfg)
        recorder = InMemoryLifecycleRecorder()
        gateway_app = create_app(config=cfg, registry=registry, recorder=recorder)
        gw_server = stack.enter_context(
            RunningUvicornServer(gateway_app, readiness_path="/api/v1/health")
        )
        yield gw_server, service_servers, registry, recorder


def test_real_http_all_five_services_and_six_workload_operations(
    live_five_services_and_gateway,
):
    gw_server, service_servers, _registry, recorder = live_five_services_and_gateway
    gw_base = f"http://127.0.0.1:{gw_server.port}"

    async def scenario() -> None:
        async with httpx.AsyncClient(base_url=gw_base, timeout=5.0) as client:
            health = await client.get("/api/v1/health")
            assert health.status_code == 200
            assert health.json()["serviceCount"] == 5
            assert health.json()["dataPlaneRouteMounted"] is True

            # Direct diagnostic probes before workload traffic must record 0 workload samples.
            async with httpx.AsyncClient(timeout=5.0) as diag_client:
                for key, srv in service_servers.items():
                    svc_base = f"http://127.0.0.1:{srv.port}"
                    assert (await diag_client.get(f"{svc_base}/health")).status_code == 200
                    metrics_before = (await diag_client.get(f"{svc_base}/metrics")).json()
                    status_before = (await diag_client.get(f"{svc_base}/status")).json()
                    assert metrics_before["sampleCount"] == 0
                    assert status_before["totalRequests"] == 0

            operations = [
                ("identity", "POST", "/gateway/identity/verify", "/verify", {"token": "ok"}, None),
                ("core_api", "POST", "/gateway/core_api/process", "/process", {"op": "run"}, None),
                ("core_api", "GET", "/gateway/core_api/items", "/items", None, None),
                ("query", "GET", "/gateway/query/search", "/search", None, {"q": "sentinel", "limit": "5"}),
                ("worker", "POST", "/gateway/worker/jobs", "/jobs", {}, None),
                ("heavy_compute", "POST", "/gateway/heavy_compute/compute", "/compute", {"n": 2}, None),
            ]

            for key, method, gw_path, expected_route, json_body, params in operations:
                req_id = str(uuid.uuid4())
                resp = await client.request(
                    method,
                    gw_path,
                    json=json_body,
                    params=params,
                    headers={"X-Request-ID": req_id},
                )
                assert resp.status_code == 200
                assert resp.headers.get("x-request-id") == req_id
                payload = resp.json()
                assert payload["serviceKey"] == key
                assert payload["route"] == expected_route
                assert payload["status"] == "ok"
                assert payload["requestId"] == req_id

            # Verify each service actually handled its Gateway-forwarded workload requests.
            expected_counts = {
                "identity": 1,
                "core_api": 2,
                "query": 1,
                "worker": 1,
                "heavy_compute": 1,
            }
            async with httpx.AsyncClient(timeout=5.0) as diag_client:
                for key, expected_count in expected_counts.items():
                    svc_base = f"http://127.0.0.1:{service_servers[key].port}"
                    status_after = (await diag_client.get(f"{svc_base}/status")).json()
                    metrics_after = (await diag_client.get(f"{svc_base}/metrics")).json()
                    assert status_after["totalRequests"] == expected_count
                    assert metrics_after["sampleCount"] == expected_count

    asyncio.run(scenario())

    records = recorder.list_records()
    assert len(records) == 6
    assert all(r.final_outcome == "forwarded" and r.status_code == 200 for r in records)


def test_real_http_disabled_service_does_not_reach_running_service(
    live_five_services_and_gateway,
):
    gw_server, service_servers, registry, recorder = live_five_services_and_gateway
    gw_base = f"http://127.0.0.1:{gw_server.port}"
    worker_base = f"http://127.0.0.1:{service_servers['worker'].port}"

    registry.set_enabled("worker", False)

    async def scenario() -> None:
        async with httpx.AsyncClient(base_url=gw_base, timeout=5.0) as client:
            resp = await client.post("/gateway/worker/jobs", json={})
        assert resp.status_code == 503
        rid = resp.headers.get("x-request-id")
        assert rid is not None
        body = resp.json()
        assert body["error"]["code"] == "SERVICE_UNAVAILABLE"
        assert body["error"]["requestId"] == rid

        async with httpx.AsyncClient(base_url=worker_base, timeout=5.0) as diag:
            status = (await diag.get("/status")).json()
            assert status["totalRequests"] == 0

    asyncio.run(scenario())

    records = recorder.list_records()
    assert len(records) == 1
    assert records[0].service_key == "worker"
    assert records[0].final_outcome == "rejected"
    assert records[0].status_code == 503


def test_real_http_forwards_simulated_service_503_unchanged_without_wrapping():
    failing_profile = replace(
        DEFAULT_SERVICE_PROFILES["core_api"],
        latency_jitter_ms=0.0,
        base_error_rate=1.0,
        random_seed=1,
    )
    failing_app = create_service_app(failing_profile, sleep_fn=_instant_sleep)

    with RunningUvicornServer(failing_app, readiness_path="/health") as svc_server:
        cfg = GatewayConfig.from_env(
            {"SENTINELFLOW_CORE_API_URL": f"http://127.0.0.1:{svc_server.port}"}
        )
        recorder = InMemoryLifecycleRecorder()
        gw_app = create_app(config=cfg, recorder=recorder)
        with RunningUvicornServer(gw_app, readiness_path="/api/v1/health") as gw_server:
            async def scenario() -> None:
                req_id = str(uuid.uuid4())
                async with httpx.AsyncClient(
                    base_url=f"http://127.0.0.1:{gw_server.port}", timeout=5.0
                ) as client:
                    resp = await client.post(
                        "/gateway/core_api/process",
                        json={"op": "fail"},
                        headers={"X-Request-ID": req_id},
                    )
                assert resp.status_code == 503
                assert resp.headers.get("x-request-id") == req_id
                body = resp.json()
                assert "error" not in body  # Must NOT be wrapped in Gateway error envelope.
                assert body["serviceKey"] == "core_api"
                assert body["route"] == "/process"
                assert body["status"] == "error"
                assert body["requestId"] == req_id

            asyncio.run(scenario())

    records = recorder.list_records()
    assert len(records) == 1
    assert records[0].final_outcome == "forwarded"
    assert records[0].status_code == 503


def test_real_http_rate_limit_queue_timeout_and_queue_full_against_running_service():
    profile = replace(
        DEFAULT_SERVICE_PROFILES["identity"],
        latency_jitter_ms=0.0,
        base_error_rate=0.0,
        random_seed=1,
    )
    svc_app = create_service_app(profile, sleep_fn=_instant_sleep)

    with RunningUvicornServer(svc_app, readiness_path="/health") as svc_server:
        # 1 token/s, per-service queue cap = 1, max wait = 0.25s so queue-full and
        # queue-timeout execute deterministically in under 1 second over real HTTP.
        cfg = GatewayConfig.from_env(
            {
                "SENTINELFLOW_IDENTITY_URL": f"http://127.0.0.1:{svc_server.port}",
                "SENTINELFLOW_IDENTITY_RPS_LIMIT": "1",
                "SENTINELFLOW_QUEUE_GLOBAL_CAPACITY": "5",
                "SENTINELFLOW_QUEUE_PER_SERVICE_CAP": "1",
                "SENTINELFLOW_QUEUE_MAX_WAIT_SECONDS": "0.25",
            }
        )
        recorder = InMemoryLifecycleRecorder()
        gw_app = create_app(config=cfg, recorder=recorder)
        with RunningUvicornServer(gw_app, readiness_path="/api/v1/health") as gw_server:
            async def scenario() -> None:
                async with httpx.AsyncClient(
                    base_url=f"http://127.0.0.1:{gw_server.port}", timeout=5.0
                ) as client:
                    # Request 1 drains the single initial token immediately.
                    first = await client.post("/gateway/identity/verify", json={})
                    assert first.status_code == 200

                    # Requests 2 & 3 hit an empty bucket concurrently:
                    # one enters the cap=1 queue and expires (429 QUEUE_TIMEOUT);
                    # the other overflows the cap=1 queue immediately (503 QUEUE_FULL).
                    r2, r3 = await asyncio.gather(
                        client.post("/gateway/identity/verify", json={}),
                        client.post("/gateway/identity/verify", json={}),
                    )

                statuses = sorted((r2.status_code, r3.status_code))
                assert statuses == [429, 503]
                by_status = {r2.status_code: r2, r3.status_code: r3}
                assert by_status[429].json()["error"]["code"] == "QUEUE_TIMEOUT"
                assert by_status[503].json()["error"]["code"] == "QUEUE_FULL"

            asyncio.run(scenario())

    records = recorder.list_records()
    outcomes = sorted((r.status_code, r.final_outcome) for r in records)
    assert outcomes == [(200, "forwarded"), (429, "throttled"), (503, "rejected")]
