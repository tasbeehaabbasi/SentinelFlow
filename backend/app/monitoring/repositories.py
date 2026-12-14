"""Raw-SQL asyncpg repositories for monitoring persistence (Member 2)."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, List, Optional, Sequence
from uuid import UUID

from app.monitoring.models import MetricSampleRecord

DEFAULT_LIST_LIMIT = 500
MAX_LIST_LIMIT = 5000

_INSERT_SAMPLE_SQL = """
INSERT INTO public.metric_samples (
    experiment_id,
    service_id,
    source,
    observed_at,
    window_start,
    window_end,
    cpu,
    latency_ms,
    rps,
    error_rate,
    queue_depth,
    sample_count,
    is_stale,
    metadata
) VALUES (
    $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14::jsonb
)
"""

_SELECT_COLUMNS = """
    experiment_id,
    service_id,
    source,
    observed_at,
    window_start,
    window_end,
    cpu,
    latency_ms,
    rps,
    error_rate,
    queue_depth,
    sample_count,
    is_stale,
    metadata
"""


def _validate_limit(limit: int) -> int:
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ValueError("limit must be an integer")
    if limit < 1 or limit > MAX_LIST_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_LIST_LIMIT}")
    return limit


def _ensure_utc(value: Optional[datetime], name: str) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _validate_range(
    from_: Optional[datetime],
    to: Optional[datetime],
) -> tuple[Optional[datetime], Optional[datetime]]:
    checked_from = _ensure_utc(from_, "from_")
    checked_to = _ensure_utc(to, "to")
    if checked_from is not None and checked_to is not None and checked_from > checked_to:
        raise ValueError("from_ must be <= to")
    return checked_from, checked_to


def _to_float_or_none(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return float(value)
    return float(value)


def _decode_metadata(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, str):
        parsed = json.loads(value)
        if not isinstance(parsed, dict):
            raise ValueError("metadata JSON must decode to a dict")
        return parsed
    return dict(value)


def _row_to_record(row: Any) -> MetricSampleRecord:
    return MetricSampleRecord(
        experiment_id=row["experiment_id"],
        service_id=row["service_id"],
        source=row["source"],
        observed_at=row["observed_at"],
        window_start=row["window_start"],
        window_end=row["window_end"],
        cpu=_to_float_or_none(row["cpu"]),
        latency_ms=_to_float_or_none(row["latency_ms"]),
        rps=_to_float_or_none(row["rps"]),
        error_rate=_to_float_or_none(row["error_rate"]),
        queue_depth=row["queue_depth"],
        sample_count=row["sample_count"],
        is_stale=bool(row["is_stale"]),
        metadata=_decode_metadata(row["metadata"]),
    )


def _record_to_params(record: MetricSampleRecord) -> tuple[Any, ...]:
    return (
        record.experiment_id,
        record.service_id,
        record.source,
        record.observed_at,
        record.window_start,
        record.window_end,
        record.cpu,
        record.latency_ms,
        record.rps,
        record.error_rate,
        record.queue_depth,
        record.sample_count,
        record.is_stale,
        json.dumps(record.metadata),
    )


class MetricSampleRepository:
    """Async repository for writing and querying `public.metric_samples`."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool

    async def insert_batch(self, records: Sequence[MetricSampleRecord]) -> int:
        """Persist a batch of MetricSampleRecord rows, preserving NULLs."""
        if not records:
            return 0
        params = [_record_to_params(rec) for rec in records]
        async with self._pool.acquire() as conn:
            await conn.executemany(_INSERT_SAMPLE_SQL, params)
        return len(params)

    async def _list_by_column(
        self,
        column: str,
        subject_id: UUID,
        *,
        from_: Optional[datetime] = None,
        to: Optional[datetime] = None,
        limit: int = DEFAULT_LIST_LIMIT,
    ) -> List[MetricSampleRecord]:
        checked_limit = _validate_limit(limit)
        checked_from, checked_to = _validate_range(from_, to)

        clauses = [f"{column} = $1"]
        args: List[Any] = [subject_id]
        idx = 2
        if checked_from is not None:
            clauses.append(f"observed_at >= ${idx}")
            args.append(checked_from)
            idx += 1
        if checked_to is not None:
            clauses.append(f"observed_at <= ${idx}")
            args.append(checked_to)
            idx += 1

        args.append(checked_limit)
        sql = (
            f"SELECT {_SELECT_COLUMNS} FROM public.metric_samples "
            f"WHERE {' AND '.join(clauses)} "
            f"ORDER BY observed_at ASC, id ASC "
            f"LIMIT ${idx}"
        )
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *args)
        return [_row_to_record(row) for row in rows]

    async def list_by_experiment(
        self,
        experiment_id: UUID,
        from_: Optional[datetime] = None,
        to: Optional[datetime] = None,
        limit: int = DEFAULT_LIST_LIMIT,
    ) -> List[MetricSampleRecord]:
        return await self._list_by_column(
            "experiment_id",
            experiment_id,
            from_=from_,
            to=to,
            limit=limit,
        )

    async def list_by_service(
        self,
        service_id: UUID,
        from_: Optional[datetime] = None,
        to: Optional[datetime] = None,
        limit: int = DEFAULT_LIST_LIMIT,
    ) -> List[MetricSampleRecord]:
        return await self._list_by_column(
            "service_id",
            service_id,
            from_=from_,
            to=to,
            limit=limit,
        )
