"""Backend ML predictor contracts and offline-artifact inference service."""

from __future__ import annotations

from app.predictor.contracts import (
    CANONICAL_API_FEATURES,
    CANONICAL_SNAKE_FEATURES,
    PredictionInput,
    PredictionResult,
    PredictionStatus,
    classify_risk_label,
)
from app.predictor.service import PredictorService

__all__ = [
    "CANONICAL_API_FEATURES",
    "CANONICAL_SNAKE_FEATURES",
    "PredictionInput",
    "PredictionResult",
    "PredictionStatus",
    "PredictorService",
    "classify_risk_label",
]
