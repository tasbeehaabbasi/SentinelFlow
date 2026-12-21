"""Unit tests for versioned dataset builder and data-quality reporting."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest

from app.monitoring.models import MetricSampleRecord, service_id_for_key
from ml.training.dataset import build_dataset, split_feature_target_groups
from ml.training.features import CANONICAL_FEATURE_COLUMNS

EXP_1 = UUID("11111111-1111-4111-8111-111111111111")
EXP_2 = UUID("22222222-2222-4222-8222-222222222222")
SVC_ID = service_id_for_key("identity")
SVC_HC = service_id_for_key("heavy_compute")
T0 = datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc)


def _build_run_samples(
    experiment_id: UUID,
    service_id: UUID,
    *,
    num_seconds: int,
    degrade_start: int | None = None,
    stale_at: int | None = None,
    null_latency_at: int | None = None,
    unpaired_at: int | None = None,
) -> list[MetricSampleRecord]:
    records: list[MetricSampleRecord] = []
    for sec in range(num_seconds):
        ts = T0 + timedelta(seconds=sec)
        degraded = degrade_start is not None and sec >= degrade_start
        is_stale = stale_at is not None and sec == stale_at
        lat = None if (null_latency_at is not None and sec == null_latency_at) else (1200.0 if degraded else 45.0)
        err = 0.08 if degraded else 0.005

        records.append(
            MetricSampleRecord(
                experiment_id=experiment_id,
                service_id=service_id,
                source="service",
                observed_at=ts + timedelta(milliseconds=120),
                cpu=None if is_stale else (85.0 if degraded else 22.0),
                is_stale=is_stale,
                metadata={"cycle_at": ts.isoformat()},
            )
        )
        if unpaired_at is None or sec != unpaired_at:
            records.append(
                MetricSampleRecord(
                    experiment_id=experiment_id,
                    service_id=service_id,
                    source="gateway",
                    observed_at=ts + timedelta(milliseconds=5),
                    cpu=None,
                    latency_ms=lat,
                    rps=25.0,
                    error_rate=err,
                    queue_depth=3 if degraded else 0,
                    sample_count=250,
                    is_stale=False,
                    metadata={"cycle_at": ts.isoformat()},
                )
            )
    return records


def test_build_dataset_filters_unusable_rows_without_zero_filling_and_reports_quality() -> None:
    # Run 1 (12s, identity): healthy except stale at t=1 and null latency at t=2; trailing 7..11 lack 5s horizon.
    run1 = _build_run_samples(
        EXP_1,
        SVC_ID,
        num_seconds=12,
        degrade_start=None,
        stale_at=1,
        null_latency_at=2,
    )
    # Run 2 (12s, heavy_compute): degrades from t=4..11 and unpaired at t=0.
    run2 = _build_run_samples(
        EXP_2,
        SVC_HC,
        num_seconds=12,
        degrade_start=4,
        unpaired_at=0,
    )

    result = build_dataset(run1 + run2, dataset_tag="fixture")
    report = result.quality_report

    assert report.total_joined_rows == 24
    # Run 1 usable: t=3, 4, 5, 6 -> 4 rows. t=0 has stale/null future
    # evidence and is unknown rather than being silently labelled healthy.
    # Run 2 usable: t=1, 2, 3, 4, 5, 6 -> 6 rows (t=0 unpaired, t=7..11 trailing)
    assert report.usable_rows == 10
    assert report.excluded_counts["insufficient_horizon"] == 10
    assert report.excluded_counts["stale"] == 1
    assert report.excluded_counts["unpaired"] == 1
    assert report.feature_missing_counts["cpu"] == 1
    assert report.feature_missing_counts["latency_ms"] == 2  # 1 null latency + 1 unpaired gateway

    # Run 2 t=1..6 all see degradation at 4,5,6.. within 5s -> 6 positive rows; Run 1 has 4 negative rows.
    assert report.class_distribution["positive"] == 6
    assert report.class_distribution["negative"] == 4
    assert report.class_distribution["positive_rate"] == pytest.approx(6 / 10)
    assert len(report.per_experiment_summary) == 2
    assert report.dataset_version.startswith("fixture-features-v1+degradation-5s-v2-")

    X, y, groups = split_feature_target_groups(result.training_df)
    assert tuple(X.columns) == CANONICAL_FEATURE_COLUMNS
    assert len(X) == len(y) == len(groups) == 10
    assert not X.isna().any().any()
    assert set(groups.unique()) == {str(EXP_1), str(EXP_2)}

    # Audit table preserves every joined row including stale/unpaired/null rows.
    assert len(result.all_rows) == 24


def test_build_dataset_empty_and_single_run_warnings() -> None:
    empty_res = build_dataset([])
    assert empty_res.training_df.empty
    assert empty_res.quality_report.usable_rows == 0
    assert empty_res.quality_report.class_distribution["positive_rate"] is None
    assert "No usable training rows remain after filtering." in empty_res.quality_report.warnings

    X, y, groups = split_feature_target_groups(empty_res.training_df)
    assert X.empty
    assert tuple(X.columns) == CANONICAL_FEATURE_COLUMNS
    assert y.empty
    assert groups.empty

    single_run = _build_run_samples(EXP_1, SVC_ID, num_seconds=10)
    single_res = build_dataset(single_run)
    assert any("Only 1 experiment run" in w for w in single_res.quality_report.warnings)
    assert any("No positive degradation labels" in w for w in single_res.quality_report.warnings)
