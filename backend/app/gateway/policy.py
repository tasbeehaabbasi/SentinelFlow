"""Gateway policy proposal validation and application boundary (Member 1).

The Adaptive Controller submits a versioned proposal; the gateway validates
bounds, monotonicity, and traffic-manager acceptance before reporting applied
or rejected. A persisted DB row never counts as applied until this succeeds.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, Optional, Protocol

from .registry import ServiceRegistry
from .traffic_port import TrafficManagerClosedError, UnknownServiceError

VALID_POLICY_MODES = frozenset({"fixed", "adaptive"})
ADAPTIVE_MIN_FACTOR = 0.25
ADAPTIVE_MAX_FACTOR = 1.00
TRAFFIC_MIN_RATE_RPS = 1.0


class PolicyTrafficTarget(Protocol):
    """Subset of TrafficManager v3.0 used by policy application."""

    def update_service_policy(self, service_key: str, rps_limit: float) -> object: ...


@dataclass(frozen=True)
class PolicyProposal:
    service_key: str
    proposed_rate_limit_rps: float
    version: int
    policy_mode: str = "adaptive"
    reason: Optional[str] = None


@dataclass(frozen=True)
class PolicyApplicationResult:
    status: str  # "applied" or "rejected"
    service_key: str
    version: int
    applied_rate_limit_rps: Optional[float]
    reason: str


class PolicyVersionTracker:
    """Tracks the highest applied policy version per service in memory."""

    def __init__(self) -> None:
        self._versions: Dict[str, int] = {}

    def last_version(self, service_key: str) -> int:
        return self._versions.get(service_key, 0)

    def seed_version(self, service_key: str, version: int) -> None:
        """Initialize or advance a service's version without ever lowering it."""
        if (
            isinstance(version, int)
            and not isinstance(version, bool)
            and version > self._versions.get(service_key, 0)
        ):
            self._versions[service_key] = version

    def record_applied(self, service_key: str, version: int) -> None:
        self._versions[service_key] = version


def _reject(proposal: PolicyProposal, reason: str) -> PolicyApplicationResult:
    return PolicyApplicationResult(
        status="rejected",
        service_key=proposal.service_key,
        version=proposal.version,
        applied_rate_limit_rps=None,
        reason=reason,
    )


def validate_policy_proposal(
    proposal: PolicyProposal,
    *,
    registry: ServiceRegistry,
    version_tracker: Optional[PolicyVersionTracker] = None,
) -> PolicyApplicationResult:
    """Validate a proposal without applying or updating Gateway state."""
    service = registry.get(proposal.service_key)
    if service is None:
        return _reject(proposal, "Unknown service key.")
    if proposal.policy_mode not in VALID_POLICY_MODES:
        return _reject(proposal, "Invalid policy mode.")
    if not isinstance(proposal.version, int) or isinstance(proposal.version, bool) or proposal.version <= 0:
        return _reject(proposal, "Policy version must be a positive integer.")
    if version_tracker is not None and proposal.version <= version_tracker.last_version(proposal.service_key):
        return _reject(proposal, "Policy version must increase monotonically.")

    rate = proposal.proposed_rate_limit_rps
    if (
        not isinstance(rate, (int, float))
        or isinstance(rate, bool)
        or not math.isfinite(rate)
        or rate <= 0
    ):
        return _reject(proposal, "Rate limit must be a finite number > 0.")
    if rate < TRAFFIC_MIN_RATE_RPS:
        return _reject(proposal, "Rate limit must be >= 1.0 RPS.")

    baseline = service.configured_rps_limit
    if proposal.policy_mode == "fixed":
        if float(rate) != float(baseline):
            return _reject(proposal, "Fixed policy mode does not allow rate changes.")
    else:
        min_allowed = baseline * ADAPTIVE_MIN_FACTOR
        max_allowed = baseline * ADAPTIVE_MAX_FACTOR
        if rate < min_allowed or rate > max_allowed:
            return _reject(
                proposal,
                "Proposed rate limit is outside adaptive bounds (25%-100% of baseline).",
            )
    return PolicyApplicationResult(
        status="applied",
        service_key=proposal.service_key,
        version=proposal.version,
        applied_rate_limit_rps=float(rate),
        reason="Proposal is valid.",
    )


def apply_policy_proposal(
    proposal: PolicyProposal,
    *,
    registry: ServiceRegistry,
    traffic_manager: PolicyTrafficTarget,
    version_tracker: Optional[PolicyVersionTracker] = None,
) -> PolicyApplicationResult:
    """Validate a controller proposal and apply it atomically via TrafficManager."""
    validation = validate_policy_proposal(
        proposal,
        registry=registry,
        version_tracker=version_tracker,
    )
    if validation.status != "applied":
        return validation
    rate = float(proposal.proposed_rate_limit_rps)
    version = proposal.version

    try:
        traffic_manager.update_service_policy(proposal.service_key, float(rate))
    except (ValueError, UnknownServiceError, TrafficManagerClosedError):
        return _reject(proposal, "Traffic manager rejected policy update.")

    if version_tracker is not None:
        version_tracker.record_applied(proposal.service_key, version)

    return PolicyApplicationResult(
        status="applied",
        service_key=proposal.service_key,
        version=version,
        applied_rate_limit_rps=float(rate),
        reason=proposal.reason or "Policy applied.",
    )
