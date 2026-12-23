"""Controller decision and proposal models for the Adaptive Controller."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Literal, Optional
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, field_validator, model_validator


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _format_utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class ControllerDecisionState(str, Enum):
    HOLD = "hold"
    MONITOR = "monitor"
    REDUCE = "reduce"
    RECOVER = "recover"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"


POLICY_ACTION_STATUS_FOR_DECISION = {
    ControllerDecisionState.HOLD: "proposed",        # no-change proposal
    ControllerDecisionState.MONITOR: "proposed",
    ControllerDecisionState.REDUCE: "proposed",
    ControllerDecisionState.RECOVER: "proposed",
    ControllerDecisionState.UNAVAILABLE: "failed",
    ControllerDecisionState.FAILED: "failed",
}

EVENT_TYPE_FOR_DECISION = {
    ControllerDecisionState.HOLD: "risk_evaluated",
    ControllerDecisionState.MONITOR: "risk_evaluated",
    ControllerDecisionState.REDUCE: "policy_proposed",
    ControllerDecisionState.RECOVER: "recovery_step",
    ControllerDecisionState.UNAVAILABLE: "input_unavailable",
    ControllerDecisionState.FAILED: "input_unavailable",
}

SEVERITY_FOR_DECISION = {
    ControllerDecisionState.HOLD: "info",
    ControllerDecisionState.MONITOR: "info",
    ControllerDecisionState.REDUCE: "warning",
    ControllerDecisionState.RECOVER: "info",
    ControllerDecisionState.UNAVAILABLE: "warning",
    ControllerDecisionState.FAILED: "error",
}


@dataclass(frozen=True)
class PolicySnapshot:
    """Minimal immutable policy snapshot for controller tracking."""
    service_key: str
    rate_limit_rps: float
    version: int
    is_baseline: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "serviceKey": self.service_key,
            "rateLimitRps": self.rate_limit_rps,
            "version": self.version,
        }


@dataclass
class ServiceControllerState:
    """Per-service, per-experiment mutable controller state."""
    service_key: str
    experiment_id: UUID
    baseline_rps: float
    current_rps: float
    current_version: int = 0
    # Hysteresis counters
    consecutive_low_risk_samples: int = 0
    consecutive_high_risk_samples: int = 0
    # Timing
    last_policy_change_monotonic: float = 0.0
    last_recovery_step_monotonic: float = 0.0
    # State flags
    in_recovery: bool = False
    # Proposal dedup: track last proposed rate to avoid duplicate proposals
    last_proposed_rps: Optional[float] = None
    last_proposed_version: int = 0


@dataclass(frozen=True)
class ControllerDecision:
    """Immutable record of one controller evaluation cycle output."""
    id: UUID
    experiment_id: UUID
    service_id: UUID
    service_key: str
    prediction_id: Optional[UUID]
    model_version: Optional[str]
    risk_policy_version: str
    previous_policy: Optional[PolicySnapshot]
    decision_state: ControllerDecisionState
    reason: str
    created_at: datetime
    # Proposed rate; None for HOLD/MONITOR/UNAVAILABLE/FAILED
    proposed_rate_limit_rps: Optional[float] = None
    proposed_policy_version: Optional[int] = None
    # Risk score used for this decision (None when unavailable)
    risk_score_used: Optional[float] = None
    # Correlation across related events
    correlation_id: UUID = field(default_factory=uuid4)

    def to_api_dict(self) -> Dict[str, Any]:
        return {
            "id": str(self.id),
            "experimentId": str(self.experiment_id),
            "serviceId": str(self.service_id),
            "serviceKey": self.service_key,
            "predictionId": str(self.prediction_id) if self.prediction_id else None,
            "modelVersion": self.model_version,
            "riskPolicyVersion": self.risk_policy_version,
            "previousPolicy": self.previous_policy.to_dict() if self.previous_policy else None,
            "decisionState": self.decision_state.value,
            "reason": self.reason,
            "createdAt": _format_utc_iso(self.created_at),
            "proposedRateLimitRps": self.proposed_rate_limit_rps,
            "proposedPolicyVersion": self.proposed_policy_version,
            "riskScoreUsed": self.risk_score_used,
            "correlationId": str(self.correlation_id),
        }
