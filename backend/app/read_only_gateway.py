"""Isolated historical-read gateway. No operational lifespan components are created."""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import re
from typing import AsyncIterator, Mapping

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .common.read_only_db import ReadOnlyDatabaseConfig, ReadOnlyDatabaseError, ReadOnlyPool
from .gateway.errors import error_envelope
from .gateway.request_id import resolve_request_id
from .monitoring.repositories import ExperimentRepository, MetricSampleRepository, ServiceRepository
from .monitoring.persistence import UnavailablePersistenceSink
from .monitoring.router import MonitoringApiError, create_monitoring_router
from .predictor.repositories import PredictionRepository


def gateway_mode(env: Mapping[str, str] | None = None) -> str:
    source = os.environ if env is None else env
    mode = source.get("SENTINELFLOW_GATEWAY_MODE", "normal")
    if mode not in ("normal", "read_only"):
        raise ValueError("SENTINELFLOW_GATEWAY_MODE must be normal or read_only.")
    return mode


# Full path matches keep operational GETs, future routes and documentation closed.
_READ_PATHS = tuple(re.compile(pattern) for pattern in (
    r"/api/v1/health",
    r"/api/v1/experiments",
    r"/api/v1/experiments/[^/]+",
    r"/api/v1/experiments/[^/]+/(?:results|metrics|predictions|control-events)",
    r"/api/v1/metrics/latest",
    r"/api/v1/services/[^/]+/metrics",
    r"/api/v1/predictions/latest",
    r"/api/v1/control-events",
))


class HistoricalReadGuard:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] == "http" and not (
            scope["method"] == "GET" and any(p.fullmatch(scope["path"]) for p in _READ_PATHS)
        ):
            response = JSONResponse(
                status_code=403,
                content=error_envelope(
                    "READ_ONLY_MODE", "Operation is unavailable in read-only mode.",
                    resolve_request_id(None),
                ),
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def create_read_only_app() -> FastAPI:
    if os.environ.get("SENTINELFLOW_ADAPTIVE_ENFORCEMENT_ENABLED", "").strip() == "true":
        raise ReadOnlyDatabaseError("Adaptive enforcement must be disabled in read-only mode.")
    db_config = ReadOnlyDatabaseConfig.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        pool = ReadOnlyPool(db_config)
        await pool.open()
        try:
            app.state.read_only_pool = pool
            # Historical responses cannot attest to the state of a live writer.
            # This inert sink is never started, submitted to, or flushed.
            app.state.persistence_sink = UnavailablePersistenceSink(reason="Read-only mode")
            app.state.experiment_repository = ExperimentRepository(pool)
            app.state.metric_repository = MetricSampleRepository(pool)
            app.state.service_repository = ServiceRepository(pool)
            app.state.prediction_repository = PredictionRepository(pool)
            from .controller.repositories import ControlEventRepository
            app.state.control_event_repository = ControlEventRepository(pool)
            app.state.predictor_ready = False
            try:
                from .predictor.service import PredictorService
                root = Path(__file__).resolve().parents[2]
                configured_artifact = os.environ.get("PREDICTOR_ARTIFACT_DIR", "").strip()
                artifact = (Path(configured_artifact).expanduser() if configured_artifact else
                            root / "ml/artifacts/core-calibrated-20261222")
                if not artifact.is_absolute():
                    artifact = root / artifact
                app.state.predictor_ready = PredictorService(artifact_dir=artifact).is_ready
            except Exception:
                app.state.predictor_ready = False
            yield
        finally:
            await pool.close()

    app = FastAPI(title="SentinelFlow Gateway", version="0.1.0", lifespan=lifespan)
    app.add_middleware(HistoricalReadGuard)
    app.include_router(create_monitoring_router())

    @app.exception_handler(MonitoringApiError)
    async def monitoring_error(request: Request, exc: MonitoringApiError):
        return JSONResponse(status_code=exc.status_code, content=error_envelope(
            exc.code, exc.message, resolve_request_id(None), exc.details))

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        return JSONResponse(status_code=400, content=error_envelope(
            "VALIDATION_ERROR", "Invalid request parameters or payload.",
            resolve_request_id(None), {"errors": len(exc.errors())}))

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        return JSONResponse(status_code=exc.status_code, content=error_envelope(
            "INVALID_ROUTE", "Route not found.", resolve_request_id(None)))

    @app.get("/api/v1/health")
    async def health(request: Request):
        connected = False
        latest = None
        try:
            async with request.app.state.read_only_pool.acquire() as conn:
                latest = await conn.fetchval("SELECT max(observed_at) FROM public.metric_samples")
                connected = True
        except Exception:
            pass
        now = datetime.now(timezone.utc)
        age = (now - latest).total_seconds() if latest is not None else None
        freshness = ("unavailable" if not connected else "empty" if age is None else
                     "recent" if 0 <= age <= 10 else "stale" if age > 10 else "future")
        return {
            "status": "healthy" if connected else "degraded",
            "timestamp": now.isoformat().replace("+00:00", "Z"),
            "operatingMode": "READ_ONLY",
            "components": {
                "gateway": "healthy", "database": "connected" if connected else "unavailable",
                "databaseReadOnlyProtection": "verified" if connected else "unavailable",
                "predictor": "healthy" if request.app.state.predictor_ready else "unavailable",
                "monitoring": "historical_reads" if connected else "unavailable",
                "liveCollection": "disabled", "experimentExecution": "disabled",
                "controllerDispatch": "disabled", "adaptiveEnforcement": "disabled",
            },
            "telemetry": {
                "latestObservedAt": latest.isoformat().replace("+00:00", "Z") if latest else None,
                "freshness": freshness, "live": False,
            },
            "dataPlaneRouteMounted": False,
            "adaptivePolicyEnforcement": {"enabled": False, "mode": "read-only"},
        }

    return app
