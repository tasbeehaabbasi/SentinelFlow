"""Async raw-SQL persistence for prediction evidence."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional, Sequence
from uuid import UUID

from app.predictor.contracts import PredictionResult

DEFAULT_PREDICTIONS_LIMIT = 500
MAX_PREDICTIONS_LIMIT = 5000

_PREDICTION_COLUMNS = """
    id,
    experiment_id,
    service_id,
    created_at,
    observation_window_start,
    observation_window_end,
    model_version,
    status,
    risk_score,
    risk_label,
    input_features,
    reason
"""


def _validate_limit(limit: int) -> int:
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ValueError("limit must be an integer")
    if not 1 <= limit <= MAX_PREDICTIONS_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_PREDICTIONS_LIMIT}")
    return limit


def _validate_offset(offset: int) -> int:
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("offset must be a non-negative integer")
    return offset


def _decode_features(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        decoded = json.loads(value)
    elif value is None:
        decoded = {}
    else:
        decoded = value
    if not isinstance(decoded, dict):
        raise ValueError("input_features must be a JSON object")
    return decoded


def _row_to_prediction(row: Any) -> PredictionResult:
    score = row["risk_score"]
    if isinstance(score, Decimal):
        score = float(score)
    return PredictionResult(
        id=row["id"],
        experiment_id=row["experiment_id"],
        service_id=row["service_id"],
        created_at=row["created_at"],
        observation_window_start=row["observation_window_start"],
        observation_window_end=row["observation_window_end"],
        model_version=row["model_version"],
        status=row["status"],
        risk_score=score,
        risk_label=row["risk_label"],
        input_features=_decode_features(row["input_features"]),
        reason=row["reason"],
    )


def _prediction_args(prediction: PredictionResult) -> tuple[Any, ...]:
    """Encode one evidence row identically for single and cycle inserts."""
    return (
        prediction.id,
        prediction.experiment_id,
        prediction.service_id,
        prediction.created_at.astimezone(timezone.utc),
        prediction.observation_window_start.astimezone(timezone.utc),
        prediction.observation_window_end.astimezone(timezone.utc),
        prediction.model_version,
        prediction.status,
        prediction.risk_score,
        prediction.risk_label,
        json.dumps(prediction.input_features, allow_nan=False),
        prediction.reason,
    )


class PredictionRepository:
    """Write and retrieve prediction evidence using the canonical predictions table."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool

    async def insert_prediction(self, prediction: PredictionResult) -> bool:
        """Insert one prediction evidence row and return whether it was persisted."""
        sql = """
        INSERT INTO public.predictions (
            id, experiment_id, service_id, created_at,
            observation_window_start, observation_window_end, model_version,
            status, risk_score, risk_label, input_features, reason
        ) VALUES (
            $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::jsonb, $12
        )
        ON CONFLICT (
            experiment_id,
            service_id,
            observation_window_start,
            observation_window_end
        ) WHERE experiment_id IS NOT NULL DO NOTHING
        RETURNING id
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, *_prediction_args(prediction))
        return row is not None

    async def insert_predictions(
        self, predictions: Sequence[PredictionResult]
    ) -> set[UUID]:
        """Persist a sampling cycle in one statement; return only newly inserted IDs.

        The coordinator supplies at most one result per canonical service. A single
        statement is atomic, and the existing evidence deduplication index remains
        authoritative. No update, retry or callback is performed for a duplicate.
        """
        if not predictions:
            return set()
        args: list[Any] = []
        values: list[str] = []
        for prediction in predictions:
            offset = len(args)
            placeholders = [f"${offset + index}" for index in range(1, 13)]
            placeholders[10] += "::jsonb"
            values.append("(" + ", ".join(placeholders) + ")")
            args.extend(_prediction_args(prediction))
        sql = f"""
        INSERT INTO public.predictions ({_PREDICTION_COLUMNS})
        VALUES {", ".join(values)}
        ON CONFLICT (
            experiment_id,
            service_id,
            observation_window_start,
            observation_window_end
        ) WHERE experiment_id IS NOT NULL DO NOTHING
        RETURNING id
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *args)
        return {row["id"] for row in rows}


    async def list_latest(
        self,
        *,
        experiment_id: Optional[UUID] = None,
        limit: int = DEFAULT_PREDICTIONS_LIMIT,
        offset: int = 0,
    ) -> list[PredictionResult]:
        checked_limit = _validate_limit(limit)
        checked_offset = _validate_offset(offset)
        clauses: list[str] = []
        args: list[Any] = []
        if experiment_id is not None:
            clauses.append("experiment_id = $1")
            args.append(experiment_id)
        where_sql = f"WHERE {' AND '.join(clauses)} " if clauses else ""
        limit_param = len(args) + 1
        args.extend((checked_limit, checked_offset))
        sql = (
            f"SELECT DISTINCT ON (service_id) {_PREDICTION_COLUMNS} "
            f"FROM public.predictions {where_sql}"
            f"ORDER BY service_id, observation_window_end DESC, created_at DESC, id DESC "
            f"LIMIT ${limit_param} OFFSET ${limit_param + 1}"
        )
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *args)
        return [_row_to_prediction(row) for row in rows]

    async def list_by_experiment(
        self,
        experiment_id: UUID,
        *,
        from_: Optional[datetime] = None,
        to: Optional[datetime] = None,
        limit: int = DEFAULT_PREDICTIONS_LIMIT,
        offset: int = 0,
        service_id: Optional[UUID] = None,
    ) -> list[PredictionResult]:
        if not isinstance(experiment_id, UUID):
            raise ValueError("experiment_id must be a UUID")
        checked_limit = _validate_limit(limit)
        checked_offset = _validate_offset(offset)
        if from_ is not None and (from_.tzinfo is None or from_.utcoffset() is None):
            raise ValueError("from_ must be timezone-aware")
        if to is not None and (to.tzinfo is None or to.utcoffset() is None):
            raise ValueError("to must be timezone-aware")
        from_utc = from_.astimezone(timezone.utc) if from_ is not None else None
        to_utc = to.astimezone(timezone.utc) if to is not None else None
        if from_utc is not None and to_utc is not None and from_utc > to_utc:
            raise ValueError("from_ must be <= to")
        if service_id is not None and not isinstance(service_id, UUID):
            raise ValueError("service_id must be a UUID")

        clauses = ["experiment_id = $1"]
        args: list[Any] = [experiment_id]
        if service_id is not None:
            args.append(service_id)
            clauses.append(f"service_id = ${len(args)}")
        if from_utc is not None:
            args.append(from_utc)
            clauses.append(f"observation_window_end >= ${len(args)}")
        if to_utc is not None:
            args.append(to_utc)
            clauses.append(f"observation_window_end <= ${len(args)}")
        limit_param = len(args) + 1
        args.extend((checked_limit, checked_offset))
        sql = (
            f"SELECT {_PREDICTION_COLUMNS} FROM public.predictions "
            f"WHERE {' AND '.join(clauses)} "
            "ORDER BY observation_window_end ASC, service_id ASC, created_at ASC "
            f"LIMIT ${limit_param} OFFSET ${limit_param + 1}"
        )
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *args)
        return [_row_to_prediction(row) for row in rows]
