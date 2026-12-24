"""Focused offline controls for committed Core M6 training readiness."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import numpy as np
import pandas as pd
import pytest

from ml.training.dataset import CORE_SPLITS, build_dataset, load_committed_core_dataset
from ml.training.features import CANONICAL_FEATURE_COLUMNS, join_monitoring_samples, samples_to_dataframe
from ml.training.labels import generate_degradation_labels
from ml.training.splits import create_group_cv_splits, partition_committed_core_splits
from ml.training.train import TrainingConfig, _select_candidate


T0 = datetime(2026, 12, 20, tzinfo=timezone.utc)
EXP = "11111111-1111-4111-8111-111111111111"
SVC = "22222222-2222-4222-8222-222222222222"


def _raw_row(source: str, second: int, **overrides: object) -> dict[str, object]:
    timestamp = T0 + timedelta(seconds=second)
    row: dict[str, object] = {
        "experiment_id": EXP,
        "service_id": SVC,
        "source": source,
        "observed_at": timestamp,
        "cycle_at": timestamp,
        "cpu": 12.0 if source == "service" else None,
        "latency_ms": 25.0 if source == "gateway" else None,
        "rps": 4.0 if source == "gateway" else None,
        "error_rate": 0.0 if source == "gateway" else None,
        "queue_depth": 1 if source == "gateway" else None,
        "sample_count": 10,
        "is_stale": False,
    }
    row.update(overrides)
    return row


def _joined_frame(
    *,
    offsets: list[int] | None = None,
    latency: list[float | None] | None = None,
    error_rate: list[float | None] | None = None,
    stale: list[bool] | None = None,
    warmup: list[bool] | None = None,
    after_gap: list[bool] | None = None,
) -> pd.DataFrame:
    offsets = offsets or list(range(7))
    return pd.DataFrame(
        {
            "experiment_id": [EXP] * len(offsets),
            "service_id": [SVC] * len(offsets),
            "cycle_at": [T0 + timedelta(seconds=value) for value in offsets],
            "latency_ms": latency or [20.0] * len(offsets),
            "error_rate": error_rate or [0.0] * len(offsets),
            "is_stale": stale or [False] * len(offsets),
            "in_warmup": warmup or [False] * len(offsets),
            "after_gap": after_gap or [False] * len(offsets),
        }
    )


def _committed_training_frame() -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    assignments = {
        "train": ("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1", "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2", "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa3"),
        "validation": ("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1",),
        "test": ("cccccccc-cccc-4ccc-8ccc-ccccccccccc1",),
    }
    for split, experiments in assignments.items():
        for experiment_id in experiments:
            for label in (0, 1):
                row = {
                    "campaign": "core",
                    "split": split,
                    "experiment_id": experiment_id,
                    "label": label,
                }
                row.update({column: float(label) for column in CANONICAL_FEATURE_COLUMNS})
                rows.append(row)
    return pd.DataFrame(rows)


def test_real_core_parquet_loader_validates_and_preserves_cleaner_metadata() -> None:
    repository_root = Path(__file__).resolve().parents[3]
    loaded = load_committed_core_dataset(repository_root / "ml" / "data" / "core")

    assert len(loaded.long_samples) == 2 * len(loaded.paired_samples)
    assert set(loaded.long_samples["campaign"].dropna().astype(str)) == {"core"}
    assert set(loaded.run_table["split"].dropna().astype(str)) == CORE_SPLITS
    assert isinstance(loaded.long_samples["cycle_at"].dtype, pd.DatetimeTZDtype)
    assert loaded.long_samples["latency_ms"].isna().any()  # nullable values were retained, not filled
    assert {"in_warmup", "after_gap", "latency_status", "cpu_applicable"}.issubset(
        loaded.long_samples.columns
    )


def test_explicit_boolean_parsing_preserves_false_and_rejects_ambiguity() -> None:
    rows = [
        _raw_row(
            "service",
            0,
            is_stale="false",
            in_warmup="true",
            after_gap=0.0,
            cpu_applicable=1,
            latency_status="not_applicable",
        ),
        _raw_row(
            "gateway",
            0,
            is_stale=True,
            in_warmup=False,
            after_gap=1,
            queue_applicable=0,
            latency_status="observed",
            error_rate_status="observed",
        ),
    ]
    frame = samples_to_dataframe(rows)
    assert frame["is_stale"].tolist() == [False, True]
    assert frame["in_warmup"].tolist() == [True, False]
    assert frame["after_gap"].tolist() == [False, True]
    assert bool(frame.loc[0, "cpu_applicable"]) is True
    assert bool(frame.loc[1, "queue_applicable"]) is False

    joined = join_monitoring_samples(rows).frame.iloc[0]
    assert joined["in_warmup"] == True
    assert joined["after_gap"] == True
    assert joined["latency_status"] == "observed"
    assert joined["error_rate_status"] == "observed"
    assert bool(joined["service_cpu_applicable"]) is True
    assert bool(joined["queue_applicable"]) is False

    with pytest.raises(ValueError, match="is_stale must be a boolean"):
        samples_to_dataframe([_raw_row("service", 1, is_stale="not-sure")])


def test_warmup_gap_and_incomplete_future_evidence_never_create_healthy_labels() -> None:
    warmup = generate_degradation_labels(_joined_frame(warmup=[True] + [False] * 6))
    assert pd.isna(warmup.iloc[0]["label"])
    assert warmup.iloc[0]["label_reason"] == "current_in_warmup"

    gap = generate_degradation_labels(_joined_frame(after_gap=[False, False, False, True, False, False, False]))
    assert pd.isna(gap.iloc[0]["label"])
    assert gap.iloc[0]["label_reason"] == "future_gap"

    stale = generate_degradation_labels(_joined_frame(stale=[False, False, True, False, False, False, False]))
    assert pd.isna(stale.iloc[0]["label"])
    assert stale.iloc[0]["label_reason"] == "future_stale"

    missing = generate_degradation_labels(
        _joined_frame(error_rate=[0.0, 0.0, None, 0.0, 0.0, 0.0, 0.0])
    )
    assert pd.isna(missing.iloc[0]["label"])
    assert missing.iloc[0]["label_reason"] == "future_missing_metric"


def test_confirmed_positive_before_a_gap_is_retained_but_quality_is_recorded() -> None:
    labeled = generate_degradation_labels(
        _joined_frame(
            latency=[20.0, 1200.0, 1200.0, 1200.0, 20.0, 20.0, 20.0],
            after_gap=[False, False, False, False, True, False, False],
        )
    )
    assert labeled.iloc[0]["label"] == 1
    assert labeled.iloc[0]["label_reason"] == "positive_latency_ms_with_future_gap"
    assert labeled.iloc[0]["future_evidence_complete"] == False
    assert labeled.iloc[0]["future_evidence_issue"] == "gap"


def test_dataset_excludes_warmup_and_rejects_qualification_provenance() -> None:
    core_rows = [
        row
        for second in range(8)
        for row in (
            _raw_row("service", second, campaign="core", split="train", in_warmup=second == 0),
            _raw_row("gateway", second, campaign="core", split="train", in_warmup=second == 0),
        )
    ]
    result = build_dataset(
        core_rows,
        expected_campaign="core",
        allowed_splits=CORE_SPLITS,
    )
    assert result.quality_report.excluded_counts["warmup"] == 1
    assert not result.training_df["in_warmup"].any()

    qualification_rows = [
        row
        for second in range(8)
        for row in (
            _raw_row("service", second, campaign="qualification", split="train"),
            _raw_row("gateway", second, campaign="qualification", split="train"),
        )
    ]
    with pytest.raises(ValueError, match="provenance"):
        build_dataset(
            qualification_rows,
            expected_campaign="core",
            allowed_splits=CORE_SPLITS,
        )


def test_committed_partitions_keep_groups_isolated_and_cv_train_only() -> None:
    frame = _committed_training_frame()
    partition = partition_committed_core_splits(frame)
    assert set(partition.train_experiment_ids).isdisjoint(partition.validation_experiment_ids)
    assert set(partition.train_experiment_ids).isdisjoint(partition.test_experiment_ids)
    assert set(partition.validation_experiment_ids).isdisjoint(partition.test_experiment_ids)

    train = frame.iloc[partition.train_indices].reset_index(drop=True)
    plan = create_group_cv_splits(
        train[list(CANONICAL_FEATURE_COLUMNS)], train["label"], train["experiment_id"], n_splits=3
    )
    for fold in plan.folds:
        assert set(fold.train_experiment_ids).issubset(partition.train_experiment_ids)
        assert set(fold.val_experiment_ids).issubset(partition.train_experiment_ids)
        assert set(fold.train_experiment_ids).isdisjoint(fold.val_experiment_ids)

    with pytest.raises(ValueError, match="Only campaign='core'"):
        partition_committed_core_splits(frame.assign(campaign="qualification"))
    with pytest.raises(ValueError, match="cross committed split boundaries"):
        partition_committed_core_splits(
            pd.concat([frame, frame.iloc[[0]].assign(split="test")], ignore_index=True)
        )
    with pytest.raises(ValueError, match="random or caller-selected"):
        TrainingConfig(held_out_fraction=0.2)


def test_candidate_selection_uses_validation_metrics_not_training_oof_metrics() -> None:
    def metric(*, recall: float, f1: float) -> SimpleNamespace:
        return SimpleNamespace(
            recall=recall,
            f1=f1,
            brier_score=0.1,
            precision=0.5,
            inference_latency_ms_per_sample=1.0,
            false_negatives=0,
            accuracy=0.5,
        )

    candidates = {
        "cv_favored": SimpleNamespace(
            pooled_oof_metrics=metric(recall=0.99, f1=0.99),
            validation_metrics=metric(recall=0.10, f1=0.10),
        ),
        "validation_favored": SimpleNamespace(
            pooled_oof_metrics=metric(recall=0.10, f1=0.10),
            validation_metrics=metric(recall=0.99, f1=0.99),
        ),
    }
    selected, _ = _select_candidate(candidates)
    assert selected == "validation_favored"
