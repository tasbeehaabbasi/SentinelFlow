"""Central authorization gate for Adaptive Controller policy enforcement."""

from __future__ import annotations

import os
from dataclasses import dataclass

AUTOMATIC_ENFORCEMENT_ENV = "SENTINELFLOW_ADAPTIVE_ENFORCEMENT_ENABLED"


@dataclass(frozen=True)
class AutomaticEnforcementGate:
    """Fail-safe authorization for automatic Gateway policy application."""

    enabled: bool = False

    @classmethod
    def from_env(cls) -> "AutomaticEnforcementGate":
        raw = os.environ.get(AUTOMATIC_ENFORCEMENT_ENV)
        if not isinstance(raw, str):
            return cls(enabled=False)
        return cls(enabled=raw.strip() == "true")

    def diagnostics(self) -> dict[str, object]:
        return {
            "enabled": self.enabled,
            "authorizationEnv": AUTOMATIC_ENFORCEMENT_ENV,
            "mode": "automatic" if self.enabled else "proposal-only",
        }
