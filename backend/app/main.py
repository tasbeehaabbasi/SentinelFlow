"""FastAPI gateway application factory and lifecycle wiring (Member 1)."""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import logging
from typing import Any, AsyncIterator, Optional

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.routing import Route, request_response

from .common.db import DatabaseConfig, DatabasePool, sanitize_db_error
from .gateway.config import GatewayConfig
from .gateway.errors import (
    INTERNAL_ERROR,
    METHOD_NOT_ALLOWED,
    INVALID_ROUTE,
    INVALID_REQUEST,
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
from .monitoring.collector import MonitoringCollector
from .monitoring.degradation import (
    DegradationOrchestrator,
    LoopbackServiceControlClient,
)
from .monitoring.lifecycle import ExperimentLifecycle
from .monitoring.models import MetricPersistenceSink
from .monitoring.outcomes import ExperimentRequestOutcomeTracker
from .monitoring.persistence import (
    BufferedMetricPersistenceSink,
    MetricSampleWriter,
    UnavailablePersistenceSink,
)
from .monitoring.repositories import (
    ExperimentRepository,
    MetricSampleRepository,
    ServiceRepository,
)
from .monitoring.rolling_window import GatewayRollingWindow
from .monitoring.router import MonitoringApiError, create_monitoring_router
from .monitoring.runner import SubprocessLocustRunner, normalize_gateway_base_url
from .monitoring.sources import (
    DEFAULT_TIMEOUT_SECONDS as DEFAULT_METRICS_TIMEOUT_SECONDS,
    GatewayMetricsSource,
    ServiceMetricsSource,
)
from .predictor.coordinator import (
    EXPECTED_PREDICTOR_MODEL_VERSION,
    PredictionCoordinator,
)
from .predictor.repositories import PredictionRepository
from .read_only_gateway import create_read_only_app, gateway_mode

logger = logging.getLogger(__name__)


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


def _unavailable_queue_depth(_service_key: str) -> int:
    raise RuntimeError("TrafficManager is unavailable")


def create_app(
    *,
    config: Optional[GatewayConfig] = None,
    registry: Optional[ServiceRegistry] = None,
    registry_loader: Optional[RegistryLoader] = None,
    recorder: Optional[LifecycleRecorder] = None,
    traffic_manager: Optional[Any] = None,
    http_transport: Optional[httpx.AsyncBaseTransport] = None,
    metric_writer: Optional[MetricSampleWriter] = None,
    persistence_sink: Optional[MetricPersistenceSink] = None,
    metrics_http_transport: Optional[httpx.AsyncBaseTransport] = None,
    db_config: Optional[DatabaseConfig] = None,
    service_repository: Optional[Any] = None,
    experiment_repository: Optional[Any] = None,
    metric_repository: Optional[Any] = None,
    prediction_repository: Optional[Any] = None,
    predictor_service: Optional[Any] = None,
    control_event_repository: Optional[Any] = None,
    policy_state_repository: Optional[Any] = None,
    locust_runner: Optional[Any] = None,
    degradation_control_client: Optional[Any] = None,
) -> FastAPI:
    """Create the SentinelFlow FastAPI gateway application.

    Mounts the approved data-plane route (`/gateway/{serviceKey}/{downstreamPath}`)
    when `config.data_plane_enabled` is True, alongside control-plane `/api/v1/health`
    and monitoring/persistence lifecycle components.
    """
    if gateway_mode() == "read_only":
        if any(value is not None for value in (
            config, registry, registry_loader, recorder, traffic_manager, http_transport,
            metric_writer, persistence_sink, metrics_http_transport, db_config,
            service_repository, experiment_repository, metric_repository,
            prediction_repository, predictor_service, control_event_repository,
            policy_state_repository, locust_runner, degradation_control_client,
        )):
            raise ValueError("Operational dependencies cannot be injected into read-only mode.")
        return create_read_only_app()

    cfg = config or GatewayConfig.from_env()
    if registry is not None:
        reg = registry
    elif registry_loader is not None:
        reg = ServiceRegistry.from_loader(registry_loader)
    else:
        reg = ServiceRegistry.from_config(cfg)
    rec = recorder or InMemoryLifecycleRecorder()
    policy_tracker = PolicyVersionTracker()
    rolling_window = GatewayRollingWindow()
    outcome_tracker = ExperimentRequestOutcomeTracker()
    add_consumer = getattr(rec, "add_consumer", None)
    if callable(add_consumer):
        add_consumer(rolling_window.on_record)
        add_consumer(outcome_tracker.on_record)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db_pool: Optional[DatabasePool] = None
        repo: Optional[Any] = metric_repository
        prediction_repo: Optional[Any] = prediction_repository
        svc_repo: Optional[Any] = service_repository
        exp_repo: Optional[Any] = experiment_repository
        sink: MetricPersistenceSink
        persistence_reason = "Persistence unavailable: DATABASE_URL is not configured"

        if persistence_sink is not None:
            sink = persistence_sink
        elif metric_writer is not None:
            sink = BufferedMetricPersistenceSink(metric_writer)
        else:
            has_db_env = bool(os.environ.get("DATABASE_URL", "").strip())
            if db_config is not None or has_db_env:
                try:
                    resolved_db_cfg = db_config or DatabaseConfig.from_env()
                    candidate_pool = DatabasePool(resolved_db_cfg)
                    await candidate_pool.create()
                    db_pool = candidate_pool
                except Exception as exc:
                    persistence_reason = sanitize_db_error(exc)
                    db_pool = None
            if db_pool is not None:
                if repo is None:
                    repo = MetricSampleRepository(db_pool.pool)
                if svc_repo is None:
                    svc_repo = ServiceRepository(db_pool.pool)
                if exp_repo is None:
                    exp_repo = ExperimentRepository(db_pool.pool)
                if prediction_repo is None:
                    prediction_repo = PredictionRepository(db_pool.pool)
                sink = BufferedMetricPersistenceSink(repo)
            else:
                sink = UnavailablePersistenceSink(reason=persistence_reason)

        await sink.start()

        client = create_async_client(
            timeout_seconds=cfg.downstream_timeout_seconds,
            transport=http_transport,
        )
        metrics_client = create_async_client(
            timeout_seconds=DEFAULT_METRICS_TIMEOUT_SECONDS,
            transport=metrics_http_transport,
        )
        manager = _init_traffic_manager(cfg, reg, traffic_manager)
        predictor = predictor_service
        dependency_error: Optional[str] = None
        if predictor is None:
            project_root = Path(__file__).resolve().parents[2]
            configured_artifact_dir = os.environ.get(
                "PREDICTOR_ARTIFACT_DIR", ""
            ).strip()
            artifact_dir = (
                Path(configured_artifact_dir).expanduser()
                if configured_artifact_dir
                else project_root / "ml" / "artifacts" / "core-calibrated-20261222"
            )
            if not artifact_dir.is_absolute():
                artifact_dir = project_root / artifact_dir
            try:
                from app.predictor.service import PredictorService

                predictor = PredictorService(artifact_dir=artifact_dir)
            except ImportError as exc:
                dependency_error = f"Optional ML dependency unavailable: {type(exc).__name__}"
                logger.warning("Predictor disabled: %s", dependency_error)
            except Exception as exc:
                dependency_error = f"Predictor initialization failed: {type(exc).__name__}"
                logger.warning("Predictor disabled: %s", dependency_error)

        def mark_prediction_evidence_incomplete(
            experiment_id: Any, reason: str
        ) -> None:
            mark_incomplete = getattr(sink, "mark_evidence_incomplete", None)
            if callable(mark_incomplete):
                mark_incomplete(experiment_id=experiment_id, reason=reason)

        prediction_coordinator = PredictionCoordinator(
            predictor=predictor,
            repository=prediction_repo,
            expected_model_version=EXPECTED_PREDICTOR_MODEL_VERSION,
            dependency_error=dependency_error,
            evidence_incomplete_callback=mark_prediction_evidence_incomplete,
        )
        prediction_coordinator.start()

        # Phase 3+4: Adaptive Controller with Gateway policy enforcement
        from app.controller.controller import AdaptiveController
        from app.controller.engine_models import ControllerConfig
        from app.controller.integration import ControllerIntegration, GatewayPolicyEnforcer
        from app.controller.repositories import (
            ControlEventRepository,
            PolicyStateRepository,
        )

        control_event_repo: Optional[Any] = control_event_repository
        policy_state_repo: Optional[Any] = policy_state_repository
        if db_pool is not None:
            if control_event_repo is None:
                control_event_repo = ControlEventRepository(db_pool.pool)
            if policy_state_repo is None:
                policy_state_repo = PolicyStateRepository(db_pool.pool)

        adaptive_controller = AdaptiveController(
            config=ControllerConfig(evaluation_jitter_tolerance_seconds=0.15),
            registry=reg,
            traffic_manager=manager,
            version_tracker=policy_tracker,
            repository=control_event_repo,
            evidence_incomplete_callback=mark_prediction_evidence_incomplete,
            expected_model_version=EXPECTED_PREDICTOR_MODEL_VERSION,
        )

        # Build the enforcement path only when both the traffic manager and registry
        # are available (required for apply_policy_proposal).
        # Enforcement requires EXPLICIT opt-in via SENTINELFLOW_ADAPTIVE_ENFORCEMENT_ENABLED=true.
        # Default is disabled. Missing or any value other than the exact string "true" means disabled.
        from app.controller.authorization import AutomaticEnforcementGate

        enforcement_gate = AutomaticEnforcementGate.from_env()
        _enforcement_enabled = enforcement_gate.enabled
        if _enforcement_enabled:
            logger.info(
                "Adaptive policy enforcement ENABLED "
                "(SENTINELFLOW_ADAPTIVE_ENFORCEMENT_ENABLED=true). "
                "Controller REDUCE/RECOVER decisions will be forwarded to the Gateway."
            )
        else:
            logger.info(
                "Adaptive policy enforcement DISABLED (proposal-only mode). "
                "Set SENTINELFLOW_ADAPTIVE_ENFORCEMENT_ENABLED=true to enable."
            )

        controller_enforcer: Optional[Any] = None
        if manager is not None:
            controller_enforcer = GatewayPolicyEnforcer(
                registry=reg,
                traffic_manager=manager,
                version_tracker=policy_tracker,
                authorization_gate=enforcement_gate,
            )

        def _resolve_service_key(service_id_uuid: Any) -> Optional[str]:
            """Map a service UUID back to its canonical key via the registry."""
            from app.monitoring.models import CANONICAL_SERVICE_KEYS, service_id_for_key
            for key in CANONICAL_SERVICE_KEYS:
                try:
                    if service_id_for_key(key) == service_id_uuid:
                        return key
                except Exception:
                    pass
            return None

        controller_integration = ControllerIntegration(
            adaptive_controller,
            _resolve_service_key,
            enforcer=controller_enforcer,
            enforcement_enabled=_enforcement_enabled,
            authorization_gate=enforcement_gate,
            control_event_repository=control_event_repo,
            policy_state_repository=policy_state_repo,
            registry=reg,
            traffic_manager=manager,
            evidence_incomplete_callback=mark_prediction_evidence_incomplete,
        )

        # Wire the prediction callback: after a prediction is successfully persisted,
        # the coordinator calls on_prediction_available() on the integration, which
        # schedules controller evaluation and (when authorized) Gateway enforcement.
        prediction_coordinator.set_prediction_callback(
            controller_integration.on_prediction_available
        )
        service_source = ServiceMetricsSource(
            metrics_client,
            timeout_seconds=DEFAULT_METRICS_TIMEOUT_SECONDS,
        )
        queue_depth_fn = (
            manager.queue_depth if manager is not None else _unavailable_queue_depth
        )
        gateway_source = GatewayMetricsSource(rolling_window, queue_depth_fn)
        collector = MonitoringCollector(
            service_source=service_source,
            gateway_source=gateway_source,
            sink=sink,
            targets_provider=reg.list,
            cycle_observer=prediction_coordinator,
        )
        runner = locust_runner if locust_runner is not None else SubprocessLocustRunner()
        control_client = degradation_control_client
        if control_client is None and cfg.internal_control_secret is not None:
            control_client = LoopbackServiceControlClient(
                control_ports=cfg.service_control_ports,
                control_secret=cfg.internal_control_secret,
            )
        degradation_orchestrator = DegradationOrchestrator(
            control_client=control_client,
            registry=reg,
        )
        gateway_base_url = normalize_gateway_base_url(cfg.host, cfg.port)
        experiment_lifecycle: Optional[ExperimentLifecycle] = (
            ExperimentLifecycle(
                repository=exp_repo,
                collector=collector,
                persistence_sink=sink,
                runner=runner,
                degradation_orchestrator=degradation_orchestrator,
                gateway_base_url=gateway_base_url,
                controller_integration=controller_integration,
                outcome_tracker=outcome_tracker,
            )
            if exp_repo is not None
            else None
        )
        if experiment_lifecycle is not None:
            try:
                await experiment_lifecycle.recover_interrupted()
            except Exception:
                pass
            try:
                reconciliation_report = await experiment_lifecycle.reconcile_service_leases()
            except Exception:
                reconciliation_report = {"status": "reconciliation_error"}
        else:
            try:
                reconciliation_report = (
                    await degradation_orchestrator.reconcile_orphaned_leases(
                        repository=None
                    )
                )
            except Exception:
                reconciliation_report = {"status": "reconciliation_error"}

        # Seed PolicyVersionTracker from persisted policy_states and reconcile any
        # orphaned active runtime policy_states left by a prior crash.
        if policy_state_repo is not None:
            try:
                if callable(getattr(policy_state_repo, "list_max_versions", None)):
                    max_versions = await policy_state_repo.list_max_versions()
                    if isinstance(max_versions, dict):
                        for svc_key, max_ver in max_versions.items():
                            if isinstance(svc_key, str) and reg.get(svc_key) is not None:
                                policy_tracker.seed_version(svc_key, max_ver)

                if callable(getattr(policy_state_repo, "list_active", None)):
                    active_rows = await policy_state_repo.list_active()
                    for row in active_rows:
                        svc_key = row.get("serviceKey")
                        svc_rec = reg.get(svc_key) if isinstance(svc_key, str) else None
                        if svc_rec is None:
                            continue
                        raw_ver = row.get("version")
                        if isinstance(raw_ver, int) and not isinstance(raw_ver, bool):
                            policy_tracker.seed_version(svc_rec.key, raw_ver)
                        if row.get("policyType") != "runtime":
                            continue
                        if not callable(getattr(policy_state_repo, "restore_baseline_policy", None)):
                            continue
                        from app.monitoring.models import service_id_for_key
                        next_ver = max(
                            policy_tracker.last_version(svc_rec.key),
                            raw_ver if isinstance(raw_ver, int) and not isinstance(raw_ver, bool) else 0,
                        ) + 1
                        restored = await policy_state_repo.restore_baseline_policy(
                            service_id=service_id_for_key(svc_rec.key),
                            experiment_id=None,
                            version=next_ver,
                            rate_limit_rps=float(svc_rec.configured_rps_limit),
                            priority=str(svc_rec.priority),
                            queue_capacity=cfg.queue_global_capacity,
                        )
                        if restored is not False:
                            policy_tracker.seed_version(svc_rec.key, next_ver)
            except Exception as exc:
                logger.warning("Startup policy_states reconciliation failed: %s", type(exc).__name__)

        app.state.config = cfg
        app.state.registry = reg
        app.state.recorder = rec
        app.state.http_client = client
        app.state.traffic_manager = manager
        app.state.policy_version_tracker = policy_tracker
        app.state.db_pool = db_pool
        app.state.metric_repository = repo
        app.state.service_repository = svc_repo
        app.state.experiment_repository = exp_repo
        app.state.prediction_repository = prediction_repo
        app.state.prediction_coordinator = prediction_coordinator
        app.state.persistence_sink = sink
        app.state.rolling_window = rolling_window
        app.state.outcome_tracker = outcome_tracker
        app.state.metrics_http_client = metrics_client
        app.state.service_metrics_source = service_source
        app.state.gateway_metrics_source = gateway_source
        app.state.monitoring_collector = collector
        app.state.locust_runner = runner
        app.state.degradation_orchestrator = degradation_orchestrator
        app.state.experiment_lifecycle = experiment_lifecycle
        app.state.last_lease_reconciliation = reconciliation_report
        app.state.adaptive_controller = adaptive_controller
        app.state.control_event_repository = control_event_repo
        app.state.policy_state_repository = policy_state_repo
        app.state.controller_integration = controller_integration
        try:
            yield
        finally:
            cleanup_steps = []
            if experiment_lifecycle is not None:
                cleanup_steps.append(experiment_lifecycle.shutdown)
            cleanup_steps.extend(
                [
                    collector.stop,
                    prediction_coordinator.stop,
                    controller_integration.shutdown,
                    sink.stop,
                    metrics_client.aclose,
                ]
            )
            if db_pool is not None:
                cleanup_steps.append(db_pool.close)
            if manager is not None:
                cleanup_steps.append(manager.close)
            cleanup_steps.append(client.aclose)

            for step in cleanup_steps:
                try:
                    await step()
                except Exception:
                    pass

    app = FastAPI(
        title="SentinelFlow Gateway",
        version="0.1.0",
        lifespan=lifespan,
    )

    @app.exception_handler(MonitoringApiError)
    async def _handle_monitoring_api_error(
        request: Request, exc: MonitoringApiError
    ) -> JSONResponse:
        request_id = _extract_request_id(request, cfg)
        headers = (
            {cfg.request_id_header: request_id} if cfg.request_id_header_enabled else None
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=error_envelope(exc.code, exc.message, request_id, exc.details),
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def _handle_request_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        request_id = _extract_request_id(request, cfg)
        headers = (
            {cfg.request_id_header: request_id} if cfg.request_id_header_enabled else None
        )
        return JSONResponse(
            status_code=400,
            content=error_envelope(
                "VALIDATION_ERROR",
                "Invalid request parameters or payload.",
                request_id,
                {"errors": len(exc.errors())},
            ),
            headers=headers,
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
        status_code = exc.status_code
        if exc.status_code == 404:
            code = INVALID_ROUTE
            message = "Route not found."
        elif exc.status_code == 405:
            code = METHOD_NOT_ALLOWED
            message = GatewayError(METHOD_NOT_ALLOWED).message
        elif exc.status_code == 400:
            code = INVALID_REQUEST
            message = GatewayError(INVALID_REQUEST).message
        else:
            code = INTERNAL_ERROR
            message = GatewayError(INTERNAL_ERROR).message
            status_code = 500
        headers = (
            {cfg.request_id_header: request_id} if cfg.request_id_header_enabled else None
        )
        return JSONResponse(
            status_code=status_code,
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
        collector = getattr(request.app.state, "monitoring_collector", None)
        rw = getattr(request.app.state, "rolling_window", None)
        monitoring_status = (
            "healthy" if (collector is not None and rw is not None) else "unavailable"
        )
        sink = getattr(request.app.state, "persistence_sink", None)
        prediction_coordinator = getattr(
            request.app.state, "prediction_coordinator", None
        )
        if sink is None or isinstance(sink, UnavailablePersistenceSink):
            persistence_status = "unavailable"
        else:
            p_status = sink.status()
            if p_status.evidence_incomplete or p_status.last_error is not None:
                persistence_status = "degraded"
            else:
                persistence_status = "healthy"
        payload = {
            "status": "healthy" if traffic_ready else "degraded",
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "components": {
                "gateway": "healthy",
                "registry": "healthy",
                "trafficManager": "healthy" if traffic_ready else "unavailable",
                "monitoring": monitoring_status,
                "persistence": persistence_status,
                "predictor": (
                    "healthy"
                    if prediction_coordinator is not None
                    and prediction_coordinator.ready
                    else "unavailable"
                ),
            },
            "predictionEvidence": (
                prediction_coordinator.stats()
                if prediction_coordinator is not None
                else None
            ),
            "serviceCount": len(reg.list()),
            "dataPlaneRouteMounted": cfg.data_plane_enabled,
            "adaptiveController": (
                getattr(request.app.state, "adaptive_controller", None).stats()
                if getattr(request.app.state, "adaptive_controller", None) is not None
                else None
            ),
            "controllerIntegration": (
                getattr(request.app.state, "controller_integration", None).stats()
                if getattr(request.app.state, "controller_integration", None) is not None
                else None
            ),
            "adaptivePolicyEnforcement": (
                getattr(request.app.state, "controller_integration", None).stats()["authorization"]
                if getattr(request.app.state, "controller_integration", None) is not None
                else {"enabled": False, "mode": "proposal-only"}
            ),
        }
        return JSONResponse(status_code=200, content=payload)

    app.include_router(create_monitoring_router())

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

            active_collector = getattr(request.app.state, "monitoring_collector", None)
            active_exp_id = (
                active_collector.active_experiment_id
                if active_collector is not None
                else None
            )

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
                    experiment_id=str(active_exp_id) if active_exp_id is not None else None,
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
