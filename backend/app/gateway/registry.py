"""In-memory Service Registry (Member 1).

Seeded from configuration with the five canonical profiles. The request path
reads only this in-memory snapshot, never the database. Priority is read from
configuration, never inferred from a service name.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Dict, List, Mapping, Optional, Protocol

from .config import DEFAULT_SERVICE_PROFILES, GatewayConfig

VALID_PRIORITIES = frozenset({"critical", "normal", "background"})


@dataclass(frozen=True)
class ServiceRecord:
    key: str
    name: str
    base_url: str
    priority: str
    configured_rps_limit: float
    enabled: bool = True
    health_endpoint: str = "/health"
    metrics_endpoint: str = "/metrics"

    def __post_init__(self) -> None:
        if not self.key:
            raise ValueError("service key must be non-empty")
        if self.priority not in VALID_PRIORITIES:
            raise ValueError("invalid priority: %r" % (self.priority,))
        limit = self.configured_rps_limit
        if (
            not isinstance(limit, (int, float))
            or isinstance(limit, bool)
            or not math.isfinite(limit)
            or limit <= 0
        ):
            raise ValueError("configured_rps_limit must be a finite number > 0")
        if not self.base_url.startswith(("http://", "https://")):
            raise ValueError("base_url must be http(s)")


class RegistryLoader(Protocol):
    """Loader interface so Member 3 or a DB startup layer can supply records."""

    def load(self) -> List[ServiceRecord]: ...


class ServiceRegistry:
    def __init__(self, records: Optional[List[ServiceRecord]] = None) -> None:
        self._services: Dict[str, ServiceRecord] = self._index_records(records or [])

    @staticmethod
    def _index_records(records: List[ServiceRecord]) -> Dict[str, ServiceRecord]:
        indexed: Dict[str, ServiceRecord] = {}
        for rec in records:
            if rec.key in indexed:
                raise ValueError("duplicate service key: %s" % rec.key)
            indexed[rec.key] = rec
        return indexed

    @classmethod
    def from_config(cls, config: GatewayConfig) -> "ServiceRegistry":
        """Build the registry from a validated GatewayConfig."""
        records: List[ServiceRecord] = []
        for key, (name, priority, default_rps, default_port) in DEFAULT_SERVICE_PROFILES.items():
            url = config.service_urls.get(key, "http://127.0.0.1:%d" % default_port).rstrip("/")
            rps = config.service_rps_limits.get(key, default_rps)
            records.append(ServiceRecord(key, name, url, priority, rps))
        return cls(records)

    @classmethod
    def from_defaults(cls, env: Optional[Mapping[str, str]] = None) -> "ServiceRegistry":
        """Seed the five profiles. Base URLs and baseline limits can be overridden
        with SENTINELFLOW_<KEY>_URL and SENTINELFLOW_<KEY>_RPS_LIMIT."""
        return cls.from_config(GatewayConfig.from_env(env or {}))

    @classmethod
    def from_loader(cls, loader: RegistryLoader) -> "ServiceRegistry":
        """Construct a registry snapshot from an external loader."""
        return cls(loader.load())

    def reload_from_loader(self, loader: RegistryLoader) -> None:
        """Atomically replace the in-memory snapshot from a loader."""
        self._services = self._index_records(loader.load())

    def get(self, key: str) -> Optional[ServiceRecord]:
        return self._services.get(key)  # exact, case-sensitive

    def list(self) -> List[ServiceRecord]:
        return list(self._services.values())

    def set_enabled(self, key: str, enabled: bool) -> ServiceRecord:
        rec = self._services.get(key)
        if rec is None:
            raise KeyError(key)
        updated = replace(rec, enabled=enabled)
        self._services[key] = updated
        return updated
