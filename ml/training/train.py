"""Fold-isolated ML training, candidate selection, held-out evaluation, and artifact export."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
import sklearn

from ml.evaluation.metrics import (
    CONTROLLER_RISK_BANDS,
    ClassificationMetrics,
    ThresholdSelectionResult,
    aggregate_fold_metrics,
    compute_classification_metrics,
    measure_predict_proba,
    select_validation_threshold,
)
from ml.evaluation.report import write_evaluation_report
from ml.training.dataset import DatasetBuildResult, split_feature_target_groups
from ml.training.features import (
    CANONICAL_API_FEATURE_NAMES,
    CANONICAL_FEATURE_COLUMNS,
    FEATURE_SPEC_VERSION,
)
from ml.training.models import (
    APPROVED_CANDIDATES,
    DEFAULT_CANDIDATE_SPECS,
    FittedModelMetadata,
    fit_candidate_pipeline,
    validate_candidate_name,
)
from ml.training.splits import (
    CommittedCorePartition,
    GroupCVPlan,
    HeldOutPartition,
    create_group_cv_splits,
    partition_committed_core_splits,
)


@dataclass(frozen=True)
class TrainingConfig:
    """Configuration for reproducible run-aware ML training and evaluation."""

    n_cv_splits: int = 5
    held_out_fraction: float | None = None
    held_out_experiment_ids: tuple[str, ...] | None = None
    random_seed: int = 42
    model_version_prefix: str = "sf-degradation"
    data_origin: str = "committed_core_experiment_runs"
    selected_candidate_override: str | None = None

    def __post_init__(self) -> None:
        if self.n_cv_splits < 2:
            raise ValueError("n_cv_splits must be >= 2")
        if self.held_out_fraction is not None or self.held_out_experiment_ids is not None:
            raise ValueError(
                "Core training uses committed train/validation/test assignments; "
                "random or caller-selected held-out partitions are not permitted."
            )
        if self.selected_candidate_override is not None:
            validate_candidate_name(self.selected_candidate_override)


@dataclass(frozen=True)
class CandidateEvaluationResult:
    """Full CV comparison summary for one approved candidate model."""

    candidate_name: str
    estimator_class: str
    requires_scaling: bool
    best_params: dict[str, Any]
    calibration_metadata: FittedModelMetadata
    threshold_selection: ThresholdSelectionResult | None
    fold_metrics: tuple[ClassificationMetrics, ...]
    fold_summary: dict[str, dict[str, float]]
    pooled_oof_metrics: ClassificationMetrics
    tuning_history: tuple[dict[str, Any], ...]
    validation_metrics: ClassificationMetrics | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_name": self.candidate_name,
            "estimator_class": self.estimator_class,
            "requires_scaling": self.requires_scaling,
            "best_params": dict(self.best_params),
            "calibration_metadata": {
                "calibration_method": self.calibration_metadata.calibration_method,
                "calibration_cv_strategy": self.calibration_metadata.calibration_cv_strategy,
                "calibration_n_splits": self.calibration_metadata.calibration_n_splits,
            },
            "threshold_selection": (
                self.threshold_selection.to_dict()
                if self.threshold_selection is not None
                else None
            ),
            "fold_metrics": [m.to_dict() for m in self.fold_metrics],
            "fold_summary": dict(self.fold_summary),
            "pooled_oof_metrics": self.pooled_oof_metrics.to_dict(),
            "tuning_history": list(self.tuning_history),
            "validation_metrics": (
                self.validation_metrics.to_dict()
                if self.validation_metrics is not None
                else None
            ),
        }


@dataclass(frozen=True)
class TrainingRunResult:
    """Complete result of run-aware CV, candidate selection, held-out eval, and artifact export."""

    model_version: str
    dataset_version: str
    feature_spec_version: str
    label_spec_version: str
    data_origin: str
    random_seed: int
    library_versions: dict[str, str]
    held_out_partition: HeldOutPartition
    committed_partition: CommittedCorePartition
    cv_plan: GroupCVPlan
    candidate_results: dict[str, CandidateEvaluationResult]
    selected_candidate: str
    selection_rationale: str
    classification_threshold: float
    controller_risk_bands: tuple[float, float, float]
    held_out_metrics: ClassificationMetrics
    fitted_pipeline: Any
    fitted_calibration: FittedModelMetadata
    limitations: tuple[str, ...]
    artifact_dir: Path | None = None


def _library_versions() -> dict[str, str]:
    return {
        "python": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "numpy": np.__version__,
        "pandas": pd.__version__,
        "scikit-learn": sklearn.__version__,
        "joblib": joblib.__version__,
    }


def _evaluate_candidate_cv(
    candidate_name: str,
    X_dev: pd.DataFrame,
    y_dev: pd.Series,
    groups_dev: pd.Series,
    cv_plan: GroupCVPlan,
    *,
    random_seed: int,
) -> CandidateEvaluationResult:
    spec = validate_candidate_name(candidate_name)
    y_arr = y_dev.to_numpy(dtype=np.int64)
    g_arr = groups_dev.to_numpy(dtype=object)

    tuning_history: list[dict[str, Any]] = []
    best_score: tuple[float, float, float] | None = None
    best_params: dict[str, Any] = dict(spec.param_grid[0])
    best_oof_probs = np.zeros(len(X_dev), dtype=np.float64)
    best_fold_probs: list[tuple[int, np.ndarray, float]] = []
    best_calib_meta = FittedModelMetadata(None, None, None)

    for params in spec.param_grid:
        oof_probs = np.zeros(len(X_dev), dtype=np.float64)
        fold_probs: list[tuple[int, np.ndarray, float]] = []
        last_calib_meta = FittedModelMetadata(None, None, None)

        for fold in cv_plan.folds:
            X_tr = X_dev.iloc[fold.train_indices]
            y_tr = y_arr[fold.train_indices]
            g_tr = g_arr[fold.train_indices]
            X_va = X_dev.iloc[fold.val_indices]

            est, calib_meta = fit_candidate_pipeline(
                candidate_name,
                X_tr,
                y_tr,
                g_tr,
                params=params,
                random_state=random_seed,
            )
            last_calib_meta = calib_meta
            val_probs, val_latency_ms = measure_predict_proba(est, X_va)
            oof_probs[fold.val_indices] = val_probs
            fold_probs.append((fold.fold_index, val_probs, val_latency_ms))

        # Score tuning configs strictly on dev out-of-fold validation predictions.
        m_default = compute_classification_metrics(y_arr, oof_probs, threshold=0.5)
        denom = 4.0 * m_default.precision + m_default.recall
        f2 = (5.0 * m_default.precision * m_default.recall / denom) if denom > 0.0 else 0.0
        score_key = (round(f2, 6), round(m_default.recall, 6), -round(m_default.brier_score, 6))
        tuning_history.append(
            {
                "params": dict(params),
                "oof_recall_at_0_5": m_default.recall,
                "oof_precision_at_0_5": m_default.precision,
                "oof_f1_at_0_5": m_default.f1,
                "oof_f2_at_0_5": f2,
                "oof_brier_score": m_default.brier_score,
            }
        )
        if best_score is None or score_key > best_score:
            best_score = score_key
            best_params = dict(params)
            best_oof_probs = oof_probs
            best_fold_probs = fold_probs
            best_calib_meta = last_calib_meta

    # Training CV selects hyperparameters only. Classification threshold selection
    # is deliberately deferred to the committed validation partition.
    cv_threshold = 0.5

    fold_metrics: list[ClassificationMetrics] = []
    total_oof_latency = 0.0
    for fold_idx, val_probs, val_latency_ms in best_fold_probs:
        fold = cv_plan.folds[fold_idx]
        total_oof_latency += val_latency_ms
        fold_metrics.append(
            compute_classification_metrics(
                y_arr[fold.val_indices],
                val_probs,
                threshold=cv_threshold,
                inference_latency_ms_total=val_latency_ms,
            )
        )

    pooled_oof = compute_classification_metrics(
        y_arr,
        best_oof_probs,
        threshold=cv_threshold,
        inference_latency_ms_total=total_oof_latency,
    )
    fold_summary = aggregate_fold_metrics(fold_metrics)

    return CandidateEvaluationResult(
        candidate_name=candidate_name,
        estimator_class=spec.estimator_class,
        requires_scaling=spec.requires_scaling,
        best_params=best_params,
        calibration_metadata=best_calib_meta,
        threshold_selection=None,
        fold_metrics=tuple(fold_metrics),
        fold_summary=fold_summary,
        pooled_oof_metrics=pooled_oof,
        tuning_history=tuple(tuning_history),
    )


def _evaluate_candidate_on_committed_validation(
    candidate_result: CandidateEvaluationResult,
    X_train: pd.DataFrame,
    y_train: pd.Series,
    groups_train: pd.Series,
    X_validation: pd.DataFrame,
    y_validation: pd.Series,
    *,
    random_seed: int,
) -> CandidateEvaluationResult:
    """Fit on committed train only, then choose a threshold on validation only."""
    estimator, calibration = fit_candidate_pipeline(
        candidate_result.candidate_name,
        X_train,
        y_train.to_numpy(dtype=np.int64),
        groups_train.to_numpy(dtype=object),
        params=candidate_result.best_params,
        random_state=random_seed,
    )
    val_probs, val_latency_ms = measure_predict_proba(estimator, X_validation)
    threshold_selection = select_validation_threshold(
        y_validation.to_numpy(dtype=np.int64), val_probs
    )
    validation_metrics = compute_classification_metrics(
        y_validation.to_numpy(dtype=np.int64),
        val_probs,
        threshold=threshold_selection.selected_threshold,
        inference_latency_ms_total=val_latency_ms,
    )
    return replace(
        candidate_result,
        calibration_metadata=calibration,
        threshold_selection=threshold_selection,
        validation_metrics=validation_metrics,
    )


def _select_candidate(
    candidate_results: dict[str, CandidateEvaluationResult],
    *,
    override: str | None = None,
) -> tuple[str, str]:
    if override is not None:
        validate_candidate_name(override)
        return (
            override,
            f"Candidate {override!r} explicitly selected via configuration override after comparing all 5 approved candidates.",
        )

    # Prioritize validation recall & false-negative review, then F1, calibration
    # (lower Brier), precision, and faster inference latency.
    def _rank_key(item: tuple[str, CandidateEvaluationResult]) -> tuple[float, float, float, float, float]:
        _name, res = item
        if res.validation_metrics is None:
            raise ValueError("Candidate selection requires committed validation metrics")
        m = res.validation_metrics
        return (
            round(m.recall, 6),
            round(m.f1, 6),
            -round(m.brier_score, 6),
            round(m.precision, 6),
            -round(m.inference_latency_ms_per_sample, 6),
        )

    selected_name, selected_res = max(candidate_results.items(), key=_rank_key)
    if selected_res.validation_metrics is None:
        raise ValueError("Candidate selection requires committed validation metrics")
    m = selected_res.validation_metrics
    rationale = (
        f"Selected {selected_name!r} on committed validation evidence prioritizing recall/FN review "
        f"(recall={m.recall:.4f}, fn={m.false_negatives}, precision={m.precision:.4f}, "
        f"f1={m.f1:.4f}, brier={m.brier_score:.4f}, accuracy={m.accuracy:.4f})."
    )
    return selected_name, rationale


def export_artifact_bundle(
    training_result: TrainingRunResult,
    output_dir: Path,
) -> Path:
    """Persist fitted model, reproducible manifest JSON, and evaluation reports."""
    output_dir.mkdir(parents=True, exist_ok=True)
    model_path = output_dir / "model.joblib"
    manifest_path = output_dir / "manifest.json"

    joblib.dump(training_result.fitted_pipeline, model_path)
    write_evaluation_report(training_result, output_dir)

    selected_eval = training_result.candidate_results[training_result.selected_candidate]
    manifest = {
        "model_version": training_result.model_version,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "data_origin": training_result.data_origin,
        "dataset_version": training_result.dataset_version,
        "feature_spec_version": training_result.feature_spec_version,
        "label_spec_version": training_result.label_spec_version,
        "feature_columns": list(CANONICAL_FEATURE_COLUMNS),
        "api_feature_columns": list(CANONICAL_API_FEATURE_NAMES),
        "selected_candidate": training_result.selected_candidate,
        "estimator_class": DEFAULT_CANDIDATE_SPECS[training_result.selected_candidate].estimator_class,
        "hyperparameters": dict(selected_eval.best_params),
        "calibration": {
            "calibration_method": training_result.fitted_calibration.calibration_method,
            "calibration_cv_strategy": training_result.fitted_calibration.calibration_cv_strategy,
            "calibration_n_splits": training_result.fitted_calibration.calibration_n_splits,
        },
        "classification_threshold": training_result.classification_threshold,
        "controller_risk_bands": list(training_result.controller_risk_bands),
        "random_seed": training_result.random_seed,
        "library_versions": dict(training_result.library_versions),
        "cv_summary": selected_eval.fold_summary,
        "pooled_oof_metrics": selected_eval.pooled_oof_metrics.to_dict(),
        "validation_metrics": (
            selected_eval.validation_metrics.to_dict()
            if selected_eval.validation_metrics is not None
            else None
        ),
        "committed_core_partition": {
            "train_experiment_ids": list(training_result.committed_partition.train_experiment_ids),
            "validation_experiment_ids": list(
                training_result.committed_partition.validation_experiment_ids
            ),
            "test_experiment_ids": list(training_result.committed_partition.test_experiment_ids),
        },
        "held_out_metrics": training_result.held_out_metrics.to_dict(),
        "selection_rationale": training_result.selection_rationale,
        "limitations": list(training_result.limitations),
        "model_filename": "model.joblib",
    }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return output_dir


def load_artifact_manifest(artifact_dir: Path) -> dict[str, Any]:
    """Load and parse `manifest.json` from an exported artifact directory."""
    manifest_path = Path(artifact_dir) / "manifest.json"
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def run_training_pipeline(
    dataset_result: DatasetBuildResult,
    *,
    config: TrainingConfig | None = None,
    artifact_dir: Path | None = None,
) -> TrainingRunResult:
    """Train only on committed Core train runs and evaluate its fixed partitions."""
    cfg = config or TrainingConfig()
    if dataset_result.quality_report.dataset_provenance != "core":
        raise ValueError(
            "run_training_pipeline accepts only a validated Core dataset; "
            "Qualification or unprovenanced data is not authorized."
        )
    X_all, y_all, groups_all = split_feature_target_groups(dataset_result.training_df)
    if X_all.empty:
        raise ValueError("Cannot train ML models on an empty training DataFrame")

    committed_part = partition_committed_core_splits(dataset_result.training_df)
    # Keep the existing result/report field as a backwards-compatible alias for
    # the committed train-vs-test boundary. It is never randomly generated.
    held_out_part = HeldOutPartition(
        dev_indices=committed_part.train_indices,
        held_out_indices=committed_part.test_indices,
        dev_experiment_ids=committed_part.train_experiment_ids,
        held_out_experiment_ids=committed_part.test_experiment_ids,
        strategy="committed_core_train_test",
        warnings=(),
    )

    X_train = X_all.iloc[committed_part.train_indices].reset_index(drop=True)
    y_train = y_all.iloc[committed_part.train_indices].reset_index(drop=True)
    g_train = groups_all.iloc[committed_part.train_indices].reset_index(drop=True)
    X_validation = X_all.iloc[committed_part.validation_indices].reset_index(drop=True)
    y_validation = y_all.iloc[committed_part.validation_indices].reset_index(drop=True)
    X_test = X_all.iloc[committed_part.test_indices].reset_index(drop=True)
    y_test = y_all.iloc[committed_part.test_indices].reset_index(drop=True)

    # Grouped CV has access to committed train experiments only.
    cv_plan = create_group_cv_splits(
        X_train,
        y_train,
        g_train,
        n_splits=cfg.n_cv_splits,
        random_state=cfg.random_seed,
    )

    # Candidate parameters are tuned with training-only CV, then selection and
    # thresholding are performed on the fixed validation experiments.
    candidate_results: dict[str, CandidateEvaluationResult] = {}
    for candidate_name in APPROVED_CANDIDATES:
        cv_result = _evaluate_candidate_cv(
            candidate_name,
            X_train,
            y_train,
            g_train,
            cv_plan,
            random_seed=cfg.random_seed,
        )
        candidate_results[candidate_name] = _evaluate_candidate_on_committed_validation(
            cv_result,
            X_train,
            y_train,
            g_train,
            X_validation,
            y_validation,
            random_seed=cfg.random_seed,
        )

    # Select on validation only; test data has not been accessed so far.
    selected_name, rationale = _select_candidate(
        candidate_results,
        override=cfg.selected_candidate_override,
    )
    selected_eval = candidate_results[selected_name]
    if selected_eval.threshold_selection is None:
        raise AssertionError("Selected candidate is missing validation threshold selection")
    locked_threshold = selected_eval.threshold_selection.selected_threshold

    # Final fit remains train-only. Validation was used exclusively for selection,
    # so it is not incorporated into fitting under the approved policy.
    final_pipeline, final_calib_meta = fit_candidate_pipeline(
        selected_name,
        X_train,
        y_train,
        g_train,
        params=selected_eval.best_params,
        random_state=cfg.random_seed,
    )

    # Single-pass final evaluation on untouched committed test runs.
    ho_probs, ho_latency_ms = measure_predict_proba(final_pipeline, X_test)
    held_out_metrics = compute_classification_metrics(
        y_test.to_numpy(dtype=np.int64),
        ho_probs,
        threshold=locked_threshold,
        inference_latency_ms_total=ho_latency_ms,
    )

    limitations: list[str] = list(dataset_result.quality_report.warnings)
    if cv_plan.fallback_reason:
        limitations.append(cv_plan.fallback_reason)
    if cfg.data_origin != "committed_core_experiment_runs":
        limitations.append(
            f"Training data origin was recorded as {cfg.data_origin!r}; only committed Core experiment runs are authorized."
        )
    if len(committed_part.test_experiment_ids) < 2:
        limitations.append(
            "Committed test evaluation contains only 1 experiment run; collect more independent runs for stronger generalization evidence."
        )

    short_ds = dataset_result.quality_report.dataset_version.split("-")[-1]
    model_version = f"{cfg.model_version_prefix}-{selected_name}-{short_ds}"

    result = TrainingRunResult(
        model_version=model_version,
        dataset_version=dataset_result.quality_report.dataset_version,
        feature_spec_version=FEATURE_SPEC_VERSION,
        label_spec_version=dataset_result.quality_report.label_spec_version,
        data_origin=cfg.data_origin,
        random_seed=cfg.random_seed,
        library_versions=_library_versions(),
        held_out_partition=held_out_part,
        committed_partition=committed_part,
        cv_plan=cv_plan,
        candidate_results=candidate_results,
        selected_candidate=selected_name,
        selection_rationale=rationale,
        classification_threshold=locked_threshold,
        controller_risk_bands=CONTROLLER_RISK_BANDS,
        held_out_metrics=held_out_metrics,
        fitted_pipeline=final_pipeline,
        fitted_calibration=final_calib_meta,
        limitations=tuple(dict.fromkeys(limitations)),
        artifact_dir=artifact_dir,
    )

    if artifact_dir is not None:
        export_artifact_bundle(result, artifact_dir)

    return result
