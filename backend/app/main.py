"""FastAPI gateway application factory and lifecycle wiring (Member 1)."""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Optional

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .gateway.config import GatewayConfig
from .gateway.errors import (
    ROUTE_NOT_FOUND,
    GatewayError,
    error_envelope,
    map_exception_to_gateway_error,
)
from .gateway.forwarding import create_async_client
from .gateway.policy import PolicyVersionTracker
from .gateway.recorder import InMemoryLifecycleRecorder, LifecycleRecorder
from .gateway.registry import RegistryLoader, ServiceRegistry
from .gateway.request_id import resolve_request_id
from .gateway.traffic_port import (
    TRAFFIC_PACKAGE_AVAILABLE,
    ServicePriority,
    TrafficManager,
)


def _init_traffic_manager(
    config: GatewayConfig,
    registry: ServiceRegistry,
    injected: Optional[Any],
) -> Optional[Any]:
    if injected is not None:
        return injected
    if not TRAFFIC_PACKAGE_AVAILABLE or TrafficManager is None:
        return None
    manager = TrafficManager.from_config(
        global_queue_capacity=config.queue_global_capacity,
        per_service_queue_cap=config.queue_per_service_cap,
        queue_max_wait_seconds=config.queue_max_wait_seconds,
    )
    for rec in registry.list():
        manager.register_service(
            rec.key,
            rec.configured_rps_limit,
            ServicePriority.coerce(rec.priority),
        )
    return manager


def _extract_request_id(request: Request, config: GatewayConfig) -> str:
    if config.request_id_header_enabled:
        return resolve_request_id(request.headers.get(config.request_id_header))
    return resolve_request_id(None)


def create_app(
    *,
    config: Optional[GatewayConfig] = None,
    registry: Optional[ServiceRegistry] = None,
    registry_loader: Optional[RegistryLoader] = None,
    recorder: Optional[LifecycleRecorder] = None,
    traffic_manager: Optional[Any] = None,
    http_transport: Optional[httpx.AsyncBaseTransport] = None,
) -> FastAPI:
    """Create the SentinelFlow FastAPI gateway application.

    Note: The data-plane route (/gateway/{serviceKey}/...) is # PENDING APPROVAL
    and is intentionally NOT mounted on this app until team approval is recorded.
    """
    cfg = config or GatewayConfig.from_env()
    if registry is not None:
        reg = registry
    elif registry_loader is not None:
        reg = ServiceRegistry.from_loader(registry_loader)
    else:
        reg = ServiceRegistry.from_config(cfg)
    rec = recorder or InMemoryLifecycleRecorder()
    policy_tracker = PolicyVersionTracker()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        client = create_async_client(
            timeout_seconds=cfg.downstream_timeout_seconds,
            transport=http_transport,
        )
        manager = _init_traffic_manager(cfg, reg, traffic_manager)
        app.state.config = cfg
        app.state.registry = reg
        app.state.recorder = rec
        app.state.http_client = client
        app.state.traffic_manager = manager
        app.state.policy_version_tracker = policy_tracker
        try:
            yield
        finally:
            if manager is not None:
                await manager.close()
            await client.aclose()

    app = FastAPI(
        title="SentinelFlow Gateway",
        version="0.1.0",
        lifespan=lifespan,
    )

    @app.exception_handler(GatewayError)
    async def _handle_gateway_error(request: Request, exc: GatewayError) -> JSONResponse:
        request_id = _extract_request_id(request, cfg)
        headers = (
            {cfg.request_id_header: request_id} if cfg.request_id_header_enabled else None
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=exc.to_envelope(request_id),
            headers=headers,
        )

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_exception(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        request_id = _extract_request_id(request, cfg)
        code = ROUTE_NOT_FOUND if exc.status_code == 404 else "HTTP_ERROR"
        message = "Route not found." if exc.status_code == 404 else "Request failed."
        headers = (
            {cfg.request_id_header: request_id} if cfg.request_id_header_enabled else None
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=error_envelope(code, message, request_id),
            headers=headers,
        )

    @app.exception_handler(Exception)
    async def _handle_unexpected_exception(request: Request, exc: Exception) -> JSONResponse:
        mapped = map_exception_to_gateway_error(exc)
        request_id = _extract_request_id(request, cfg)
        headers = (
            {cfg.request_id_header: request_id} if cfg.request_id_header_enabled else None
        )
        return JSONResponse(
            status_code=mapped.status_code,
            content=mapped.to_envelope(request_id),
            headers=headers,
        )

    @app.get("/api/v1/health")
    async def get_health(request: Request) -> JSONResponse:
        manager = getattr(request.app.state, "traffic_manager", None)
        traffic_ready = manager is not None
        payload = {
            "status": "healthy" if traffic_ready else "degraded",
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "components": {
                "gateway": "healthy",
                "registry": "healthy",
                "trafficManager": "healthy" if traffic_ready else "unavailable",
            },
            "serviceCount": len(reg.list()),
            "dataPlaneRouteMounted": False,  # PENDING APPROVAL
        }
        return JSONResponse(status_code=200, content=payload)

    return app


app = create_app()
