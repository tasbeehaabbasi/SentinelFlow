"""FastAPI gateway application factory and lifecycle wiring (Member 1)."""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Optional

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.routing import Route, request_response

from .gateway.config import GatewayConfig
from .gateway.errors import (
    METHOD_NOT_ALLOWED,
    ROUTE_NOT_FOUND,
    GatewayError,
    error_envelope,
    map_exception_to_gateway_error,
)
from .gateway.forwarding import create_async_client
from .gateway.pipeline import execute_gateway_request
from .gateway.policy import PolicyVersionTracker
from .gateway.recorder import InMemoryLifecycleRecorder, LifecycleRecorder
from .gateway.registry import RegistryLoader, ServiceRegistry
from .gateway.request_id import resolve_request_id
from .gateway.traffic_port import (
    TRAFFIC_PACKAGE_AVAILABLE,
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
    service_limits = {
        rec.key: rec.configured_rps_limit for rec in registry.list()
    }
    return TrafficManager.from_config(
        service_limits=service_limits,
        max_queue_size=config.queue_global_capacity,
        max_per_service_queue=config.queue_per_service_cap,
        max_queue_wait_seconds=config.queue_max_wait_seconds,
    )


def _extract_request_id(request: Request, config: GatewayConfig) -> str:
    existing = getattr(request.state, "request_id", None)
    if existing:
        return str(existing)
    if config.request_id_header_enabled:
        return resolve_request_id(request.headers.get(config.request_id_header))
    return resolve_request_id(None)


class _MethodAgnosticRouteEndpoint:
    """ASGI endpoint wrapper so Starlette Route keeps methods=None for all HTTP verbs."""

    def __init__(self, handler: Any) -> None:
        self._app = request_response(handler)

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        await self._app(scope, receive, send)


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

    Mounts the approved data-plane route (`/gateway/{serviceKey}/{downstreamPath}`)
    when `config.data_plane_enabled` is True, alongside control-plane `/api/v1/health`.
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
        if exc.status_code == 404:
            code = ROUTE_NOT_FOUND
            message = "Route not found."
        elif exc.status_code == 405:
            code = METHOD_NOT_ALLOWED
            message = GatewayError(METHOD_NOT_ALLOWED).message
        else:
            code = "HTTP_ERROR"
            message = "Request failed."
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
            "dataPlaneRouteMounted": cfg.data_plane_enabled,
        }
        return JSONResponse(status_code=200, content=payload)

    if cfg.data_plane_enabled:
        prefix_base = cfg.data_plane_prefix.rstrip("/")

        async def _handle_data_plane(request: Request) -> Response:
            raw_bytes = request.scope.get("raw_path")
            if isinstance(raw_bytes, (bytes, bytearray)) and raw_bytes:
                raw_path = raw_bytes.decode("latin-1")
            else:
                raw_path = request.url.path
            query_bytes = request.scope.get("query_string", b"")
            query_string = (
                query_bytes.decode("latin-1")
                if isinstance(query_bytes, (bytes, bytearray))
                else str(query_bytes)
            )
            request_id = _extract_request_id(request, cfg)
            request.state.request_id = request_id
            body = await request.body()
            raw_headers = request.scope.get("headers") or []
            header_pairs = [
                (k.decode("latin-1"), v.decode("latin-1")) for k, v in raw_headers
            ]

            try:
                forwarded = await execute_gateway_request(
                    method=request.method,
                    raw_path=raw_path,
                    query_string=query_string,
                    headers=header_pairs,
                    body=body,
                    request_id=request_id,
                    config=cfg,
                    registry=reg,
                    traffic_manager=getattr(request.app.state, "traffic_manager", None),
                    http_client=request.app.state.http_client,
                    recorder=rec,
                )
            except GatewayError as exc:
                headers = (
                    {cfg.request_id_header: request_id}
                    if cfg.request_id_header_enabled
                    else None
                )
                return JSONResponse(
                    status_code=exc.status_code,
                    content=exc.to_envelope(request_id),
                    headers=headers,
                )

            response = Response(content=forwarded.body, status_code=forwarded.status_code)
            for name, value in forwarded.headers:
                response.headers.append(name, value)
            return response

        endpoint = _MethodAgnosticRouteEndpoint(_handle_data_plane)
        app.router.routes.append(
            Route(prefix_base, endpoint=endpoint, methods=None, include_in_schema=False)
        )
        app.router.routes.append(
            Route(
                f"{prefix_base}/{{downstream_path:path}}",
                endpoint=endpoint,
                methods=None,
                include_in_schema=False,
            )
        )

    return app


app = create_app()
