"""Canonical 5-feature contract and two-row monitoring sample joiner.

Joins `source='service'` (providing `cpu`) and `source='gateway'` (providing
`latency_ms`, `rps`, `error_rate`, `queue_depth`) on `(experiment_id, service_id, cycle_at)`,
where `cycle_at` comes from `metadata['cycle_at']` when available and falls back
to `observed_at` otherwise. Original `service_observed_at` and `gateway_observed_at`
timestamps, stale flags, missing values, and unpaired rows are always preserved.
"""
from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

import numpy as np
import pandas as pd

FEATURE_SPEC_VERSION: str = "features-v1"

CANONICAL_FEATURE_COLUMNS: tuple[str, ...] = (
    "cpu",
    "latency_ms",
    "rps",
    "error_rate",
    "queue_depth",
)

CANONICAL_API_FEATURE_NAMES: tuple[str, ...] = (
    "cpu",
    "latencyMs",
    "rps",
    "errorRate",
    "queueDepth",
)

SNAKE_TO_API_FEATURE_NAMES: dict[str, str] = dict(
    zip(CANONICAL_FEATURE_COLUMNS, CANONICAL_API_FEATURE_NAMES)
)
API_TO_SNAKE_FEATURE_NAMES: dict[str, str] = dict(
    zip(CANONICAL_API_FEATURE_NAMES, CANONICAL_FEATURE_COLUMNS)
)

_VALID_SOURCES = frozenset({"service", "gateway"})


@dataclass(frozen=True)
class JoinDiagnostics:
    """Summary counters for a two-row monitoring sample join."""

    total_input_rows: int
    service_rows: int
    gateway_rows: int
    joined_rows: int
    paired_rows: int
    unpaired_service_rows: int
    unpaired_gateway_rows: int
    stale_rows: int
    missing_feature_rows: int
    fallback_cycle_at_rows: int
    duplicate_rows_collapsed: int

    def to_dict(self) -> dict[str, int]:
        return {
            "total_input_rows": self.total_input_rows,
            "service_rows": self.service_rows,
            "gateway_rows": self.gateway_rows,
            "joined_rows": self.joined_rows,
            "paired_rows": self.paired_rows,
            "unpaired_service_rows": self.unpaired_service_rows,
            "unpaired_gateway_rows": self.unpaired_gateway_rows,
            "stale_rows": self.stale_rows,
            "missing_feature_rows": self.missing_feature_rows,
            "fallback_cycle_at_rows": self.fallback_cycle_at_rows,
            "duplicate_rows_collapsed": self.duplicate_rows_collapsed,
        }


@dataclass(frozen=True)
class JoinedSamplesResult:
    """Output of `join_monitoring_samples`: joined DataFrame and diagnostics."""

    frame: pd.DataFrame
    diagnostics: JoinDiagnostics


def _normalize_uuid(value: Any) -> str | None:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    if pd.isna(value):
        return None
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        return str(UUID(stripped))
    return str(UUID(str(value)))


def _parse_utc_timestamp(value: Any, field_name: str, *, required: bool) -> pd.Timestamp:
    if value is None or (isinstance(value, float) and math.isnan(value)) or value is pd.NaT:
        if required:
            raise ValueError(f"{field_name} is required")
        return pd.NaT
    if isinstance(value, pd.Timestamp):
        ts = value
    elif isinstance(value, datetime):
        ts = pd.Timestamp(value)
    elif isinstance(value, str):
        raw = value.strip()
        if not raw:
            if required:
                raise ValueError(f"{field_name} must not be empty")
            return pd.NaT
        ts = pd.Timestamp(raw)
    else:
        raise ValueError(f"{field_name} must be a timestamp or ISO-8601 string, got {value!r}")

    if ts is pd.NaT:
        if required:
            raise ValueError(f"{field_name} is required")
        return pd.NaT
    if ts.tzinfo is None:
        raise ValueError(f"{field_name} must be timezone-aware UTC")
    return ts.tz_convert(timezone.utc)


def _parse_metadata(raw: Any) -> dict[str, Any]:
    if raw is None or (isinstance(raw, float) and math.isnan(raw)):
        return {}
    if isinstance(raw, str):
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError("metadata JSON string must decode to an object")
        return parsed
    if isinstance(raw, Mapping):
        return dict(raw)
    raise ValueError(f"metadata must be a mapping or JSON string, got {type(raw).__name__}")


def _to_optional_float(value: Any, field_name: str) -> float:
    if value is None or pd.isna(value):
        return float("nan")
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be numeric, not bool")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{field_name} must be finite, got {value!r}")
    return num


def _to_optional_int(value: Any, field_name: str) -> Any:
    if value is None or pd.isna(value):
        return pd.NA
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be an integer, not bool")
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise ValueError(f"{field_name} must be an integer, got {value!r}")
        return int(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    raise ValueError(f"{field_name} must be an integer, got {value!r}")


def _extract_attr_or_key(sample: Any, snake: str, camel: str | None = None) -> Any:
    if isinstance(sample, Mapping):
        if snake in sample:
            return sample[snake]
        if camel is not None and camel in sample:
            return sample[camel]
        return None
    if hasattr(sample, snake):
        return getattr(sample, snake)
    if camel is not None and hasattr(sample, camel):
        return getattr(sample, camel)
    return None


def _empty_raw_dataframe() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "experiment_id": pd.Series(dtype="object"),
            "service_id": pd.Series(dtype="object"),
            "source": pd.Series(dtype="object"),
            "observed_at": pd.Series(dtype="datetime64[ns, UTC]"),
            "cycle_at": pd.Series(dtype="datetime64[ns, UTC]"),
            "cycle_at_source": pd.Series(dtype="object"),
            "window_start": pd.Series(dtype="datetime64[ns, UTC]"),
            "window_end": pd.Series(dtype="datetime64[ns, UTC]"),
            "cpu": pd.Series(dtype="float64"),
            "latency_ms": pd.Series(dtype="float64"),
            "rps": pd.Series(dtype="float64"),
            "error_rate": pd.Series(dtype="float64"),
            "queue_depth": pd.Series(dtype="Int64"),
            "sample_count": pd.Series(dtype="Int64"),
            "is_stale": pd.Series(dtype="bool"),
            "unavailable_reason": pd.Series(dtype="object"),
        }
    )


def _empty_joined_dataframe() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "experiment_id": pd.Series(dtype="object"),
            "service_id": pd.Series(dtype="object"),
            "cycle_at": pd.Series(dtype="datetime64[ns, UTC]"),
            "cycle_at_source": pd.Series(dtype="object"),
            "service_observed_at": pd.Series(dtype="datetime64[ns, UTC]"),
            "gateway_observed_at": pd.Series(dtype="datetime64[ns, UTC]"),
            "service_window_start": pd.Series(dtype="datetime64[ns, UTC]"),
            "service_window_end": pd.Series(dtype="datetime64[ns, UTC]"),
            "gateway_window_start": pd.Series(dtype="datetime64[ns, UTC]"),
            "gateway_window_end": pd.Series(dtype="datetime64[ns, UTC]"),
            "cpu": pd.Series(dtype="float64"),
            "latency_ms": pd.Series(dtype="float64"),
            "rps": pd.Series(dtype="float64"),
            "error_rate": pd.Series(dtype="float64"),
            "queue_depth": pd.Series(dtype="Int64"),
            "service_sample_count": pd.Series(dtype="Int64"),
            "gateway_sample_count": pd.Series(dtype="Int64"),
            "service_is_stale": pd.Series(dtype="boolean"),
            "gateway_is_stale": pd.Series(dtype="boolean"),
            "is_stale": pd.Series(dtype="bool"),
            "has_service_row": pd.Series(dtype="bool"),
            "has_gateway_row": pd.Series(dtype="bool"),
            "is_paired": pd.Series(dtype="bool"),
            "unavailable_reason": pd.Series(dtype="object"),
            "features_complete": pd.Series(dtype="bool"),
        }
    )


def samples_to_dataframe(samples: Iterable[Any] | pd.DataFrame) -> pd.DataFrame:
    """Normalize `MetricSampleRecord` items, dicts, or a DataFrame into canonical raw rows.

    Preserves missing values (`NaN`/`pd.NA`), original `observed_at` timestamps,
    `is_stale` flags, and derives `cycle_at` from `metadata['cycle_at']` when
    present, falling back to `observed_at` otherwise.
    """
    records_iter: Iterable[Any]
    if isinstance(samples, pd.DataFrame):
        if samples.empty:
            return _empty_raw_dataframe()
        records_iter = samples.to_dict(orient="records")
    else:
        records_iter = samples

    rows: list[dict[str, Any]] = []
    for item in records_iter:
        source = _extract_attr_or_key(item, "source")
        if source not in _VALID_SOURCES:
            raise ValueError(f"Invalid metric sample source: {source!r}")

        observed_at = _parse_utc_timestamp(
            _extract_attr_or_key(item, "observed_at", "observedAt"),
            "observed_at",
            required=True,
        )
        window_start = _parse_utc_timestamp(
            _extract_attr_or_key(item, "window_start", "windowStart"),
            "window_start",
            required=False,
        )
        window_end = _parse_utc_timestamp(
            _extract_attr_or_key(item, "window_end", "windowEnd"),
            "window_end",
            required=False,
        )
        metadata = _parse_metadata(_extract_attr_or_key(item, "metadata"))

        raw_cycle_at = metadata.get("cycle_at")
        if raw_cycle_at is not None and str(raw_cycle_at).strip() != "":
            cycle_at = _parse_utc_timestamp(raw_cycle_at, "metadata.cycle_at", required=True)
            cycle_at_source = "metadata_cycle_at"
        else:
            cycle_at = observed_at
            cycle_at_source = "observed_at_fallback"

        raw_is_stale = _extract_attr_or_key(item, "is_stale", "isStale")
        is_stale = False if raw_is_stale is None or pd.isna(raw_is_stale) else bool(raw_is_stale)

        unavailable_reason = metadata.get("unavailable_reason")
        if unavailable_reason is not None:
            unavailable_reason = str(unavailable_reason)

        rows.append(
            {
                "experiment_id": _normalize_uuid(
                    _extract_attr_or_key(item, "experiment_id", "experimentId")
                ),
                "service_id": _normalize_uuid(
                    _extract_attr_or_key(item, "service_id", "serviceId")
                ),
                "source": source,
                "observed_at": observed_at,
                "cycle_at": cycle_at,
                "cycle_at_source": cycle_at_source,
                "window_start": window_start,
                "window_end": window_end,
                "cpu": _to_optional_float(_extract_attr_or_key(item, "cpu"), "cpu"),
                "latency_ms": _to_optional_float(
                    _extract_attr_or_key(item, "latency_ms", "latencyMs"), "latency_ms"
                ),
                "rps": _to_optional_float(_extract_attr_or_key(item, "rps"), "rps"),
                "error_rate": _to_optional_float(
                    _extract_attr_or_key(item, "error_rate", "errorRate"), "error_rate"
                ),
                "queue_depth": _to_optional_int(
                    _extract_attr_or_key(item, "queue_depth", "queueDepth"), "queue_depth"
                ),
                "sample_count": _to_optional_int(
                    _extract_attr_or_key(item, "sample_count", "sampleCount"), "sample_count"
                ),
                "is_stale": is_stale,
                "unavailable_reason": unavailable_reason,
            }
        )

    if not rows:
        return _empty_raw_dataframe()

    df = pd.DataFrame(rows)
    df["queue_depth"] = df["queue_depth"].astype("Int64")
    df["sample_count"] = df["sample_count"].astype("Int64")
    df["is_stale"] = df["is_stale"].astype("bool")
    return df


def _deduplicate_side(
    side_df: pd.DataFrame, *, on_duplicate: str
) -> tuple[pd.DataFrame, int]:
    if side_df.empty:
        return side_df, 0
    dup_mask = side_df.duplicated(subset=["experiment_id", "service_id", "cycle_at"], keep="last")
    dup_count = int(dup_mask.sum())
    if dup_count > 0:
        if on_duplicate == "raise":
            raise ValueError(f"Detected {dup_count} duplicate rows for join key")
        side_df = side_df.loc[~dup_mask].copy()
    return side_df, dup_count


def _combine_cycle_source(row: pd.Series) -> str:
    svc_src = row["svc_cycle_at_source"]
    gw_src = row["gw_cycle_at_source"]
    has_svc = pd.notna(svc_src)
    has_gw = pd.notna(gw_src)
    if has_svc and has_gw:
        if svc_src == gw_src:
            return str(svc_src)
        return "mixed"
    if has_svc:
        return str(svc_src)
    return str(gw_src)


def join_monitoring_samples(
    samples: Iterable[Any] | pd.DataFrame,
    *,
    on_duplicate: str = "keep_last",
) -> JoinedSamplesResult:
    """Join two-row monitoring samples (`service` + `gateway`) into 5-feature cycles.

    Join key: `(experiment_id, service_id, cycle_at)`. Uses an outer join so unpaired
    service or gateway rows are retained with explicit diagnostics.
    """
    if on_duplicate not in ("keep_last", "raise"):
        raise ValueError(f"on_duplicate must be 'keep_last' or 'raise', got {on_duplicate!r}")

    raw_df = samples_to_dataframe(samples)
    total_input = len(raw_df)
    if raw_df.empty:
        return JoinedSamplesResult(
            frame=_empty_joined_dataframe(),
            diagnostics=JoinDiagnostics(
                total_input_rows=0,
                service_rows=0,
                gateway_rows=0,
                joined_rows=0,
                paired_rows=0,
                unpaired_service_rows=0,
                unpaired_gateway_rows=0,
                stale_rows=0,
                missing_feature_rows=0,
                fallback_cycle_at_rows=0,
                duplicate_rows_collapsed=0,
            ),
        )

    fallback_rows = int((raw_df["cycle_at_source"] == "observed_at_fallback").sum())

    svc_raw = raw_df.loc[raw_df["source"] == "service"].copy()
    gw_raw = raw_df.loc[raw_df["source"] == "gateway"].copy()
    svc_count = len(svc_raw)
    gw_count = len(gw_raw)

    svc_dedup, svc_dups = _deduplicate_side(svc_raw, on_duplicate=on_duplicate)
    gw_dedup, gw_dups = _deduplicate_side(gw_raw, on_duplicate=on_duplicate)

    svc_side = svc_dedup[
        [
            "experiment_id",
            "service_id",
            "cycle_at",
            "cycle_at_source",
            "observed_at",
            "window_start",
            "window_end",
            "cpu",
            "sample_count",
            "is_stale",
            "unavailable_reason",
        ]
    ].rename(
        columns={
            "cycle_at_source": "svc_cycle_at_source",
            "observed_at": "service_observed_at",
            "window_start": "service_window_start",
            "window_end": "service_window_end",
            "sample_count": "service_sample_count",
            "is_stale": "service_is_stale",
        }
    )
    svc_side["has_service_row"] = True

    gw_side = gw_dedup[
        [
            "experiment_id",
            "service_id",
            "cycle_at",
            "cycle_at_source",
            "observed_at",
            "window_start",
            "window_end",
            "latency_ms",
            "rps",
            "error_rate",
            "queue_depth",
            "sample_count",
            "is_stale",
        ]
    ].rename(
        columns={
            "cycle_at_source": "gw_cycle_at_source",
            "observed_at": "gateway_observed_at",
            "window_start": "gateway_window_start",
            "window_end": "gateway_window_end",
            "sample_count": "gateway_sample_count",
            "is_stale": "gateway_is_stale",
        }
    )
    gw_side["has_gateway_row"] = True

    merged = pd.merge(
        svc_side,
        gw_side,
        on=["experiment_id", "service_id", "cycle_at"],
        how="outer",
        sort=False,
    )

    merged["has_service_row"] = merged["has_service_row"].fillna(False).astype("bool")
    merged["has_gateway_row"] = merged["has_gateway_row"].fillna(False).astype("bool")
    merged["is_paired"] = (merged["has_service_row"] & merged["has_gateway_row"]).astype("bool")

    merged["service_is_stale"] = merged["service_is_stale"].astype("boolean")
    merged["gateway_is_stale"] = merged["gateway_is_stale"].astype("boolean")
    merged["is_stale"] = (
        merged["service_is_stale"].fillna(False).astype("bool")
        | merged["gateway_is_stale"].fillna(False).astype("bool")
    ).astype("bool")

    merged["cycle_at_source"] = merged.apply(_combine_cycle_source, axis=1)
    merged = merged.drop(columns=["svc_cycle_at_source", "gw_cycle_at_source"])

    merged["queue_depth"] = merged["queue_depth"].astype("Int64")
    merged["service_sample_count"] = merged["service_sample_count"].astype("Int64")
    merged["gateway_sample_count"] = merged["gateway_sample_count"].astype("Int64")

    has_all_features = (
        merged["cpu"].notna()
        & merged["latency_ms"].notna()
        & merged["rps"].notna()
        & merged["error_rate"].notna()
        & merged["queue_depth"].notna()
    )
    merged["features_complete"] = (
        merged["is_paired"] & (~merged["is_stale"]) & has_all_features
    ).astype("bool")

    # Sort deterministically while preserving NaN/None keys at the end.
    merged = merged.sort_values(
        by=["experiment_id", "service_id", "cycle_at"],
        ascending=[True, True, True],
        na_position="last",
        kind="mergesort",
    ).reset_index(drop=True)

    ordered_columns = list(_empty_joined_dataframe().columns)
    merged = merged[ordered_columns]

    paired_count = int(merged["is_paired"].sum())
    unpaired_svc = int((merged["has_service_row"] & ~merged["has_gateway_row"]).sum())
    unpaired_gw = int((~merged["has_service_row"] & merged["has_gateway_row"]).sum())
    stale_count = int(merged["is_stale"].sum())
    missing_feature_count = int((~has_all_features).sum())

    diagnostics = JoinDiagnostics(
        total_input_rows=total_input,
        service_rows=svc_count,
        gateway_rows=gw_count,
        joined_rows=len(merged),
        paired_rows=paired_count,
        unpaired_service_rows=unpaired_svc,
        unpaired_gateway_rows=unpaired_gw,
        stale_rows=stale_count,
        missing_feature_rows=missing_feature_count,
        fallback_cycle_at_rows=fallback_rows,
        duplicate_rows_collapsed=svc_dups + gw_dups,
    )
    return JoinedSamplesResult(frame=merged, diagnostics=diagnostics)


def extract_feature_matrix(
    joined_df: pd.DataFrame,
    *,
    api_names: bool = False,
) -> pd.DataFrame:
    """Return the exact 5 canonical feature columns in required order without zero-filling."""
    missing = [col for col in CANONICAL_FEATURE_COLUMNS if col not in joined_df.columns]
    if missing:
        raise ValueError(f"Joined DataFrame is missing canonical feature columns: {missing}")

    matrix = joined_df[list(CANONICAL_FEATURE_COLUMNS)].copy()
    # Convert Int64 queue_depth to float64 preserving missingness as NaN for sklearn pipelines.
    for col in CANONICAL_FEATURE_COLUMNS:
        matrix[col] = pd.to_numeric(matrix[col], errors="raise").astype("float64")

    if api_names:
        matrix = matrix.rename(columns=SNAKE_TO_API_FEATURE_NAMES)
    return matrix
