"""Focused tests for nested experiment-grouped probability calibration."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from sklearn.calibration import CalibratedClassifierCV

from ml.training.calibration import (
    _build_supported_group_plan,
    _fit_group_calibrator,
    _require_two_class_support,
)
from ml.training.features import CANONICAL_FEATURE_COLUMNS


def _grouped_data(
    n_runs: int = 8,
    rows_per_run: int = 12,
) -> tuple[pd.DataFrame, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(20261222)
    rows: list[list[float]] = []
    labels: list[int] = []
    groups: list[str] = []
    for run_idx in range(n_runs):
        run_id = f"00000000-0000-4000-8000-{run_idx:012d}"
        for row_idx in range(rows_per_run):
            label = int(row_idx >= rows_per_run // 2)
            center = 75.0 if label else 25.0
            rows.append(
                [
                    center + rng.normal(0.0, 2.0),
                    center * 10.0 + rng.normal(0.0, 4.0),
                    30.0 + label * 20.0 + rng.normal(0.0, 1.0),
                    0.01 + label * 0.08,
                    float(label * 8),
                ]
            )
            labels.append(label)
            groups.append(run_id)
    return (
        pd.DataFrame(rows, columns=CANONICAL_FEATURE_COLUMNS),
        np.asarray(labels, dtype=np.int64),
        np.asarray(groups, dtype=object),
    )


def test_grouped_plan_has_two_class_support_and_disjoint_experiments() -> None:
    X, y, groups = _grouped_data()
    plan, support = _build_supported_group_plan(
        X,
        y,
        groups,
        n_splits=4,
        random_seed=42,
        label="test outer",
    )

    assert plan.strategy == "StratifiedGroupKFold"
    assert len(support) == 4
    for fold in support:
        assert set(fold["train_experiment_ids"]).isdisjoint(
            fold["validation_experiment_ids"]
        )
        assert fold["train_class_counts"]["negative"] > 0
        assert fold["train_class_counts"]["positive"] > 0
        assert fold["validation_class_counts"]["negative"] > 0
        assert fold["validation_class_counts"]["positive"] > 0


@pytest.mark.parametrize("method", ["sigmoid", "isotonic"])
def test_grouped_calibrator_metadata_cv_isolation_and_prediction(method: str) -> None:
    X, y, groups = _grouped_data()
    fitted, metadata, plan, support = _fit_group_calibrator(
        X,
        y,
        groups,
        method=method,
        params={"n_estimators": 8, "learning_rate": 0.05, "max_depth": 2},
        random_seed=42,
        n_inner_splits=3,
    )

    assert isinstance(fitted, CalibratedClassifierCV)
    assert metadata.calibration_method == f"{method}_group_cv"
    assert metadata.calibration_cv_strategy == plan.strategy
    assert metadata.calibration_n_splits == 3
    assert len(support) == 3
    for train_indices, validation_indices in fitted.cv:
        assert set(groups[train_indices]).isdisjoint(groups[validation_indices])
        assert len(np.unique(y[train_indices])) == 2
        assert len(np.unique(y[validation_indices])) == 2

    probabilities = fitted.predict_proba(X)
    assert probabilities.shape == (len(X), 2)
    assert np.isfinite(probabilities).all()
    assert np.all((probabilities >= 0.0) & (probabilities <= 1.0))


def test_calibration_rejects_missing_class_support_and_unknown_method() -> None:
    X, y, groups = _grouped_data()
    with pytest.raises(ValueError, match="must contain both classes"):
        _require_two_class_support(np.zeros(len(y), dtype=np.int64), label="train")

    with pytest.raises(ValueError, match="Unsupported calibration method"):
        _fit_group_calibrator(
            X,
            y,
            groups,
            method="temperature",
            params={"n_estimators": 8},
            random_seed=42,
            n_inner_splits=3,
        )
