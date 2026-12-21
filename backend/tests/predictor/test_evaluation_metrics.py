"""Unit tests for evaluation metrics, validation threshold tuning, and end-to-end training."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

import numpy as np
import pytest

from app.monitoring.models import MetricSampleRecord, service_id_for_key
from ml.evaluation.metrics import (
    CONTROLLER_RISK_BANDS,
    aggregate_fold_metrics,
    compute_classification_metrics,
    select_validation_threshold,
)
from ml.training.dataset import build_dataset
from ml.training.models import APPROVED_CANDIDATES
from ml.training.train import TrainingConfig, run_training_pipeline


def _synthetic_multi_run_dataset(n_runs: int = 6):
    t0 = datetime(2026, 12, 16, 13, 0, 0, tzinfo=timezone.utc)
    rng = np.random.default_rng(42)
    records: list[MetricSampleRecord] = []
    services = [service_id_for_key("identity"), service_id_for_key("heavy_compute")]

    for run_idx in range(n_runs):
        exp_id = UUID(f"00000000-0000-4000-8000-{run_idx + 1:012d}")
        for svc_idx, svc_id in enumerate(services):
            # Alternate which runs degrade so every run/fold gets realistic signal.
            degrade_at = 6 if (run_idx + svc_idx) % 2 == 0 else None
            for sec in range(18):
                ts = t0 + timedelta(seconds=sec)
                degraded = degrade_at is not None and sec >= degrade_at
                pre_degraded = degrade_at is not None and (degrade_at - 3 <= sec < degrade_at)
                cpu = (
                    85.0 + rng.normal(0, 2.0)
                    if degraded
                    else (55.0 + rng.normal(0, 2.0) if pre_degraded else 18.0 + rng.normal(0, 2.0))
                )
                cpu = float(np.clip(cpu, 0.0, 100.0))
                lat = float(
                    max(
                        1.0,
                        1300.0 + rng.normal(0, 50.0)
                        if degraded
                        else (450.0 + rng.normal(0, 30.0) if pre_degraded else 35.0 + rng.normal(0, 5.0)),
                    )
                )
                err = float(np.clip(0.09 if degraded else (0.02 if pre_degraded else 0.002), 0.0, 1.0))
                q_depth = 8 if degraded else (3 if pre_degraded else 0)

                records.append(
                    MetricSampleRecord(
                        experiment_id=exp_id,
                        service_id=svc_id,
                        source="service",
                        observed_at=ts + timedelta(milliseconds=90),
                        cpu=cpu,
                        is_stale=False,
                        metadata={"cycle_at": ts.isoformat()},
                    )
                )
                records.append(
                    MetricSampleRecord(
                        experiment_id=exp_id,
                        service_id=svc_id,
                        source="gateway",
                        observed_at=ts + timedelta(milliseconds=5),
                        cpu=None,
                        latency_ms=lat,
                        rps=30.0 if degraded else 15.0,
                        error_rate=err,
                        queue_depth=q_depth,
                        sample_count=150,
                        is_stale=False,
                        metadata={"cycle_at": ts.isoformat()},
                    )
                )

    return build_dataset(records, dataset_tag="synthetic_unit")


def test_classification_metrics_and_validation_threshold_separation() -> None:
    y_true = [0, 0, 0, 1, 1, 1]
    y_prob = [0.1, 0.2, 0.4, 0.35, 0.65, 0.9]

    m = compute_classification_metrics(y_true, y_prob, threshold=0.5, inference_latency_ms_total=3.0)
    assert m.tp == 2
    assert m.fp == 0
    assert m.tn == 3
    assert m.fn == 1
    assert m.false_negatives == 1
    assert m.recall == pytest.approx(2 / 3)
    assert m.precision == pytest.approx(1.0)
    assert m.accuracy == pytest.approx(5 / 6)
    assert m.inference_latency_ms_per_sample == pytest.approx(0.5)
    assert 0.0 <= m.brier_score <= 1.0
    assert len(m.calibration_bins) >= 1

    sel = select_validation_threshold(y_true, y_prob)
    # Threshold <= 0.35 catches all 3 positives (recall=1.0, fp=1 at 0.35 vs fp=0? at 0.35 0.40 is fp=1).
    assert sel.selected_threshold <= 0.35
    assert sel.controller_risk_bands == CONTROLLER_RISK_BANDS == (0.30, 0.45, 0.70)
    assert sel.selection_rule == "maximize_f2_then_recall_then_f1_on_validation"
    assert "committed validation partition" in sel.note

    agg = aggregate_fold_metrics([m, m])
    assert agg["recall"]["mean"] == pytest.approx(2 / 3)
    assert agg["recall"]["std"] == pytest.approx(0.0)


def test_training_pipeline_rejects_unprovenanced_synthetic_data_before_any_fit() -> None:
    dataset = _synthetic_multi_run_dataset(n_runs=6)
    with pytest.raises(ValueError, match="validated Core dataset"):
        run_training_pipeline(dataset, config=TrainingConfig(n_cv_splits=4))


def test_training_config_rejects_random_or_caller_selected_held_out_partitions() -> None:
    explicit_ho = (
        "00000000-0000-4000-8000-000000000005",
        "00000000-0000-4000-8000-000000000006",
    )
    with pytest.raises(ValueError, match="random or caller-selected"):
        TrainingConfig(n_cv_splits=4, held_out_experiment_ids=explicit_ho)
    with pytest.raises(ValueError, match="random or caller-selected"):
        TrainingConfig(n_cv_splits=4, held_out_fraction=0.2)
