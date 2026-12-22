"""Approved five scikit-learn candidate pipelines and group-aware calibration."""

from __future__ import annotations

from dataclasses import dataclass
import inspect
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC
from sklearn.tree import DecisionTreeClassifier

from ml.training.splits import create_group_cv_splits

APPROVED_CANDIDATES: tuple[str, ...] = (
    "logistic_regression",
    "decision_tree",
    "random_forest",
    "svc",
    "gradient_boosting",
)


@dataclass(frozen=True)
class CandidateSpec:
    """Definition and balanced tuning space for an approved candidate model."""

    name: str
    estimator_class: str
    requires_scaling: bool
    requires_group_calibration: bool
    param_grid: tuple[dict[str, Any], ...]


DEFAULT_CANDIDATE_SPECS: dict[str, CandidateSpec] = {
    "logistic_regression": CandidateSpec(
        name="logistic_regression",
        estimator_class="LogisticRegression",
        requires_scaling=True,
        requires_group_calibration=False,
        param_grid=(
            {"C": 0.1, "class_weight": None},
            {"C": 1.0, "class_weight": None},
            {"C": 0.1, "class_weight": "balanced"},
            {"C": 1.0, "class_weight": "balanced"},
        ),
    ),
    "decision_tree": CandidateSpec(
        name="decision_tree",
        estimator_class="DecisionTreeClassifier",
        requires_scaling=False,
        requires_group_calibration=False,
        param_grid=(
            {"max_depth": 3, "min_samples_leaf": 2, "class_weight": None},
            {"max_depth": 5, "min_samples_leaf": 2, "class_weight": None},
            {"max_depth": 5, "min_samples_leaf": 4, "class_weight": "balanced"},
            {"max_depth": None, "min_samples_leaf": 4, "class_weight": "balanced"},
        ),
    ),
    "random_forest": CandidateSpec(
        name="random_forest",
        estimator_class="RandomForestClassifier",
        requires_scaling=False,
        requires_group_calibration=False,
        param_grid=(
            {"n_estimators": 50, "max_depth": 4, "class_weight": None},
            {"n_estimators": 100, "max_depth": 6, "class_weight": None},
            {"n_estimators": 50, "max_depth": 4, "class_weight": "balanced"},
            {"n_estimators": 100, "max_depth": 6, "class_weight": "balanced"},
        ),
    ),
    "svc": CandidateSpec(
        name="svc",
        estimator_class="SVC",
        requires_scaling=True,
        requires_group_calibration=True,
        param_grid=(
            {"C": 0.5, "kernel": "rbf", "class_weight": None},
            {"C": 1.0, "kernel": "rbf", "class_weight": None},
            {"C": 0.5, "kernel": "rbf", "class_weight": "balanced"},
            {"C": 1.0, "kernel": "linear", "class_weight": "balanced"},
        ),
    ),
    "gradient_boosting": CandidateSpec(
        name="gradient_boosting",
        estimator_class="GradientBoostingClassifier",
        requires_scaling=False,
        requires_group_calibration=False,
        param_grid=(
            {"n_estimators": 50, "learning_rate": 0.05, "max_depth": 2},
            {"n_estimators": 100, "learning_rate": 0.05, "max_depth": 3},
            {"n_estimators": 50, "learning_rate": 0.1, "max_depth": 2},
            {"n_estimators": 100, "learning_rate": 0.1, "max_depth": 3},
        ),
    ),
}


def validate_candidate_name(name: str) -> CandidateSpec:
    if name not in DEFAULT_CANDIDATE_SPECS:
        raise ValueError(
            f"Unsupported ML candidate {name!r}; approved candidates are {APPROVED_CANDIDATES}"
        )
    return DEFAULT_CANDIDATE_SPECS[name]


def build_base_pipeline(
    candidate_name: str,
    *,
    params: Mapping[str, Any] | None = None,
    random_state: int = 42,
) -> Pipeline:
    """Build an unfitted scikit-learn `Pipeline` for one of the 5 approved candidates."""
    validate_candidate_name(candidate_name)
    cfg = dict(params or {})

    if candidate_name == "logistic_regression":
        c_val = float(cfg.get("C", 1.0))
        lr_params = inspect.signature(LogisticRegression.__init__).parameters
        reg_kwargs = (
            {"alpha": 1.0 / c_val} if "alpha" in lr_params else {"C": c_val}
        )
        clf = LogisticRegression(
            **reg_kwargs,
            class_weight=cfg.get("class_weight"),
            max_iter=int(cfg.get("max_iter", 1000)),
            random_state=random_state,
        )
        return Pipeline([("scaler", StandardScaler()), ("classifier", clf)])

    if candidate_name == "decision_tree":
        clf = DecisionTreeClassifier(
            max_depth=cfg.get("max_depth", 5),
            min_samples_leaf=int(cfg.get("min_samples_leaf", 2)),
            class_weight=cfg.get("class_weight"),
            random_state=random_state,
        )
        return Pipeline([("classifier", clf)])

    if candidate_name == "random_forest":
        clf = RandomForestClassifier(
            n_estimators=int(cfg.get("n_estimators", 100)),
            max_depth=cfg.get("max_depth", 6),
            min_samples_leaf=int(cfg.get("min_samples_leaf", 2)),
            class_weight=cfg.get("class_weight"),
            random_state=random_state,
        )
        return Pipeline([("classifier", clf)])

    if candidate_name == "svc":
        # Do not enable SVC internal Platt scaling (which ignores experiment groups);
        # group-aware CalibratedClassifierCV wraps this pipeline in fit_candidate_pipeline().
        clf = SVC(
            C=float(cfg.get("C", 1.0)),
            kernel=str(cfg.get("kernel", "rbf")),
            class_weight=cfg.get("class_weight"),
            random_state=random_state,
        )
        return Pipeline([("scaler", StandardScaler()), ("classifier", clf)])

    clf = GradientBoostingClassifier(
        n_estimators=int(cfg.get("n_estimators", 100)),
        learning_rate=float(cfg.get("learning_rate", 0.05)),
        max_depth=int(cfg.get("max_depth", 3)),
        random_state=random_state,
    )
    return Pipeline([("classifier", clf)])


@dataclass(frozen=True)
class FittedModelMetadata:
    """Calibration and fitting provenance for a fitted candidate estimator."""

    calibration_method: str | None
    calibration_cv_strategy: str | None
    calibration_n_splits: int | None


def fit_candidate_pipeline(
    candidate_name: str,
    X_train: pd.DataFrame | np.ndarray,
    y_train: pd.Series | np.ndarray,
    groups_train: pd.Series | np.ndarray,
    *,
    params: Mapping[str, Any] | None = None,
    random_state: int = 42,
    max_calibration_splits: int = 3,
) -> tuple[Any, FittedModelMetadata]:
    """Fit a candidate pipeline strictly on training data with group-aware SVM calibration."""
    spec = validate_candidate_name(candidate_name)
    y_arr = np.asarray(y_train, dtype=np.int64)
    if len(np.unique(y_arr)) < 2:
        raise ValueError(
            f"Cannot fit {candidate_name!r}: training split contains only one class."
        )

    base_pipeline = build_base_pipeline(
        candidate_name,
        params=params,
        random_state=random_state,
    )

    if not spec.requires_group_calibration:
        base_pipeline.fit(X_train, y_arr)
        return base_pipeline, FittedModelMetadata(
            calibration_method=None,
            calibration_cv_strategy=None,
            calibration_n_splits=None,
        )

    # Group-aware probability calibration for SVC strictly inside X_train / groups_train.
    g_arr = np.asarray([str(g) for g in groups_train], dtype=object)
    unique_train_runs = len(set(g_arr.tolist()))
    if unique_train_runs < 2:
        raise ValueError(
            "Group-aware probability calibration for SVC requires at least 2 experiment runs in the training fold."
        )

    inner_plan = create_group_cv_splits(
        X_train,
        y_arr,
        g_arr,
        n_splits=min(max_calibration_splits, unique_train_runs),
        random_state=random_state,
    )
    valid_inner_splits: Sequence[tuple[np.ndarray, np.ndarray]] = [
        (f.train_indices, f.val_indices)
        for f in inner_plan.folds
        if len(np.unique(y_arr[f.train_indices])) >= 2
    ]
    if len(valid_inner_splits) < 2:
        raise ValueError(
            "Insufficient two-class inner group folds for leak-free SVC calibration."
        )
    pooled_val_indices = np.concatenate([val_idx for _tr_idx, val_idx in valid_inner_splits])
    if len(np.unique(y_arr[pooled_val_indices])) < 2:
        raise ValueError(
            "Pooled inner validation folds for SVC calibration must contain both classes (0 and 1)."
        )

    calibrated = CalibratedClassifierCV(
        estimator=base_pipeline,
        method="sigmoid",
        cv=valid_inner_splits,
        ensemble=False,
    )
    calibrated.fit(X_train, y_arr)
    return calibrated, FittedModelMetadata(
        calibration_method="sigmoid_group_cv",
        calibration_cv_strategy=inner_plan.strategy,
        calibration_n_splits=len(valid_inner_splits),
    )
