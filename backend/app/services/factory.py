"""FastAPI app factory for the simulated SentinelFlow microservices.

Every service exposes /health, /metrics, /status, GET+POST /work, plus the
service-specific workload routes declared in its profile. There is no control
or failure-injection endpoint: degradation comes only from configuration,
the documented schedule, and load-induced saturation.
"""
import asyncio
from contextlib import asynccontextmanager
import os
from typing import AsyncIterator, Awaitable, Callable, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .control import InternalControlServer
from .profiles import ServiceProfile
from .simulation import ServiceSimulator

SleepFn = Callable[[float], Awaitable[None]]

COMMON_WORKLOAD_ROUTES = (("GET", "/work"), ("POST", "/work"))


def create_service_app(
    profile: ServiceProfile,
    simulator: Optional[ServiceSimulator] = None,
    sleep_fn: SleepFn = asyncio.sleep,
    *,
    control_secret: Optional[str] = None,
    enable_control_server: Optional[bool] = None,
) -> FastAPI:
    sim = simulator if simulator is not None else ServiceSimulator(profile)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        raw_secret = (
            control_secret
            if control_secret is not None
            else (
                profile.control_secret
                if profile.control_secret is not None
                else os.environ.get("SENTINELFLOW_INTERNAL_CONTROL_SECRET")
            )
        )
        should_start_control = (
            enable_control_server
            if enable_control_server is not None
            else (raw_secret is not None)
        )
        control_server: Optional[InternalControlServer] = None
        if should_start_control:
            if profile.control_port is None:
                raise ValueError(
                    f"Service {profile.key!r} cannot start internal control without control_port."
                )
            control_server = InternalControlServer(
                simulator=sim,
                service_key=profile.key,
                control_port=profile.control_port,
                control_secret=raw_secret or "",
            )
            await control_server.start()
        app.state.control_server = control_server
        try:
            yield
        finally:
            if control_server is not None:
                await control_server.stop()

    app = FastAPI(
        title=f"SentinelFlow {profile.name} (simulated)",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.profile = profile
    app.state.simulator = sim
    app.state.control_server = None

    async def health():
        payload = sim.get_health_snapshot()
        code = 200 if payload["status"] == "healthy" else 503
        return JSONResponse(payload, status_code=code)

    async def metrics():
        return JSONResponse(sim.get_metrics_snapshot())

    async def status():
        return JSONResponse(sim.get_status_snapshot())

    app.add_api_route(profile.health_endpoint, health, methods=["GET"], name="health")
    app.add_api_route(profile.metrics_endpoint, metrics, methods=["GET"], name="metrics")
    app.add_api_route("/status", status, methods=["GET"], name="status")

    def make_workload_handler(route_label: str):
        async def workload(request: Request):
            # Body is optional and ignored: this is a simulation, not a business API.
            await request.body()
            result = await sim.execute_workload(sleep_fn=sleep_fn)
            request_id = request.headers.get("x-request-id")
            payload = {
                "serviceKey": profile.key,
                "route": route_label,
                "status": "error" if result.is_error else "ok",
                "durationMs": result.duration_ms,
                "degraded": result.degraded_active,
                "saturated": result.saturated,
            }
            headers = None
            if request_id:
                payload["requestId"] = request_id
                headers = {"X-Request-ID": request_id}
            return JSONResponse(payload, status_code=result.status_code, headers=headers)

        return workload

    for method, path in (*COMMON_WORKLOAD_ROUTES, *profile.workload_routes):
        app.add_api_route(
            path,
            make_workload_handler(path),
            methods=[method],
            name=f"workload_{method.lower()}_{path.strip('/')}",
        )

    return app