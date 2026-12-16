"""Unit tests for evaluation metrics, validation threshold tuning, and end-to-end training."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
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
from ml.training.train import TrainingConfig, load_artifact_manifest, run_training_pipeline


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

    agg = aggregate_fold_metrics([m, m])
    assert agg["recall"]["mean"] == pytest.approx(2 / 3)
    assert agg["recall"]["std"] == pytest.approx(0.0)


def test_end_to_end_training_pipeline_and_artifact_export(tmp_path: Path) -> None:
    dataset = _synthetic_multi_run_dataset(n_runs=6)
    artifact_dir = tmp_path / "artifacts" / "run-v1"

    cfg = TrainingConfig(
        n_cv_splits=4,
        held_out_fraction=0.33,
        random_seed=42,
        data_origin="synthetic_fixture",
    )
    res = run_training_pipeline(dataset, config=cfg, artifact_dir=artifact_dir)

    assert set(res.candidate_results.keys()) == set(APPROVED_CANDIDATES)
    assert res.selected_candidate in APPROVED_CANDIDATES
    assert set(res.held_out_partition.dev_experiment_ids).isdisjoint(
        set(res.held_out_partition.held_out_experiment_ids)
    )
    assert res.controller_risk_bands == (0.30, 0.45, 0.70)
    assert any("synthetic_fixture" in lim for lim in res.limitations)

    for name, c_res in res.candidate_results.items():
        assert len(c_res.fold_metrics) == res.cv_plan.n_splits
        assert c_res.pooled_oof_metrics.total_samples == len(res.held_out_partition.dev_indices)
        if name == "svc":
            assert c_res.calibration_metadata.calibration_method == "sigmoid_group_cv"

    assert res.held_out_metrics.total_samples == len(res.held_out_partition.held_out_indices)

    # Verify exported artifact files and reproducible manifest contents.
    assert (artifact_dir / "model.joblib").exists()
    assert (artifact_dir / "manifest.json").exists()
    assert (artifact_dir / "evaluation_report.json").exists()
    assert (artifact_dir / "evaluation_report.md").exists()

    manifest = load_artifact_manifest(artifact_dir)
    assert manifest["model_version"] == res.model_version
    assert manifest["dataset_version"] == dataset.quality_report.dataset_version
    assert manifest["feature_columns"] == ["cpu", "latency_ms", "rps", "error_rate", "queue_depth"]
    assert manifest["api_feature_columns"] == ["cpu", "latencyMs", "rps", "errorRate", "queueDepth"]
    assert manifest["classification_threshold"] == res.classification_threshold
    assert manifest["controller_risk_bands"] == [0.30, 0.45, 0.70]
    assert manifest["random_seed"] == 42
    assert manifest["data_origin"] == "synthetic_fixture"
    assert set(manifest["library_versions"].keys()) >= {"python", "numpy", "pandas", "scikit-learn", "joblib"}


def test_training_config_explicit_held_out_and_candidate_override(tmp_path: Path) -> None:
    dataset = _synthetic_multi_run_dataset(n_runs=6)
    explicit_ho = (
        "00000000-0000-4000-8000-000000000005",
        "00000000-0000-4000-8000-000000000006",
    )
    cfg = TrainingConfig(
        n_cv_splits=4,
        held_out_experiment_ids=explicit_ho,
        selected_candidate_override="logistic_regression",
        random_seed=42,
    )
    res = run_training_pipeline(dataset, config=cfg, artifact_dir=tmp_path / "override_bundle")

    assert res.held_out_partition.strategy == "explicit_experiment_ids"
    assert res.held_out_partition.held_out_experiment_ids == explicit_ho
    assert set(explicit_ho).isdisjoint(set(res.held_out_partition.dev_experiment_ids))
    assert set(res.candidate_results.keys()) == set(APPROVED_CANDIDATES)
    assert res.selected_candidate == "logistic_regression"
    assert "override" in res.selection_rationale
