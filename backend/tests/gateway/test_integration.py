"""End-to-end integration tests wiring Member 1 Gateway Core & Registry
with Member 2 TrafficManager (Token Bucket + Bounded Priority Queue).
"""
from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from app.gateway.config import GatewayConfig
from app.gateway.errors import GatewayError
from app.gateway.forwarding import create_async_client
from app.gateway.pipeline import execute_gateway_request
from app.gateway.policy import PolicyProposal, PolicyVersionTracker, apply_policy_proposal
from app.gateway.recorder import InMemoryLifecycleRecorder
from app.gateway.registry import ServiceRegistry
from app.gateway.traffic import TrafficManager
from app.main import create_app


class FakeClock:
    def __init__(self, initial: float = 0.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += seconds
        return self.now


def _enabled_config(**overrides) -> GatewayConfig:
    base = GatewayConfig.from_env({})
    fields = {
        "data_plane_enabled": True,
        "request_id_header_enabled": True,
        "queue_global_capacity": base.queue_global_capacity,
        "queue_per_service_cap": base.queue_per_service_cap,
        "queue_max_wait_seconds": base.queue_max_wait_seconds,
        "downstream_timeout_seconds": base.downstream_timeout_seconds,
        "max_path_length": base.max_path_length,
        "service_urls": base.service_urls,
        "service_rps_limits": base.service_rps_limits,
    }
    fields.update(overrides)
    return GatewayConfig(**fields)


def test_fastapi_data_plane_routes_through_real_registry_and_traffic_manager():
    seen: list[tuple[str, str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, str(request.url), request.headers.get("x-request-id", "")))
        return httpx.Response(200, json={"service": request.url.host, "path": request.url.path})

    cfg = _enabled_config()
    reg = ServiceRegistry.from_config(cfg)
    recorder = InMemoryLifecycleRecorder()
    app = create_app(
        config=cfg,
        registry=reg,
        recorder=recorder,
        http_transport=httpx.MockTransport(handler),
    )

    rid = str(uuid.uuid4())
    with TestClient(app) as client:
        health = client.get("/api/v1/health")
        assert health.status_code == 200
        assert health.json()["dataPlaneRouteMounted"] is True

        # Forward to all 5 seeded services via the auto-initialized real TrafficManager.
        for key, port in (
            ("identity", 8001),
            ("core_api", 8002),
            ("query", 8003),
            ("worker", 8004),
            ("heavy_compute", 8005),
        ):
            resp = client.get(
                f"/gateway/{key}/stub?x=1",
                headers={"X-Request-ID": rid},
            )
            assert resp.status_code == 200
            assert resp.headers["X-Request-ID"] == rid
            assert seen[-1] == ("GET", f"http://localhost:{port}/stub?x=1", rid)
            assert 0.0 <= app.state.traffic_manager.snapshot(key).tokens <= (
                app.state.traffic_manager.snapshot(key).capacity
            )

        # Raw percent-encoded traversal must NOT be decoded by Starlette before resolve_route.
        bad_trav = client.get("/gateway/identity/%2e%2e/secret")
        assert bad_trav.status_code == 404
        assert bad_trav.json()["error"]["code"] == "ROUTE_NOT_FOUND"

        bad_slash = client.get("/gateway/identity/a%2fb")
        assert bad_slash.status_code == 404
        assert bad_slash.json()["error"]["code"] == "ROUTE_NOT_FOUND"

        # Unsupported methods including HEAD/OPTIONS return 404 ROUTE_NOT_FOUND.
        assert client.head("/gateway/identity/stub").status_code == 404
        assert client.options("/gateway/identity/stub").status_code == 404

        # Disabled service returns 503 without forwarding or consuming tokens.
        tokens_before = app.state.traffic_manager.snapshot("worker").tokens
        reg.set_enabled("worker", False)
        disabled_resp = client.get("/gateway/worker/stub")
        assert disabled_resp.status_code == 503
        assert disabled_resp.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
        assert len(seen) == 5
        assert app.state.traffic_manager.snapshot("worker").tokens >= tokens_before

    records = recorder.list_records()
    assert len(records) == 10
    assert sum(1 for r in records if r.final_outcome == "forwarded") == 5
    assert sum(1 for r in records if r.final_outcome == "rejected") == 5


def test_fastapi_data_plane_deterministic_token_consumption_and_disabled_preserves_tokens():
    clock = FakeClock(100.0)
    cfg = _enabled_config()
    reg = ServiceRegistry.from_config(cfg)
    tm = TrafficManager.from_config(
        service_limits={rec.key: rec.configured_rps_limit for rec in reg.list()},
        max_queue_size=cfg.queue_global_capacity,
        max_per_service_queue=cfg.queue_per_service_cap,
        max_queue_wait_seconds=cfg.queue_max_wait_seconds,
        clock=clock,
    )
    app = create_app(
        config=cfg,
        registry=reg,
        traffic_manager=tm,
        http_transport=httpx.MockTransport(lambda req: httpx.Response(200, content=b"ok")),
    )

    with TestClient(app) as client:
        assert client.get("/gateway/identity/ping").status_code == 200
        assert client.get("/gateway/heavy_compute/ping").status_code == 200
        assert tm.snapshot("identity").tokens == pytest.approx(79.0)
        assert tm.snapshot("heavy_compute").tokens == pytest.approx(19.0)

        reg.set_enabled("identity", False)
        assert client.get("/gateway/identity/ping").status_code == 503
        assert tm.snapshot("identity").tokens == pytest.approx(79.0)


def test_pipeline_queues_admits_rejects_full_and_times_out_with_real_components():
    async def scenario() -> None:
        clock = FakeClock(0.0)
        cfg = _enabled_config(
            queue_global_capacity=10,
            queue_per_service_cap=2,
            queue_max_wait_seconds=1.0,
            service_rps_limits={
                "identity": 1.0,
                "core_api": 60.0,
                "query": 100.0,
                "worker": 30.0,
                "heavy_compute": 20.0,
            },
        )
        reg = ServiceRegistry.from_config(cfg)
        tm = TrafficManager.from_config(
            service_limits={rec.key: rec.configured_rps_limit for rec in reg.list()},
            max_queue_size=cfg.queue_global_capacity,
            max_per_service_queue=cfg.queue_per_service_cap,
            max_queue_wait_seconds=cfg.queue_max_wait_seconds,
            clock=clock,
        )
        recorder = InMemoryLifecycleRecorder()

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"ok")

        async with create_async_client(
            timeout_seconds=3.0, transport=httpx.MockTransport(handler)
        ) as client:
            # 1. Immediate admission drains identity's 1 token.
            r0 = await execute_gateway_request(
                method="GET",
                raw_path="/gateway/identity/work",
                query_string="",
                headers={},
                body=b"",
                request_id="req-0",
                config=cfg,
                registry=reg,
                traffic_manager=tm,
                http_client=client,
                recorder=recorder,
            )
            assert r0.status_code == 200
            assert len(recorder.list_queued_events()) == 0

            # 2. Next 2 requests enter the queue (per-service cap = 2).
            t1 = asyncio.create_task(
                execute_gateway_request(
                    method="GET",
                    raw_path="/gateway/identity/work",
                    query_string="",
                    headers={},
                    body=b"",
                    request_id="req-1",
                    config=cfg,
                    registry=reg,
                    traffic_manager=tm,
                    http_client=client,
                    recorder=recorder,
                )
            )
            t2 = asyncio.create_task(
                execute_gateway_request(
                    method="GET",
                    raw_path="/gateway/identity/work",
                    query_string="",
                    headers={},
                    body=b"",
                    request_id="req-2",
                    config=cfg,
                    registry=reg,
                    traffic_manager=tm,
                    http_client=client,
                    recorder=recorder,
                )
            )
            await asyncio.sleep(0)
            assert tm.queue_depth("identity") == 2
            assert [e.request_id for e in recorder.list_queued_events()] == ["req-1", "req-2"]

            # 3. Eligible other service (query) is NOT head-of-line blocked by identity!
            r_query = await execute_gateway_request(
                method="GET",
                raw_path="/gateway/query/work",
                query_string="",
                headers={},
                body=b"",
                request_id="req-query",
                config=cfg,
                registry=reg,
                traffic_manager=tm,
                http_client=client,
                recorder=recorder,
            )
            assert r_query.status_code == 200

            # 4. 3rd identity request hits QueueFullError -> 503 QUEUE_FULL without queued event.
            with pytest.raises(GatewayError) as exc_full:
                await execute_gateway_request(
                    method="GET",
                    raw_path="/gateway/identity/work",
                    query_string="",
                    headers={},
                    body=b"",
                    request_id="req-full",
                    config=cfg,
                    registry=reg,
                    traffic_manager=tm,
                    http_client=client,
                    recorder=recorder,
                )
            assert (exc_full.value.status_code, exc_full.value.code, exc_full.value.outcome) == (
                503,
                "QUEUE_FULL",
                "rejected",
            )
            assert len(recorder.list_queued_events()) == 2  # req-full was NOT recorded as queued

            # 5. Advance 1.0s -> t1 (oldest FIFO) is admitted, t2 expires at deadline (1.0s).
            clock.advance(1.0)
            tm._queue._run_cycle()

            res1 = await t1
            assert res1.status_code == 200

            with pytest.raises(GatewayError) as exc_timeout:
                await t2
            assert (exc_timeout.value.status_code, exc_timeout.value.code, exc_timeout.value.outcome) == (
                429,
                "RATE_LIMITED",
                "throttled",
            )

            assert tm.queue_depth("identity") == 0

            by_id = {rec.request_id: rec for rec in recorder.list_records()}
            assert (by_id["req-0"].admission_outcome, by_id["req-0"].final_outcome) == ("immediate", "forwarded")
            assert (by_id["req-1"].admission_outcome, by_id["req-1"].final_outcome) == ("queued", "forwarded")
            assert (by_id["req-full"].admission_outcome, by_id["req-full"].final_outcome) == ("rejected", "rejected")
            assert (by_id["req-2"].admission_outcome, by_id["req-2"].final_outcome) == ("queued", "throttled")

        await tm.close()

    asyncio.run(scenario())


def test_policy_update_and_downstream_failures_in_integrated_pipeline():
    async def scenario() -> None:
        cfg = _enabled_config()
        reg = ServiceRegistry.from_config(cfg)
        tm = TrafficManager.from_config(
            {rec.key: rec.configured_rps_limit for rec in reg.list()}
        )
        tracker = PolicyVersionTracker()
        recorder = InMemoryLifecycleRecorder()

        # Adaptive controller reduces heavy_compute from 20.0 -> 5.0 (25% floor).
        applied = apply_policy_proposal(
            PolicyProposal("heavy_compute", 5.0, version=1, reason="high risk"),
            registry=reg,
            traffic_manager=tm,
            version_tracker=tracker,
        )
        assert applied.status == "applied"
        assert tm.snapshot("heavy_compute").tokens == pytest.approx(5.0)

        mode = "5xx"

        def handler(request: httpx.Request) -> httpx.Response:
            if mode == "5xx":
                return httpx.Response(503, content=b"down")
            if mode == "timeout":
                raise httpx.ReadTimeout("timeout", request=request)
            raise httpx.ConnectError("refused", request=request)

        async with create_async_client(
            timeout_seconds=3.0, transport=httpx.MockTransport(handler)
        ) as client:
            # Downstream 5xx is still final_outcome="forwarded".
            r_5xx = await execute_gateway_request(
                method="GET",
                raw_path="/gateway/heavy_compute/work",
                query_string="",
                headers={},
                body=b"",
                request_id="r-5xx",
                config=cfg,
                registry=reg,
                traffic_manager=tm,
                http_client=client,
                recorder=recorder,
            )
            assert r_5xx.status_code == 503

            mode = "timeout"
            with pytest.raises(GatewayError) as exc_to:
                await execute_gateway_request(
                    method="GET",
                    raw_path="/gateway/heavy_compute/work",
                    query_string="",
                    headers={},
                    body=b"",
                    request_id="r-to",
                    config=cfg,
                    registry=reg,
                    traffic_manager=tm,
                    http_client=client,
                    recorder=recorder,
                )
            assert (exc_to.value.status_code, exc_to.value.code) == (504, "DOWNSTREAM_TIMEOUT")

            mode = "connect"
            with pytest.raises(GatewayError) as exc_conn:
                await execute_gateway_request(
                    method="GET",
                    raw_path="/gateway/heavy_compute/work",
                    query_string="",
                    headers={},
                    body=b"",
                    request_id="r-conn",
                    config=cfg,
                    registry=reg,
                    traffic_manager=tm,
                    http_client=client,
                    recorder=recorder,
                )
            assert (exc_conn.value.status_code, exc_conn.value.code) == (502, "DOWNSTREAM_UNREACHABLE")

        by_id = {rec.request_id: rec for rec in recorder.list_records()}
        assert (by_id["r-5xx"].final_outcome, by_id["r-5xx"].status_code) == ("forwarded", 503)
        assert (by_id["r-to"].final_outcome, by_id["r-to"].status_code) == ("failed", 504)
        assert (by_id["r-conn"].final_outcome, by_id["r-conn"].status_code) == ("failed", 502)

        await tm.close()

    asyncio.run(scenario())
