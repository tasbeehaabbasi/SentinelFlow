"""Training-only, experiment-grouped calibration for the selected Gradient Boosting model."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.calibration import CalibratedClassifierCV
from sklearn.metrics import brier_score_loss

from ml.evaluation.metrics import (
    CONTROLLER_RISK_BANDS,
    compute_classification_metrics,
    measure_predict_proba,
    select_validation_threshold,
)
from ml.training.dataset import (
    DEFAULT_CORE_DATA_DIR,
    DatasetBuildResult,
    build_committed_core_dataset,
    split_feature_target_groups,
)
from ml.training.features import CANONICAL_API_FEATURE_NAMES, CANONICAL_FEATURE_COLUMNS
from ml.training.models import (
    FittedModelMetadata,
    build_base_pipeline,
)
from ml.training.splits import (
    GroupCVPlan,
    partition_committed_core_splits,
    create_group_cv_splits,
)

DEFAULT_RAW_ARTIFACT_DIR = (
    Path(__file__).resolve().parents[1] / "artifacts" / "core-full-20261221"
)
DEFAULT_CALIBRATED_ARTIFACT_DIR = (
    Path(__file__).resolve().parents[1] / "artifacts" / "core-calibrated-20261222"
)
CALIBRATION_METHODS = ("sigmoid", "isotonic")
ECE_BIN_COUNT = 10


@dataclass(frozen=True)
class CalibrationRunResult:
    """Comparison, validation assessment, and separately exported calibrated model."""

    model_version: str
    selected_method: str
    artifact_dir: Path
    manifest: dict[str, Any]
    comparison: dict[str, Any]


def _class_counts(y: Sequence[int] | np.ndarray) -> dict[str, int]:
    values = np.asarray(y, dtype=np.int64)
    return {
        "negative": int(np.count_nonzero(values == 0)),
        "positive": int(np.count_nonzero(values == 1)),
    }


def _per_run_class_support(
    y: np.ndarray,
    groups: np.ndarray,
) -> list[dict[str, Any]]:
    return [
        {
            "experiment_id": run_id,
            "class_counts": _class_counts(y[groups == run_id]),
            "contains_both_classes": len(np.unique(y[groups == run_id])) == 2,
        }
        for run_id in sorted(set(groups.tolist()))
    ]


def _require_two_class_support(y: Sequence[int] | np.ndarray, *, label: str) -> None:
    counts = _class_counts(y)
    if counts["negative"] == 0 or counts["positive"] == 0:
        raise ValueError(
            f"{label} must contain both classes; got "
            f"negative={counts['negative']}, positive={counts['positive']}."
        )


def _validate_group_plan(
    plan: GroupCVPlan,
    y: Sequence[int] | np.ndarray,
    groups: Sequence[str] | np.ndarray,
    *,
    label: str,
) -> list[dict[str, Any]]:
    y_arr = np.asarray(y, dtype=np.int64)
    group_arr = np.asarray(groups, dtype=object).astype(str)
    support: list[dict[str, Any]] = []
    seen_validation_indices: list[int] = []
    for fold in plan.folds:
        train_groups = set(fold.train_experiment_ids)
        validation_groups = set(fold.val_experiment_ids)
        if not train_groups.isdisjoint(validation_groups):
            raise ValueError(f"{label} fold {fold.fold_index} has experiment-group leakage.")
        if np.intersect1d(fold.train_indices, fold.val_indices).size:
            raise ValueError(f"{label} fold {fold.fold_index} has overlapping row indices.")
        if set(group_arr[fold.train_indices]) != train_groups:
            raise ValueError(f"{label} fold {fold.fold_index} train group metadata is inconsistent.")
        if set(group_arr[fold.val_indices]) != validation_groups:
            raise ValueError(f"{label} fold {fold.fold_index} validation group metadata is inconsistent.")
        train_counts = _class_counts(y_arr[fold.train_indices])
        validation_counts = _class_counts(y_arr[fold.val_indices])
        _require_two_class_support(y_arr[fold.train_indices], label=f"{label} fold {fold.fold_index} train")
        _require_two_class_support(
            y_arr[fold.val_indices], label=f"{label} fold {fold.fold_index} validation"
        )
        support.append(
            {
                "fold_index": fold.fold_index,
                "train_experiment_ids": sorted(train_groups),
                "validation_experiment_ids": sorted(validation_groups),
                "train_class_counts": train_counts,
                "validation_class_counts": validation_counts,
            }
        )
        seen_validation_indices.extend(fold.val_indices.tolist())
    if sorted(seen_validation_indices) != list(range(len(y_arr))):
        raise ValueError(f"{label} folds must cover every row exactly once as validation data.")
    return support


def _build_supported_group_plan(
    X: pd.DataFrame,
    y: Sequence[int] | np.ndarray,
    groups: Sequence[str] | np.ndarray,
    *,
    n_splits: int,
    random_seed: int,
    label: str,
) -> tuple[GroupCVPlan, list[dict[str, Any]]]:
    _require_two_class_support(y, label=label)
    unique_runs = len(set(np.asarray(groups, dtype=object).astype(str).tolist()))
    if unique_runs < n_splits:
        raise ValueError(
            f"{label} requires at least {n_splits} experiment runs for the requested "
            f"fold count; got {unique_runs}."
        )
    plan = create_group_cv_splits(
        X,
        y,
        groups,
        n_splits=n_splits,
        random_state=random_seed,
    )
    support = _validate_group_plan(plan, y, groups, label=label)
    return plan, support


def _reliability_summary(
    y_true: Sequence[int] | np.ndarray,
    probabilities: Sequence[float] | np.ndarray,
) -> dict[str, Any]:
    y_arr = np.asarray(y_true, dtype=np.int64)
    p_arr = np.asarray(probabilities, dtype=np.float64)
    if len(y_arr) == 0 or len(y_arr) != len(p_arr):
        raise ValueError("Calibration metrics require non-empty, equally sized targets and scores.")
    if not np.isfinite(p_arr).all() or np.any((p_arr < 0.0) | (p_arr > 1.0)):
        raise ValueError("Calibration probabilities must be finite values in [0, 1].")

    edges = np.linspace(0.0, 1.0, ECE_BIN_COUNT + 1)
    bins: list[dict[str, Any]] = []
    weighted_absolute_error = 0.0
    for bin_index in range(ECE_BIN_COUNT):
        lower = float(edges[bin_index])
        upper = float(edges[bin_index + 1])
        if bin_index == ECE_BIN_COUNT - 1:
            mask = (p_arr >= lower) & (p_arr <= upper)
        else:
            mask = (p_arr >= lower) & (p_arr < upper)
        count = int(mask.sum())
        mean_predicted = float(np.mean(p_arr[mask])) if count else None
        observed_rate = float(np.mean(y_arr[mask])) if count else None
        absolute_gap = (
            abs(mean_predicted - observed_rate)
            if mean_predicted is not None and observed_rate is not None
            else None
        )
        if absolute_gap is not None:
            weighted_absolute_error += count / len(y_arr) * absolute_gap
        bins.append(
            {
                "bin_lower": lower,
                "bin_upper": upper,
                "count": count,
                "mean_predicted_probability": mean_predicted,
                "observed_positive_rate": observed_rate,
                "absolute_gap": absolute_gap,
            }
        )
    return {
        "sample_count": len(y_arr),
        "brier_score": float(brier_score_loss(y_arr, p_arr)),
        "ece_equal_width_10_bins": float(weighted_absolute_error),
        "ece_definition": (
            "Sum over 10 equal-width probability bins of (bin sample fraction) "
            "times absolute difference between mean predicted probability and "
            "observed positive rate."
        ),
        "reliability_bins": bins,
    }


def _variability(values: Sequence[float]) -> dict[str, float]:
    arr = np.asarray(values, dtype=np.float64)
    if arr.size == 0 or not np.isfinite(arr).all():
        raise ValueError("Cannot summarize an empty or non-finite metric sequence.")
    return {
        "mean": float(np.mean(arr)),
        "population_std": float(np.std(arr, ddof=0)),
        "minimum": float(np.min(arr)),
        "maximum": float(np.max(arr)),
    }


def _fit_group_calibrator(
    X: pd.DataFrame,
    y: np.ndarray,
    groups: np.ndarray,
    *,
    method: str,
    params: dict[str, Any],
    random_seed: int,
    n_inner_splits: int,
    cv_plan: GroupCVPlan | None = None,
) -> tuple[CalibratedClassifierCV, FittedModelMetadata, GroupCVPlan, list[dict[str, Any]]]:
    if method not in CALIBRATION_METHODS:
        raise ValueError(f"Unsupported calibration method: {method!r}")
    inner_plan = cv_plan
    if inner_plan is None:
        inner_plan, _ = _build_supported_group_plan(
            X,
            y,
            groups,
            n_splits=n_inner_splits,
            random_seed=random_seed,
            label=f"{method} inner calibration",
        )
    inner_support = _validate_group_plan(inner_plan, y, groups, label=f"{method} inner calibration")
    splits = [(fold.train_indices, fold.val_indices) for fold in inner_plan.folds]
    estimator = build_base_pipeline(
        "gradient_boosting",
        params=params,
        random_state=random_seed,
    )
    calibrated = CalibratedClassifierCV(
        estimator=estimator,
        method=method,
        cv=splits,
        ensemble=False,
    )
    calibrated.fit(X, y)
    metadata = FittedModelMetadata(
        calibration_method=f"{method}_group_cv",
        calibration_cv_strategy=inner_plan.strategy,
        calibration_n_splits=inner_plan.n_splits,
    )
    return calibrated, metadata, inner_plan, inner_support


def _method_oof_result(
    y: np.ndarray,
    groups: np.ndarray,
    probabilities: np.ndarray,
    fold_predictions: list[dict[str, Any]],
) -> dict[str, Any]:
    pooled = _reliability_summary(y, probabilities)
    fold_summaries = [
        {
            "fold_index": item["fold_index"],
            "experiment_ids": item["experiment_ids"],
            **_reliability_summary(item["y_true"], item["probabilities"]),
        }
        for item in fold_predictions
    ]
    per_run: list[dict[str, Any]] = []
    for run_id in sorted(set(groups.tolist())):
        mask = groups == run_id
        per_run.append(
            {
                "experiment_id": run_id,
                **_reliability_summary(y[mask], probabilities[mask]),
            }
        )
    return {
        "pooled_oof": pooled,
        "fold_metrics": fold_summaries,
        "fold_variability": {
            "brier_score": _variability([item["brier_score"] for item in fold_summaries]),
            "ece_equal_width_10_bins": _variability(
                [item["ece_equal_width_10_bins"] for item in fold_summaries]
            ),
        },
        "per_experiment_metrics": per_run,
        "per_experiment_variability": {
            "brier_score": _variability([item["brier_score"] for item in per_run]),
            "ece_equal_width_10_bins": _variability(
                [item["ece_equal_width_10_bins"] for item in per_run]
            ),
        },
    }


def _load_and_validate_source_manifest(raw_artifact_dir: Path) -> dict[str, Any]:
    manifest_path = raw_artifact_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Raw model manifest not found: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("selected_candidate") != "gradient_boosting":
        raise ValueError("Source artifact must be the selected Gradient Boosting artifact.")
    if manifest.get("feature_columns") != list(CANONICAL_FEATURE_COLUMNS):
        raise ValueError("Source artifact feature order does not match the canonical feature order.")
    model_filename = manifest.get("model_filename")
    if not isinstance(model_filename, str) or not (raw_artifact_dir / model_filename).is_file():
        raise ValueError("Source artifact manifest does not reference an existing model file.")
    if not isinstance(manifest.get("hyperparameters"), dict):
        raise ValueError("Source artifact manifest must contain selected model hyperparameters.")
    return manifest


def run_gradient_boosting_calibration(
    dataset_result: DatasetBuildResult,
    *,
    raw_artifact_dir: Path = DEFAULT_RAW_ARTIFACT_DIR,
    artifact_dir: Path = DEFAULT_CALIBRATED_ARTIFACT_DIR,
    n_outer_splits: int = 5,
    n_inner_splits: int = 3,
    random_seed: int = 42,
) -> CalibrationRunResult:
    """Compare and export calibration without fitting on validation or touching test features."""
    raw_dir = Path(raw_artifact_dir).resolve()
    output_dir = Path(artifact_dir).resolve()
    if output_dir == raw_dir or raw_dir in output_dir.parents:
        raise ValueError("Calibrated output must not overwrite or be nested inside the raw artifact.")
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite existing calibrated artifact: {output_dir}")
    if dataset_result.quality_report.dataset_provenance != "core":
        raise ValueError("Calibration accepts only a validated committed Core dataset.")
    if n_outer_splits < 2 or n_inner_splits < 2:
        raise ValueError("Outer and inner grouped calibration folds must each be at least 2.")

    source_manifest = _load_and_validate_source_manifest(raw_dir)
    if source_manifest.get("dataset_version") != dataset_result.quality_report.dataset_version:
        raise ValueError("Dataset version does not match the selected raw model manifest.")
    if source_manifest.get("feature_spec_version") != dataset_result.quality_report.feature_spec_version:
        raise ValueError("Feature specification does not match the selected raw model manifest.")
    if source_manifest.get("label_spec_version") != dataset_result.quality_report.label_spec_version:
        raise ValueError("Label specification does not match the selected raw model manifest.")

    training_df = dataset_result.training_df
    committed = partition_committed_core_splits(training_df)
    # Keep test rows out of feature/target extraction and every subsequent operation.
    train_validation_df = training_df.loc[
        training_df["split"].astype(str).isin(("train", "validation"))
    ].copy().reset_index(drop=True)
    X_dev, y_dev, groups_dev = split_feature_target_groups(train_validation_df)
    split_values = train_validation_df["split"].astype(str).to_numpy()
    train_indices = np.flatnonzero(split_values == "train")
    validation_indices = np.flatnonzero(split_values == "validation")
    if not train_indices.size or not validation_indices.size:
        raise ValueError("Committed training and validation partitions must both contain usable rows.")
    if set(groups_dev.iloc[train_indices]).intersection(set(groups_dev.iloc[validation_indices])):
        raise ValueError("Experiment leakage detected between committed train and validation partitions.")

    X_train = X_dev.iloc[train_indices].reset_index(drop=True)
    y_train = y_dev.iloc[train_indices].to_numpy(dtype=np.int64)
    groups_train = groups_dev.iloc[train_indices].to_numpy(dtype=object).astype(str)
    X_validation = X_dev.iloc[validation_indices].reset_index(drop=True)
    y_validation = y_dev.iloc[validation_indices].to_numpy(dtype=np.int64)
    groups_validation = groups_dev.iloc[validation_indices].to_numpy(dtype=object).astype(str)
    if set(groups_train.tolist()) != set(committed.train_experiment_ids):
        raise ValueError("Usable training rows do not match the committed train experiment assignment.")
    if set(groups_validation.tolist()) != set(committed.validation_experiment_ids):
        raise ValueError(
            "Usable validation rows do not match the committed validation experiment assignment."
        )
    _require_two_class_support(y_train, label="Committed training partition")
    _require_two_class_support(y_validation, label="Committed validation partition")

    outer_plan, outer_support = _build_supported_group_plan(
        X_train,
        y_train,
        groups_train,
        n_splits=n_outer_splits,
        random_seed=random_seed,
        label="Outer calibration comparison",
    )
    params = dict(source_manifest["hyperparameters"])
    oof_by_method = {
        method: np.full(len(y_train), np.nan, dtype=np.float64)
        for method in CALIBRATION_METHODS
    }
    fold_predictions: dict[str, list[dict[str, Any]]] = {
        method: [] for method in CALIBRATION_METHODS
    }
    inner_support_by_outer_fold: dict[str, list[dict[str, Any]]] = {}
    for outer_fold in outer_plan.folds:
        X_outer_train = X_train.iloc[outer_fold.train_indices].reset_index(drop=True)
        y_outer_train = y_train[outer_fold.train_indices]
        groups_outer_train = groups_train[outer_fold.train_indices]
        X_outer_validation = X_train.iloc[outer_fold.val_indices]
        y_outer_validation = y_train[outer_fold.val_indices]
        inner_plan, inner_support = _build_supported_group_plan(
            X_outer_train,
            y_outer_train,
            groups_outer_train,
            n_splits=n_inner_splits,
            random_seed=random_seed + outer_fold.fold_index + 1,
            label=f"Outer fold {outer_fold.fold_index} inner calibration",
        )
        inner_support_by_outer_fold[str(outer_fold.fold_index)] = inner_support
        for method in CALIBRATION_METHODS:
            calibrated, _metadata, _plan, _support = _fit_group_calibrator(
                X_outer_train,
                y_outer_train,
                groups_outer_train,
                method=method,
                params=params,
                random_seed=random_seed,
                n_inner_splits=n_inner_splits,
                cv_plan=inner_plan,
            )
            probabilities, _ = measure_predict_proba(calibrated, X_outer_validation)
            if len(probabilities) != len(outer_fold.val_indices):
                raise ValueError(f"{method} returned an unexpected number of outer-fold scores.")
            oof_by_method[method][outer_fold.val_indices] = probabilities
            fold_predictions[method].append(
                {
                    "fold_index": outer_fold.fold_index,
                    "experiment_ids": sorted(outer_fold.val_experiment_ids),
                    "y_true": y_outer_validation,
                    "probabilities": probabilities,
                }
            )

    comparison_methods = {
        method: _method_oof_result(
            y_train,
            groups_train,
            oof_by_method[method],
            fold_predictions[method],
        )
        for method in CALIBRATION_METHODS
    }
    selected_method = min(
        CALIBRATION_METHODS,
        key=lambda method: (
            comparison_methods[method]["pooled_oof"]["brier_score"],
            comparison_methods[method]["pooled_oof"]["ece_equal_width_10_bins"],
            method,
        ),
    )
    selection_rationale = (
        "Selected the method with the lowest pooled outer-fold training OOF Brier score; "
        "equal Brier scores are resolved by lower 10-bin equal-width ECE, then method name. "
        "Validation and test partitions are not used for calibration-method selection."
    )

    final_inner_plan, final_inner_support = _build_supported_group_plan(
        X_train,
        y_train,
        groups_train,
        n_splits=n_inner_splits,
        random_seed=random_seed,
        label="Final full-training calibration",
    )
    final_model, final_metadata, _, _ = _fit_group_calibrator(
        X_train,
        y_train,
        groups_train,
        method=selected_method,
        params=params,
        random_seed=random_seed,
        n_inner_splits=n_inner_splits,
        cv_plan=final_inner_plan,
    )
    validation_probabilities, validation_latency_ms = measure_predict_proba(
        final_model, X_validation
    )
    threshold_selection = select_validation_threshold(y_validation, validation_probabilities)
    validation_metrics = compute_classification_metrics(
        y_validation,
        validation_probabilities,
        threshold=threshold_selection.selected_threshold,
        inference_latency_ms_total=validation_latency_ms,
    )
    validation_calibration = _reliability_summary(y_validation, validation_probabilities)

    train_ids = sorted(set(groups_train.tolist()))
    validation_ids = sorted(set(groups_validation.tolist()))
    model_digest = hashlib.sha256(
        json.dumps(
            {
                "source_model_version": source_manifest["model_version"],
                "dataset_version": dataset_result.quality_report.dataset_version,
                "selected_method": selected_method,
                "train_experiment_ids": train_ids,
                "random_seed": random_seed,
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()[:10]
    model_version = (
        f"{source_manifest['model_version']}-calibrated-{selected_method}-{model_digest}"
    )
    comparison = {
        "model_version": model_version,
        "source_model_version": source_manifest["model_version"],
        "dataset_version": dataset_result.quality_report.dataset_version,
        "feature_spec_version": dataset_result.quality_report.feature_spec_version,
        "label_spec_version": dataset_result.quality_report.label_spec_version,
        "feature_columns": list(CANONICAL_FEATURE_COLUMNS),
        "api_feature_columns": list(CANONICAL_API_FEATURE_NAMES),
        "calibration_methods": comparison_methods,
        "selected_method": selected_method,
        "selection_rule": selection_rationale,
        "class_support": {
            "train_total": _class_counts(y_train),
            "train_per_experiment": _per_run_class_support(y_train, groups_train),
            "validation_total": _class_counts(y_validation),
            "validation_per_experiment": _per_run_class_support(
                y_validation, groups_validation
            ),
            "outer_folds": {
                "strategy": outer_plan.strategy,
                "n_splits": outer_plan.n_splits,
                "random_seed": random_seed,
                "support": outer_support,
            },
            "inner_folds_by_outer_fold": {
                "strategy": "same experiment-grouped plan used for both calibration methods per outer fold",
                "n_splits_requested": n_inner_splits,
                "random_seed_rule": "random_seed + outer_fold_index + 1",
                "support": inner_support_by_outer_fold,
            },
            "final_calibrator": {
                "strategy": final_inner_plan.strategy,
                "n_splits": final_inner_plan.n_splits,
                "random_seed": random_seed,
                "support": final_inner_support,
            },
        },
        "fit_scope": {
            "training_experiment_ids": train_ids,
            "validation_experiment_ids": validation_ids,
            "excluded_test_experiment_count": len(committed.test_experiment_ids),
            "validation_used_for": ["calibrated assessment", "classification threshold selection"],
            "test_partition_used": False,
            "qualification_data_used": False,
        },
        "validation": {
            "calibration_metrics": validation_calibration,
            "classification_metrics": validation_metrics.to_dict(),
            "threshold_selection": threshold_selection.to_dict(),
        },
    }

    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite existing calibrated artifact: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=False)
    model_path = output_dir / "model.joblib"
    joblib.dump(final_model, model_path)
    report_path = output_dir / "calibration_report.json"
    report_path.write_text(json.dumps(comparison, indent=2) + "\n", encoding="utf-8")
    manifest = {
        "model_version": model_version,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "data_origin": "committed_core_experiment_runs",
        "dataset_version": dataset_result.quality_report.dataset_version,
        "source_model_version": source_manifest["model_version"],
        "feature_spec_version": dataset_result.quality_report.feature_spec_version,
        "label_spec_version": dataset_result.quality_report.label_spec_version,
        "feature_columns": list(CANONICAL_FEATURE_COLUMNS),
        "api_feature_columns": list(CANONICAL_API_FEATURE_NAMES),
        "selected_candidate": "gradient_boosting",
        "estimator_class": source_manifest["estimator_class"],
        "hyperparameters": params,
        "calibration": {
            "calibration_method": final_metadata.calibration_method,
            "calibration_cv_strategy": final_metadata.calibration_cv_strategy,
            "calibration_n_splits": final_metadata.calibration_n_splits,
            "comparison_methods": list(CALIBRATION_METHODS),
            "selected_by": "lowest_pooled_outer_fold_training_oof_brier_score",
            "random_seed": random_seed,
            "outer_cv_strategy": outer_plan.strategy,
            "outer_cv_n_splits": outer_plan.n_splits,
            "inner_cv_strategy": final_inner_plan.strategy,
            "inner_cv_n_splits": final_inner_plan.n_splits,
            "ece_definition": comparison_methods[selected_method]["pooled_oof"][
                "ece_definition"
            ],
        },
        "classification_threshold": threshold_selection.selected_threshold,
        "controller_risk_bands": list(CONTROLLER_RISK_BANDS),
        "random_seed": random_seed,
        "library_versions": {
            "python": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
            "numpy": np.__version__,
            "pandas": pd.__version__,
            "scikit-learn": sklearn.__version__,
            "joblib": joblib.__version__,
        },
        "calibration_comparison_filename": "calibration_report.json",
        "model_filename": "model.joblib",
        "validation_metrics": validation_metrics.to_dict(),
        "validation_calibration_metrics": validation_calibration,
        "committed_core_partition": {
            "train_experiment_ids": train_ids,
            "validation_experiment_ids": validation_ids,
            "test_partition_used": False,
        },
        "source_manifest_filename": str((raw_dir / "manifest.json").name),
        "fit_scope": comparison["fit_scope"],
        "limitations": [
            "The previously evaluated committed test partition was not fitted on or evaluated.",
            "Controller activation and controller risk-band calibration are not authorized by this artifact.",
            "Reliability bins and ECE are descriptive, sample-dependent calibration estimates.",
        ],
    }
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n",
        encoding="utf-8",
    )
    return CalibrationRunResult(
        model_version=model_version,
        selected_method=selected_method,
        artifact_dir=output_dir,
        manifest=manifest,
        comparison=comparison,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_CORE_DATA_DIR)
    parser.add_argument("--raw-artifact-dir", type=Path, default=DEFAULT_RAW_ARTIFACT_DIR)
    parser.add_argument(
        "--artifact-dir",
        type=Path,
        default=DEFAULT_CALIBRATED_ARTIFACT_DIR,
    )
    parser.add_argument("--outer-folds", type=int, default=5)
    parser.add_argument("--inner-folds", type=int, default=3)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    dataset_result = build_committed_core_dataset(args.data_dir)
    result = run_gradient_boosting_calibration(
        dataset_result,
        raw_artifact_dir=args.raw_artifact_dir,
        artifact_dir=args.artifact_dir,
        n_outer_splits=args.outer_folds,
        n_inner_splits=args.inner_folds,
        random_seed=args.seed,
    )
    print(
        json.dumps(
            {
                "model_version": result.model_version,
                "selected_method": result.selected_method,
                "artifact_dir": str(result.artifact_dir),
                "validation_brier_score": result.manifest["validation_calibration_metrics"][
                    "brier_score"
                ],
                "validation_threshold": result.manifest["classification_threshold"],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
