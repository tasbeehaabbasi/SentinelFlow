"""Offline ML evaluation metrics and report utilities."""

from __future__ import annotations

from ml.evaluation.metrics import (
    CONTROLLER_RISK_BANDS,
    ClassificationMetrics,
    ThresholdSelectionResult,
    aggregate_fold_metrics,
    compute_classification_metrics,
    measure_predict_proba,
    select_validation_threshold,
)
from ml.evaluation.report import (
    build_evaluation_report_dict,
    write_evaluation_report,
)

__all__ = [
    "CONTROLLER_RISK_BANDS",
    "ClassificationMetrics",
    "ThresholdSelectionResult",
    "aggregate_fold_metrics",
    "build_evaluation_report_dict",
    "compute_classification_metrics",
    "measure_predict_proba",
    "select_validation_threshold",
    "write_evaluation_report",
]
