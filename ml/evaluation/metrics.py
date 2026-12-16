"""Classification, calibration, latency, and validation-threshold evaluation metrics."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any, Sequence

import numpy as np
from sklearn.metrics import (
    accuracy_score,
    brier_score_loss,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)

# Adaptive Controller risk bands are distinct from the binary classification threshold.
CONTROLLER_RISK_BANDS: tuple[float, float, float] = (0.30, 0.45, 0.70)


@dataclass(frozen=True)
class ClassificationMetrics:
    """Complete evaluation metrics treating degradation (label=1) as positive class."""

    accuracy: float
    precision: float
    recall: float
    f1: float
    tp: int
    fp: int
    tn: int
    fn: int
    false_negatives: int
    positive_count: int
    negative_count: int
    total_samples: int
    positive_rate: float
    brier_score: float
    inference_latency_ms_total: float
    inference_latency_ms_per_sample: float
    threshold_used: float
    calibration_bins: tuple[dict[str, float | int], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "accuracy": self.accuracy,
            "precision": self.precision,
            "recall": self.recall,
            "f1": self.f1,
            "confusion_matrix": {
                "tp": self.tp,
                "fp": self.fp,
                "tn": self.tn,
                "fn": self.fn,
            },
            "false_negatives": self.false_negatives,
            "class_distribution": {
                "positive": self.positive_count,
                "negative": self.negative_count,
                "total": self.total_samples,
                "positive_rate": self.positive_rate,
            },
            "brier_score": self.brier_score,
            "inference_latency_ms_total": self.inference_latency_ms_total,
            "inference_latency_ms_per_sample": self.inference_latency_ms_per_sample,
            "threshold_used": self.threshold_used,
            "calibration_bins": list(self.calibration_bins),
        }


@dataclass(frozen=True)
class ThresholdSelectionResult:
    """Result of validation-only binary classification threshold tuning."""

    selected_threshold: float
    selection_rule: str
    candidate_scores: tuple[dict[str, float], ...]
    controller_risk_bands: tuple[float, float, float]
    note: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "selected_threshold": self.selected_threshold,
            "selection_rule": self.selection_rule,
            "candidate_scores": list(self.candidate_scores),
            "controller_risk_bands": list(self.controller_risk_bands),
            "note": self.note,
        }


def measure_predict_proba(estimator: Any, X: Any) -> tuple[np.ndarray, float]:
    """Run `predict_proba` and return `(positive_class_probabilities, elapsed_ms)`."""
    started = time.perf_counter()
    probs_2d = np.asarray(estimator.predict_proba(X), dtype=np.float64)
    elapsed_ms = max(0.0, (time.perf_counter() - started) * 1000.0)

    classes = list(getattr(estimator, "classes_", [0, 1]))
    if probs_2d.ndim == 2 and 1 in classes:
        pos_idx = classes.index(1)
        pos_probs = probs_2d[:, pos_idx]
    elif probs_2d.ndim == 2 and probs_2d.shape[1] >= 2:
        pos_probs = probs_2d[:, 1]
    else:
        pos_probs = probs_2d.ravel()

    pos_probs = np.clip(pos_probs, 0.0, 1.0)
    return pos_probs, elapsed_ms


def _compute_calibration_bins(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    *,
    n_bins: int = 5,
) -> tuple[dict[str, float | int], ...]:
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    bins: list[dict[str, float | int]] = []
    for idx in range(n_bins):
        low = float(edges[idx])
        high = float(edges[idx + 1])
        if idx == n_bins - 1:
            mask = (y_prob >= low) & (y_prob <= high)
        else:
            mask = (y_prob >= low) & (y_prob < high)
        count = int(mask.sum())
        if count > 0:
            bins.append(
                {
                    "bin_lower": round(low, 4),
                    "bin_upper": round(high, 4),
                    "count": count,
                    "mean_predicted_prob": float(np.mean(y_prob[mask])),
                    "observed_positive_rate": float(np.mean(y_true[mask])),
                }
            )
    return tuple(bins)


def compute_classification_metrics(
    y_true: Sequence[int] | np.ndarray,
    y_prob: Sequence[float] | np.ndarray,
    *,
    threshold: float = 0.5,
    inference_latency_ms_total: float = 0.0,
) -> ClassificationMetrics:
    """Compute required evaluation metrics with degradation (`1`) as the positive class."""
    if not math.isfinite(threshold) or not (0.0 <= threshold <= 1.0):
        raise ValueError(f"threshold must be in [0.0, 1.0], got {threshold!r}")
    y_arr = np.asarray(y_true, dtype=np.int64)
    p_arr = np.asarray(y_prob, dtype=np.float64)
    if len(y_arr) != len(p_arr) or len(y_arr) == 0:
        raise ValueError("y_true and y_prob must be non-empty and equal length")

    y_pred = (p_arr >= threshold).astype(np.int64)
    cm = confusion_matrix(y_arr, y_pred, labels=[0, 1])
    tn, fp, fn, tp = (int(cm[0, 0]), int(cm[0, 1]), int(cm[1, 0]), int(cm[1, 1]))

    pos_count = int((y_arr == 1).sum())
    neg_count = int((y_arr == 0).sum())
    total = len(y_arr)

    brier = float(brier_score_loss(y_arr, np.clip(p_arr, 0.0, 1.0)))
    latency_total = max(0.0, float(inference_latency_ms_total))

    return ClassificationMetrics(
        accuracy=float(accuracy_score(y_arr, y_pred)),
        precision=float(precision_score(y_arr, y_pred, pos_label=1, zero_division=0.0)),
        recall=float(recall_score(y_arr, y_pred, pos_label=1, zero_division=0.0)),
        f1=float(f1_score(y_arr, y_pred, pos_label=1, zero_division=0.0)),
        tp=tp,
        fp=fp,
        tn=tn,
        fn=fn,
        false_negatives=fn,
        positive_count=pos_count,
        negative_count=neg_count,
        total_samples=total,
        positive_rate=pos_count / total,
        brier_score=brier,
        inference_latency_ms_total=latency_total,
        inference_latency_ms_per_sample=latency_total / total,
        threshold_used=float(threshold),
        calibration_bins=_compute_calibration_bins(y_arr, p_arr),
    )


def select_validation_threshold(
    y_true: Sequence[int] | np.ndarray,
    y_prob: Sequence[float] | np.ndarray,
    *,
    candidate_thresholds: Sequence[float] | None = None,
) -> ThresholdSelectionResult:
    """Select classification threshold on validation probabilities only.

    Prioritizes recall / false-negative review via F2 score while considering F1
    and precision as tie-breakers. Kept strictly separate from Adaptive Controller
    risk bands (0.30, 0.45, 0.70).
    """
    y_arr = np.asarray(y_true, dtype=np.int64)
    p_arr = np.asarray(y_prob, dtype=np.float64)
    if len(y_arr) != len(p_arr) or len(y_arr) == 0:
        raise ValueError("y_true and y_prob must be non-empty and equal length")

    grid = (
        tuple(float(round(t, 4)) for t in candidate_thresholds)
        if candidate_thresholds is not None
        else tuple(round(0.10 + 0.05 * i, 2) for i in range(17))
    )

    scored: list[dict[str, float]] = []
    best_key: tuple[float, float, float, float] | None = None
    best_threshold = 0.5

    for thr in grid:
        if not (0.0 <= thr <= 1.0):
            raise ValueError(f"Candidate threshold must be in [0.0, 1.0], got {thr!r}")
        m = compute_classification_metrics(y_arr, p_arr, threshold=thr)
        denom = 4.0 * m.precision + m.recall
        f2 = (5.0 * m.precision * m.recall / denom) if denom > 0.0 else 0.0
        scored.append(
            {
                "threshold": thr,
                "recall": m.recall,
                "precision": m.precision,
                "f1": m.f1,
                "f2": f2,
                "false_negatives": float(m.false_negatives),
            }
        )
        key = (round(f2, 6), round(m.recall, 6), round(m.f1, 6), -abs(thr - 0.5))
        if best_key is None or key > best_key:
            best_key = key
            best_threshold = thr

    return ThresholdSelectionResult(
        selected_threshold=best_threshold,
        selection_rule="maximize_f2_then_recall_then_f1_on_validation_oof",
        candidate_scores=tuple(scored),
        controller_risk_bands=CONTROLLER_RISK_BANDS,
        note=(
            "Classification threshold was tuned strictly on cross-validation out-of-fold "
            "probabilities and is separate from Adaptive Controller risk bands (0.30, 0.45, 0.70)."
        ),
    )


def aggregate_fold_metrics(
    fold_metrics: Sequence[ClassificationMetrics],
) -> dict[str, dict[str, float]]:
    """Compute mean and standard deviation across CV folds for key metrics."""
    if not fold_metrics:
        raise ValueError("fold_metrics must not be empty")

    fields = (
        "accuracy",
        "precision",
        "recall",
        "f1",
        "brier_score",
        "false_negatives",
        "inference_latency_ms_per_sample",
    )
    summary: dict[str, dict[str, float]] = {}
    for field in fields:
        vals = np.asarray([float(getattr(m, field)) for m in fold_metrics], dtype=np.float64)
        summary[field] = {
            "mean": float(np.mean(vals)),
            "std": float(np.std(vals, ddof=0)),
        }
    return summary
