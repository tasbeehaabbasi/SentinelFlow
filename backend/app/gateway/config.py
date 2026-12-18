"""Gateway configuration and environment loading (Member 1).

All configurable bounds, service URLs, rate limits, and approved data-plane
settings (GATEWAY_ROUTE_CONTRACT.md) are loaded from environment variables or
injected config rather than hard-coded in request handlers.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from typing import Dict, Mapping, Optional
from urllib.parse import urlparse

from app.services.control import validate_control_secret
from app.services.profiles import default_control_port_for

# Canonical service seed definitions: key -> (display name, priority, baseline RPS, default port).
# Configurable prototype defaults, not measured capacities (PRD section 4.2).
DEFAULT_SERVICE_PROFILES: Dict[str, tuple[str, str, float, int]] = {
    "identity": ("Identity Service", "critical", 80.0, 8001),
    "core_api": ("Core API Service", "critical", 60.0, 8002),
    "query": ("Query Service", "normal", 100.0, 8003),
    "worker": ("Worker Service", "background", 30.0, 8004),
    "heavy_compute": ("Heavy Compute Service", "background", 20.0, 8005),
}

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
DEFAULT_QUEUE_GLOBAL_CAPACITY = 200
DEFAULT_QUEUE_PER_SERVICE_CAP = 50
DEFAULT_QUEUE_MAX_WAIT_SECONDS = 2.0
DEFAULT_DOWNSTREAM_TIMEOUT_SECONDS = 3.0

# Approved data-plane defaults (GATEWAY_ROUTE_CONTRACT.md).
# Backward-compatible aliases are retained for existing imports.
DEFAULT_DATA_PLANE_ENABLED = True
DEFAULT_DATA_PLANE_PREFIX = "/gateway/"
DEFAULT_REQUEST_ID_HEADER_ENABLED = True
DEFAULT_REQUEST_ID_HEADER = "X-Request-ID"
DEFAULT_MAX_PATH_LENGTH = 2048

PENDING_DATA_PLANE_ENABLED = DEFAULT_DATA_PLANE_ENABLED
PENDING_DATA_PLANE_PREFIX = DEFAULT_DATA_PLANE_PREFIX
PENDING_MAX_PATH_LENGTH = DEFAULT_MAX_PATH_LENGTH


def _parse_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError("Invalid integer for %s: %r" % (name, raw)) from exc


def _parse_float(env: Mapping[str, str], name: str, default: float) -> float:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError("Invalid float for %s: %r" % (name, raw)) from exc
    if not math.isfinite(value):
        raise ValueError("Non-finite float for %s: %r" % (name, raw))
    return value


def _parse_bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError("Invalid boolean for %s: %r" % (name, raw))


def _default_service_urls() -> Dict[str, str]:
    return {
        key: "http://127.0.0.1:%d" % port
        for key, (_name, _prio, _rps, port) in DEFAULT_SERVICE_PROFILES.items()
    }


def _default_service_rps_limits() -> Dict[str, float]:
    return {
        key: rps
        for key, (_name, _prio, rps, _port) in DEFAULT_SERVICE_PROFILES.items()
    }


def _url_port_or_default(url: str, fallback_port: int) -> int:
    parsed = urlparse(url)
    if parsed.port is not None:
        return parsed.port
    if parsed.scheme == "https":
        return 443
    if parsed.scheme == "http":
        return 80
    return fallback_port


def _default_service_control_ports() -> Dict[str, int]:
    return {
        key: default_control_port_for(port)
        for key, (_name, _prio, _rps, port) in DEFAULT_SERVICE_PROFILES.items()
    }


@dataclass(frozen=True)
class GatewayConfig:
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    queue_global_capacity: int = DEFAULT_QUEUE_GLOBAL_CAPACITY
    queue_per_service_cap: int = DEFAULT_QUEUE_PER_SERVICE_CAP
    queue_max_wait_seconds: float = DEFAULT_QUEUE_MAX_WAIT_SECONDS
    downstream_timeout_seconds: float = DEFAULT_DOWNSTREAM_TIMEOUT_SECONDS
    data_plane_enabled: bool = DEFAULT_DATA_PLANE_ENABLED
    data_plane_prefix: str = DEFAULT_DATA_PLANE_PREFIX
    request_id_header_enabled: bool = DEFAULT_REQUEST_ID_HEADER_ENABLED
    request_id_header: str = DEFAULT_REQUEST_ID_HEADER
    max_path_length: int = DEFAULT_MAX_PATH_LENGTH
    service_urls: Dict[str, str] = field(default_factory=_default_service_urls)
    service_rps_limits: Dict[str, float] = field(default_factory=_default_service_rps_limits)
    service_control_ports: Dict[str, int] = field(default_factory=_default_service_control_ports)
    internal_control_secret: Optional[str] = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if not self.host:
            raise ValueError("host must be non-empty")
        if not (1 <= self.port <= 65535):
            raise ValueError("port must be between 1 and 65535")
        if self.queue_global_capacity <= 0:
            raise ValueError("queue_global_capacity must be > 0")
        if self.queue_per_service_cap <= 0:
            raise ValueError("queue_per_service_cap must be > 0")
        if self.queue_per_service_cap > self.queue_global_capacity:
            raise ValueError("queue_per_service_cap cannot exceed queue_global_capacity")
        if not math.isfinite(self.queue_max_wait_seconds) or self.queue_max_wait_seconds <= 0:
            raise ValueError("queue_max_wait_seconds must be finite and > 0")
        if not math.isfinite(self.downstream_timeout_seconds) or self.downstream_timeout_seconds <= 0:
            raise ValueError("downstream_timeout_seconds must be finite and > 0")
        if self.max_path_length <= 0:
            raise ValueError("max_path_length must be > 0")
        if self.data_plane_prefix != DEFAULT_DATA_PLANE_PREFIX:
            raise ValueError("data_plane_prefix is fixed at '/gateway/'")
        if not self.request_id_header_enabled:
            raise ValueError("X-Request-ID correlation is required")
        if self.request_id_header != DEFAULT_REQUEST_ID_HEADER:
            raise ValueError("request_id_header is fixed at 'X-Request-ID'")
        for key, url in self.service_urls.items():
            if not url.startswith(("http://", "https://")):
                raise ValueError("invalid base URL for %s: %r" % (key, url))
        for key, rps in self.service_rps_limits.items():
            if not math.isfinite(rps) or rps <= 0:
                raise ValueError("invalid RPS limit for %s: %r" % (key, rps))

        used_ports: Dict[int, str] = {self.port: "gateway.port"}
        for key, url in self.service_urls.items():
            default_port = DEFAULT_SERVICE_PROFILES[key][3] if key in DEFAULT_SERVICE_PROFILES else 0
            svc_port = _url_port_or_default(url, default_port)
            used_ports.setdefault(svc_port, f"{key}.http_port")

        for key, cport in self.service_control_ports.items():
            if isinstance(cport, bool) or not isinstance(cport, int) or not (1 <= cport <= 65535):
                raise ValueError(f"invalid control port for {key}: {cport!r}")
            if cport in used_ports:
                raise ValueError(
                    f"control port collision for {key}: port {cport} conflicts with {used_ports[cport]}"
                )
            used_ports[cport] = f"{key}.control_port"

        if self.internal_control_secret is not None:
            object.__setattr__(
                self,
                "internal_control_secret",
                validate_control_secret(self.internal_control_secret),
            )

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "GatewayConfig":
        source = os.environ if env is None else env
        urls: Dict[str, str] = {}
        limits: Dict[str, float] = {}
        control_ports: Dict[str, int] = {}
        for key, (_name, _prio, default_rps, default_port) in DEFAULT_SERVICE_PROFILES.items():
            upper = key.upper()
            raw_url = source.get("SENTINELFLOW_%s_URL" % upper, "http://127.0.0.1:%d" % default_port)
            clean_url = raw_url.rstrip("/")
            urls[key] = clean_url
            limits[key] = _parse_float(
                source, "SENTINELFLOW_%s_RPS_LIMIT" % upper, default_rps
            )
            url_port = _url_port_or_default(clean_url, default_port)
            control_ports[key] = _parse_int(
                source,
                "SENTINELFLOW_%s_CONTROL_PORT" % upper,
                default_control_port_for(url_port),
            )

        prefix = source.get("SENTINELFLOW_DATA_PLANE_PREFIX")
        if prefix is not None and prefix != DEFAULT_DATA_PLANE_PREFIX:
            raise ValueError("SENTINELFLOW_DATA_PLANE_PREFIX is fixed at '/gateway/'")

        raw_secret = source.get("SENTINELFLOW_INTERNAL_CONTROL_SECRET")
        if raw_secret is not None:
            validate_control_secret(raw_secret)

        return cls(
            host=source.get("SENTINELFLOW_HOST", DEFAULT_HOST) or DEFAULT_HOST,
            port=_parse_int(source, "SENTINELFLOW_PORT", DEFAULT_PORT),
            queue_global_capacity=_parse_int(
                source, "SENTINELFLOW_QUEUE_GLOBAL_CAPACITY", DEFAULT_QUEUE_GLOBAL_CAPACITY
            ),
            queue_per_service_cap=_parse_int(
                source, "SENTINELFLOW_QUEUE_PER_SERVICE_CAP", DEFAULT_QUEUE_PER_SERVICE_CAP
            ),
            queue_max_wait_seconds=_parse_float(
                source, "SENTINELFLOW_QUEUE_MAX_WAIT_SECONDS", DEFAULT_QUEUE_MAX_WAIT_SECONDS
            ),
            downstream_timeout_seconds=_parse_float(
                source, "SENTINELFLOW_DOWNSTREAM_TIMEOUT_SECONDS", DEFAULT_DOWNSTREAM_TIMEOUT_SECONDS
            ),
            data_plane_enabled=_parse_bool(
                source, "SENTINELFLOW_DATA_PLANE_ENABLED", PENDING_DATA_PLANE_ENABLED
            ),
            data_plane_prefix=DEFAULT_DATA_PLANE_PREFIX,
            request_id_header_enabled=_parse_bool(
                source, "SENTINELFLOW_REQUEST_ID_HEADER_ENABLED", DEFAULT_REQUEST_ID_HEADER_ENABLED
            ),
            request_id_header=source.get(
                "SENTINELFLOW_REQUEST_ID_HEADER", DEFAULT_REQUEST_ID_HEADER
            )
            or DEFAULT_REQUEST_ID_HEADER,
            max_path_length=_parse_int(
                source, "SENTINELFLOW_MAX_PATH_LENGTH", PENDING_MAX_PATH_LENGTH
            ),
            service_urls=urls,
            service_rps_limits=limits,
            service_control_ports=control_ports,
            internal_control_secret=raw_secret.strip() if raw_secret is not None else None,
        )
