"""Risk interpretation policy for the Adaptive Controller.

APPROVAL STATUS: The risk bands (0.30, 0.45, 0.70) and reduction percentages are
configurable prototype defaults from TRD/PRD. They are recorded in the calibrated
artifact manifest (controller_risk_bands: [0.3, 0.45, 0.7]) and are consistent with
the project documentation. They have NOT been formally approved for automatic enforcement
through the Gateway policy application boundary.

Phase 3 produces proposals only. Phase 4 will add the enforcement step after approval.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, Tuple


RISK_POLICY_VERSION = "v1-trd-defaults-proposed"
"""Version identifier for the risk-policy configuration.
Updated here whenever risk bands, reduction percentages, or stability rules change.
"""


@dataclass(frozen=True)
class RiskBand:
    """One risk-score band and its corresponding controller action."""
    lower_inclusive: float  # score >= lower_inclusive
    upper_exclusive: float  # score < upper_exclusive (use math.inf for the top band)
    action: str             # 'reduce_high', 'reduce_low', 'hold', 'recover_candidate'


@dataclass(frozen=True)
class RiskPolicy:
    """Configurable risk-interpretation policy for the Adaptive Controller.

    All numeric parameters are configurable. The defaults match TRD/PRD §11
    and the manifest controller_risk_bands. They are NOT formally approved
    for auto-enforcement and are labelled as proposals in Phase 3.
    """
    # Risk bands (lower inclusive boundary)
    band_critical: float = 0.70   # reduce by high_reduction_pct
    band_elevated: float = 0.45   # reduce by low_reduction_pct
    band_watch: float = 0.30      # hold
    # band_low: everything below 0.30 is a recovery candidate

    # Reduction percentages (fraction of CURRENT active limit)
    high_reduction_pct: float = 0.20   # 20% reduction at critical band
    low_reduction_pct: float = 0.10    # 10% reduction at elevated band

    # Stability requirements
    consecutive_high_risk_before_reduce: int = 1   # samples required before first REDUCE
    consecutive_low_risk_before_recover: int = 10  # consecutive low-risk samples before recovery

    # Bounds (fraction of configured baseline)
    min_rate_factor: float = 0.25   # 25% of baseline floor
    max_rate_factor: float = 1.00   # 100% of baseline ceiling

    # Cooldown between policy changes (seconds)
    cooldown_seconds: float = 5.0

    # Recovery step size (fraction of configured baseline added per step)
    recovery_step_pct: float = 0.10   # +10% of baseline per recovery step

    # Minimum time between recovery steps (seconds)
    recovery_interval_seconds: float = 10.0

    # Maximum single reduction (fraction of CURRENT active limit)
    max_single_reduction_pct: float = 0.20

    version: str = RISK_POLICY_VERSION

    def get_action_for_score(self, risk_score: float) -> str:
        """Return the action string for a given risk score."""
        if not math.isfinite(risk_score) or risk_score < 0.0 or risk_score > 1.0:
            raise ValueError(f"risk_score must be finite and in [0,1], got {risk_score!r}")
        if risk_score >= self.band_critical:
            return "reduce_high"
        if risk_score >= self.band_elevated:
            return "reduce_low"
        if risk_score >= self.band_watch:
            return "hold"
        return "recover_candidate"

    def compute_reduced_rate(self, current_rps: float, action: str, baseline_rps: float) -> float:
        """Compute the target rate after a reduction, clamped to [min, max] of baseline."""
        if action == "reduce_high":
            pct = self.high_reduction_pct
        elif action == "reduce_low":
            pct = self.low_reduction_pct
        else:
            raise ValueError(f"action {action!r} does not reduce rate")
        raw = current_rps * (1.0 - pct)
        min_rps = baseline_rps * self.min_rate_factor
        max_rps = baseline_rps * self.max_rate_factor
        return max(min_rps, min(max_rps, raw))

    def compute_recovery_rate(self, current_rps: float, baseline_rps: float) -> float:
        """Compute the target rate after one recovery step, clamped to [min, max] of baseline."""
        step = baseline_rps * self.recovery_step_pct
        raw = current_rps + step
        min_rps = baseline_rps * self.min_rate_factor
        max_rps = baseline_rps * self.max_rate_factor
        return max(min_rps, min(max_rps, raw))


DEFAULT_RISK_POLICY = RiskPolicy()
