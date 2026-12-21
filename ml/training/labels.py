"""Timestamp-aware 5-second degradation label generator.

Canonical label definition (PRD §6.1, TRD §8.1, AGENTS.md §10):
At sample timestamp t for `(experiment_id, service_id)`, the future label is 1
if, within `(t, t + horizon_seconds]`, either:
  - `error_rate >= 0.05` for 3 consecutive 1-second valid samples, OR
  - `latency_ms >= 1000.0` for 3 consecutive 1-second valid samples.

Trailing observations lacking the full 5-second future horizon (`t + 5s > run_end`)
are excluded (`label = pd.NA`). Warm-up observations, monitoring gaps, null
future label metrics, and stale future samples are never treated as evidence that
a horizon is healthy. They reset degradation streaks and leave the label unknown
unless an independently observed, contiguous positive streak establishes label 1.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import pandas as pd

LABEL_SPEC_VERSION: str = "degradation-5s-v2"
DEFAULT_HORIZON_SECONDS: float = 5.0
DEFAULT_ERROR_RATE_THRESHOLD: float = 0.05
DEFAULT_LATENCY_MS_THRESHOLD: float = 1000.0
DEFAULT_CONSECUTIVE_SAMPLES: int = 3
DEFAULT_EXPECTED_STEP_SECONDS: float = 1.0
DEFAULT_STEP_TOLERANCE_SECONDS: float = 0.25


@dataclass(frozen=True)
class LabelConfig:
    """Versioned parameters for future degradation labeling."""

    label_version: str = LABEL_SPEC_VERSION
    horizon_seconds: float = DEFAULT_HORIZON_SECONDS
    error_rate_threshold: float = DEFAULT_ERROR_RATE_THRESHOLD
    latency_ms_threshold: float = DEFAULT_LATENCY_MS_THRESHOLD
    consecutive_samples: int = DEFAULT_CONSECUTIVE_SAMPLES
    expected_step_seconds: float = DEFAULT_EXPECTED_STEP_SECONDS
    step_tolerance_seconds: float = DEFAULT_STEP_TOLERANCE_SECONDS
    respect_stale: bool = True

    def __post_init__(self) -> None:
        if not self.label_version or not self.label_version.strip():
            raise ValueError("label_version must be non-empty")
        if not math.isfinite(self.horizon_seconds) or self.horizon_seconds <= 0.0:
            raise ValueError("horizon_seconds must be finite and > 0")
        if not math.isfinite(self.error_rate_threshold) or not (0.0 <= self.error_rate_threshold <= 1.0):
            raise ValueError("error_rate_threshold must be between 0.0 and 1.0")
        if not math.isfinite(self.latency_ms_threshold) or self.latency_ms_threshold < 0.0:
            raise ValueError("latency_ms_threshold must be >= 0")
        if self.consecutive_samples < 1:
            raise ValueError("consecutive_samples must be >= 1")
        if not math.isfinite(self.expected_step_seconds) or self.expected_step_seconds <= 0.0:
            raise ValueError("expected_step_seconds must be > 0")
        if not math.isfinite(self.step_tolerance_seconds) or self.step_tolerance_seconds < 0.0:
            raise ValueError("step_tolerance_seconds must be >= 0")

    def to_dict(self) -> dict[str, Any]:
        return {
            "label_version": self.label_version,
            "horizon_seconds": self.horizon_seconds,
            "error_rate_threshold": self.error_rate_threshold,
            "latency_ms_threshold": self.latency_ms_threshold,
            "consecutive_samples": self.consecutive_samples,
            "expected_step_seconds": self.expected_step_seconds,
            "step_tolerance_seconds": self.step_tolerance_seconds,
            "respect_stale": self.respect_stale,
        }


def generate_degradation_labels(
    joined_df: pd.DataFrame,
    config: LabelConfig | None = None,
) -> pd.DataFrame:
    """Attach 5-second future degradation labels to a joined monitoring DataFrame."""
    cfg = config or LabelConfig()

    required_cols = ("experiment_id", "service_id", "cycle_at", "error_rate", "latency_ms", "is_stale")
    missing = [col for col in required_cols if col not in joined_df.columns]
    if missing:
        raise ValueError(f"Joined DataFrame is missing required labeling columns: {missing}")

    out = joined_df.copy()
    # These fields are emitted by the joiner. Defaults retain compatibility for
    # callers providing a legacy pre-joined frame, while the Core loader always
    # supplies the cleaner-authored values.
    if "in_warmup" not in out.columns:
        out["in_warmup"] = False
    if "after_gap" not in out.columns:
        out["after_gap"] = False
    if out.empty:
        out["label"] = pd.Series(dtype="Int64")
        out["has_sufficient_horizon"] = pd.Series(dtype="bool")
        out["future_evidence_complete"] = pd.Series(dtype="bool")
        out["future_evidence_issue"] = pd.Series(dtype="object")
        out["label_reason"] = pd.Series(dtype="object")
        out["label_version"] = pd.Series(dtype="object")
        return out

    labels: list[Any] = [pd.NA] * len(out)
    has_horizon: list[bool] = [False] * len(out)
    future_complete: list[bool] = [False] * len(out)
    future_issues: list[str | None] = [None] * len(out)
    reasons: list[str] = ["unprocessed"] * len(out)

    horizon_ns = int(round(cfg.horizon_seconds * 1_000_000_000))
    min_step_ns = max(1, int(round((cfg.expected_step_seconds - cfg.step_tolerance_seconds) * 1_000_000_000)))
    max_step_ns = int(round((cfg.expected_step_seconds + cfg.step_tolerance_seconds) * 1_000_000_000))

    # Flag rows missing grouping keys immediately without leaking across runs.
    for idx in range(len(out)):
        exp_val = out.iloc[idx]["experiment_id"]
        svc_val = out.iloc[idx]["service_id"]
        ts_val = out.iloc[idx]["cycle_at"]
        if pd.isna(exp_val):
            reasons[idx] = "missing_experiment_id"
        elif pd.isna(svc_val):
            reasons[idx] = "missing_service_id"
        elif pd.isna(ts_val):
            reasons[idx] = "missing_timestamp"

    valid_group_mask = (
        out["experiment_id"].notna() & out["service_id"].notna() & out["cycle_at"].notna()
    )
    grouped = out.loc[valid_group_mask].groupby(
        ["experiment_id", "service_id"], sort=False
    )

    for _group_key, group_df in grouped:
        ordered = group_df.sort_values("cycle_at", kind="mergesort")
        pos_indices = [out.index.get_loc(idx) for idx in ordered.index]

        ts_series = pd.to_datetime(ordered["cycle_at"], utc=True)
        times_ns = [int(ts.value) for ts in ts_series]
        run_end_ns = max(times_ns)

        is_stale_vals = ordered["is_stale"].fillna(True).astype(bool).tolist()
        warmup_vals = ordered["in_warmup"].fillna(False).astype(bool).tolist()
        after_gap_vals = ordered["after_gap"].fillna(False).astype(bool).tolist()
        err_series = ordered["error_rate"].tolist()
        lat_series = ordered["latency_ms"].tolist()

        n = len(pos_indices)
        for i in range(n):
            out_pos = pos_indices[i]
            t_i = times_ns[i]
            horizon_end = t_i + horizon_ns
            if warmup_vals[i]:
                labels[out_pos] = pd.NA
                has_horizon[out_pos] = False
                future_complete[out_pos] = False
                future_issues[out_pos] = "current_warmup"
                reasons[out_pos] = "current_in_warmup"
                continue
            if horizon_end > run_end_ns:
                has_horizon[out_pos] = False
                labels[out_pos] = pd.NA
                reasons[out_pos] = "insufficient_horizon"
                continue

            has_horizon[out_pos] = True
            err_streak = 0
            lat_streak = 0
            prev_valid_ns: int | None = None
            err_positive = False
            lat_positive = False
            first_issue: str | None = None
            for j in range(i + 1, n):
                t_j = times_ns[j]
                if t_j <= t_i:
                    continue
                if t_j > horizon_end:
                    # A cleaner flag or a discontinuity crossing the end of the
                    # requested horizon means the last in-window sample did not
                    # establish complete coverage. The unchanged 1.25s tolerance
                    # defines this continuity check.
                    if after_gap_vals[j] or (
                        prev_valid_ns is None
                        or not (min_step_ns <= (t_j - prev_valid_ns) <= max_step_ns)
                    ):
                        first_issue = first_issue or "gap"
                    break

                issue: str | None = None
                if after_gap_vals[j]:
                    issue = "gap"
                elif prev_valid_ns is not None and not (
                    min_step_ns <= (t_j - prev_valid_ns) <= max_step_ns
                ):
                    issue = "gap"
                elif warmup_vals[j]:
                    issue = "warmup"
                elif is_stale_vals[j]:
                    issue = "stale"
                elif pd.isna(err_series[j]) or pd.isna(lat_series[j]):
                    issue = "missing_metric"

                if issue is not None:
                    first_issue = first_issue or issue
                    err_streak = 0
                    lat_streak = 0
                    prev_valid_ns = None
                    continue

                contiguous = (
                    prev_valid_ns is not None
                    and min_step_ns <= (t_j - prev_valid_ns) <= max_step_ns
                )
                err_streak = (
                    err_streak + 1
                    if contiguous and float(err_series[j]) >= cfg.error_rate_threshold
                    else (1 if float(err_series[j]) >= cfg.error_rate_threshold else 0)
                )
                lat_streak = (
                    lat_streak + 1
                    if contiguous and float(lat_series[j]) >= cfg.latency_ms_threshold
                    else (1 if float(lat_series[j]) >= cfg.latency_ms_threshold else 0)
                )
                err_positive = err_positive or err_streak >= cfg.consecutive_samples
                lat_positive = lat_positive or lat_streak >= cfg.consecutive_samples
                prev_valid_ns = t_j

            future_complete[out_pos] = first_issue is None
            future_issues[out_pos] = first_issue
            if err_positive and lat_positive:
                labels[out_pos] = 1
                reasons[out_pos] = "positive_both" if first_issue is None else f"positive_both_with_future_{first_issue}"
            elif err_positive:
                labels[out_pos] = 1
                reasons[out_pos] = (
                    "positive_error_rate"
                    if first_issue is None
                    else f"positive_error_rate_with_future_{first_issue}"
                )
            elif lat_positive:
                labels[out_pos] = 1
                reasons[out_pos] = (
                    "positive_latency_ms"
                    if first_issue is None
                    else f"positive_latency_ms_with_future_{first_issue}"
                )
            elif first_issue is not None:
                labels[out_pos] = pd.NA
                reasons[out_pos] = f"future_{first_issue}"
            else:
                labels[out_pos] = 0
                reasons[out_pos] = "negative"

    out["label"] = pd.Series(labels, index=out.index, dtype="Int64")
    out["has_sufficient_horizon"] = pd.Series(has_horizon, index=out.index, dtype="bool")
    out["future_evidence_complete"] = pd.Series(
        future_complete, index=out.index, dtype="bool"
    )
    out["future_evidence_issue"] = pd.Series(future_issues, index=out.index, dtype="object")
    out["label_reason"] = pd.Series(reasons, index=out.index, dtype="object")
    out["label_version"] = cfg.label_version
    return out
