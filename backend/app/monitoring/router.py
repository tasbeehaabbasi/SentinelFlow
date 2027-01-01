"""REST API routes for monitoring metrics and experiment management (M4/M5).

Implements `BACKEND_SCHEMA.md` §4.2 and §4.3 endpoints, including runner-backed
`/start` and `/stop` experiment lifecycle endpoints.
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
import json
from typing import Any, Dict, Iterable, List, Optional
from uuid import UUID

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app.monitoring.models import (
    CANONICAL_SERVICE_KEYS,
    TERMINAL_EXPERIMENT_STATUSES,
    VALID_EXPERIMENT_STATUSES,
    VALID_POLICY_MODES,
    VALID_SCENARIO_KEYS,
    ExperimentCreateInput,
    ExperimentRecord,
    MetricSampleRecord,
    PersistedService,
    PersistenceStatus,
    service_id_for_key,
)
from app.monitoring.lifecycle import (
    ExperimentLifecycleStartupError,
    ExperimentLifecycleStopError,
)
from app.monitoring.persistence import UnavailablePersistenceSink
from app.monitoring.repositories import (
    ActiveExperimentConflictError,
    DEFAULT_EXPERIMENTS_LIMIT,
    DEFAULT_LIST_LIMIT,
    ExperimentNotFoundError,
    InvalidExperimentTransitionError,
    MAX_EXPERIMENTS_LIMIT,
    MAX_LIST_LIMIT,
    VALID_METRIC_SOURCES,
    VALID_TELEMETRY_SCOPES,
)
from app.gateway.policy import PolicyProposal, validate_policy_proposal


class MonitoringApiError(Exception):
    """Domain error mapped to the `BACKEND_SCHEMA.md` §5.5 error envelope."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = dict(details) if details else {}


def _format_utc_z(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_uuid(raw: str, field_name: str) -> UUID:
    try:
        return UUID(raw.strip())
    except (ValueError, AttributeError) as exc:
        raise MonitoringApiError(
            400,
            "VALIDATION_ERROR",
            f"Invalid UUID for {field_name}.",
            details={"field": field_name},
        ) from exc


def _parse_utc_iso_param(raw: Optional[str], field_name: str) -> Optional[datetime]:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        raise MonitoringApiError(
            400,
            "VALIDATION_ERROR",
            f"{field_name} must be a non-empty UTC ISO-8601 timestamp.",
            details={"field": field_name},
        )
    normalized = cleaned[:-1] + "+00:00" if cleaned.endswith(("Z", "z")) else cleaned
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise MonitoringApiError(
            400,
            "VALIDATION_ERROR",
            f"{field_name} is not a valid ISO-8601 timestamp.",
            details={"field": field_name},
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise MonitoringApiError(
            400,
            "VALIDATION_ERROR",
            f"{field_name} must include a timezone offset or trailing Z.",
            details={"field": field_name},
        )
    return parsed.astimezone(timezone.utc)


def _parse_time_range(
    from_raw: Optional[str], to_raw: Optional[str]
) -> tuple[Optional[datetime], Optional[datetime]]:
    from_dt = _parse_utc_iso_param(from_raw, "from")
    to_dt = _parse_utc_iso_param(to_raw, "to")
    if from_dt is not None and to_dt is not None and from_dt > to_dt:
        raise MonitoringApiError(
            400,
            "VALIDATION_ERROR",
            "'from' timestamp must be <= 'to' timestamp.",
            details={"field": "from"},
        )
    return from_dt, to_dt


def _parse_limit(raw: Optional[int], *, default: int, max_limit: int) -> int:
    if raw is None:
        return default
    if raw < 1 or raw > max_limit:
        raise MonitoringApiError(
            400,
            "VALIDATION_ERROR",
            f"limit must be between 1 and {max_limit}.",
            details={"field": "limit"},
        )
    return raw


def _serialize_sample(sample: MetricSampleRecord) -> Dict[str, Any]:
    return {
        "experimentId": str(sample.experiment_id) if sample.experiment_id else None,
        "serviceId": str(sample.service_id) if sample.service_id else None,
        "source": sample.source,
        "observedAt": _format_utc_z(sample.observed_at),
        "windowStart": _format_utc_z(sample.window_start),
        "windowEnd": _format_utc_z(sample.window_end),
        "cpu": sample.cpu,
        "latencyMs": sample.latency_ms,
        "rps": sample.rps,
        "errorRate": sample.error_rate,
        "queueDepth": sample.queue_depth,
        "sampleCount": sample.sample_count,
        "isStale": sample.is_stale,
        "metadata": sample.metadata,
    }


def _serialize_prediction(prediction: Any) -> Dict[str, Any]:
    """Return only the public prediction fields in BACKEND_SCHEMA.md §5.3."""
    return prediction.to_api_dict()


def _serialize_service_view(
    service: PersistedService, samples: List[MetricSampleRecord], request: Request
) -> Dict[str, Any]:
    """Combine persisted configuration and observations with any live gateway limit."""
    matching = [sample for sample in samples if sample.service_id == service.id]
    latest = max(matching, key=lambda sample: sample.observed_at, default=None)
    age = (datetime.now(timezone.utc) - latest.observed_at).total_seconds() if latest else None
    manager = getattr(request.app.state, "traffic_manager", None)
    registry = getattr(request.app.state, "registry", None)
    active_limit = None
    if manager is not None and registry is not None and registry.get(service.key) is not None:
        active_limit = manager.snapshot(service.key).refill_rate
    return {
        "id": str(service.id), "key": service.key, "name": service.name,
        "baseUrl": service.base_url, "healthEndpoint": service.health_endpoint,
        "metricsEndpoint": service.metrics_endpoint, "priority": service.priority,
        "enabled": service.enabled, "configuredRpsLimit": service.configured_rps_limit,
        "activeRpsLimit": active_limit,
        # A metric sample does not establish current service readiness.
        "healthStatus": "unknown", "lastObservedAt": _format_utc_z(latest.observed_at) if latest else None,
        "metricsStale": latest is None or latest.is_stale or age is None or not 0 <= age <= 3,
    }


def _serialize_experiment(exp: ExperimentRecord) -> Dict[str, Any]:
    return {
        "id": str(exp.id),
        "name": exp.name,
        "scenarioKey": exp.scenario_key,
        "policyMode": exp.policy_mode,
        "status": exp.status,
        "configuration": exp.configuration,
        "trafficConfig": exp.traffic_config,
        "runnerId": exp.runner_id,
        "startedAt": _format_utc_z(exp.started_at),
        "endedAt": _format_utc_z(exp.ended_at),
        "createdAt": _format_utc_z(exp.created_at),
        "summary": exp.summary,
        "failureReason": exp.failure_reason,
    }


def _build_service_profiles_snapshot(services: Iterable[Any]) -> Dict[str, Dict[str, Any]]:
    """Build and validate the canonical five-service profile snapshot for an experiment."""
    snapshot: Dict[str, Dict[str, Any]] = {}
    valid_priorities = ("critical", "normal", "background")
    for svc in services:
        key = getattr(svc, "key", None)
        if not isinstance(key, str) or key not in CANONICAL_SERVICE_KEYS:
            continue
        if key in snapshot:
            raise MonitoringApiError(
                503,
                "SERVICE_PROFILES_INVALID",
                f"Duplicate service profile for '{key}'.",
            )
        priority = getattr(svc, "priority", None)
        enabled = getattr(svc, "enabled", None)
        rps_limit = getattr(svc, "configured_rps_limit", None)
        if (
            priority not in valid_priorities
            or not isinstance(enabled, bool)
            or isinstance(rps_limit, bool)
            or not isinstance(rps_limit, (int, float))
            or not math.isfinite(float(rps_limit))
            or float(rps_limit) <= 0
        ):
            raise MonitoringApiError(
                503,
                "SERVICE_PROFILES_INVALID",
                f"Invalid service profile configuration for '{key}'.",
            )
        snapshot[key] = {
            "priority": str(priority),
            "enabled": enabled,
            "configuredRpsLimit": float(rps_limit),
        }

    missing = [key for key in CANONICAL_SERVICE_KEYS if key not in snapshot]
    if missing:
        raise MonitoringApiError(
            503,
            "SERVICE_PROFILES_UNAVAILABLE",
            f"Incomplete service profiles; missing: {', '.join(missing)}.",
        )
    return {key: snapshot[key] for key in CANONICAL_SERVICE_KEYS}


def _require_repo(request: Request, attr_name: str, label: str) -> Any:
    repo = getattr(request.app.state, attr_name, None)
    if repo is None:
        raise MonitoringApiError(
            503,
            "PERSISTENCE_UNAVAILABLE",
            f"{label} is unavailable because database persistence is not configured.",
        )
    return repo


def _require_experiment_lifecycle(request: Request) -> Any:
    lifecycle = getattr(request.app.state, "experiment_lifecycle", None)
    if lifecycle is None:
        raise MonitoringApiError(
            503,
            "PERSISTENCE_UNAVAILABLE",
            "Experiment lifecycle is unavailable because database persistence is not configured.",
        )
    return lifecycle


def _sink_status(
    request: Request,
    experiment_id: Optional[UUID] = None,
) -> Optional[PersistenceStatus]:
    sink = getattr(request.app.state, "persistence_sink", None)
    if sink is None:
        return None
    if experiment_id is not None:
        scoped_status = getattr(sink, "status_for_experiment", None)
        if callable(scoped_status):
            return scoped_status(experiment_id)
    return sink.status()


def _collector_incomplete_for_experiment(
    request: Request,
    exp_id: Optional[UUID],
) -> bool:
    collector = getattr(request.app.state, "monitoring_collector", None)
    if collector is None:
        return False
    if exp_id is not None:
        check_fn = getattr(collector, "is_experiment_incomplete", None)
        if callable(check_fn):
            return bool(check_fn(exp_id))
        if getattr(collector, "active_experiment_id", None) != exp_id:
            return False
    stats_fn = getattr(collector, "stats", None)
    if callable(stats_fn):
        return bool(getattr(stats_fn(), "evidence_incomplete", False))
    return False


def _build_samples_completeness(
    samples: List[MetricSampleRecord],
    sink_status: Optional[PersistenceStatus],
    *,
    sink_unavailable: bool,
    collector_incomplete: bool = False,
) -> Dict[str, Any]:
    stale_count = sum(1 for s in samples if s.is_stale)
    dropped = sink_status.dropped_count if sink_status is not None else 0
    rejected = sink_status.rejected_count if sink_status is not None else 0
    evidence_incomplete = (
        sink_unavailable
        or collector_incomplete
        or (sink_status is not None and sink_status.evidence_incomplete)
        or dropped > 0
        or rejected > 0
    )
    return {
        "evidenceComplete": not evidence_incomplete,
        "sampleCount": len(samples),
        "staleSampleCount": stale_count,
        "droppedCount": dropped,
        "rejectedCount": rejected,
    }


def _persisted_policy_matches_gateway(
    persisted_row: Dict[str, Any],
    *,
    service_id: str,
    active_rps: float,
    tracker_version: int,
    queue_capacity: int,
    priority: str,
    is_baseline: bool,
    active_experiment_id: Optional[str],
) -> bool:
    """Reuse persisted metadata only when it describes the current live policy."""
    if persisted_row.get("isActive") is not True:
        return False
    if persisted_row.get("serviceId") != service_id:
        return False
    if persisted_row.get("queueCapacity") != queue_capacity:
        return False
    if persisted_row.get("priority") != priority:
        return False
    persisted_rate = persisted_row.get("rateLimitRps")
    if isinstance(persisted_rate, bool) or not isinstance(persisted_rate, (int, float)):
        return False
    if not math.isfinite(float(persisted_rate)):
        return False
    if not math.isclose(float(persisted_rate), active_rps, rel_tol=1e-9, abs_tol=1e-9):
        return False
    persisted_version = persisted_row.get("version")
    policy_type = persisted_row.get("policyType")
    if type(persisted_version) is not int:
        return False
    if tracker_version == 0:
        return policy_type == "baseline" and is_baseline and persisted_version == 1
    if persisted_version != tracker_version:
        return False
    if policy_type == "baseline":
        return is_baseline
    if policy_type != "runtime":
        return False
    if is_baseline:
        # Recovery may reach baseline within a run. After the run closes, the
        # same rate and version do not prove its historical metadata is current.
        return (
            active_experiment_id is not None
            and persisted_row.get("experimentId") == active_experiment_id
        )
    return True


def create_monitoring_router() -> APIRouter:
    """Create the `/api/v1` router for monitoring metrics and experiments."""
    router = APIRouter(prefix="/api/v1", tags=["monitoring"])

    async def service_views(request: Request, samples: Optional[List[MetricSampleRecord]] = None) -> List[Dict[str, Any]]:
        services = await _require_repo(request, "service_repository", "Service repository").list_all()
        if samples is None:
            samples = await _require_repo(request, "metric_repository", "Metric repository").list_latest(
                limit=MAX_LIST_LIMIT
            )
        return [_serialize_service_view(service, samples, request) for service in services]

    @router.get("/services")
    async def list_services(request: Request) -> JSONResponse:
        services = await service_views(request)
        return JSONResponse({"count": len(services), "services": services})

    @router.get("/services/{serviceId}")
    async def get_service(request: Request, serviceId: str) -> JSONResponse:
        service_id = _parse_uuid(serviceId, "serviceId")
        service = await _require_repo(request, "service_repository", "Service repository").get_by_id(service_id)
        if service is None:
            raise MonitoringApiError(404, "SERVICE_NOT_FOUND", "Service not found.",
                                     details={"serviceId": str(service_id)})
        samples = await _require_repo(request, "metric_repository", "Metric repository").list_latest(
            limit=MAX_LIST_LIMIT
        )
        return JSONResponse(_serialize_service_view(service, samples, request))

    @router.get("/overview")
    async def get_overview(request: Request) -> JSONResponse:
        samples = await _require_repo(request, "metric_repository", "Metric repository").list_latest(
            limit=MAX_LIST_LIMIT
        )
        services = await service_views(request, samples)
        experiments = _require_repo(request, "experiment_repository", "Experiment repository")
        events = _require_repo(request, "control_event_repository", "Control-event repository")
        active = await experiments.get_active()
        recent = await events.list_latest(limit=10)
        policies = None
        if getattr(request.app.state, "traffic_manager", None) is not None:
            policies = json.loads((await get_active_policies(request)).body)["policies"]
        return JSONResponse({
            "services": services, "latestMetrics": [_serialize_sample(s) for s in samples],
            "activePolicies": policies, "currentExperiment": _serialize_experiment(active) if active else None,
            "recentEvents": recent,
        })

    @router.get("/experiments")
    async def list_experiments(
        request: Request,
        status: Optional[str] = Query(default=None),
        scenarioKey: Optional[str] = Query(default=None),
        policyMode: Optional[str] = Query(default=None),
        limit: Optional[int] = Query(default=None),
        offset: int = Query(default=0),
    ) -> JSONResponse:
        repo = _require_repo(request, "experiment_repository", "Experiment repository")
        checked_limit = _parse_limit(
            limit, default=DEFAULT_EXPERIMENTS_LIMIT, max_limit=MAX_EXPERIMENTS_LIMIT
        )
        if offset < 0:
            raise MonitoringApiError(
                400, "VALIDATION_ERROR", "offset must be >= 0.", details={"field": "offset"}
            )
        if status is not None and status not in VALID_EXPERIMENT_STATUSES:
            raise MonitoringApiError(
                400, "VALIDATION_ERROR", "Invalid experiment status.", details={"field": "status"}
            )
        if scenarioKey is not None and scenarioKey not in VALID_SCENARIO_KEYS:
            raise MonitoringApiError(
                400,
                "VALIDATION_ERROR",
                "Invalid scenarioKey.",
                details={"field": "scenarioKey"},
            )
        if policyMode is not None and policyMode not in VALID_POLICY_MODES:
            raise MonitoringApiError(
                400, "VALIDATION_ERROR", "Invalid policyMode.", details={"field": "policyMode"}
            )

        rows = await repo.list_experiments(
            status=status,
            scenario_key=scenarioKey,
            policy_mode=policyMode,
            limit=checked_limit,
            offset=offset,
        )
        return JSONResponse(
            status_code=200,
            content={
                "experiments": [_serialize_experiment(r) for r in rows],
                "count": len(rows),
                "limit": checked_limit,
                "offset": offset,
            },
        )

    @router.post("/experiments")
    async def create_experiment(
        request: Request,
        payload: Dict[str, Any] = Body(...),
    ) -> JSONResponse:
        repo = _require_repo(request, "experiment_repository", "Experiment repository")
        try:
            validated = ExperimentCreateInput.model_validate(payload)
        except ValidationError as exc:
            first_msg = exc.errors()[0].get("msg", "Invalid experiment payload.")
            raise MonitoringApiError(
                400,
                "VALIDATION_ERROR",
                str(first_msg),
                details={"errors": len(exc.errors())},
            ) from exc

        service_repo = getattr(request.app.state, "service_repository", None)
        registry = getattr(request.app.state, "registry", None)
        if service_repo is not None:
            services = await service_repo.list_all()
        elif registry is not None:
            services = registry.list()
        else:
            raise MonitoringApiError(
                503,
                "SERVICE_PROFILES_UNAVAILABLE",
                "Service profiles are unavailable to snapshot experiment configuration.",
            )

        service_profiles = _build_service_profiles_snapshot(services)
        merged_configuration = {
            **validated.configuration,
            "serviceProfiles": service_profiles,
        }
        snapshot_payload = validated.model_copy(
            update={"configuration": merged_configuration}
        )
        created = await repo.create(snapshot_payload)
        return JSONResponse(status_code=201, content=_serialize_experiment(created))

    @router.get("/experiments/{experimentId}")
    async def get_experiment(request: Request, experimentId: str) -> JSONResponse:
        repo = _require_repo(request, "experiment_repository", "Experiment repository")
        exp_id = _parse_uuid(experimentId, "experimentId")
        record = await repo.get_by_id(exp_id)
        if record is None:
            raise MonitoringApiError(
                404, "EXPERIMENT_NOT_FOUND", "Experiment not found.", details={"experimentId": str(exp_id)}
            )
        return JSONResponse(status_code=200, content=_serialize_experiment(record))

    @router.post("/experiments/{experimentId}/start")
    async def start_experiment(request: Request, experimentId: str) -> JSONResponse:
        lifecycle = _require_experiment_lifecycle(request)
        exp_id = _parse_uuid(experimentId, "experimentId")
        try:
            started = await lifecycle.start(exp_id)
        except ExperimentNotFoundError as exc:
            raise MonitoringApiError(
                404,
                "EXPERIMENT_NOT_FOUND",
                "Experiment not found.",
                details={"experimentId": str(exp_id)},
            ) from exc
        except ActiveExperimentConflictError as exc:
            raise MonitoringApiError(
                409,
                "EXPERIMENT_ALREADY_RUNNING",
                "Another experiment is active.",
                details={"experimentId": str(exp_id)},
            ) from exc
        except InvalidExperimentTransitionError as exc:
            raise MonitoringApiError(
                409,
                "INVALID_STATE_TRANSITION",
                "Experiment cannot be started from its current status.",
                details={"experimentId": str(exp_id)},
            ) from exc
        except ExperimentLifecycleStartupError as exc:
            raise MonitoringApiError(
                500,
                "INTERNAL_ERROR",
                "Experiment runner failed to start.",
                details={"experimentId": str(exp_id)},
            ) from exc

        # Register the experiment with the controller integration so it knows
        # the policy_mode (fixed/adaptive) before the first prediction arrives.
        controller_integration = getattr(request.app.state, "controller_integration", None)
        if controller_integration is not None:
            try:
                controller_integration.register_experiment_explicit(
                    exp_id,
                    started.policy_mode,
                )
            except Exception:
                pass  # Non-fatal; auto-register fallback will handle it

        return JSONResponse(status_code=200, content=_serialize_experiment(started))

    @router.post("/experiments/{experimentId}/stop")
    async def stop_experiment(request: Request, experimentId: str) -> JSONResponse:
        lifecycle = _require_experiment_lifecycle(request)
        exp_id = _parse_uuid(experimentId, "experimentId")
        try:
            stopped = await lifecycle.stop(exp_id)
        except ExperimentNotFoundError as exc:
            raise MonitoringApiError(
                404,
                "EXPERIMENT_NOT_FOUND",
                "Experiment not found.",
                details={"experimentId": str(exp_id)},
            ) from exc
        except InvalidExperimentTransitionError as exc:
            raise MonitoringApiError(
                409,
                "INVALID_STATE_TRANSITION",
                "Experiment cannot be stopped from its current status.",
                details={"experimentId": str(exp_id)},
            ) from exc
        except ExperimentLifecycleStopError as exc:
            raise MonitoringApiError(
                500,
                "INTERNAL_ERROR",
                "Experiment runner failed to stop.",
                details={"experimentId": str(exp_id)},
            ) from exc

        # Release controller state only when stopping an actually closed/non-queued experiment.
        if stopped.status in TERMINAL_EXPERIMENT_STATUSES:
            controller_integration = getattr(request.app.state, "controller_integration", None)
            if controller_integration is not None:
                try:
                    controller_integration.close_experiment(exp_id)
                except Exception:
                    pass  # Non-fatal

        return JSONResponse(status_code=200, content=_serialize_experiment(stopped))

    @router.get("/experiments/{experimentId}/results")
    async def get_experiment_results(request: Request, experimentId: str) -> JSONResponse:
        exp_repo = _require_repo(request, "experiment_repository", "Experiment repository")
        metric_repo = _require_repo(request, "metric_repository", "Metric repository")
        exp_id = _parse_uuid(experimentId, "experimentId")

        exp = await exp_repo.get_by_id(exp_id)
        if exp is None:
            raise MonitoringApiError(
                404, "EXPERIMENT_NOT_FOUND", "Experiment not found.", details={"experimentId": str(exp_id)}
            )

        metric_summary = await metric_repo.summarize_by_experiment(exp_id)
        summary_dict = exp.summary or {}
        sink = getattr(request.app.state, "persistence_sink", None)
        sink_status = _sink_status(request, exp_id)
        collector = getattr(request.app.state, "monitoring_collector", None)
        is_active_collector = (
            collector is not None and collector.active_experiment_id == exp_id
        )
        collector_incomplete = _collector_incomplete_for_experiment(request, exp_id)

        dropped_count = int(summary_dict.get("droppedCount", 0) or 0)
        rejected_count = int(summary_dict.get("rejectedCount", 0) or 0)
        last_persistence_error = summary_dict.get("lastError")
        if is_active_collector and sink_status is not None:
            dropped_count = max(dropped_count, sink_status.dropped_count)
            rejected_count = max(rejected_count, sink_status.rejected_count)
            if sink_status.last_error is not None:
                last_persistence_error = sink_status.last_error

        total_samples = int(metric_summary["total_samples"])
        stale_samples = int(metric_summary["stale_samples"])
        warnings: List[str] = []
        if exp.status == "incomplete" or bool(summary_dict.get("evidenceIncomplete")):
            warnings.append("Experiment evidence marked incomplete.")
        if is_active_collector and sink_status is not None and sink_status.evidence_incomplete:
            warnings.append("Active persistence sink reported incomplete evidence.")
        if collector_incomplete:
            warnings.append("Monitoring collector reported incomplete evidence.")
        if dropped_count > 0:
            warnings.append(f"{dropped_count} metric samples were dropped.")
        if rejected_count > 0:
            warnings.append(f"{rejected_count} metric samples were rejected.")
        if total_samples == 0:
            warnings.append("No metric samples recorded for this experiment.")
        if stale_samples > 0:
            warnings.append(f"{stale_samples} recorded samples are marked stale.")
        if exp.status != "completed":
            warnings.append(f"Experiment status is '{exp.status}', not 'completed'.")

        evidence_complete = (
            exp.status == "completed"
            and not bool(summary_dict.get("evidenceIncomplete"))
            and not collector_incomplete
            and not (is_active_collector and sink_status is not None and sink_status.evidence_incomplete)
            and dropped_count == 0
            and rejected_count == 0
            and total_samples > 0
        )

        degradation_meta = (
            summary_dict.get("degradation")
            if isinstance(summary_dict.get("degradation"), dict)
            else None
        )
        restoration_status = (
            str(degradation_meta.get("restorationStatus", "not_required"))
            if degradation_meta is not None
            else "not_required"
        )
        if restoration_status == "failed":
            warnings.append("Service degradation restoration failed and requires retry.")

        request_outcomes: Dict[str, Any] = {
            "totalRequests": None,
            "processedRequests": None,
            "rejectedRequests": None,
            "throttledRequests": None,
            "unavailableServiceRequests": None,
            "downstreamFailures": None,
            "complete": False,
        }
        outcome_tracker = getattr(request.app.state, "outcome_tracker", None)
        live_outcomes = (
            outcome_tracker.snapshot(exp_id)
            if outcome_tracker is not None and callable(getattr(outcome_tracker, "snapshot", None))
            else None
        )
        if live_outcomes is not None:
            request_outcomes = live_outcomes.to_dict(
                complete=(exp.status == "completed" and evidence_complete)
            )
        elif isinstance(summary_dict.get("requestOutcomes"), dict):
            raw_outcomes = summary_dict["requestOutcomes"]
            required_keys = (
                "totalRequests",
                "processedRequests",
                "rejectedRequests",
                "throttledRequests",
                "unavailableServiceRequests",
                "downstreamFailures",
            )
            if all(
                isinstance(raw_outcomes.get(k), int) and not isinstance(raw_outcomes.get(k), bool)
                for k in required_keys
            ):
                request_outcomes = {
                    **{k: int(raw_outcomes[k]) for k in required_keys},
                    "complete": bool(raw_outcomes.get("complete", False))
                    and not bool(summary_dict.get("evidenceIncomplete")),
                }

        return JSONResponse(
            status_code=200,
            content={
                "experiment": _serialize_experiment(exp),
                "summary": exp.summary,
                "restorationStatus": restoration_status,
                "requestOutcomes": request_outcomes,
                "metricSummary": {
                    "totalSamples": total_samples,
                    "staleSampleCount": stale_samples,
                    "firstObservedAt": _format_utc_z(metric_summary["first_observed_at"]),
                    "lastObservedAt": _format_utc_z(metric_summary["last_observed_at"]),
                },
                "completeness": {
                    "evidenceComplete": evidence_complete,
                    "droppedCount": dropped_count,
                    "rejectedCount": rejected_count,
                    "staleSampleCount": stale_samples,
                    "lastPersistenceError": last_persistence_error,
                    "warnings": warnings,
                },
            },
        )

    @router.get("/predictions/latest")
    async def get_latest_predictions(
        request: Request,
        experimentId: Optional[str] = Query(default=None),
        limit: Optional[int] = Query(default=None),
        offset: int = Query(default=0),
    ) -> JSONResponse:
        prediction_repo = _require_repo(
            request, "prediction_repository", "Prediction repository"
        )
        checked_limit = _parse_limit(
            limit, default=DEFAULT_LIST_LIMIT, max_limit=MAX_LIST_LIMIT
        )
        if offset < 0:
            raise MonitoringApiError(
                400,
                "VALIDATION_ERROR",
                "offset must be >= 0.",
                details={"field": "offset"},
            )
        exp_id = _parse_uuid(experimentId, "experimentId") if experimentId else None
        predictions = await prediction_repo.list_latest(
            experiment_id=exp_id,
            limit=checked_limit,
            offset=offset,
        )
        return JSONResponse(
            status_code=200,
            content={
                "experimentId": str(exp_id) if exp_id else None,
                "count": len(predictions),
                "limit": checked_limit,
                "offset": offset,
                "predictions": [_serialize_prediction(item) for item in predictions],
            },
        )

    @router.get("/control-events")
    async def get_control_events(
        request: Request,
        experimentId: Optional[str] = Query(default=None),
        serviceId: Optional[str] = Query(default=None),
        severity: Optional[str] = Query(default=None),
        limit: Optional[int] = Query(default=None),
        offset: int = Query(default=0),
    ) -> JSONResponse:
        repository = getattr(request.app.state, "control_event_repository", None)
        if repository is None:
            raise MonitoringApiError(
                503,
                "PERSISTENCE_UNAVAILABLE",
                "Control-event persistence is unavailable.",
            )
        exp_id = _parse_uuid(experimentId, "experimentId") if experimentId else None
        svc_id = _parse_uuid(serviceId, "serviceId") if serviceId else None
        checked_limit = _parse_limit(
            limit, default=DEFAULT_LIST_LIMIT, max_limit=MAX_LIST_LIMIT
        )
        if offset < 0:
            raise MonitoringApiError(
                400,
                "VALIDATION_ERROR",
                "offset must be >= 0.",
                details={"field": "offset"},
            )
        rows = await repository.list_latest(
            experiment_id=exp_id,
            service_id=svc_id,
            severity=severity,
            limit=checked_limit,
            offset=offset,
        )
        return JSONResponse(
            status_code=200,
            content={
                "experimentId": str(exp_id) if exp_id else None,
                "serviceId": str(svc_id) if svc_id else None,
                "severity": severity,
                "count": len(rows),
                "limit": checked_limit,
                "offset": offset,
                "events": rows,
            },
        )

    @router.get("/policies/active")
    async def get_active_policies(request: Request) -> JSONResponse:
        policy_repo = getattr(request.app.state, "policy_state_repository", None)
        persisted: List[Dict[str, Any]] = []
        if policy_repo is not None:
            try:
                persisted = await policy_repo.list_active()
            except Exception as exc:
                raise MonitoringApiError(
                    503,
                    "PERSISTENCE_UNAVAILABLE",
                    "Policy-state repository is unavailable.",
                    details={"reason": type(exc).__name__},
                ) from exc

        persisted_by_key: Dict[str, Dict[str, Any]] = {}
        for row in persisted:
            key = row.get("serviceKey")
            if isinstance(key, str) and key and key not in persisted_by_key:
                persisted_by_key[key] = row

        registry = getattr(request.app.state, "registry", None)
        traffic_manager = getattr(request.app.state, "traffic_manager", None)
        tracker = getattr(request.app.state, "policy_version_tracker", None)
        if registry is None or traffic_manager is None or tracker is None:
            # Persisted rows and configured baselines cannot acknowledge live enforcement.
            raise MonitoringApiError(
                500,
                "INTERNAL_ERROR",
                "Gateway active policy state is unavailable.",
            )

        try:
            services = registry.list()
            queue_capacity = traffic_manager.queue_stats().max_size
            if type(queue_capacity) is not int or queue_capacity <= 0:
                raise ValueError("Invalid live queue capacity")
        except Exception as exc:
            raise MonitoringApiError(
                500,
                "INTERNAL_ERROR",
                "Gateway active policy state is unavailable.",
            ) from exc

        lifecycle = getattr(request.app.state, "experiment_lifecycle", None)
        active_experiment = getattr(lifecycle, "active_experiment_id", None)
        active_experiment_id = str(active_experiment) if active_experiment is not None else None

        policies: List[Dict[str, Any]] = []
        for service in services:
            service_id = str(service_id_for_key(service.key))
            baseline_rps = float(service.configured_rps_limit)
            try:
                raw_rate = traffic_manager.snapshot(service.key).refill_rate
                if (
                    isinstance(raw_rate, bool)
                    or not isinstance(raw_rate, (int, float))
                    or not math.isfinite(float(raw_rate))
                    or raw_rate <= 0
                ):
                    raise ValueError("Invalid live rate limit")
                active_rps = float(raw_rate)
                tracker_version = tracker.last_version(service.key)
                if type(tracker_version) is not int or tracker_version < 0:
                    raise ValueError("Invalid live policy version")
            except Exception as exc:
                raise MonitoringApiError(
                    500,
                    "INTERNAL_ERROR",
                    "Gateway active policy snapshot is unavailable.",
                    details={"serviceKey": service.key},
                ) from exc

            is_baseline = math.isclose(active_rps, baseline_rps, rel_tol=1e-9, abs_tol=1e-9)
            persisted_row = persisted_by_key.get(service.key)
            if persisted_row is not None and _persisted_policy_matches_gateway(
                persisted_row,
                service_id=service_id,
                active_rps=active_rps,
                tracker_version=tracker_version,
                queue_capacity=queue_capacity,
                priority=service.priority,
                is_baseline=is_baseline,
                active_experiment_id=active_experiment_id,
            ):
                policies.append({
                    **persisted_row,
                    "rateLimitRps": active_rps,
                    "queueCapacity": queue_capacity,
                    "priority": service.priority,
                    "isActive": True,
                    "gatewayAcknowledged": True,
                })
                continue

            policies.append({
                "serviceId": service_id,
                "serviceKey": service.key,
                "experimentId": None,
                "policyType": "baseline" if is_baseline else "runtime",
                "version": tracker_version if tracker_version > 0 else 1,
                "rateLimitRps": active_rps,
                "queueCapacity": queue_capacity,
                "priority": service.priority,
                "configuration": {},
                "createdBy": "system",
                "isActive": True,
                "gatewayAcknowledged": True,
            })
        return JSONResponse(
            status_code=200,
            content={"count": len(policies), "policies": policies},
        )

    @router.post("/policies/validate")
    async def validate_policy(
        request: Request,
        payload: Dict[str, Any] = Body(...),
    ) -> JSONResponse:
        registry = getattr(request.app.state, "registry", None)
        tracker = getattr(request.app.state, "policy_version_tracker", None)
        if registry is None:
            raise MonitoringApiError(
                503,
                "PERSISTENCE_UNAVAILABLE",
                "Policy validation is unavailable because the Gateway registry is not configured.",
            )

        service_key = payload.get("serviceKey")
        rate = payload.get("proposedRateLimitRps")
        version = payload.get("version")
        policy_mode = payload.get("policyMode", "adaptive")
        reason = payload.get("reason")
        if not isinstance(service_key, str):
            raise MonitoringApiError(
                400,
                "INVALID_POLICY_PROPOSAL",
                "serviceKey must be a non-empty service key.",
                details={"field": "serviceKey"},
            )
        if isinstance(rate, bool) or not isinstance(rate, (int, float)):
            raise MonitoringApiError(
                400,
                "INVALID_POLICY_PROPOSAL",
                "proposedRateLimitRps must be a number.",
                details={"field": "proposedRateLimitRps"},
            )
        if isinstance(version, bool) or not isinstance(version, int):
            raise MonitoringApiError(
                400,
                "INVALID_POLICY_PROPOSAL",
                "version must be a positive integer.",
                details={"field": "version"},
            )
        if policy_mode not in ("fixed", "adaptive"):
            raise MonitoringApiError(
                400,
                "INVALID_POLICY_PROPOSAL",
                "policyMode must be fixed or adaptive.",
                details={"field": "policyMode"},
            )

        proposal = PolicyProposal(
            service_key=service_key,
            proposed_rate_limit_rps=float(rate),
            version=version,
            policy_mode=policy_mode,
            reason=reason if isinstance(reason, str) else None,
        )
        result = validate_policy_proposal(
            proposal,
            registry=registry,
            version_tracker=tracker,
        )
        if result.status != "applied":
            raise MonitoringApiError(
                400,
                "INVALID_POLICY_PROPOSAL",
                result.reason,
                details={"serviceKey": service_key},
            )
        return JSONResponse(
            status_code=200,
            content={
                "valid": True,
                "serviceKey": service_key,
                "policyMode": policy_mode,
                "proposedRateLimitRps": float(rate),
                "version": version,
                "reason": "Proposal is valid.",
            },
        )

    @router.get("/experiments/{experimentId}/control-events")
    async def get_experiment_control_events(
        request: Request,
        experimentId: str,
        serviceId: Optional[str] = Query(default=None),
        severity: Optional[str] = Query(default=None),
        limit: Optional[int] = Query(default=None),
        offset: int = Query(default=0),
    ) -> JSONResponse:
        experiment_repo = _require_repo(
            request, "experiment_repository", "Experiment repository"
        )
        repository = getattr(request.app.state, "control_event_repository", None)
        if repository is None:
            raise MonitoringApiError(
                503,
                "PERSISTENCE_UNAVAILABLE",
                "Control-event persistence is unavailable.",
            )
        exp_id = _parse_uuid(experimentId, "experimentId")
        svc_id = _parse_uuid(serviceId, "serviceId") if serviceId else None
        if await experiment_repo.get_by_id(exp_id) is None:
            raise MonitoringApiError(
                404,
                "EXPERIMENT_NOT_FOUND",
                "Experiment not found.",
                details={"experimentId": str(exp_id)},
            )
        checked_limit = _parse_limit(
            limit, default=DEFAULT_LIST_LIMIT, max_limit=MAX_LIST_LIMIT
        )
        if offset < 0:
            raise MonitoringApiError(
                400,
                "VALIDATION_ERROR",
                "offset must be >= 0.",
                details={"field": "offset"},
            )
        rows = await repository.list_by_experiment(
            exp_id,
            service_id=svc_id,
            severity=severity,
            limit=checked_limit,
            offset=offset,
        )
        return JSONResponse(
            status_code=200,
            content={
                "experimentId": str(exp_id),
                "serviceId": str(svc_id) if svc_id else None,
                "severity": severity,
                "count": len(rows),
                "limit": checked_limit,
                "offset": offset,
                "events": rows,
            },
        )

    @router.get("/experiments/{experimentId}/predictions")
    async def get_experiment_predictions(
        request: Request,
        experimentId: str,
        from_: Optional[str] = Query(default=None, alias="from"),
        to: Optional[str] = Query(default=None),
        serviceId: Optional[str] = Query(default=None),
        limit: Optional[int] = Query(default=None),
        offset: int = Query(default=0),
    ) -> JSONResponse:
        experiment_repo = _require_repo(
            request, "experiment_repository", "Experiment repository"
        )
        prediction_repo = _require_repo(
            request, "prediction_repository", "Prediction repository"
        )
        exp_id = _parse_uuid(experimentId, "experimentId")
        svc_id = _parse_uuid(serviceId, "serviceId") if serviceId else None
        from_dt, to_dt = _parse_time_range(from_, to)
        checked_limit = _parse_limit(
            limit, default=DEFAULT_LIST_LIMIT, max_limit=MAX_LIST_LIMIT
        )
        if offset < 0:
            raise MonitoringApiError(
                400,
                "VALIDATION_ERROR",
                "offset must be >= 0.",
                details={"field": "offset"},
            )
        experiment = await experiment_repo.get_by_id(exp_id)
        if experiment is None:
            raise MonitoringApiError(
                404,
                "EXPERIMENT_NOT_FOUND",
                "Experiment not found.",
                details={"experimentId": str(exp_id)},
            )
        predictions = await prediction_repo.list_by_experiment(
            exp_id,
            from_=from_dt,
            to=to_dt,
            service_id=svc_id,
            limit=checked_limit,
            offset=offset,
        )
        return JSONResponse(
            status_code=200,
            content={
                "experimentId": str(exp_id),
                "serviceId": str(svc_id) if svc_id else None,
                "from": _format_utc_z(from_dt),
                "to": _format_utc_z(to_dt),
                "count": len(predictions),
                "limit": checked_limit,
                "offset": offset,
                "predictions": [_serialize_prediction(item) for item in predictions],
            },
        )

    @router.get("/metrics/latest")
    async def get_latest_metrics(
        request: Request,
        experimentId: Optional[str] = Query(default=None),
        source: Optional[str] = Query(default=None),
        scope: Optional[str] = Query(default=None),
        limit: Optional[int] = Query(default=None),
    ) -> JSONResponse:
        metric_repo = _require_repo(request, "metric_repository", "Metric repository")
        checked_limit = _parse_limit(limit, default=DEFAULT_LIST_LIMIT, max_limit=MAX_LIST_LIMIT)
        exp_id = _parse_uuid(experimentId, "experimentId") if experimentId is not None else None
        if source is not None and source not in VALID_METRIC_SOURCES:
            raise MonitoringApiError(
                400, "VALIDATION_ERROR", "Invalid metric source.", details={"field": "source"}
            )
        if scope is not None and scope not in VALID_TELEMETRY_SCOPES:
            raise MonitoringApiError(
                400, "VALIDATION_ERROR", "Invalid telemetry scope.", details={"field": "scope"}
            )

        latest_kwargs: Dict[str, Any] = {
            "experiment_id": exp_id,
            "source": source,
            "limit": checked_limit,
        }
        if scope is not None:
            latest_kwargs["scope"] = scope
        samples = await metric_repo.list_latest(**latest_kwargs)
        sink = getattr(request.app.state, "persistence_sink", None)
        completeness = _build_samples_completeness(
            samples,
            _sink_status(request, exp_id),
            sink_unavailable=isinstance(sink, UnavailablePersistenceSink),
            collector_incomplete=_collector_incomplete_for_experiment(request, exp_id),
        )
        return JSONResponse(
            status_code=200,
            content={
                "experimentId": str(exp_id) if exp_id else None,
                "limit": checked_limit,
                "count": len(samples),
                "samples": [_serialize_sample(s) for s in samples],
                "completeness": completeness,
            },
        )

    @router.get("/services/{serviceId}/metrics")
    async def get_service_metrics(
        request: Request,
        serviceId: str,
        from_: Optional[str] = Query(default=None, alias="from"),
        to: Optional[str] = Query(default=None),
        source: Optional[str] = Query(default=None),
        scope: Optional[str] = Query(default=None),
        limit: Optional[int] = Query(default=None),
    ) -> JSONResponse:
        service_repo = _require_repo(request, "service_repository", "Service repository")
        metric_repo = _require_repo(request, "metric_repository", "Metric repository")
        svc_id = _parse_uuid(serviceId, "serviceId")
        from_dt, to_dt = _parse_time_range(from_, to)
        checked_limit = _parse_limit(limit, default=DEFAULT_LIST_LIMIT, max_limit=MAX_LIST_LIMIT)
        if source is not None and source not in VALID_METRIC_SOURCES:
            raise MonitoringApiError(
                400, "VALIDATION_ERROR", "Invalid metric source.", details={"field": "source"}
            )
        if scope is not None and scope not in VALID_TELEMETRY_SCOPES:
            raise MonitoringApiError(
                400, "VALIDATION_ERROR", "Invalid telemetry scope.", details={"field": "scope"}
            )

        service = await service_repo.get_by_id(svc_id)
        if service is None:
            raise MonitoringApiError(
                404, "SERVICE_NOT_FOUND", "Service not found.", details={"serviceId": str(svc_id)}
            )

        service_kwargs: Dict[str, Any] = {
            "from_": from_dt,
            "to": to_dt,
            "limit": checked_limit,
            "source": source,
        }
        if scope is not None:
            service_kwargs["scope"] = scope
        samples = await metric_repo.list_by_service(svc_id, **service_kwargs)
        sink = getattr(request.app.state, "persistence_sink", None)
        completeness = _build_samples_completeness(
            samples,
            _sink_status(request),
            sink_unavailable=isinstance(sink, UnavailablePersistenceSink),
            collector_incomplete=_collector_incomplete_for_experiment(request, None),
        )
        completeness["truncated"] = len(samples) == checked_limit
        return JSONResponse(
            status_code=200,
            content={
                "serviceId": str(svc_id),
                "serviceKey": service.key,
                "from": _format_utc_z(from_dt),
                "to": _format_utc_z(to_dt),
                "limit": checked_limit,
                "count": len(samples),
                "samples": [_serialize_sample(s) for s in samples],
                "completeness": completeness,
            },
        )

    @router.get("/experiments/{experimentId}/metrics")
    async def get_experiment_metrics(
        request: Request,
        experimentId: str,
        from_: Optional[str] = Query(default=None, alias="from"),
        to: Optional[str] = Query(default=None),
        serviceId: Optional[str] = Query(default=None),
        source: Optional[str] = Query(default=None),
        limit: Optional[int] = Query(default=None),
    ) -> JSONResponse:
        exp_repo = _require_repo(request, "experiment_repository", "Experiment repository")
        metric_repo = _require_repo(request, "metric_repository", "Metric repository")
        exp_id = _parse_uuid(experimentId, "experimentId")
        svc_id = _parse_uuid(serviceId, "serviceId") if serviceId is not None else None
        from_dt, to_dt = _parse_time_range(from_, to)
        checked_limit = _parse_limit(limit, default=DEFAULT_LIST_LIMIT, max_limit=MAX_LIST_LIMIT)
        if source is not None and source not in VALID_METRIC_SOURCES:
            raise MonitoringApiError(
                400, "VALIDATION_ERROR", "Invalid metric source.", details={"field": "source"}
            )

        exp = await exp_repo.get_by_id(exp_id)
        if exp is None:
            raise MonitoringApiError(
                404, "EXPERIMENT_NOT_FOUND", "Experiment not found.", details={"experimentId": str(exp_id)}
            )

        samples = await metric_repo.list_by_experiment(
            exp_id,
            from_=from_dt,
            to=to_dt,
            limit=checked_limit,
            service_id=svc_id,
            source=source,
        )
        sink = getattr(request.app.state, "persistence_sink", None)
        completeness = _build_samples_completeness(
            samples,
            _sink_status(request, exp_id),
            sink_unavailable=isinstance(sink, UnavailablePersistenceSink),
            collector_incomplete=_collector_incomplete_for_experiment(request, exp_id),
        )
        exp_summary = exp.summary or {}
        if exp.status == "incomplete" or bool(exp_summary.get("evidenceIncomplete")):
            completeness["evidenceComplete"] = False
        completeness["truncated"] = len(samples) == checked_limit
        return JSONResponse(
            status_code=200,
            content={
                "experimentId": str(exp_id),
                "from": _format_utc_z(from_dt),
                "to": _format_utc_z(to_dt),
                "limit": checked_limit,
                "count": len(samples),
                "samples": [_serialize_sample(s) for s in samples],
                "completeness": completeness,
            },
        )

    return router
