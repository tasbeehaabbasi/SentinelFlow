"""Configuration-driven profiles for the five SentinelFlow simulated services.

All canonical identities, priorities, baseline RPS limits, ports, and
simulation/degradation settings are loaded from validated configuration or
`SENTINELFLOW_<KEY>_*` environment variables. Priority is never inferred from
service names. Gateway-compatible registry records are exported without
importing `backend/app/gateway/`.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field, replace
from typing import Dict, List, Mapping, Optional, Tuple
from urllib.parse import urlparse

from .control import validate_control_secret

VALID_PRIORITIES = frozenset({"critical", "normal", "background"})

CANONICAL_SERVICE_KEYS: Tuple[str, ...] = (
    "identity",
    "core_api",
    "query",
    "worker",
    "heavy_compute",
)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_HEALTH_ENDPOINT = "/health"
DEFAULT_METRICS_ENDPOINT = "/metrics"


def default_control_port_for(service_port: int) -> int:
    """Derive a non-colliding loopback control port from a service's HTTP port."""
    candidate = service_port + 10000
    if candidate <= 65535:
        return candidate
    return service_port - 10000

# Canonical service-specific workload routes (in addition to /work, /status, /health, /metrics).
SERVICE_WORKLOAD_ROUTES: Dict[str, Tuple[Tuple[str, str], ...]] = {
    "identity": (("POST", "/verify"),),
    "core_api": (("POST", "/process"), ("GET", "/items")),
    "query": (("GET", "/search"),),
    "worker": (("POST", "/jobs"),),
    "heavy_compute": (("POST", "/compute"),),
}


@dataclass(frozen=True)
class ServiceRecordData:
    """Gateway ServiceRecord-compatible data transfer object."""

    key: str
    name: str
    base_url: str
    priority: str
    configured_rps_limit: float
    enabled: bool = True
    health_endpoint: str = DEFAULT_HEALTH_ENDPOINT
    metrics_endpoint: str = DEFAULT_METRICS_ENDPOINT

    def to_dict(self) -> Dict[str, object]:
        return {
            "key": self.key,
            "name": self.name,
            "base_url": self.base_url,
            "priority": self.priority,
            "configured_rps_limit": self.configured_rps_limit,
            "enabled": self.enabled,
            "health_endpoint": self.health_endpoint,
            "metrics_endpoint": self.metrics_endpoint,
        }


def _validate_finite_float(value: float, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{field_name} must be a finite number, got {value!r}")
    return float(value)


def _validate_non_negative_float(value: float, field_name: str) -> float:
    num = _validate_finite_float(value, field_name)
    if num < 0:
        raise ValueError(f"{field_name} must be >= 0, got {value!r}")
    return num


def _validate_ratio(value: float, field_name: str) -> float:
    num = _validate_finite_float(value, field_name)
    if not (0.0 <= num <= 1.0):
        raise ValueError(f"{field_name} must be between 0.0 and 1.0, got {value!r}")
    return num


def _validate_percent(value: float, field_name: str) -> float:
    num = _validate_finite_float(value, field_name)
    if not (0.0 <= num <= 100.0):
        raise ValueError(f"{field_name} must be between 0.0 and 100.0, got {value!r}")
    return num


@dataclass(frozen=True)
class ServiceProfile:
    """Validated configuration profile for one simulated microservice."""

    key: str
    name: str
    priority: str
    configured_rps_limit: float
    port: int
    host: str = DEFAULT_HOST
    base_url: Optional[str] = None
    control_host: str = DEFAULT_HOST
    control_port: Optional[int] = None
    control_secret: Optional[str] = field(default=None, repr=False)
    enabled: bool = True
    ready: bool = True
    health_endpoint: str = DEFAULT_HEALTH_ENDPOINT
    metrics_endpoint: str = DEFAULT_METRICS_ENDPOINT
    description: str = ""
    workload_routes: Tuple[Tuple[str, str], ...] = ()

    # Baseline simulation parameters
    base_latency_ms: float = 20.0
    latency_jitter_ms: float = 5.0
    base_error_rate: float = 0.001
    idle_cpu_percent: float = 10.0
    cpu_per_inflight: float = 2.0
    saturation_concurrency: int = 25
    saturation_latency_ms_per_req: float = 20.0
    saturation_error_rate_step: float = 0.01

    # Controlled degradation & recovery parameters
    degraded: bool = False
    degraded_extra_latency_ms: float = 350.0
    degraded_error_rate: float = 0.20
    degraded_cpu_floor: float = 75.0
    degrade_after_seconds: Optional[float] = None
    degrade_duration_seconds: Optional[float] = None
    degrade_repeat: bool = False
    random_seed: Optional[int] = None

    def __post_init__(self) -> None:
        if not self.key or not self.key.strip():
            raise ValueError("service key must be non-empty")
        if not self.name or not self.name.strip():
            raise ValueError("service name must be non-empty")
        if self.priority not in VALID_PRIORITIES:
            raise ValueError(f"invalid priority {self.priority!r}; expected one of {sorted(VALID_PRIORITIES)}")

        rps = _validate_finite_float(self.configured_rps_limit, "configured_rps_limit")
        if rps <= 0:
            raise ValueError(f"configured_rps_limit must be > 0, got {self.configured_rps_limit!r}")
        object.__setattr__(self, "configured_rps_limit", rps)

        if isinstance(self.port, bool) or not isinstance(self.port, int) or not (1 <= self.port <= 65535):
            raise ValueError(f"port must be an integer between 1 and 65535, got {self.port!r}")
        if not self.host or not self.host.strip():
            raise ValueError("host must be non-empty")

        resolved_url = (
            self.base_url.rstrip("/")
            if self.base_url is not None
            else f"http://127.0.0.1:{self.port}"
        )
        if not resolved_url.startswith(("http://", "https://")):
            raise ValueError(f"base_url must start with http:// or https://, got {resolved_url!r}")
        object.__setattr__(self, "base_url", resolved_url)

        if self.control_host != DEFAULT_HOST:
            raise ValueError("control_host must be '127.0.0.1'")
        resolved_control_port = (
            default_control_port_for(self.port)
            if self.control_port is None
            else self.control_port
        )
        if (
            isinstance(resolved_control_port, bool)
            or not isinstance(resolved_control_port, int)
            or not (1 <= resolved_control_port <= 65535)
        ):
            raise ValueError(
                f"control_port must be an integer between 1 and 65535, got {resolved_control_port!r}"
            )
        if resolved_control_port == self.port:
            raise ValueError(
                f"control_port ({resolved_control_port}) cannot equal service port ({self.port}) for {self.key!r}"
            )
        object.__setattr__(self, "control_port", resolved_control_port)

        if self.control_secret is not None:
            object.__setattr__(
                self,
                "control_secret",
                validate_control_secret(self.control_secret),
            )

        if not self.health_endpoint.startswith("/"):
            raise ValueError("health_endpoint must start with '/'")
        if not self.metrics_endpoint.startswith("/"):
            raise ValueError("metrics_endpoint must start with '/'")

        object.__setattr__(
            self,
            "base_latency_ms",
            _validate_non_negative_float(self.base_latency_ms, "base_latency_ms"),
        )
        object.__setattr__(
            self,
            "latency_jitter_ms",
            _validate_non_negative_float(self.latency_jitter_ms, "latency_jitter_ms"),
        )
        object.__setattr__(
            self,
            "base_error_rate",
            _validate_ratio(self.base_error_rate, "base_error_rate"),
        )
        object.__setattr__(
            self,
            "idle_cpu_percent",
            _validate_percent(self.idle_cpu_percent, "idle_cpu_percent"),
        )
        object.__setattr__(
            self,
            "cpu_per_inflight",
            _validate_non_negative_float(self.cpu_per_inflight, "cpu_per_inflight"),
        )
        if (
            isinstance(self.saturation_concurrency, bool)
            or not isinstance(self.saturation_concurrency, int)
            or self.saturation_concurrency < 1
        ):
            raise ValueError(
                f"saturation_concurrency must be an integer >= 1, got {self.saturation_concurrency!r}"
            )
        object.__setattr__(
            self,
            "saturation_latency_ms_per_req",
            _validate_non_negative_float(
                self.saturation_latency_ms_per_req, "saturation_latency_ms_per_req"
            ),
        )
        object.__setattr__(
            self,
            "saturation_error_rate_step",
            _validate_ratio(self.saturation_error_rate_step, "saturation_error_rate_step"),
        )
        object.__setattr__(
            self,
            "degraded_extra_latency_ms",
            _validate_non_negative_float(
                self.degraded_extra_latency_ms, "degraded_extra_latency_ms"
            ),
        )
        object.__setattr__(
            self,
            "degraded_error_rate",
            _validate_ratio(self.degraded_error_rate, "degraded_error_rate"),
        )
        object.__setattr__(
            self,
            "degraded_cpu_floor",
            _validate_percent(self.degraded_cpu_floor, "degraded_cpu_floor"),
        )

        if (self.degrade_after_seconds is None) != (self.degrade_duration_seconds is None):
            raise ValueError(
                "degrade_after_seconds and degrade_duration_seconds must both be set when scheduling degradation"
            )
        if self.degrade_after_seconds is not None:
            after = _validate_non_negative_float(
                self.degrade_after_seconds, "degrade_after_seconds"
            )
            duration = _validate_finite_float(
                self.degrade_duration_seconds,  # type: ignore[arg-type]
                "degrade_duration_seconds",
            )
            if duration <= 0:
                raise ValueError(
                    f"degrade_duration_seconds must be > 0, got {self.degrade_duration_seconds!r}"
                )
            object.__setattr__(self, "degrade_after_seconds", after)
            object.__setattr__(self, "degrade_duration_seconds", duration)

        if self.random_seed is not None and (
            isinstance(self.random_seed, bool) or not isinstance(self.random_seed, int)
        ):
            raise ValueError(f"random_seed must be an integer or None, got {self.random_seed!r}")

    def to_registry_record(self) -> ServiceRecordData:
        """Export a Gateway ServiceRecord-compatible representation."""
        assert self.base_url is not None
        return ServiceRecordData(
            key=self.key,
            name=self.name,
            base_url=self.base_url,
            priority=self.priority,
            configured_rps_limit=self.configured_rps_limit,
            enabled=self.enabled,
            health_endpoint=self.health_endpoint,
            metrics_endpoint=self.metrics_endpoint,
        )


DEFAULT_SERVICE_PROFILES: Dict[str, ServiceProfile] = {
    "identity": ServiceProfile(
        key="identity",
        name="Identity Service",
        priority="critical",
        configured_rps_limit=80.0,
        port=8001,
        description="Steady, low-latency simulated identity/verification service",
        workload_routes=SERVICE_WORKLOAD_ROUTES["identity"],
        base_latency_ms=12.0,
        latency_jitter_ms=4.0,
        base_error_rate=0.001,
        idle_cpu_percent=8.0,
        cpu_per_inflight=1.8,
        saturation_concurrency=40,
        saturation_latency_ms_per_req=15.0,
        saturation_error_rate_step=0.005,
        degraded_extra_latency_ms=250.0,
        degraded_error_rate=0.12,
        degraded_cpu_floor=70.0,
    ),
    "core_api": ServiceProfile(
        key="core_api",
        name="Core API Service",
        priority="critical",
        configured_rps_limit=60.0,
        port=8002,
        description="Main simulated operations, bursty writes, occasional errors",
        workload_routes=SERVICE_WORKLOAD_ROUTES["core_api"],
        base_latency_ms=25.0,
        latency_jitter_ms=12.0,
        base_error_rate=0.005,
        idle_cpu_percent=12.0,
        cpu_per_inflight=2.5,
        saturation_concurrency=30,
        saturation_latency_ms_per_req=25.0,
        saturation_error_rate_step=0.01,
        degraded_extra_latency_ms=400.0,
        degraded_error_rate=0.18,
        degraded_cpu_floor=75.0,
    ),
    "query": ServiceProfile(
        key="query",
        name="Query Service",
        priority="normal",
        configured_rps_limit=100.0,
        port=8003,
        description="Read-heavy, high-throughput simulated query workload",
        workload_routes=SERVICE_WORKLOAD_ROUTES["query"],
        base_latency_ms=18.0,
        latency_jitter_ms=6.0,
        base_error_rate=0.001,
        idle_cpu_percent=10.0,
        cpu_per_inflight=1.5,
        saturation_concurrency=50,
        saturation_latency_ms_per_req=12.0,
        saturation_error_rate_step=0.005,
        degraded_extra_latency_ms=300.0,
        degraded_error_rate=0.10,
        degraded_cpu_floor=72.0,
    ),
    "worker": ServiceProfile(
        key="worker",
        name="Worker Service",
        priority="background",
        configured_rps_limit=30.0,
        port=8004,
        description="Slower simulated background job processing and queue buildup",
        workload_routes=SERVICE_WORKLOAD_ROUTES["worker"],
        base_latency_ms=65.0,
        latency_jitter_ms=20.0,
        base_error_rate=0.005,
        idle_cpu_percent=15.0,
        cpu_per_inflight=4.5,
        saturation_concurrency=12,
        saturation_latency_ms_per_req=60.0,
        saturation_error_rate_step=0.015,
        degraded_extra_latency_ms=650.0,
        degraded_error_rate=0.22,
        degraded_cpu_floor=82.0,
    ),
    "heavy_compute": ServiceProfile(
        key="heavy_compute",
        name="Heavy Compute Service",
        priority="background",
        configured_rps_limit=20.0,
        port=8005,
        description="Resource-intensive simulated compute service that degrades under load",
        workload_routes=SERVICE_WORKLOAD_ROUTES["heavy_compute"],
        base_latency_ms=110.0,
        latency_jitter_ms=35.0,
        base_error_rate=0.008,
        idle_cpu_percent=22.0,
        cpu_per_inflight=7.0,
        saturation_concurrency=8,
        saturation_latency_ms_per_req=120.0,
        saturation_error_rate_step=0.025,
        degraded_extra_latency_ms=900.0,
        degraded_error_rate=0.28,
        degraded_cpu_floor=90.0,
    ),
}


def _parse_bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"Invalid boolean for {name}: {raw!r}")


def _parse_int(env: Mapping[str, str], name: str, default: Optional[int]) -> Optional[int]:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"Invalid integer for {name}: {raw!r}") from exc


def _parse_float(env: Mapping[str, str], name: str, default: Optional[float]) -> Optional[float]:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw.strip())
    except ValueError as exc:
        raise ValueError(f"Invalid float for {name}: {raw!r}") from exc
    if not math.isfinite(value):
        raise ValueError(f"Non-finite float for {name}: {raw!r}")
    return value


def _parse_str(env: Mapping[str, str], name: str, default: str) -> str:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip()


def load_service_profile(
    service_key: str,
    env: Optional[Mapping[str, str]] = None,
) -> ServiceProfile:
    """Load one canonical service profile with `SENTINELFLOW_<KEY>_*` env overrides."""
    if service_key not in DEFAULT_SERVICE_PROFILES:
        raise KeyError(f"Unknown canonical service key: {service_key!r}")

    source_env = os.environ if env is None else env
    base = DEFAULT_SERVICE_PROFILES[service_key]
    prefix = f"SENTINELFLOW_{service_key.upper()}_"

    url_override = source_env.get(f"{prefix}URL")
    url_clean = url_override.strip().rstrip("/") if url_override and url_override.strip() else None

    port_raw = _parse_int(source_env, f"{prefix}PORT", None)
    host_raw = source_env.get(f"{prefix}HOST")
    host = host_raw.strip() if host_raw and host_raw.strip() else base.host

    if url_clean is not None:
        parsed = urlparse(url_clean)
        if parsed.port is not None:
            url_port: Optional[int] = parsed.port
        elif parsed.scheme == "https":
            url_port = 443
        elif parsed.scheme == "http":
            url_port = 80
        else:
            url_port = None

        if port_raw is not None:
            if url_port is not None and url_port != port_raw:
                raise ValueError(
                    f"Conflicting configuration for {service_key}: "
                    f"{prefix}URL ({url_clean!r}, port {url_port}) does not match "
                    f"{prefix}PORT ({port_raw})"
                )
            port = port_raw
        elif url_port is not None:
            port = url_port
        else:
            port = base.port
    elif port_raw is not None:
        port = port_raw
    else:
        port = base.port

    if url_clean is not None:
        base_url = url_clean
    elif host_raw and host_raw.strip() and host != DEFAULT_HOST:
        base_url = f"http://{host}:{port}"
    else:
        base_url = f"http://127.0.0.1:{port}"

    global_seed = _parse_int(source_env, "SENTINELFLOW_SEED", base.random_seed)
    service_seed = _parse_int(source_env, f"{prefix}SEED", global_seed)
    control_port = _parse_int(source_env, f"{prefix}CONTROL_PORT", None)
    control_secret = source_env.get("SENTINELFLOW_INTERNAL_CONTROL_SECRET")

    return replace(
        base,
        name=_parse_str(source_env, f"{prefix}NAME", base.name),
        priority=_parse_str(source_env, f"{prefix}PRIORITY", base.priority),
        configured_rps_limit=_parse_float(
            source_env, f"{prefix}RPS_LIMIT", base.configured_rps_limit
        ),  # type: ignore[arg-type]
        host=host,
        port=port,
        base_url=base_url,
        control_host=DEFAULT_HOST,
        control_port=control_port,
        control_secret=control_secret,
        enabled=_parse_bool(source_env, f"{prefix}ENABLED", base.enabled),
        ready=_parse_bool(source_env, f"{prefix}READY", base.ready),
        base_latency_ms=_parse_float(
            source_env, f"{prefix}BASE_LATENCY_MS", base.base_latency_ms
        ),  # type: ignore[arg-type]
        latency_jitter_ms=_parse_float(
            source_env, f"{prefix}LATENCY_JITTER_MS", base.latency_jitter_ms
        ),  # type: ignore[arg-type]
        base_error_rate=_parse_float(
            source_env, f"{prefix}BASE_ERROR_RATE", base.base_error_rate
        ),  # type: ignore[arg-type]
        idle_cpu_percent=_parse_float(
            source_env, f"{prefix}IDLE_CPU_PERCENT", base.idle_cpu_percent
        ),  # type: ignore[arg-type]
        cpu_per_inflight=_parse_float(
            source_env, f"{prefix}CPU_PER_INFLIGHT", base.cpu_per_inflight
        ),  # type: ignore[arg-type]
        saturation_concurrency=_parse_int(
            source_env, f"{prefix}SATURATION_CONCURRENCY", base.saturation_concurrency
        ),  # type: ignore[arg-type]
        saturation_latency_ms_per_req=_parse_float(
            source_env,
            f"{prefix}SATURATION_LATENCY_MS_PER_REQ",
            base.saturation_latency_ms_per_req,
        ),  # type: ignore[arg-type]
        saturation_error_rate_step=_parse_float(
            source_env,
            f"{prefix}SATURATION_ERROR_RATE_STEP",
            base.saturation_error_rate_step,
        ),  # type: ignore[arg-type]
        degraded=_parse_bool(source_env, f"{prefix}DEGRADED", base.degraded),
        degraded_extra_latency_ms=_parse_float(
            source_env,
            f"{prefix}DEGRADED_EXTRA_LATENCY_MS",
            base.degraded_extra_latency_ms,
        ),  # type: ignore[arg-type]
        degraded_error_rate=_parse_float(
            source_env, f"{prefix}DEGRADED_ERROR_RATE", base.degraded_error_rate
        ),  # type: ignore[arg-type]
        degraded_cpu_floor=_parse_float(
            source_env, f"{prefix}DEGRADED_CPU_FLOOR", base.degraded_cpu_floor
        ),  # type: ignore[arg-type]
        degrade_after_seconds=_parse_float(
            source_env, f"{prefix}DEGRADE_AFTER_SECONDS", base.degrade_after_seconds
        ),
        degrade_duration_seconds=_parse_float(
            source_env, f"{prefix}DEGRADE_DURATION_SECONDS", base.degrade_duration_seconds
        ),
        degrade_repeat=_parse_bool(
            source_env, f"{prefix}DEGRADE_REPEAT", base.degrade_repeat
        ),
        random_seed=service_seed,
    )


def load_all_service_profiles(
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, ServiceProfile]:
    """Load all five canonical service profiles and validate port non-collision."""
    profiles = {
        key: load_service_profile(key, env=env)
        for key in CANONICAL_SERVICE_KEYS
    }
    seen_ports: Dict[int, str] = {}
    for key, profile in profiles.items():
        if profile.port in seen_ports:
            raise ValueError(
                f"Port collision between {seen_ports[profile.port]} and {key} HTTP port {profile.port}"
            )
        seen_ports[profile.port] = f"{key}.port"
    for key, profile in profiles.items():
        assert profile.control_port is not None
        if profile.control_port in seen_ports:
            raise ValueError(
                f"Control port collision between {seen_ports[profile.control_port]} and {key} control port {profile.control_port}"
            )
        seen_ports[profile.control_port] = f"{key}.control_port"
    return profiles


class ServiceProfileRegistryLoader:
    """RegistryLoader-compatible adapter returning ServiceRecordData objects."""

    def __init__(self, env: Optional[Mapping[str, str]] = None) -> None:
        self._env = env

    def load(self) -> List[ServiceRecordData]:
        profiles = load_all_service_profiles(env=self._env)
        return [profile.to_registry_record() for profile in profiles.values()]


def export_registry_records(
    env: Optional[Mapping[str, str]] = None,
) -> List[ServiceRecordData]:
    """Return Gateway ServiceRecord-compatible entries for all five services."""
    return ServiceProfileRegistryLoader(env=env).load()
