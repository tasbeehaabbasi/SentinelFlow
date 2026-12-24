"""Unit tests for canonical 5-feature contract and two-row monitoring joiner."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

import numpy as np
import pandas as pd
import pytest

from app.monitoring.models import MetricSampleRecord, service_id_for_key
from ml.training.features import (
    CANONICAL_API_FEATURE_NAMES,
    CANONICAL_FEATURE_COLUMNS,
    extract_feature_matrix,
    join_monitoring_samples,
    samples_to_dataframe,
)

EXP_1 = UUID("11111111-1111-4111-8111-111111111111")
SVC_ID = service_id_for_key("identity")
SVC_QUERY = service_id_for_key("query")
T0 = datetime(2026, 12, 16, 10, 0, 0, tzinfo=timezone.utc)


def _svc_row(
    cycle_at: datetime,
    *,
    observed_at: datetime | None = None,
    cpu: float | None = 25.0,
    is_stale: bool = False,
    experiment_id: UUID | None = EXP_1,
    service_id: UUID = SVC_ID,
    use_cycle_at_meta: bool = True,
    unavailable_reason: str | None = None,
) -> MetricSampleRecord:
    meta: dict[str, str] = {}
    if use_cycle_at_meta:
        meta["cycle_at"] = cycle_at.isoformat()
    if unavailable_reason is not None:
        meta["unavailable_reason"] = unavailable_reason
    return MetricSampleRecord(
        experiment_id=experiment_id,
        service_id=service_id,
        source="service",
        observed_at=observed_at or cycle_at,
        window_start=cycle_at - timedelta(seconds=10),
        window_end=cycle_at,
        cpu=cpu,
        latency_ms=15.0 if cpu is not None else None,
        rps=10.0 if cpu is not None else None,
        error_rate=0.0 if cpu is not None else None,
        queue_depth=None,
        sample_count=100 if cpu is not None else None,
        is_stale=is_stale,
        metadata=meta,
    )


def _gw_row(
    cycle_at: datetime,
    *,
    observed_at: datetime | None = None,
    latency_ms: float | None = 40.0,
    rps: float | None = 12.0,
    error_rate: float | None = 0.01,
    queue_depth: int | None = 2,
    sample_count: int | None = 120,
    is_stale: bool = False,
    experiment_id: UUID | None = EXP_1,
    service_id: UUID = SVC_ID,
    use_cycle_at_meta: bool = True,
) -> MetricSampleRecord:
    meta: dict[str, str] = {}
    if use_cycle_at_meta:
        meta["cycle_at"] = cycle_at.isoformat()
    return MetricSampleRecord(
        experiment_id=experiment_id,
        service_id=service_id,
        source="gateway",
        observed_at=observed_at or cycle_at,
        window_start=cycle_at - timedelta(seconds=10),
        window_end=cycle_at,
        cpu=None,
        latency_ms=latency_ms,
        rps=rps,
        error_rate=error_rate,
        queue_depth=queue_depth,
        sample_count=sample_count,
        is_stale=is_stale,
        metadata=meta,
    )


def test_canonical_feature_ordering() -> None:
    assert CANONICAL_FEATURE_COLUMNS == (
        "cpu",
        "latency_ms",
        "rps",
        "error_rate",
        "queue_depth",
    )
    assert CANONICAL_API_FEATURE_NAMES == (
        "cpu",
        "latencyMs",
        "rps",
        "errorRate",
        "queueDepth",
    )


def test_join_uses_cycle_at_when_observed_at_differs_and_preserves_timestamps() -> None:
    # Service payload clock is 240ms ahead/behind collector clock, sharing metadata['cycle_at'].
    svc_obs = T0 + timedelta(milliseconds=240)
    gw_obs = T0 + timedelta(milliseconds=5)

    samples = [
        _svc_row(T0, observed_at=svc_obs, cpu=42.5),
        _gw_row(T0, observed_at=gw_obs, latency_ms=85.0, rps=30.0, error_rate=0.02, queue_depth=4),
    ]
    joined = join_monitoring_samples(samples)
    df = joined.frame

    assert len(df) == 1
    row = df.iloc[0]
    assert row["is_paired"] == True
    assert row["cycle_at"] == pd.Timestamp(T0)
    assert row["cycle_at_source"] == "metadata_cycle_at"
    assert row["service_observed_at"] == pd.Timestamp(svc_obs)
    assert row["gateway_observed_at"] == pd.Timestamp(gw_obs)
    assert row["cpu"] == pytest.approx(42.5)
    assert row["latency_ms"] == pytest.approx(85.0)
    assert row["rps"] == pytest.approx(30.0)
    assert row["error_rate"] == pytest.approx(0.02)
    assert row["queue_depth"] == 4
    assert row["features_complete"] == True

    X_snake = extract_feature_matrix(df, api_names=False)
    assert tuple(X_snake.columns) == CANONICAL_FEATURE_COLUMNS
    X_api = extract_feature_matrix(df, api_names=True)
    assert tuple(X_api.columns) == CANONICAL_API_FEATURE_NAMES


def test_join_falls_back_to_observed_at_and_preserves_unpaired_stale_and_nulls() -> None:
    t1 = T0 + timedelta(seconds=1)
    t2 = T0 + timedelta(seconds=2)
    t3 = T0 + timedelta(seconds=3)

    samples = [
        # T0: paired, fallback to observed_at (no metadata.cycle_at), idle gateway (null latency/error)
        _svc_row(T0, cpu=10.0, use_cycle_at_meta=False),
        _gw_row(
            T0,
            latency_ms=None,
            rps=0.0,
            error_rate=None,
            queue_depth=0,
            sample_count=0,
            use_cycle_at_meta=False,
        ),
        # t1: unpaired service row (no gateway row)
        _svc_row(t1, cpu=15.0),
        # t2: unpaired gateway row (no service row)
        _gw_row(t2, latency_ms=50.0, rps=5.0, error_rate=0.0, queue_depth=1),
        # t3: paired, but service row unavailable/stale -> cpu=None (must NOT zero-fill)
        _svc_row(t3, cpu=None, is_stale=True, unavailable_reason="timeout"),
        _gw_row(t3, latency_ms=200.0, rps=8.0, error_rate=0.05, queue_depth=3),
    ]

    result = join_monitoring_samples(samples)
    df = result.frame
    diag = result.diagnostics

    assert diag.total_input_rows == 6
    assert diag.joined_rows == 4
    assert diag.paired_rows == 2
    assert diag.unpaired_service_rows == 1
    assert diag.unpaired_gateway_rows == 1
    assert diag.stale_rows == 1
    assert diag.fallback_cycle_at_rows == 2

    # T0: idle gateway null latency/error preserved (not zero-filled)
    r0 = df.iloc[0]
    assert r0["cycle_at_source"] == "observed_at_fallback"
    assert r0["rps"] == pytest.approx(0.0)
    assert np.isnan(r0["latency_ms"])
    assert np.isnan(r0["error_rate"])
    assert r0["features_complete"] == False

    # t1: unpaired service
    r1 = df.iloc[1]
    assert r1["has_service_row"] == True
    assert r1["has_gateway_row"] == False
    assert r1["is_paired"] == False
    assert pd.isna(r1["gateway_observed_at"])
    assert pd.isna(r1["queue_depth"])

    # t2: unpaired gateway
    r2 = df.iloc[2]
    assert r2["has_service_row"] == False
    assert r2["has_gateway_row"] == True
    assert r2["is_paired"] == False
    assert pd.isna(r2["service_observed_at"])
    assert np.isnan(r2["cpu"])

    # t3: stale unavailable service row
    r3 = df.iloc[3]
    assert r3["is_paired"] == True
    assert r3["is_stale"] == True
    assert r3["service_is_stale"] == True
    assert r3["gateway_is_stale"] == False
    assert r3["unavailable_reason"] == "timeout"
    assert np.isnan(r3["cpu"])
    assert r3["features_complete"] == False


def test_duplicate_handling_and_input_validation() -> None:
    empty = join_monitoring_samples([])
    assert empty.frame.empty
    assert empty.diagnostics.joined_rows == 0

    dup_samples = [
        _svc_row(T0, cpu=20.0),
        _svc_row(T0, cpu=35.0),
        _gw_row(T0),
    ]
    kept = join_monitoring_samples(dup_samples, on_duplicate="keep_last")
    assert kept.diagnostics.duplicate_rows_collapsed == 1
    assert kept.frame.iloc[0]["cpu"] == pytest.approx(35.0)

    with pytest.raises(ValueError):
        join_monitoring_samples(dup_samples, on_duplicate="raise")

    with pytest.raises(ValueError):
        samples_to_dataframe([{"source": "unknown", "observed_at": T0}])

    with pytest.raises(ValueError):
        samples_to_dataframe([{"source": "service", "observed_at": T0.replace(tzinfo=None)}])

    # Different services stay separate even at the exact same cycle_at.
    multi_svc = join_monitoring_samples(
        [
            _svc_row(T0, service_id=SVC_ID, cpu=10.0),
            _gw_row(T0, service_id=SVC_ID),
            _svc_row(T0, service_id=SVC_QUERY, cpu=20.0),
            _gw_row(T0, service_id=SVC_QUERY),
        ]
    )
    assert len(multi_svc.frame) == 2
