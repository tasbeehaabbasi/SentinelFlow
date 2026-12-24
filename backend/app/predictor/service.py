"""Offline-artifact ML predictor service for near-term degradation risk."""

from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

import joblib
import numpy as np
import pandas as pd

from app.predictor.contracts import (
    CANONICAL_SNAKE_FEATURES,
    PredictionInput,
    PredictionResult,
    classify_risk_label,
    utc_now,
)

DEFAULT_MAX_STALENESS_SECONDS: float = 3.0
DEFAULT_FUTURE_TOLERANCE_SECONDS: float = 1.0


def _validate_features(request: PredictionInput) -> Optional[str]:
    """Validate required 5 features without ever zero-filling missing values."""
    if request.cpu is None:
        return "Missing required feature: cpu"
    if isinstance(request.cpu, bool) or not isinstance(request.cpu, (int, float)):
        return "Invalid cpu type"
    if not math.isfinite(float(request.cpu)) or not (0.0 <= float(request.cpu) <= 100.0):
        return f"Out-of-range cpu: {request.cpu!r}"

    if request.latency_ms is None:
        return "Missing required feature: latencyMs"
    if isinstance(request.latency_ms, bool) or not isinstance(request.latency_ms, (int, float)):
        return "Invalid latencyMs type"
    if not math.isfinite(float(request.latency_ms)) or float(request.latency_ms) < 0.0:
        return f"Out-of-range latencyMs: {request.latency_ms!r}"

    if request.rps is None:
        return "Missing required feature: rps"
    if isinstance(request.rps, bool) or not isinstance(request.rps, (int, float)):
        return "Invalid rps type"
    if not math.isfinite(float(request.rps)) or float(request.rps) < 0.0:
        return f"Out-of-range rps: {request.rps!r}"

    if request.error_rate is None:
        return "Missing required feature: errorRate"
    if isinstance(request.error_rate, bool) or not isinstance(request.error_rate, (int, float)):
        return "Invalid errorRate type"
    if not math.isfinite(float(request.error_rate)) or not (0.0 <= float(request.error_rate) <= 1.0):
        return f"Out-of-range errorRate: {request.error_rate!r}"

    if request.queue_depth is None:
        return "Missing required feature: queueDepth"
    if isinstance(request.queue_depth, bool) or not isinstance(request.queue_depth, int):
        return "Invalid queueDepth type: must be a non-negative integer"
    if request.queue_depth < 0:
        return f"Out-of-range queueDepth: {request.queue_depth!r}"

    return None


class PredictorService:
    """Loads a versioned offline-trained pipeline and produces calibrated risk estimates.

    Strictly read-only: never modifies gateway policy, never forwards requests,
    and never fabricates risk scores when inputs or artifacts are invalid/stale.
    """

    def __init__(
        self,
        *,
        artifact_dir: Optional[Path | str] = None,
        max_staleness_seconds: float = DEFAULT_MAX_STALENESS_SECONDS,
        future_tolerance_seconds: float = DEFAULT_FUTURE_TOLERANCE_SECONDS,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        if not math.isfinite(max_staleness_seconds) or max_staleness_seconds <= 0.0:
            raise ValueError("max_staleness_seconds must be finite and > 0")
        if not math.isfinite(future_tolerance_seconds) or future_tolerance_seconds < 0.0:
            raise ValueError("future_tolerance_seconds must be finite and >= 0")
        self._max_staleness_seconds = float(max_staleness_seconds)
        self._future_tolerance_seconds = float(future_tolerance_seconds)
        self._clock = clock

        self._model: Optional[Any] = None
        self._model_version: Optional[str] = None
        self._feature_columns: tuple[str, ...] = CANONICAL_SNAKE_FEATURES
        self._load_state: str = "unconfigured"  # "unconfigured" | "loaded" | "failed"
        self._load_error: Optional[str] = None

        if artifact_dir is not None:
            self.load_artifact(artifact_dir)

    @property
    def is_ready(self) -> bool:
        return self._load_state == "loaded" and self._model is not None

    @property
    def model_version(self) -> Optional[str]:
        return self._model_version

    def load_artifact(self, artifact_dir: Path | str) -> None:
        """Load a versioned model artifact bundle (`manifest.json` + `model.joblib`)."""
        base = Path(artifact_dir)
        self._model = None
        self._model_version = None
        self._load_error = None

        manifest_path = base / "manifest.json"
        if not manifest_path.exists():
            self._load_state = "failed"
            self._load_error = "Model manifest not found"
            return

        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(manifest, dict):
                raise ValueError("manifest must be a JSON object")
            version = manifest.get("model_version")
            if not isinstance(version, str) or not version.strip():
                raise ValueError("manifest missing model_version")
            feature_cols = tuple(manifest.get("feature_columns") or ())
            if feature_cols != CANONICAL_SNAKE_FEATURES:
                raise ValueError(
                    f"manifest feature_columns {feature_cols!r} do not match canonical {CANONICAL_SNAKE_FEATURES!r}"
                )
            model_filename = manifest.get("model_filename", "model.joblib")
            model_path = base / str(model_filename)
            if not model_path.exists():
                raise FileNotFoundError(f"Missing model file: {model_filename}")
            loaded_model = joblib.load(model_path)
            if not hasattr(loaded_model, "predict_proba"):
                raise TypeError("Loaded model artifact does not support predict_proba")
        except Exception as exc:
            self._load_state = "failed"
            self._load_error = f"Artifact load failed: {type(exc).__name__}"
            return

        self._model = loaded_model
        self._model_version = version.strip()
        self._feature_columns = feature_cols
        self._load_state = "loaded"
        self._load_error = None

    def _unavailable(
        self,
        request: PredictionInput,
        now: datetime,
        reason: str,
    ) -> PredictionResult:
        return PredictionResult(
            experiment_id=request.experiment_id,
            service_id=request.service_id,
            created_at=now,
            observation_window_start=request.observation_window_start,
            observation_window_end=request.observation_window_end,
            model_version=self._model_version,
            status="unavailable",
            risk_score=None,
            risk_label=None,
            input_features=request.to_input_features_dict(),
            reason=reason,
        )

    def _failed(
        self,
        request: PredictionInput,
        now: datetime,
        reason: str,
    ) -> PredictionResult:
        return PredictionResult(
            experiment_id=request.experiment_id,
            service_id=request.service_id,
            created_at=now,
            observation_window_start=request.observation_window_start,
            observation_window_end=request.observation_window_end,
            model_version=self._model_version,
            status="failed",
            risk_score=None,
            risk_label=None,
            input_features=request.to_input_features_dict(),
            reason=reason,
        )

    def predict(self, request: PredictionInput) -> PredictionResult:
        """Estimate near-term degradation risk for one service observation."""
        now = self._clock()

        if self._load_state == "unconfigured":
            return self._unavailable(request, now, "No registered model artifact configured")
        if self._load_state == "failed" or self._model is None:
            return self._failed(
                request,
                now,
                self._load_error or "Model artifact unavailable due to load failure",
            )

        if request.is_stale:
            return self._unavailable(request, now, "Input metrics are marked stale")
        reference_time = (
            request.observed_at
            if request.observed_at is not None
            else request.observation_window_end
        )
        age_seconds = (now - reference_time).total_seconds()
        if age_seconds < -self._future_tolerance_seconds:
            return self._unavailable(
                request,
                now,
                f"Input observation timestamp is in the future by {-age_seconds:.2f}s "
                f"(tolerance {self._future_tolerance_seconds:.2f}s)",
            )
        if age_seconds > self._max_staleness_seconds:
            return self._unavailable(
                request,
                now,
                f"Input metrics are stale ({age_seconds:.2f}s > {self._max_staleness_seconds:.2f}s)",
            )

        invalid_reason = _validate_features(request)
        if invalid_reason is not None:
            return self._unavailable(request, now, invalid_reason)

        row_values = {
            "cpu": [float(request.cpu)],  # type: ignore[arg-type]
            "latency_ms": [float(request.latency_ms)],  # type: ignore[arg-type]
            "rps": [float(request.rps)],  # type: ignore[arg-type]
            "error_rate": [float(request.error_rate)],  # type: ignore[arg-type]
            "queue_depth": [float(request.queue_depth)],  # type: ignore[arg-type]
        }
        X_infer = pd.DataFrame(row_values, columns=list(self._feature_columns))

        try:
            probs = np.asarray(self._model.predict_proba(X_infer), dtype=np.float64)
            classes = list(getattr(self._model, "classes_", [0, 1]))
            if probs.ndim == 2 and 1 in classes:
                raw_score = float(probs[0, classes.index(1)])
            elif probs.ndim == 2 and probs.shape[1] >= 2:
                raw_score = float(probs[0, 1])
            else:
                raw_score = float(probs.ravel()[0])
            if not math.isfinite(raw_score):
                return self._failed(request, now, "Model produced non-finite risk score")
            if raw_score < 0.0 or raw_score > 1.0:
                return self._failed(request, now, "Model produced out-of-range risk score")
            risk_score = raw_score
        except Exception as exc:
            return self._failed(request, now, f"Inference error: {type(exc).__name__}")

        return PredictionResult(
            experiment_id=request.experiment_id,
            service_id=request.service_id,
            created_at=now,
            observation_window_start=request.observation_window_start,
            observation_window_end=request.observation_window_end,
            model_version=self._model_version,
            status="available",
            risk_score=risk_score,
            risk_label=classify_risk_label(risk_score),
            input_features=request.to_input_features_dict(),
            reason=None,
        )
