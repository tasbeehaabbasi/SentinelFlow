"""Backend predictor contracts with lazy loading of optional ML dependencies."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.predictor.contracts import (
    CANONICAL_API_FEATURES,
    CANONICAL_SNAKE_FEATURES,
    PredictionInput,
    PredictionResult,
    PredictionStatus,
    classify_risk_label,
)

if TYPE_CHECKING:
    from app.predictor.service import PredictorService


def __getattr__(name: str) -> Any:
    if name == "PredictorService":
        from app.predictor.service import PredictorService

        return PredictorService
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

__all__ = [
    "CANONICAL_API_FEATURES",
    "CANONICAL_SNAKE_FEATURES",
    "PredictionInput",
    "PredictionResult",
    "PredictionStatus",
    "PredictorService",
    "classify_risk_label",
]
