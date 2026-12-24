"""Unit and integration tests for backend `app.predictor` contracts and service."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import joblib
import pytest

from app.monitoring.models import MetricSampleRecord, service_id_for_key
from app.predictor import (
    PredictionInput,
    PredictionResult,
    PredictorService,
)
from ml.training.dataset import CORE_SPLITS, build_dataset, load_committed_core_dataset
from ml.training.train import TrainingConfig, run_training_pipeline

EXP_ID = UUID("11111111-1111-4111-8111-111111111111")
SVC_ID = service_id_for_key("identity")
NOW = datetime(2026, 12, 16, 14, 0, 0, tzinfo=timezone.utc)


class _BrokenModel:
    def predict_proba(self, _X):
        raise RuntimeError("secret internal failure")


class _NanModel:
    classes_ = [0, 1]

    def predict_proba(self, _X):
        return [[float("nan"), float("nan")]]


class _FixedScoreModel:
    classes_ = [0, 1]

    def __init__(self, score: float) -> None:
        self._score = score

    def predict_proba(self, _X):
        return [[1.0 - self._score, self._score]]


def _committed_core_fixture_dataset():
    """Build a compact, deterministic slice of the validated Core dataset.

    This keeps the artifact fixture on authorized Core evidence while avoiding
    full-data retraining for predictor-service unit tests. The selected runs
    include the committed train, validation, and test partitions and enough
    train runs for run-aware SVC calibration.
    """
    core = load_committed_core_dataset()
    run_table = core.run_table.sort_values("run_order", kind="mergesort")
    counts = {"train": 6, "validation": 2, "test": 2}
    experiment_ids: list[str] = []
    for split, count in counts.items():
        experiment_ids.extend(
            run_table.loc[run_table["split"] == split, "experiment_id"].head(count).tolist()
        )

    return build_dataset(
        core.long_samples.loc[core.long_samples["experiment_id"].isin(experiment_ids)],
        dataset_tag="core-predictor-fixture",
        expected_campaign="core",
        allowed_splits=CORE_SPLITS,
        on_duplicate="raise",
    )


@pytest.fixture(scope="module")
def exported_bundle(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, str]:
    dataset = _committed_core_fixture_dataset()
    artifact_dir = tmp_path_factory.mktemp("predictor_bundle")
    train_res = run_training_pipeline(
        dataset,
        config=TrainingConfig(n_cv_splits=3, random_seed=42),
        artifact_dir=artifact_dir,
    )
    return artifact_dir, train_res.model_version


def _valid_input(**overrides) -> PredictionInput:
    base = {
        "service_id": SVC_ID,
        "experiment_id": EXP_ID,
        "observation_window_start": NOW - timedelta(seconds=10),
        "observation_window_end": NOW,
        "observed_at": NOW - timedelta(seconds=1),
        "is_stale": False,
        "cpu": 42.0,
        "latency_ms": 120.0,
        "rps": 20.0,
        "error_rate": 0.01,
        "queue_depth": 2,
    }
    base.update(overrides)
    return PredictionInput(**base)


def test_prediction_result_contract_and_api_serialization() -> None:
    res = PredictionResult(
        experiment_id=EXP_ID,
        service_id=SVC_ID,
        created_at=NOW,
        observation_window_start=NOW - timedelta(seconds=10),
        observation_window_end=NOW,
        model_version="sf-degradation-v1",
        status="available",
        risk_score=0.64,
        risk_label="elevated",
        input_features={"cpu": 42.0},
        reason=None,
    )
    payload = res.to_api_dict()
    assert set(payload.keys()) == {
        "id",
        "experimentId",
        "serviceId",
        "createdAt",
        "observationWindowStart",
        "observationWindowEnd",
        "modelVersion",
        "status",
        "riskScore",
        "riskLabel",
        "reason",
    }
    assert payload["riskScore"] == pytest.approx(0.64)
    assert payload["reason"] is None

    # Invariants: unavailable/failed cannot carry risk_score and must carry reason.
    with pytest.raises(ValueError):
        PredictionResult(
            service_id=SVC_ID,
            observation_window_start=NOW - timedelta(seconds=10),
            observation_window_end=NOW,
            status="unavailable",
            risk_score=0.2,
            reason="missing",
        )
    with pytest.raises(ValueError):
        PredictionResult(
            service_id=SVC_ID,
            observation_window_start=NOW - timedelta(seconds=10),
            observation_window_end=NOW,
            status="failed",
            risk_score=None,
            reason=None,
        )
    with pytest.raises(ValueError):
        PredictionResult(
            service_id=SVC_ID,
            observation_window_start=NOW - timedelta(seconds=10),
            observation_window_end=NOW,
            status="available",
            risk_score=None,
        )


def test_predictor_service_end_to_end_with_exported_artifact(
    exported_bundle: tuple[Path, str],
) -> None:
    artifact_dir, model_version = exported_bundle

    predictor = PredictorService(artifact_dir=artifact_dir, clock=lambda: NOW)
    assert predictor.is_ready is True
    assert predictor.model_version == model_version

    # Valid healthy input and degraded input built from monitoring records with differing observed_at.
    svc_rec = MetricSampleRecord(
        experiment_id=EXP_ID,
        service_id=SVC_ID,
        source="service",
        observed_at=NOW - timedelta(milliseconds=500),
        window_start=NOW - timedelta(seconds=10),
        window_end=NOW,
        cpu=88.0,
        is_stale=False,
        metadata={"cycle_at": NOW.isoformat()},
    )
    gw_rec = MetricSampleRecord(
        experiment_id=EXP_ID,
        service_id=SVC_ID,
        source="gateway",
        observed_at=NOW - timedelta(milliseconds=600),
        window_start=NOW - timedelta(seconds=10),
        window_end=NOW,
        latency_ms=1350.0,
        rps=32.0,
        error_rate=0.09,
        queue_depth=8,
        sample_count=320,
        is_stale=False,
        metadata={"cycle_at": NOW.isoformat()},
    )

    req = PredictionInput.from_monitoring_records(svc_rec, gw_rec)
    pred = predictor.predict(req)
    assert pred.status == "available"
    assert pred.risk_score is not None and 0.0 <= pred.risk_score <= 1.0
    assert pred.risk_label in {"low", "watch", "elevated", "critical"}
    assert pred.model_version == model_version
    assert pred.reason is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"cpu": None},
        {"latency_ms": None},
        {"rps": None},
        {"error_rate": None},
        {"queue_depth": None},
        {"is_stale": True},
        {"observed_at": NOW - timedelta(seconds=4)},
        {"cpu": 105.0},
        {"error_rate": 1.2},
        {"latency_ms": -1.0},
        {"queue_depth": -1},
        {"queue_depth": True},
    ],
)
def test_predictor_returns_unavailable_never_zero_filling_on_missing_stale_or_invalid_inputs(
    exported_bundle: tuple[Path, str], overrides: dict
) -> None:
    artifact_dir, _model_version = exported_bundle
    predictor = PredictorService(artifact_dir=artifact_dir, clock=lambda: NOW)

    out = predictor.predict(_valid_input(**overrides))
    assert out.status == "unavailable"
    assert out.risk_score is None
    assert out.risk_label is None
    assert out.reason is not None and len(out.reason) > 0


def test_predictor_handles_unconfigured_corrupt_and_inference_error_states(tmp_path: Path) -> None:
    # Unconfigured predictor -> unavailable
    unconfigured = PredictorService(clock=lambda: NOW)
    out_unconf = unconfigured.predict(_valid_input())
    assert out_unconf.status == "unavailable"
    assert out_unconf.risk_score is None

    # Missing directory -> failed
    missing = PredictorService(artifact_dir=tmp_path / "does_not_exist", clock=lambda: NOW)
    out_missing = missing.predict(_valid_input())
    assert out_missing.status == "failed"
    assert out_missing.risk_score is None

    # Manifest with wrong feature column ordering -> failed
    bad_dir = tmp_path / "bad_order"
    bad_dir.mkdir()
    (bad_dir / "manifest.json").write_text(
        json.dumps({"model_version": "bad-v1", "feature_columns": ["rps", "cpu"]}),
        encoding="utf-8",
    )
    bad_order = PredictorService(artifact_dir=bad_dir, clock=lambda: NOW)
    assert bad_order.is_ready is False
    assert bad_order.predict(_valid_input()).status == "failed"

    # Runtime exception inside model.predict_proba -> failed with sanitized reason
    err_dir = tmp_path / "broken_model"
    err_dir.mkdir()
    joblib.dump(_BrokenModel(), err_dir / "model.joblib")
    (err_dir / "manifest.json").write_text(
        json.dumps(
            {
                "model_version": "broken-v1",
                "feature_columns": ["cpu", "latency_ms", "rps", "error_rate", "queue_depth"],
                "model_filename": "model.joblib",
            }
        ),
        encoding="utf-8",
    )
    broken = PredictorService(artifact_dir=err_dir, clock=lambda: NOW)
    out_broken = broken.predict(_valid_input())
    assert out_broken.status == "failed"
    assert out_broken.risk_score is None
    assert out_broken.reason == "Inference error: RuntimeError"
    assert "secret" not in out_broken.reason

    # Non-finite (NaN) model output -> failed with risk_score=None
    nan_dir = tmp_path / "nan_model"
    nan_dir.mkdir()
    joblib.dump(_NanModel(), nan_dir / "model.joblib")
    (nan_dir / "manifest.json").write_text(
        json.dumps(
            {
                "model_version": "nan-v1",
                "feature_columns": ["cpu", "latency_ms", "rps", "error_rate", "queue_depth"],
                "model_filename": "model.joblib",
            }
        ),
        encoding="utf-8",
    )
    nan_svc = PredictorService(artifact_dir=nan_dir, clock=lambda: NOW)
    out_nan = nan_svc.predict(_valid_input())
    assert out_nan.status == "failed"
    assert out_nan.risk_score is None
    assert out_nan.reason == "Model produced non-finite risk score"


def test_predictor_observed_at_none_fallback_and_future_timestamp_rejection(
    exported_bundle: tuple[Path, str],
) -> None:
    artifact_dir, _model_version = exported_bundle
    predictor = PredictorService(artifact_dir=artifact_dir, clock=lambda: NOW)

    # 1. observed_at=None with fresh observation_window_end -> available
    fresh_no_obs = predictor.predict(
        _valid_input(
            observed_at=None,
            observation_window_start=NOW - timedelta(seconds=11),
            observation_window_end=NOW - timedelta(seconds=1),
        )
    )
    assert fresh_no_obs.status == "available"
    assert fresh_no_obs.risk_score is not None

    # 2. observed_at=None with stale observation_window_end (> 3s old) -> unavailable
    stale_no_obs = predictor.predict(
        _valid_input(
            observed_at=None,
            observation_window_start=NOW - timedelta(seconds=15),
            observation_window_end=NOW - timedelta(seconds=5),
        )
    )
    assert stale_no_obs.status == "unavailable"
    assert stale_no_obs.risk_score is None
    assert "stale" in (stale_no_obs.reason or "").lower()

    # 3. Future observed_at beyond 1.0s tolerance -> unavailable
    future_obs = predictor.predict(_valid_input(observed_at=NOW + timedelta(seconds=2)))
    assert future_obs.status == "unavailable"
    assert future_obs.risk_score is None
    assert "future" in (future_obs.reason or "").lower()

    # 4. observed_at=None with future observation_window_end beyond tolerance -> unavailable
    future_win = predictor.predict(
        _valid_input(
            observed_at=None,
            observation_window_start=NOW - timedelta(seconds=8),
            observation_window_end=NOW + timedelta(seconds=2),
        )
    )
    assert future_win.status == "unavailable"
    assert future_win.risk_score is None
    assert "future" in (future_win.reason or "").lower()


def _write_custom_model_bundle(tmp_path: Path, name: str, model: object) -> Path:
    bundle_dir = tmp_path / name
    bundle_dir.mkdir()
    joblib.dump(model, bundle_dir / "model.joblib")
    (bundle_dir / "manifest.json").write_text(
        json.dumps(
            {
                "model_version": f"{name}-v1",
                "feature_columns": ["cpu", "latency_ms", "rps", "error_rate", "queue_depth"],
                "model_filename": "model.joblib",
            }
        ),
        encoding="utf-8",
    )
    return bundle_dir


@pytest.mark.parametrize(
    "bad_score",
    [
        float("nan"),
        float("inf"),
        float("-inf"),
        -0.2,
        1.2,
    ],
)
def test_predictor_rejects_invalid_predict_proba_outputs(
    tmp_path: Path, bad_score: float
) -> None:
    bundle_dir = _write_custom_model_bundle(tmp_path, "invalid_prob", _FixedScoreModel(bad_score))
    predictor = PredictorService(artifact_dir=bundle_dir, clock=lambda: NOW)

    out = predictor.predict(_valid_input())
    assert out.status == "failed"
    assert out.risk_score is None
    assert out.risk_label is None
    assert out.reason is not None and len(out.reason.strip()) > 0
    for forbidden in ("Traceback", "secret", "predict_proba", "RuntimeError"):
        assert forbidden not in out.reason


@pytest.mark.parametrize("boundary_score", [0.0, 1.0])
def test_predictor_accepts_boundary_predict_proba_outputs(
    tmp_path: Path, boundary_score: float
) -> None:
    bundle_dir = _write_custom_model_bundle(
        tmp_path, "boundary_prob", _FixedScoreModel(boundary_score)
    )
    predictor = PredictorService(artifact_dir=bundle_dir, clock=lambda: NOW)

    out = predictor.predict(_valid_input())
    assert out.status == "available"
    assert out.risk_score == pytest.approx(boundary_score)
    assert out.reason is None
