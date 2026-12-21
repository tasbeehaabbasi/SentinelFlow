"""Unit tests for the timestamp-aware 5-second degradation label generator."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pandas as pd
import pytest

from app.monitoring.models import MetricSampleRecord, service_id_for_key
from ml.training.features import join_monitoring_samples
from ml.training.labels import LabelConfig, generate_degradation_labels

EXP_1 = UUID("11111111-1111-4111-8111-111111111111")
EXP_2 = UUID("22222222-2222-4222-8222-222222222222")
SVC_1 = service_id_for_key("identity")
SVC_2 = service_id_for_key("heavy_compute")
T0 = datetime(2026, 12, 16, 11, 0, 0, tzinfo=timezone.utc)


def _make_series(
    *,
    experiment_id: UUID | None = EXP_1,
    service_id: UUID = SVC_1,
    offsets_sec: list[int],
    latencies: list[float | None] | None = None,
    error_rates: list[float | None] | None = None,
    stale_flags: list[bool] | None = None,
) -> list[MetricSampleRecord]:
    rows: list[MetricSampleRecord] = []
    for idx, off in enumerate(offsets_sec):
        ts = T0 + timedelta(seconds=off)
        lat = 50.0 if latencies is None else latencies[idx]
        err = 0.01 if error_rates is None else error_rates[idx]
        stale = False if stale_flags is None else stale_flags[idx]
        rows.append(
            MetricSampleRecord(
                experiment_id=experiment_id,
                service_id=service_id,
                source="service",
                observed_at=ts,
                cpu=None if stale else 20.0,
                queue_depth=None,
                is_stale=stale,
                metadata={"cycle_at": ts.isoformat()},
            )
        )
        rows.append(
            MetricSampleRecord(
                experiment_id=experiment_id,
                service_id=service_id,
                source="gateway",
                observed_at=ts,
                cpu=None,
                latency_ms=lat,
                rps=10.0,
                error_rate=err,
                queue_depth=0,
                sample_count=100,
                is_stale=False,
                metadata={"cycle_at": ts.isoformat()},
            )
        )
    return rows


def test_positive_labels_for_3_consecutive_error_rate_or_latency_within_5s() -> None:
    # 10 seconds [0..9]:
    # - error_rate >= 0.05 at t=3,4,5 (3 consecutive)
    # - latency_ms >= 1000 at t=5,6,7 (3 consecutive)
    offsets = list(range(10))
    errors = [0.0, 0.0, 0.0, 0.05, 0.06, 0.05, 0.0, 0.0, 0.0, 0.0]
    latencies = [40.0, 40.0, 40.0, 40.0, 40.0, 1000.0, 1100.0, 1200.0, 40.0, 40.0]

    joined = join_monitoring_samples(_make_series(offsets_sec=offsets, latencies=latencies, error_rates=errors))
    labeled = generate_degradation_labels(joined.frame)

    # t=0: (0, 5] contains error streak at 3,4,5 -> positive_error_rate
    assert labeled.iloc[0]["label"] == 1
    assert labeled.iloc[0]["label_reason"] == "positive_error_rate"

    # t=1: (1, 6] contains error streak 3,4,5 -> positive_error_rate
    assert labeled.iloc[1]["label"] == 1

    # t=2: (2, 7] contains BOTH error streak (3,4,5) and latency streak (5,6,7)
    assert labeled.iloc[2]["label"] == 1
    assert labeled.iloc[2]["label_reason"] == "positive_both"

    # t=3: (3, 8] only has 4,5 from error (2 consecutive) + 5,6,7 from latency (3 consecutive)
    assert labeled.iloc[3]["label"] == 1
    assert labeled.iloc[3]["label_reason"] == "positive_latency_ms"

    # t=4: (4, 9] contains latency 5,6,7 -> positive_latency_ms
    assert labeled.iloc[4]["label"] == 1
    assert labeled.iloc[4]["label_reason"] == "positive_latency_ms"

    # t=5..9 lack 5 full seconds of future horizon (run_end = 9) -> excluded (NA)
    for idx in range(5, 10):
        assert labeled.iloc[idx]["has_sufficient_horizon"] == False
        assert pd.isna(labeled.iloc[idx]["label"])
        assert labeled.iloc[idx]["label_reason"] == "insufficient_horizon"


def test_negative_when_only_two_consecutive_or_streak_completes_after_5s() -> None:
    # At t=0: (0, 5] has latency >= 1000 at t=4, 5, while t=6 is outside 5s horizon.
    offsets = list(range(8))
    latencies = [20.0, 20.0, 20.0, 20.0, 1000.0, 1000.0, 1000.0, 20.0]

    joined = join_monitoring_samples(_make_series(offsets_sec=offsets, latencies=latencies))
    labeled = generate_degradation_labels(joined.frame)

    # t=0: only 2 consecutive in (0, 5] -> negative
    assert labeled.iloc[0]["label"] == 0
    assert labeled.iloc[0]["label_reason"] == "negative"
    # t=1: (1, 6] includes 4, 5, 6 -> positive!
    assert labeled.iloc[1]["label"] == 1
    assert labeled.iloc[1]["label_reason"] == "positive_latency_ms"


def test_gap_stale_or_null_future_evidence_is_unknown_not_healthy() -> None:
    # A gap, stale sample, or null metric makes a negative horizon unknowable;
    # no future condition is allowed to default it to label 0.
    gap_rows = _make_series(
        offsets_sec=[0, 1, 2, 4, 5, 6],
        latencies=[20.0, 1200.0, 1200.0, 1200.0, 20.0, 20.0],
    )
    joined_gap = join_monitoring_samples(gap_rows)
    labeled_gap = generate_degradation_labels(joined_gap.frame)
    assert pd.isna(labeled_gap.iloc[0]["label"])
    assert labeled_gap.iloc[0]["label_reason"] == "future_gap"

    # Stale sample at t=3 breaks streak across t=2,3,4
    stale_rows = _make_series(
        offsets_sec=list(range(7)),
        latencies=[20.0, 1200.0, 1200.0, 1200.0, 1200.0, 20.0, 20.0],
        stale_flags=[False, False, False, True, False, False, False],
    )
    joined_stale = join_monitoring_samples(stale_rows)
    labeled_stale = generate_degradation_labels(joined_stale.frame)
    assert pd.isna(labeled_stale.iloc[0]["label"])
    assert labeled_stale.iloc[0]["label_reason"] == "future_stale"

    # Null error_rate at t=3 breaks streak across t=2,3,4
    null_rows = _make_series(
        offsets_sec=list(range(7)),
        error_rates=[0.0, 0.10, 0.10, None, 0.10, 0.0, 0.0],
    )
    joined_null = join_monitoring_samples(null_rows)
    labeled_null = generate_degradation_labels(joined_null.frame)
    assert pd.isna(labeled_null.iloc[0]["label"])
    assert labeled_null.iloc[0]["label_reason"] == "future_missing_metric"


def test_experiment_and_service_isolation_and_missing_experiment_id() -> None:
    exp1_rows = _make_series(
        experiment_id=EXP_1,
        service_id=SVC_1,
        offsets_sec=list(range(7)),
        latencies=[20.0] * 7,
    )
    exp2_rows = _make_series(
        experiment_id=EXP_2,
        service_id=SVC_1,
        offsets_sec=list(range(7)),
        latencies=[1500.0] * 7,
    )
    svc2_rows = _make_series(
        experiment_id=EXP_1,
        service_id=SVC_2,
        offsets_sec=list(range(7)),
        latencies=[1500.0] * 7,
    )
    no_exp_rows = _make_series(
        experiment_id=None,
        service_id=SVC_1,
        offsets_sec=list(range(7)),
        latencies=[1500.0] * 7,
    )

    joined = join_monitoring_samples(exp1_rows + exp2_rows + svc2_rows + no_exp_rows)
    labeled = generate_degradation_labels(joined.frame, LabelConfig())

    exp1_svc1 = labeled[(labeled["experiment_id"] == str(EXP_1)) & (labeled["service_id"] == str(SVC_1))]
    assert (exp1_svc1.loc[exp1_svc1["has_sufficient_horizon"], "label"] == 0).all()

    exp2_svc1 = labeled[(labeled["experiment_id"] == str(EXP_2)) & (labeled["service_id"] == str(SVC_1))]
    assert (exp2_svc1.loc[exp2_svc1["has_sufficient_horizon"], "label"] == 1).all()

    missing_exp = labeled[labeled["experiment_id"].isna()]
    assert len(missing_exp) == 7
    assert (missing_exp["label_reason"] == "missing_experiment_id").all()
    assert missing_exp["label"].isna().all()
