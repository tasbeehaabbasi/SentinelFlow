"""Pure SentinelFlow workload definitions, scenario schedules, and response validators.

Kept free of `locust` / `gevent` imports so unit tests can verify scenario math,
route safety, and response-contract validation without monkey-patching asyncio.
"""
from __future__ import annotations

import math
import os
import random
import re
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional, Tuple
from uuid import UUID

CANONICAL_SERVICE_KEYS: Tuple[str, ...] = (
    "identity",
    "core_api",
    "query",
    "worker",
    "heavy_compute",
)

CANONICAL_SCENARIOS: Tuple[str, ...] = (
    "normal",
    "ramp_up",
    "burst",
    "sustained_load",
    "degraded_service",
    "recovery",
)

REQUIRED_WORKLOAD_FIELDS: Tuple[str, ...] = (
    "serviceKey",
    "route",
    "status",
    "durationMs",
    "degraded",
    "saturated",
    "requestId",
)

GATEWAY_ERROR_CODES = frozenset(
    {
        "INVALID_REQUEST",
        "INVALID_ROUTE",
        "SERVICE_UNAVAILABLE",
        "RATE_LIMITED",
        "QUEUE_FULL",
        "QUEUE_TIMEOUT",
        "UPSTREAM_CONNECTION_FAILED",
        "UPSTREAM_TIMEOUT",
        "METHOD_NOT_ALLOWED",
        "INTERNAL_ERROR",
    }
)

_INTERNAL_SERVICE_PORT_RE = re.compile(
    r"^https?://(?:127\.0\.0\.1|localhost):800[1-5](?:/|$)", re.I
)


@dataclass(frozen=True)
class WorkloadOperation:
    """One approved Gateway data-plane workload operation."""

    operation_key: str
    service_key: str
    method: str
    gateway_path: str
    expected_route: str
    name: str
    json_body: Optional[Dict[str, Any]] = None
    params: Optional[Dict[str, Any]] = None


APPROVED_OPERATIONS: Tuple[WorkloadOperation, ...] = (
    WorkloadOperation(
        operation_key="identity_verify",
        service_key="identity",
        method="POST",
        gateway_path="/gateway/identity/verify",
        expected_route="/verify",
        name="POST identity/verify",
        json_body={"token": "locust-workload"},
    ),
    WorkloadOperation(
        operation_key="core_process",
        service_key="core_api",
        method="POST",
        gateway_path="/gateway/core_api/process",
        expected_route="/process",
        name="POST core_api/process",
        json_body={"operation": "locust-workload"},
    ),
    WorkloadOperation(
        operation_key="core_items",
        service_key="core_api",
        method="GET",
        gateway_path="/gateway/core_api/items",
        expected_route="/items",
        name="GET core_api/items",
    ),
    WorkloadOperation(
        operation_key="query_search",
        service_key="query",
        method="GET",
        gateway_path="/gateway/query/search",
        expected_route="/search",
        name="GET query/search",
        params={"q": "sentinel", "limit": 10},
    ),
    WorkloadOperation(
        operation_key="worker_jobs",
        service_key="worker",
        method="POST",
        gateway_path="/gateway/worker/jobs",
        expected_route="/jobs",
        name="POST worker/jobs",
        json_body={},
    ),
    WorkloadOperation(
        operation_key="heavy_compute",
        service_key="heavy_compute",
        method="POST",
        gateway_path="/gateway/heavy_compute/compute",
        expected_route="/compute",
        name="POST heavy_compute/compute",
        json_body={"iterations": 5},
    ),
)

_OPERATIONS_BY_KEY: Dict[str, WorkloadOperation] = {
    op.operation_key: op for op in APPROVED_OPERATIONS
}


@dataclass(frozen=True)
class ScenarioDefinition:
    """Static definition for one canonical Locust traffic scenario."""

    scenario_key: str
    description: str
    wait_min_seconds: float
    wait_max_seconds: float
    operation_weights: Dict[str, int]
    default_target_service: Optional[str] = None


SCENARIO_DEFINITIONS: Dict[str, ScenarioDefinition] = {
    "normal": ScenarioDefinition(
        scenario_key="normal",
        description="Steady low-to-moderate baseline load respecting service priority tiers.",
        wait_min_seconds=0.8,
        wait_max_seconds=1.5,
        operation_weights={
            "identity_verify": 3,
            "core_process": 2,
            "core_items": 2,
            "query_search": 3,
            "worker_jobs": 1,
            "heavy_compute": 1,
        },
    ),
    "ramp_up": ScenarioDefinition(
        scenario_key="ramp_up",
        description="Four-stage step-wise concurrency increase from 25% to 100% of target users.",
        wait_min_seconds=0.35,
        wait_max_seconds=0.75,
        operation_weights={
            "identity_verify": 3,
            "core_process": 2,
            "core_items": 2,
            "query_search": 3,
            "worker_jobs": 2,
            "heavy_compute": 1,
        },
    ),
    "burst": ScenarioDefinition(
        scenario_key="burst",
        description="Warm-up followed by aggressive spike load to deplete buckets and queue requests.",
        wait_min_seconds=0.05,
        wait_max_seconds=0.25,
        operation_weights={
            "identity_verify": 2,
            "core_process": 3,
            "core_items": 2,
            "query_search": 2,
            "worker_jobs": 2,
            "heavy_compute": 2,
        },
    ),
    "sustained_load": ScenarioDefinition(
        scenario_key="sustained_load",
        description="Continuous high-concurrency load across the run duration to observe saturation.",
        wait_min_seconds=0.1,
        wait_max_seconds=0.35,
        operation_weights={
            "identity_verify": 2,
            "core_process": 3,
            "core_items": 2,
            "query_search": 3,
            "worker_jobs": 2,
            "heavy_compute": 2,
        },
    ),
    "degraded_service": ScenarioDefinition(
        scenario_key="degraded_service",
        description="Concentrates workload on target_service while keeping other services active.",
        wait_min_seconds=0.25,
        wait_max_seconds=0.65,
        operation_weights={
            "identity_verify": 2,
            "core_process": 2,
            "core_items": 1,
            "query_search": 2,
            "worker_jobs": 1,
            "heavy_compute": 1,
        },
        default_target_service="heavy_compute",
    ),
    "recovery": ScenarioDefinition(
        scenario_key="recovery",
        description="Baseline -> overload spike -> stepped recovery down to baseline concurrency.",
        wait_min_seconds=0.3,
        wait_max_seconds=0.7,
        operation_weights={
            "identity_verify": 3,
            "core_process": 2,
            "core_items": 2,
            "query_search": 3,
            "worker_jobs": 1,
            "heavy_compute": 1,
        },
    ),
}


@dataclass(frozen=True)
class ScenarioConfig:
    """Resolved, validated runtime scenario configuration."""

    scenario_key: str
    users: Optional[int]
    spawn_rate: Optional[float]
    duration_seconds: Optional[int]
    target_service: Optional[str]
    wait_min_seconds: float
    wait_max_seconds: float
    operation_weights: Tuple[Tuple[WorkloadOperation, int], ...]
    seed: Optional[int]
    allow_simulated_503: bool = True


@dataclass(frozen=True)
class ResponseValidationResult:
    """Structured outcome of validating one Gateway/service HTTP response."""

    ok: bool
    classification: str  # "forwarded_ok" | "simulated_downstream_503" | "gateway_error" | "contract_violation"
    reason: Optional[str] = None
    gateway_error_code: Optional[str] = None
    request_id: Optional[str] = None


def _parse_optional_int(raw: Optional[str], name: str, *, min_value: int) -> Optional[int]:
    if raw is None or not raw.strip():
        return None
    try:
        val = int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc
    if val < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {val}")
    return val


def _parse_optional_float(raw: Optional[str], name: str, *, min_value: float) -> Optional[float]:
    if raw is None or not raw.strip():
        return None
    try:
        val = float(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{name} must be a number, got {raw!r}") from exc
    if not math.isfinite(val) or val <= min_value:
        raise ValueError(f"{name} must be finite and > {min_value}, got {val}")
    return val


def _normalize_uuid(raw: Any) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        return str(UUID(cleaned))
    except ValueError:
        return None


def validate_gateway_host(host: Optional[str]) -> None:
    """Reject accidental direct targeting of internal service ports 8001-8005."""
    if not host:
        return
    if _INTERNAL_SERVICE_PORT_RE.match(host.strip()):
        raise ValueError(
            "Locust host must target the Gateway (port 8000), never direct service ports 8001-8005."
        )


def resolve_scenario_config(
    env: Optional[Mapping[str, str]] = None,
    *,
    users: Optional[int] = None,
    spawn_rate: Optional[float] = None,
    duration_seconds: Optional[int] = None,
) -> ScenarioConfig:
    """Resolve and validate scenario settings from environment and CLI options."""
    source = os.environ if env is None else env
    raw_scenario = source.get("SENTINELFLOW_SCENARIO_KEY", "normal").strip() or "normal"
    if raw_scenario not in SCENARIO_DEFINITIONS:
        raise ValueError(
            f"Unsupported SENTINELFLOW_SCENARIO_KEY={raw_scenario!r}; expected one of {CANONICAL_SCENARIOS}."
        )
    definition = SCENARIO_DEFINITIONS[raw_scenario]

    raw_target = source.get("SENTINELFLOW_TARGET_SERVICE", "").strip()
    target_service: Optional[str]
    if raw_target:
        if raw_target not in CANONICAL_SERVICE_KEYS:
            raise ValueError(
                f"Invalid SENTINELFLOW_TARGET_SERVICE={raw_target!r}; expected one of {CANONICAL_SERVICE_KEYS}."
            )
        target_service = raw_target
    else:
        target_service = definition.default_target_service

    resolved_users = (
        users
        if users is not None
        else _parse_optional_int(source.get("SENTINELFLOW_TRAFFIC_USERS"), "users", min_value=1)
    )
    resolved_spawn = (
        spawn_rate
        if spawn_rate is not None
        else _parse_optional_float(
            source.get("SENTINELFLOW_TRAFFIC_SPAWN_RATE"), "spawnRate", min_value=0.0
        )
    )
    resolved_duration = (
        duration_seconds
        if duration_seconds is not None
        else _parse_optional_int(
            source.get("SENTINELFLOW_TRAFFIC_DURATION_SECONDS"),
            "durationSeconds",
            min_value=1,
        )
    )

    raw_seed = source.get("SENTINELFLOW_LOAD_SEED") or source.get("SENTINELFLOW_SEED")
    seed: Optional[int] = None
    if raw_seed is not None and raw_seed.strip():
        try:
            seed = int(raw_seed.strip())
        except ValueError as exc:
            raise ValueError(f"Invalid seed value: {raw_seed!r}") from exc

    weights: Dict[str, int] = dict(definition.operation_weights)
    if target_service is not None:
        for op_key, op in _OPERATIONS_BY_KEY.items():
            if op.service_key == target_service:
                weights[op_key] = max(weights.get(op_key, 1), 6)

    weighted_ops = tuple(
        (_OPERATIONS_BY_KEY[op_key], weights[op_key])
        for op_key in weights
        if weights[op_key] > 0
    )

    return ScenarioConfig(
        scenario_key=definition.scenario_key,
        users=resolved_users,
        spawn_rate=resolved_spawn,
        duration_seconds=resolved_duration,
        target_service=target_service,
        wait_min_seconds=definition.wait_min_seconds,
        wait_max_seconds=definition.wait_max_seconds,
        operation_weights=weighted_ops,
        seed=seed,
        allow_simulated_503=True,
    )


def compute_shape_tick(
    config: ScenarioConfig,
    elapsed_seconds: float,
) -> Optional[Tuple[int, float]]:
    """Compute deterministic `(user_count, spawn_rate)` for `elapsed_seconds`."""
    if elapsed_seconds < 0:
        elapsed_seconds = 0.0

    target_users = max(1, config.users if config.users is not None else 5)
    base_spawn = max(
        0.5,
        float(config.spawn_rate) if config.spawn_rate is not None else float(target_users),
    )
    duration = config.duration_seconds

    if duration is not None and elapsed_seconds >= float(duration):
        return None

    scenario = config.scenario_key
    if scenario in {"normal", "sustained_load", "degraded_service"}:
        return (target_users, base_spawn)

    total = float(duration) if duration is not None else 60.0
    progress = min(1.0, elapsed_seconds / max(1.0, total))

    if scenario == "ramp_up":
        if progress < 0.25:
            stage_users = max(1, round(target_users * 0.25))
        elif progress < 0.50:
            stage_users = max(1, round(target_users * 0.50))
        elif progress < 0.75:
            stage_users = max(1, round(target_users * 0.75))
        else:
            stage_users = target_users
        return (stage_users, base_spawn)

    if scenario == "burst":
        if progress < 0.15:
            return (max(1, round(target_users * 0.25)), base_spawn)
        if progress < 0.75:
            return (target_users, max(base_spawn, float(target_users)))
        return (max(1, round(target_users * 0.35)), max(base_spawn, float(target_users)))

    if scenario == "recovery":
        if progress < 0.25:
            return (max(1, round(target_users * 0.30)), base_spawn)
        if progress < 0.55:
            return (target_users, max(base_spawn, float(target_users)))
        if progress < 0.80:
            return (max(1, round(target_users * 0.50)), max(base_spawn, float(target_users)))
        return (max(1, round(target_users * 0.25)), base_spawn)

    return (target_users, base_spawn)


def select_operation(
    config: ScenarioConfig, rng: random.Random
) -> WorkloadOperation:
    """Select an approved workload operation using configured scenario weights."""
    ops = [op for op, _w in config.operation_weights]
    weights = [w for _op, w in config.operation_weights]
    return rng.choices(ops, weights=weights, k=1)[0]


def validate_response_payload(
    *,
    status_code: int,
    headers: Mapping[str, str],
    json_loader: Any,
    expected_service: str,
    expected_route: str,
    sent_request_id: Optional[str] = None,
    allow_simulated_503: bool = True,
) -> ResponseValidationResult:
    """Validate response status, JSON shape, `X-Request-ID` correlation, and failure type."""
    raw_header_id = None
    for k, v in headers.items():
        if k.lower() == "x-request-id":
            raw_header_id = v
            break

    header_uuid = _normalize_uuid(raw_header_id)
    if header_uuid is None:
        return ResponseValidationResult(
            ok=False,
            classification="contract_violation",
            reason="Missing or invalid X-Request-ID response header",
        )

    expected_req_uuid = _normalize_uuid(sent_request_id) if sent_request_id is not None else None
    if sent_request_id is not None and (expected_req_uuid is None or header_uuid != expected_req_uuid):
        return ResponseValidationResult(
            ok=False,
            classification="contract_violation",
            reason="X-Request-ID response header did not match sent request ID",
            request_id=header_uuid,
        )

    try:
        data = json_loader()
    except Exception:
        return ResponseValidationResult(
            ok=False,
            classification="contract_violation",
            reason=f"Response HTTP {status_code} was not valid JSON",
            request_id=header_uuid,
        )

    if not isinstance(data, dict):
        return ResponseValidationResult(
            ok=False,
            classification="contract_violation",
            reason=f"Response HTTP {status_code} JSON root must be an object",
            request_id=header_uuid,
        )

    # Gateway §5.5 error envelope (400/404/405/429/500/502/503/504).
    if "error" in data and status_code != 200:
        err = data.get("error")
        if not isinstance(err, dict):
            return ResponseValidationResult(
                ok=False,
                classification="contract_violation",
                reason="Malformed Gateway error envelope: 'error' must be an object",
                request_id=header_uuid,
            )
        code = err.get("code")
        message = err.get("message")
        body_req_id = _normalize_uuid(err.get("requestId"))
        if not isinstance(code, str) or not code.strip() or not isinstance(message, str):
            return ResponseValidationResult(
                ok=False,
                classification="contract_violation",
                reason="Malformed Gateway error envelope fields",
                request_id=header_uuid,
            )
        if body_req_id != header_uuid:
            return ResponseValidationResult(
                ok=False,
                classification="contract_violation",
                reason="Gateway error.requestId did not match X-Request-ID header",
                gateway_error_code=code,
                request_id=header_uuid,
            )
        return ResponseValidationResult(
            ok=False,
            classification="gateway_error",
            reason=f"Gateway HTTP {status_code} ({code}): {message}",
            gateway_error_code=code,
            request_id=header_uuid,
        )

    # Downstream simulated workload contract (HTTP 200 "ok" or forwarded simulated HTTP 503 "error").
    if status_code not in (200, 503):
        return ResponseValidationResult(
            ok=False,
            classification="contract_violation",
            reason=f"Unexpected HTTP {status_code} without Gateway error envelope",
            request_id=header_uuid,
        )

    missing = [field for field in REQUIRED_WORKLOAD_FIELDS if field not in data]
    if missing:
        return ResponseValidationResult(
            ok=False,
            classification="contract_violation",
            reason=f"Missing workload response fields: {missing}",
            request_id=header_uuid,
        )

    if data["serviceKey"] != expected_service:
        return ResponseValidationResult(
            ok=False,
            classification="contract_violation",
            reason=f"Unexpected serviceKey {data['serviceKey']!r}, expected {expected_service!r}",
            request_id=header_uuid,
        )

    if data["route"] != expected_route:
        return ResponseValidationResult(
            ok=False,
            classification="contract_violation",
            reason=f"Unexpected downstream route {data['route']!r}, expected {expected_route!r}",
            request_id=header_uuid,
        )

    duration_ms = data["durationMs"]
    if (
        isinstance(duration_ms, bool)
        or not isinstance(duration_ms, (int, float))
        or not math.isfinite(float(duration_ms))
        or float(duration_ms) < 0.0
    ):
        return ResponseValidationResult(
            ok=False,
            classification="contract_violation",
            reason=f"Invalid durationMs value: {duration_ms!r}",
            request_id=header_uuid,
        )

    if not isinstance(data["degraded"], bool) or not isinstance(data["saturated"], bool):
        return ResponseValidationResult(
            ok=False,
            classification="contract_violation",
            reason="degraded and saturated fields must be booleans",
            request_id=header_uuid,
        )

    body_req_uuid = _normalize_uuid(data["requestId"])
    if body_req_uuid != header_uuid:
        return ResponseValidationResult(
            ok=False,
            classification="contract_violation",
            reason="Workload body requestId did not match X-Request-ID header",
            request_id=header_uuid,
        )

    if status_code == 200:
        if data["status"] != "ok":
            return ResponseValidationResult(
                ok=False,
                classification="contract_violation",
                reason=f"HTTP 200 response expected status='ok', got {data['status']!r}",
                request_id=header_uuid,
            )
        return ResponseValidationResult(
            ok=True,
            classification="forwarded_ok",
            request_id=header_uuid,
        )

    if data["status"] != "error":
        return ResponseValidationResult(
            ok=False,
            classification="contract_violation",
            reason=f"Simulated HTTP 503 expected status='error', got {data['status']!r}",
            request_id=header_uuid,
        )
    if not allow_simulated_503:
        return ResponseValidationResult(
            ok=False,
            classification="simulated_downstream_503",
            reason="Downstream service returned simulated HTTP 503 error",
            request_id=header_uuid,
        )
    return ResponseValidationResult(
        ok=True,
        classification="simulated_downstream_503",
        request_id=header_uuid,
    )


def apply_exception_exit_code(environment: Any) -> None:
    """Force non-zero exit when Locust task exceptions happened even with `--exit-code-on-error 0`."""
    runner = getattr(environment, "runner", None)
    exceptions = getattr(runner, "exceptions", None)
    if exceptions:
        if getattr(environment, "process_exit_code", None) in (None, 0):
            environment.process_exit_code = 2
