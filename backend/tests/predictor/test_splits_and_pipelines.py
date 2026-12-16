"""Unit tests for experiment-aware splitting, group leakage prevention, and 5 candidate pipelines."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from sklearn.calibration import CalibratedClassifierCV
from sklearn.preprocessing import StandardScaler

from ml.training.features import CANONICAL_FEATURE_COLUMNS
from ml.training.models import (
    APPROVED_CANDIDATES,
    build_base_pipeline,
    fit_candidate_pipeline,
)
from ml.training.splits import create_group_cv_splits, partition_held_out_runs


def _synthetic_grouped_data(
    n_runs: int = 6,
    rows_per_run: int = 10,
) -> tuple[pd.DataFrame, pd.Series, pd.Series]:
    rng = np.random.default_rng(123)
    frames: list[pd.DataFrame] = []
    targets: list[int] = []
    groups: list[str] = []

    for run_idx in range(n_runs):
        exp_id = f"00000000-0000-4000-8000-{run_idx:012d}"
        degraded_run = run_idx % 2 == 1
        for step in range(rows_per_run):
            is_pos = 1 if (degraded_run and step >= rows_per_run // 2) else 0
            frames.append(
                pd.DataFrame(
                    [
                        {
                            "cpu": float(80.0 + rng.normal(0, 2) if is_pos else 20.0 + rng.normal(0, 2)),
                            "latency_ms": float(1150.0 + rng.normal(0, 20) if is_pos else 40.0 + rng.normal(0, 5)),
                            "rps": float(35.0 + rng.normal(0, 2) if is_pos else 15.0 + rng.normal(0, 2)),
                            "error_rate": float(0.08 if is_pos else 0.005),
                            "queue_depth": float(10 if is_pos else 1),
                        }
                    ],
                    columns=list(CANONICAL_FEATURE_COLUMNS),
                )
            )
            targets.append(is_pos)
            groups.append(exp_id)

    X = pd.concat(frames, ignore_index=True)
    y = pd.Series(targets, name="label", dtype="int64")
    g = pd.Series(groups, name="experiment_id", dtype="object")
    return X, y, g


def test_held_out_and_group_cv_splits_keep_experiment_ids_strictly_disjoint() -> None:
    X, y, g = _synthetic_grouped_data(n_runs=6, rows_per_run=8)

    part = partition_held_out_runs(X, y, g, held_out_fraction=0.33, random_state=42)
    assert set(part.dev_experiment_ids).isdisjoint(set(part.held_out_experiment_ids))
    assert len(part.dev_experiment_ids) + len(part.held_out_experiment_ids) == 6
    assert len(np.intersect1d(part.dev_indices, part.held_out_indices)) == 0

    X_dev = X.iloc[part.dev_indices].reset_index(drop=True)
    y_dev = y.iloc[part.dev_indices].reset_index(drop=True)
    g_dev = g.iloc[part.dev_indices].reset_index(drop=True)

    plan = create_group_cv_splits(X_dev, y_dev, g_dev, n_splits=4, random_state=42)
    assert plan.strategy in ("StratifiedGroupKFold", "GroupKFold")
    assert plan.n_splits >= 2

    covered_val = []
    for fold in plan.folds:
        assert set(fold.train_experiment_ids).isdisjoint(set(fold.val_experiment_ids))
        assert len(np.intersect1d(fold.train_indices, fold.val_indices)) == 0
        covered_val.extend(fold.val_indices.tolist())

    assert sorted(covered_val) == list(range(len(X_dev)))


def test_group_kfold_fallback_when_runs_have_single_class_skew() -> None:
    # Only 1 positive run and 2 negative runs: StratifiedGroupKFold cannot avoid
    # a single-class training fold when the sole positive run is in validation.
    X, y, g = _synthetic_grouped_data(n_runs=3, rows_per_run=6)
    y = pd.Series([0] * 12 + [1] * 6, name="label", dtype="int64")

    plan = create_group_cv_splits(X, y, g, n_splits=3, random_state=42)
    assert plan.strategy == "GroupKFold"
    assert plan.fallback_reason is not None
    for fold in plan.folds:
        assert set(fold.train_experiment_ids).isdisjoint(set(fold.val_experiment_ids))


def test_split_validation_rejects_single_run() -> None:
    X, y, g = _synthetic_grouped_data(n_runs=1, rows_per_run=6)
    with pytest.raises(ValueError):
        partition_held_out_runs(X, y, g)
    with pytest.raises(ValueError):
        create_group_cv_splits(X, y, g)


def test_five_approved_candidates_scaling_and_group_aware_svc_calibration() -> None:
    assert APPROVED_CANDIDATES == (
        "logistic_regression",
        "decision_tree",
        "random_forest",
        "svc",
        "gradient_boosting",
    )

    with pytest.raises(ValueError):
        build_base_pipeline("xgboost")

    X, y, g = _synthetic_grouped_data(n_runs=5, rows_per_run=8)
    for name in APPROVED_CANDIDATES:
        pipe = build_base_pipeline(name, random_state=42)
        has_scaler = any(isinstance(step, StandardScaler) for _k, step in pipe.steps)
        if name in ("logistic_regression", "svc"):
            assert has_scaler is True
        else:
            assert has_scaler is False

        fitted, calib_meta = fit_candidate_pipeline(name, X, y, g, random_state=42)
        probs = fitted.predict_proba(X)
        assert probs.shape == (len(X), 2)
        assert np.all((probs >= 0.0) & (probs <= 1.0))

        if name == "svc":
            assert isinstance(fitted, CalibratedClassifierCV)
            assert fitted.ensemble is False
            assert isinstance(fitted.cv, list)
            assert calib_meta.calibration_method == "sigmoid_group_cv"
            # Verify every inner calibration split respects experiment boundaries.
            for tr_idx, va_idx in fitted.cv:
                assert set(g.iloc[tr_idx]).isdisjoint(set(g.iloc[va_idx]))
        else:
            assert calib_meta.calibration_method is None


def test_scaler_fits_strictly_on_training_fold_not_validation_or_held_out() -> None:
    X, y, g = _synthetic_grouped_data(n_runs=4, rows_per_run=6)
    part = partition_held_out_runs(X, y, g, held_out_fraction=0.25, random_state=7)

    # Inject extreme outlier in held-out set; training scaler mean/scale must ignore it.
    X_modified = X.copy()
    X_modified.iloc[part.held_out_indices, 0] = 100.0
    X_modified.iloc[part.held_out_indices, 1] = 99999.0

    X_dev = X_modified.iloc[part.dev_indices]
    y_dev = y.iloc[part.dev_indices]
    g_dev = g.iloc[part.dev_indices]

    fitted, _ = fit_candidate_pipeline("logistic_regression", X_dev, y_dev, g_dev, random_state=7)
    scaler: StandardScaler = fitted.named_steps["scaler"]
    assert scaler.mean_[1] == pytest.approx(float(X_dev["latency_ms"].mean()))
    assert scaler.mean_[1] < 2000.0


def test_svc_calibration_rejects_insufficient_runs_and_single_class_pooled_val() -> None:
    # Single run -> < 2 runs cannot perform group-aware SVC calibration.
    X_one, y_one, g_one = _synthetic_grouped_data(n_runs=1, rows_per_run=6)
    y_one = pd.Series([0, 0, 0, 1, 1, 1], name="label", dtype="int64")
    with pytest.raises(ValueError, match="at least 2 experiment runs"):
        fit_candidate_pipeline("svc", X_one, y_one, g_one, random_state=42)

    # Three runs where ONLY run 2 contains positives:
    # inner GroupKFold fold holding out run 2 has single-class train_indices (filtered out),
    # leaving pooled validation indices with only class 0 -> must raise ValueError.
    X_skew, _y_skew, g_skew = _synthetic_grouped_data(n_runs=3, rows_per_run=6)
    y_skew = pd.Series([0] * 12 + [1] * 6, name="label", dtype="int64")
    with pytest.raises(ValueError, match="both classes \\(0 and 1\\)"):
        fit_candidate_pipeline("svc", X_skew, y_skew, g_skew, random_state=42)
