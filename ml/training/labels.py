"""Timestamp-aware 5-second degradation label generator.

Canonical label definition (PRD §6.1, TRD §8.1, AGENTS.md §10):
At sample timestamp t for `(experiment_id, service_id)`, the future label is 1
if, within `(t, t + horizon_seconds]`, either:
  - `error_rate >= 0.05` for 3 consecutive 1-second valid samples, OR
  - `latency_ms >= 1000.0` for 3 consecutive 1-second valid samples.

Trailing observations lacking the full 5-second future horizon (`t + 5s > run_end`)
are excluded (`label = pd.NA`). Missing cycles (gaps > expected step + tolerance),
null metric values, and stale samples (`is_stale == True`) reset streaks and are
never bridged or zero-filled.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import pandas as pd

LABEL_SPEC_VERSION: str = "degradation-5s-v1"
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


def _check_consecutive_condition(
    future_times_ns: list[int],
    future_triggered: list[bool],
    *,
    required_consecutive: int,
    min_step_ns: int,
    max_step_ns: int,
) -> bool:
    streak = 0
    prev_ns: int | None = None
    for ts_ns, ok in zip(future_times_ns, future_triggered):
        if not ok:
            streak = 0
            prev_ns = None
            continue
        if prev_ns is not None and (min_step_ns <= (ts_ns - prev_ns) <= max_step_ns):
            streak += 1
        else:
            streak = 1
        prev_ns = ts_ns
        if streak >= required_consecutive:
            return True
    return False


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
    if out.empty:
        out["label"] = pd.Series(dtype="Int64")
        out["has_sufficient_horizon"] = pd.Series(dtype="bool")
        out["label_reason"] = pd.Series(dtype="object")
        out["label_version"] = pd.Series(dtype="object")
        return out

    labels: list[Any] = [pd.NA] * len(out)
    has_horizon: list[bool] = [False] * len(out)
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
        err_series = ordered["error_rate"].tolist()
        lat_series = ordered["latency_ms"].tolist()

        err_triggered = [
            (not (cfg.respect_stale and stale))
            and (val is not None and not pd.isna(val) and float(val) >= cfg.error_rate_threshold)
            for stale, val in zip(is_stale_vals, err_series)
        ]
        lat_triggered = [
            (not (cfg.respect_stale and stale))
            and (val is not None and not pd.isna(val) and float(val) >= cfg.latency_ms_threshold)
            for stale, val in zip(is_stale_vals, lat_series)
        ]

        n = len(pos_indices)
        for i in range(n):
            out_pos = pos_indices[i]
            t_i = times_ns[i]
            horizon_end = t_i + horizon_ns
            if horizon_end > run_end_ns:
                has_horizon[out_pos] = False
                labels[out_pos] = pd.NA
                reasons[out_pos] = "insufficient_horizon"
                continue

            has_horizon[out_pos] = True

            future_times: list[int] = []
            future_err: list[bool] = []
            future_lat: list[bool] = []
            for j in range(i + 1, n):
                t_j = times_ns[j]
                if t_j <= t_i:
                    continue
                if t_j > horizon_end:
                    break
                future_times.append(t_j)
                future_err.append(err_triggered[j])
                future_lat.append(lat_triggered[j])

            err_pos = _check_consecutive_condition(
                future_times,
                future_err,
                required_consecutive=cfg.consecutive_samples,
                min_step_ns=min_step_ns,
                max_step_ns=max_step_ns,
            )
            lat_pos = _check_consecutive_condition(
                future_times,
                future_lat,
                required_consecutive=cfg.consecutive_samples,
                min_step_ns=min_step_ns,
                max_step_ns=max_step_ns,
            )

            if err_pos and lat_pos:
                labels[out_pos] = 1
                reasons[out_pos] = "positive_both"
            elif err_pos:
                labels[out_pos] = 1
                reasons[out_pos] = "positive_error_rate"
            elif lat_pos:
                labels[out_pos] = 1
                reasons[out_pos] = "positive_latency_ms"
            else:
                labels[out_pos] = 0
                reasons[out_pos] = "negative"

    out["label"] = pd.Series(labels, index=out.index, dtype="Int64")
    out["has_sufficient_horizon"] = pd.Series(has_horizon, index=out.index, dtype="bool")
    out["label_reason"] = pd.Series(reasons, index=out.index, dtype="object")
    out["label_version"] = cfg.label_version
    return out
