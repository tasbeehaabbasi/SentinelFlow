from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import pytest

from app.predictor.contracts import PredictionResult
from app.predictor.repositories import PredictionRepository


def _utc(offset_seconds: int = 0) -> datetime:
    return datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc) + timedelta(
        seconds=offset_seconds
    )


def _prediction(status: str = "available") -> PredictionResult:
    available = status == "available"
    return PredictionResult(
        experiment_id=uuid4(),
        service_id=uuid4(),
        created_at=_utc(11),
        observation_window_start=_utc(0),
        observation_window_end=_utc(10),
        model_version="pinned-model",
        status=status,
        risk_score=0.61 if available else None,
        risk_label="elevated" if available else None,
        input_features={"cpu": 60.0, "queueDepth": 2},
        reason=None if available else "Metrics are unavailable.",
    )


class _Connection:
    def __init__(self) -> None:
        self.fetchrow_result: Any = None
        self.fetch_result: list[Any] = []
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    async def fetchrow(self, sql: str, *args: Any) -> Any:
        self.calls.append((sql, args))
        return self.fetchrow_result

    async def fetch(self, sql: str, *args: Any) -> list[Any]:
        self.calls.append((sql, args))
        return self.fetch_result


class _Acquire:
    def __init__(self, connection: _Connection) -> None:
        self._connection = connection

    async def __aenter__(self) -> _Connection:
        return self._connection

    async def __aexit__(self, *exc_info: Any) -> None:
        return None


class _Pool:
    def __init__(self, connection: _Connection) -> None:
        self.connection = connection
        self.acquisitions = 0

    def acquire(self) -> _Acquire:
        self.acquisitions += 1
        return _Acquire(self.connection)


def test_insert_persists_feature_snapshot_as_json_without_exposing_api_fields():
    connection = _Connection()
    connection.fetchrow_result = {"id": uuid4()}
    repo = PredictionRepository(_Pool(connection))
    prediction = _prediction()

    inserted = asyncio.run(repo.insert_prediction(prediction))

    assert inserted
    sql, args = connection.calls[0]
    assert "INSERT INTO public.predictions" in sql
    assert "input_features" in sql
    assert args[1] == prediction.experiment_id
    assert args[2] == prediction.service_id
    assert json.loads(args[10]) == prediction.input_features


def test_latest_and_history_queries_are_scoped_and_bound_parameters():
    connection = _Connection()
    repo = PredictionRepository(_Pool(connection))
    experiment_id = uuid4()
    service_id = uuid4()
    start = _utc()
    end = _utc(60)

    async def scenario() -> None:
        await repo.list_latest(experiment_id=experiment_id, limit=7, offset=2)
        await repo.list_by_experiment(
            experiment_id,
            from_=start,
            to=end,
            service_id=service_id,
            limit=9,
            offset=3,
        )

    asyncio.run(scenario())

    latest_sql, latest_args = connection.calls[0]
    assert "DISTINCT ON (service_id)" in latest_sql
    assert latest_args == (experiment_id, 7, 2)
    history_sql, history_args = connection.calls[1]
    assert "experiment_id = $1" in history_sql
    assert "service_id = $2" in history_sql
    assert "ORDER BY observation_window_end ASC, service_id ASC, created_at ASC, id ASC" in history_sql
    assert history_args == (experiment_id, service_id, start, end, 9, 3)


def test_database_row_round_trips_unavailable_without_score_and_api_omits_features():
    prediction = _prediction("unavailable")
    row = {
        "id": prediction.id,
        "experiment_id": prediction.experiment_id,
        "service_id": prediction.service_id,
        "created_at": prediction.created_at,
        "observation_window_start": prediction.observation_window_start,
        "observation_window_end": prediction.observation_window_end,
        "model_version": prediction.model_version,
        "status": prediction.status,
        "risk_score": None,
        "risk_label": None,
        "input_features": json.dumps(prediction.input_features),
        "reason": prediction.reason,
    }
    connection = _Connection()
    connection.fetch_result = [row]
    repo = PredictionRepository(_Pool(connection))

    result = asyncio.run(repo.list_by_experiment(prediction.experiment_id))

    assert len(result) == 1
    assert result[0].status == "unavailable"
    assert result[0].risk_score is None
    assert result[0].input_features == prediction.input_features
    assert "inputFeatures" not in result[0].to_api_dict()


@pytest.mark.parametrize(
    ("limit", "offset"),
    [(0, 0), (5001, 0), (1, -1), (True, 0)],
)
def test_invalid_pagination_is_rejected_before_database_access(limit: Any, offset: int):
    connection = _Connection()
    repo = PredictionRepository(_Pool(connection))

    with pytest.raises(ValueError):
        asyncio.run(repo.list_latest(limit=limit, offset=offset))

    assert connection.calls == []


def test_non_object_feature_json_is_rejected():
    connection = _Connection()
    repo = PredictionRepository(_Pool(connection))
    prediction = _prediction("unavailable")
    row = {
        "id": prediction.id,
        "experiment_id": prediction.experiment_id,
        "service_id": prediction.service_id,
        "created_at": prediction.created_at,
        "observation_window_start": prediction.observation_window_start,
        "observation_window_end": prediction.observation_window_end,
        "model_version": prediction.model_version,
        "status": "unavailable",
        "risk_score": None,
        "risk_label": None,
        "input_features": "[]",
        "reason": "Metrics are unavailable.",
    }
    connection.fetch_result = [row]

    with pytest.raises(ValueError, match="JSON object"):
        asyncio.run(repo.list_by_experiment(prediction.experiment_id))



def test_batch_insert_uses_one_statement_and_returns_only_inserted_ids():
    connection = _Connection()
    pool = _Pool(connection)
    repo = PredictionRepository(pool)
    predictions = [_prediction(status) for status in (
        "available", "unavailable", "available", "failed", "available"
    )]
    connection.fetch_result = [
        {"id": predictions[index].id} for index in (4, 0, 2)
    ]

    inserted = asyncio.run(repo.insert_predictions(predictions))

    assert inserted == {predictions[index].id for index in (0, 2, 4)}
    assert pool.acquisitions == 1
    assert len(connection.calls) == 1
    sql, args = connection.calls[0]
    assert "INSERT INTO public.predictions" in sql
    assert "WHERE experiment_id IS NOT NULL DO NOTHING" in sql
    assert "RETURNING id" in sql
    assert len(args) == 60
    for index, prediction in enumerate(predictions):
        offset = index * 12
        assert f"${offset + 11}::jsonb" in sql
        assert args[offset:offset + 10] == (
            prediction.id, prediction.experiment_id, prediction.service_id,
            prediction.created_at, prediction.observation_window_start,
            prediction.observation_window_end, prediction.model_version,
            prediction.status, prediction.risk_score, prediction.risk_label,
        )
        assert json.loads(args[offset + 10]) == prediction.input_features
        assert args[offset + 11] == prediction.reason


def test_empty_batch_never_acquires_database_connection():
    connection = _Connection()
    pool = _Pool(connection)
    repo = PredictionRepository(pool)
    assert asyncio.run(repo.insert_predictions([])) == set()
    assert pool.acquisitions == 0
    assert connection.calls == []


def test_batch_insert_propagates_database_failure_without_second_write():
    class FailingConnection(_Connection):
        async def fetch(self, sql: str, *args: Any) -> list[Any]:
            self.calls.append((sql, args))
            raise RuntimeError("database unavailable")

    connection = FailingConnection()
    pool = _Pool(connection)
    repo = PredictionRepository(pool)
    try:
        asyncio.run(repo.insert_predictions([_prediction(), _prediction()]))
    except RuntimeError as exc:
        assert str(exc) == "database unavailable"
    else:
        raise AssertionError("Database failure must propagate to the coordinator.")
    assert pool.acquisitions == 1
    assert len(connection.calls) == 1
