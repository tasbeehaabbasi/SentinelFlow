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
from app.gateway.recorder import InMemoryLifecycleRecorder, utc_now
from app.gateway.registry import ServiceRegistry
from app.gateway.traffic import TrafficManager
from app.main import create_app
from app.monitoring.rolling_window import GatewayRollingWindow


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
            assert seen[-1] == ("GET", f"http://127.0.0.1:{port}/stub?x=1", rid)
            assert 0.0 <= app.state.traffic_manager.snapshot(key).tokens <= (
                app.state.traffic_manager.snapshot(key).capacity
            )

        # Raw percent-encoded traversal must NOT be decoded by Starlette before resolve_route.
        bad_trav = client.get("/gateway/identity/%2e%2e/secret")
        assert bad_trav.status_code == 404
        assert bad_trav.json()["error"]["code"] == "INVALID_ROUTE"

        bad_slash = client.get("/gateway/identity/a%2fb")
        assert bad_slash.status_code == 404
        assert bad_slash.json()["error"]["code"] == "INVALID_ROUTE"

        # Unsupported methods including HEAD/OPTIONS return 405 METHOD_NOT_ALLOWED.
        head_resp = client.head("/gateway/identity/stub")
        assert head_resp.status_code == 405
        assert head_resp.headers.get("X-Request-ID") is not None

        opt_resp = client.options("/gateway/identity/stub")
        assert opt_resp.status_code == 405
        assert opt_resp.json()["error"]["code"] == "METHOD_NOT_ALLOWED"
        assert opt_resp.json()["error"]["requestId"] == opt_resp.headers["X-Request-ID"]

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
    rejected_405 = [r for r in records if r.status_code == 405]
    assert len(rejected_405) == 2
    assert all(
        r.admission_outcome == "rejected"
        and r.final_outcome == "rejected"
        and r.service_key == "identity"
        for r in rejected_405
    )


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
                "QUEUE_TIMEOUT",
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


def test_unsupported_methods_reach_pipeline_record_lifecycle_and_skip_traffic_manager():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.method)
        return httpx.Response(200, content=b"ok")

    cfg = _enabled_config()
    reg = ServiceRegistry.from_config(cfg)
    recorder = InMemoryLifecycleRecorder()
    app = create_app(
        config=cfg,
        registry=reg,
        recorder=recorder,
        http_transport=httpx.MockTransport(handler),
    )

    with TestClient(app) as client:
        tokens_before = app.state.traffic_manager.snapshot("identity").tokens
        for method in ("HEAD", "OPTIONS", "TRACE", "CONNECT", "PURGE", "CUSTOM"):
            rid = str(uuid.uuid4())
            resp = client.request(
                method,
                "/gateway/identity/verify",
                headers={"X-Request-ID": rid},
            )
            assert resp.status_code == 405
            assert resp.headers.get("X-Request-ID") == rid
            if method != "HEAD":
                body = resp.json()
                assert body["error"]["code"] == "METHOD_NOT_ALLOWED"
                assert body["error"]["requestId"] == rid
                assert body["error"]["message"]

        assert app.state.traffic_manager.snapshot("identity").tokens == pytest.approx(
            tokens_before
        )
        assert app.state.traffic_manager.queue_depth("identity") == 0

        # Unknown service precedes method check -> 404 INVALID_ROUTE with service_key=None.
        unknown_resp = client.request("CONNECT", "/gateway/unknown/verify")
        assert unknown_resp.status_code == 404
        assert unknown_resp.json()["error"]["code"] == "INVALID_ROUTE"
        assert unknown_resp.json()["error"]["requestId"] == unknown_resp.headers["X-Request-ID"]

        # Disabled service precedes method check -> 503 SERVICE_UNAVAILABLE with service_key="worker".
        reg.set_enabled("worker", False)
        disabled_resp = client.request("PURGE", "/gateway/worker/jobs")
        assert disabled_resp.status_code == 503
        assert disabled_resp.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
        assert disabled_resp.json()["error"]["requestId"] == disabled_resp.headers["X-Request-ID"]

        # Lowercase method passed directly to pipeline (client libraries normalize 'get' to 'GET').
        async def run_lowercase() -> None:
            with pytest.raises(GatewayError) as ei:
                await execute_gateway_request(
                    method="get",
                    raw_path="/gateway/identity/verify",
                    query_string="",
                    headers={},
                    body=b"",
                    request_id=str(uuid.uuid4()),
                    config=cfg,
                    registry=reg,
                    traffic_manager=app.state.traffic_manager,
                    http_client=app.state.http_client,
                    recorder=recorder,
                )
            assert (ei.value.status_code, ei.value.code, ei.value.outcome) == (
                405,
                "METHOD_NOT_ALLOWED",
                "rejected",
            )

        asyncio.run(run_lowercase())

    assert seen == []
    assert len(recorder.list_queued_events()) == 0
    records = recorder.list_records()
    assert len(records) == 9
    for rec in records[:6]:
        assert (rec.service_key, rec.admission_outcome, rec.final_outcome, rec.status_code) == (
            "identity",
            "rejected",
            "rejected",
            405,
        )
    assert (records[6].service_key, records[6].status_code, records[6].final_outcome) == (
        None,
        404,
        "rejected",
    )
    assert (records[7].service_key, records[7].status_code, records[7].final_outcome) == (
        "worker",
        503,
        "rejected",
    )
    assert (records[8].service_key, records[8].status_code, records[8].final_outcome) == (
        "identity",
        405,
        "rejected",
    )


def test_policy_update_and_downstream_failures_in_integrated_pipeline():
    async def scenario() -> None:
        cfg = _enabled_config()
        reg = ServiceRegistry.from_config(cfg)
        tm = TrafficManager.from_config(
            {rec.key: rec.configured_rps_limit for rec in reg.list()}
        )
        tracker = PolicyVersionTracker()
        recorder = InMemoryLifecycleRecorder()
        window = GatewayRollingWindow()
        recorder.add_consumer(window.on_record)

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
            if mode == "4xx":
                return httpx.Response(400, content=b"invalid")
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
            window_5xx = window.snapshot("heavy_compute")
            assert window_5xx.sample_count == 1
            assert window_5xx.error_rate == pytest.approx(1.0)

            mode = "4xx"
            r_4xx = await execute_gateway_request(
                method="GET",
                raw_path="/gateway/heavy_compute/work",
                query_string="",
                headers={},
                body=b"",
                request_id="r-4xx",
                config=cfg,
                registry=reg,
                traffic_manager=tm,
                http_client=client,
                recorder=recorder,
            )
            assert r_4xx.status_code == 400
            window_with_4xx = window.snapshot("heavy_compute")
            assert window_with_4xx.sample_count == 2
            assert window_with_4xx.error_rate == pytest.approx(0.5)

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
            assert (exc_to.value.status_code, exc_to.value.code) == (504, "UPSTREAM_TIMEOUT")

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
            assert (exc_conn.value.status_code, exc_conn.value.code) == (502, "UPSTREAM_CONNECTION_FAILED")

        by_id = {rec.request_id: rec for rec in recorder.list_records()}
        assert (by_id["r-5xx"].final_outcome, by_id["r-5xx"].status_code) == ("forwarded", 503)
        assert (by_id["r-4xx"].final_outcome, by_id["r-4xx"].status_code) == ("forwarded", 400)
        assert (by_id["r-to"].final_outcome, by_id["r-to"].status_code) == ("failed", 504)
        assert (by_id["r-conn"].final_outcome, by_id["r-conn"].status_code) == ("failed", 502)

        await tm.close()

    asyncio.run(scenario())


def test_unsupported_methods_reach_pipeline_record_lifecycle_and_skip_traffic_manager():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.method)
        return httpx.Response(200, content=b"ok")

    cfg = _enabled_config()
    reg = ServiceRegistry.from_config(cfg)
    recorder = InMemoryLifecycleRecorder()
    app = create_app(
        config=cfg,
        registry=reg,
        recorder=recorder,
        http_transport=httpx.MockTransport(handler),
    )

    with TestClient(app) as client:
        tokens_before = app.state.traffic_manager.snapshot("identity").tokens
        for method in ("HEAD", "OPTIONS", "TRACE", "CONNECT", "PURGE", "CUSTOM"):
            rid = str(uuid.uuid4())
            resp = client.request(
                method,
                "/gateway/identity/verify",
                headers={"X-Request-ID": rid},
            )
            assert resp.status_code == 405
            assert resp.headers.get("X-Request-ID") == rid
            if method != "HEAD":
                body = resp.json()
                assert body["error"]["code"] == "METHOD_NOT_ALLOWED"
                assert body["error"]["requestId"] == rid
                assert body["error"]["message"]

        assert app.state.traffic_manager.snapshot("identity").tokens == pytest.approx(
            tokens_before
        )
        assert app.state.traffic_manager.queue_depth("identity") == 0

        # Unknown service precedes method check -> 404 INVALID_ROUTE with service_key=None.
        unknown_resp = client.request("CONNECT", "/gateway/unknown/verify")
        assert unknown_resp.status_code == 404
        assert unknown_resp.json()["error"]["code"] == "INVALID_ROUTE"
        assert unknown_resp.json()["error"]["requestId"] == unknown_resp.headers["X-Request-ID"]

        # Disabled service precedes method check -> 503 SERVICE_UNAVAILABLE with service_key="worker".
        reg.set_enabled("worker", False)
        disabled_resp = client.request("PURGE", "/gateway/worker/jobs")
        assert disabled_resp.status_code == 503
        assert disabled_resp.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
        assert disabled_resp.json()["error"]["requestId"] == disabled_resp.headers["X-Request-ID"]

        # Lowercase method passed directly to pipeline (client libraries normalize 'get' to 'GET').
        async def run_lowercase() -> None:
            with pytest.raises(GatewayError) as ei:
                await execute_gateway_request(
                    method="get",
                    raw_path="/gateway/identity/verify",
                    query_string="",
                    headers={},
                    body=b"",
                    request_id=str(uuid.uuid4()),
                    config=cfg,
                    registry=reg,
                    traffic_manager=app.state.traffic_manager,
                    http_client=app.state.http_client,
                    recorder=recorder,
                )
            assert (ei.value.status_code, ei.value.code, ei.value.outcome) == (
                405,
                "METHOD_NOT_ALLOWED",
                "rejected",
            )

        asyncio.run(run_lowercase())

    assert seen == []
    assert len(recorder.list_queued_events()) == 0
    records = recorder.list_records()
    assert len(records) == 9
    for rec in records[:6]:
        assert (rec.service_key, rec.admission_outcome, rec.final_outcome, rec.status_code) == (
            "identity",
            "rejected",
            "rejected",
            405,
        )
    assert (records[6].service_key, records[6].status_code, records[6].final_outcome) == (
        None,
        404,
        "rejected",
    )
    assert (records[7].service_key, records[7].status_code, records[7].final_outcome) == (
        "worker",
        503,
        "rejected",
    )
    assert (records[8].service_key, records[8].status_code, records[8].final_outcome) == (
        "identity",
        405,
        "rejected",
    )


class _SignalingRecorder(InMemoryLifecycleRecorder):
    def __init__(self) -> None:
        super().__init__()
        self.queued_event_seen = asyncio.Event()

    def record_queued(
        self,
        request_id: str,
        service_key: str,
        *,
        experiment_id: str | None = None,
        occurred_at=None,
    ) -> None:
        super().record_queued(
            request_id,
            service_key,
            experiment_id=experiment_id,
            occurred_at=occurred_at,
        )
        self.queued_event_seen.set()


class _BlockingAsyncTransport(httpx.AsyncBaseTransport):
    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self._release = asyncio.Event()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.entered.set()
        await self._release.wait()
        return httpx.Response(200, content=b"ok")


def test_queue_wait_cancellation_closes_queued_lifecycle_without_inflating_errors():
    async def scenario() -> None:
        clock = FakeClock(100.0)
        cfg = _enabled_config(
            queue_max_wait_seconds=2.0,
            service_rps_limits={
                "identity": 80.0,
                "core_api": 60.0,
                "query": 100.0,
                "worker": 1.0,
                "heavy_compute": 20.0,
            },
        )
        reg = ServiceRegistry.from_config(cfg)
        tm = TrafficManager.from_config(
            service_limits={rec.key: rec.configured_rps_limit for rec in reg.list()},
            clock=clock,
        )
        recorder = _SignalingRecorder()
        window = GatewayRollingWindow(window_seconds=10.0)

        def ok_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"ok")

        async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as client:
            immediate = await execute_gateway_request(
                method="POST",
                raw_path="/gateway/worker/jobs",
                query_string="",
                headers={},
                body=b"{}",
                request_id="req-immediate",
                config=cfg,
                registry=reg,
                traffic_manager=tm,
                http_client=client,
                recorder=recorder,
            )
            assert immediate.status_code == 200

            task = asyncio.create_task(
                execute_gateway_request(
                    method="POST",
                    raw_path="/gateway/worker/jobs",
                    query_string="",
                    headers={},
                    body=b"{}",
                    request_id="req-queued-cancel",
                    config=cfg,
                    registry=reg,
                    traffic_manager=tm,
                    http_client=client,
                    recorder=recorder,
                )
            )
            await recorder.queued_event_seen.wait()
            assert tm.queue_stats().per_service_depth.get("worker", 0) == 1

            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        assert tm.queue_stats().global_depth == 0
        assert tm.queue_stats().per_service_depth.get("worker", 0) == 0
        assert tm.snapshot("worker").tokens == pytest.approx(0.0)

        queued_events = recorder.list_queued_events()
        assert [ev.request_id for ev in queued_events] == ["req-queued-cancel"]

        records = recorder.list_records()
        cancel_records = [rec for rec in records if rec.request_id == "req-queued-cancel"]
        assert len(cancel_records) == 1
        rec = cancel_records[0]
        assert rec.admission_outcome == "queued"
        assert rec.final_outcome == "rejected"
        assert rec.status_code == 499
        assert rec.queued_at is not None
        assert rec.queue_wait_ms is not None and rec.queue_wait_ms >= 0.0

        # Every queued event has a matching terminal lifecycle record (no orphans).
        terminal_ids = {item.request_id for item in records}
        assert all(ev.request_id in terminal_ids for ev in queued_events)

        for item in records:
            window.on_record(item)
        snap = window.snapshot("worker", now=utc_now())
        assert snap.sample_count == 1
        assert snap.error_rate == pytest.approx(0.0)

        await tm.close()

    asyncio.run(scenario())


def test_forwarding_cancellation_records_single_non_failure_terminal_outcome():
    async def scenario() -> None:
        cfg = _enabled_config()
        reg = ServiceRegistry.from_config(cfg)
        tm = TrafficManager.from_config(
            service_limits={rec.key: rec.configured_rps_limit for rec in reg.list()},
        )
        recorder = InMemoryLifecycleRecorder()
        window = GatewayRollingWindow(window_seconds=10.0)
        transport = _BlockingAsyncTransport()

        async with httpx.AsyncClient(transport=transport) as client:
            task = asyncio.create_task(
                execute_gateway_request(
                    method="POST",
                    raw_path="/gateway/identity/verify",
                    query_string="",
                    headers={},
                    body=b"{}",
                    request_id="req-fwd-cancel",
                    config=cfg,
                    registry=reg,
                    traffic_manager=tm,
                    http_client=client,
                    recorder=recorder,
                )
            )
            await transport.entered.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        assert len(recorder.list_queued_events()) == 0
        records = recorder.list_records()
        assert len(records) == 1
        rec = records[0]
        assert rec.request_id == "req-fwd-cancel"
        assert rec.admission_outcome == "immediate"
        assert rec.final_outcome == "rejected"
        assert rec.status_code == 499
        assert rec.status_code not in (502, 504)

        window.on_record(rec)
        snap = window.snapshot("identity", now=utc_now())
        assert snap.sample_count == 0
        assert snap.error_rate is None

        await tm.close()

    asyncio.run(scenario())


def test_unexpected_exception_records_failed_500_for_rolling_window_and_http_envelope():
    secret_detail = "unexpected-internal-failure-secret"

    class _ExplodingAfterQueueTrafficManager:
        async def acquire(self, service_key, priority, *, on_queued=None):
            if on_queued is not None:
                on_queued()
            raise RuntimeError(secret_detail)

    async def pipeline_scenario() -> None:
        cfg = _enabled_config()
        reg = ServiceRegistry.from_config(cfg)
        recorder = InMemoryLifecycleRecorder()

        # Unexpected exception inside traffic_manager.acquire after queuing.
        with pytest.raises(GatewayError) as acquire_exc:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _req: httpx.Response(200))
            ) as client:
                await execute_gateway_request(
                    method="POST",
                    raw_path="/gateway/worker/jobs",
                    query_string="",
                    headers={},
                    body=b"{}",
                    request_id="req-acquire-boom",
                    config=cfg,
                    registry=reg,
                    traffic_manager=_ExplodingAfterQueueTrafficManager(),
                    http_client=client,
                    recorder=recorder,
                )
        assert (acquire_exc.value.status_code, acquire_exc.value.code, acquire_exc.value.outcome) == (
            500,
            "INTERNAL_ERROR",
            "failed",
        )
        assert secret_detail not in acquire_exc.value.message

        queued_events = recorder.list_queued_events()
        assert [ev.request_id for ev in queued_events] == ["req-acquire-boom"]
        records = recorder.list_records()
        assert len(records) == 1
        assert records[0].admission_outcome == "queued"
        assert records[0].final_outcome == "failed"
        assert records[0].status_code == 500
        assert records[0].queued_at is not None
        assert records[0].queue_wait_ms is not None and records[0].queue_wait_ms >= 0.0

    asyncio.run(pipeline_scenario())

    # Full FastAPI app: 1 successful request + 1 unexpected transport RuntimeError -> 50% error_rate.
    mode = "ok"

    def transport_handler(_request: httpx.Request) -> httpx.Response:
        if mode == "boom":
            raise RuntimeError(secret_detail)
        return httpx.Response(200, content=b"ok")

    cfg = _enabled_config()
    reg = ServiceRegistry.from_config(cfg)
    recorder = InMemoryLifecycleRecorder()
    app = create_app(
        config=cfg,
        registry=reg,
        recorder=recorder,
        http_transport=httpx.MockTransport(transport_handler),
    )

    with TestClient(app) as client:
        ok_resp = client.post("/gateway/identity/verify", json={"x": 1})
        assert ok_resp.status_code == 200

        mode = "boom"
        boom_rid = str(uuid.uuid4())
        boom_resp = client.post(
            "/gateway/identity/verify",
            json={"x": 2},
            headers={"X-Request-ID": boom_rid},
        )
        assert boom_resp.status_code == 500
        assert boom_resp.headers["X-Request-ID"] == boom_rid
        assert boom_resp.json() == {
            "error": {
                "code": "INTERNAL_ERROR",
                "message": "Internal gateway error.",
                "requestId": boom_rid,
                "details": {},
            }
        }
        assert secret_detail not in boom_resp.text

    records = recorder.list_records()
    assert len(records) == 2
    assert (records[0].final_outcome, records[0].status_code) == ("forwarded", 200)
    assert (records[1].request_id, records[1].admission_outcome, records[1].final_outcome, records[1].status_code) == (
        boom_rid,
        "immediate",
        "failed",
        500,
    )

    window = GatewayRollingWindow(window_seconds=10.0)
    for item in records:
        window.on_record(item)
    snap = window.snapshot("identity", now=utc_now())
    assert snap.sample_count == 2
    assert snap.error_rate == pytest.approx(0.5)
    assert snap.rps == pytest.approx(0.2)
