"""Raw-SQL asyncpg repositories for monitoring persistence (Member 2)."""
from __future__ import annotations

import json
from contextlib import nullcontext
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence
from uuid import UUID, uuid4

from app.monitoring.models import (
    ACTIVE_EXPERIMENT_STATUSES,
    CANONICAL_SERVICE_KEYS,
    TERMINAL_EXPERIMENT_STATUSES,
    VALID_EXPERIMENT_STATUSES,
    VALID_EXPERIMENT_TRANSITIONS,
    VALID_POLICY_MODES,
    VALID_SCENARIO_KEYS,
    ExperimentCreateInput,
    ExperimentRecord,
    MetricSampleRecord,
    PersistedService,
    service_id_for_key,
)

DEFAULT_LIST_LIMIT = 500
MAX_LIST_LIMIT = 5000
DEFAULT_EXPERIMENTS_LIMIT = 50
MAX_EXPERIMENTS_LIMIT = 500
VALID_METRIC_SOURCES = frozenset({"gateway", "service"})
VALID_TELEMETRY_SCOPES = frozenset({"continuous", "experiment"})


class ExperimentNotFoundError(Exception):
    """Raised when an experiment UUID does not exist."""


class ActiveExperimentConflictError(Exception):
    """Raised when another experiment is already active."""


class InvalidExperimentTransitionError(Exception):
    """Raised on an illegal experiment status transition."""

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


def _validate_limit(limit: int, *, max_limit: int = MAX_LIST_LIMIT) -> int:
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ValueError("limit must be an integer")
    if limit < 1 or limit > max_limit:
        raise ValueError(f"limit must be between 1 and {max_limit}")
    return limit


def _validate_offset(offset: int) -> int:
    if isinstance(offset, bool) or not isinstance(offset, int):
        raise ValueError("offset must be an integer")
    if offset < 0:
        raise ValueError("offset must be >= 0")
    return offset


def _validate_uuid(value: Any, name: str) -> UUID:
    if not isinstance(value, UUID):
        raise ValueError(f"{name} must be a UUID")
    return value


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


def _decode_json_dict(value: Any, *, allow_none: bool = False) -> Optional[dict[str, Any]]:
    if value is None:
        return None if allow_none else {}
    if isinstance(value, str):
        parsed = json.loads(value)
        if not isinstance(parsed, dict):
            raise ValueError("JSON column must decode to a dict")
        return parsed
    return dict(value)


def _decode_metadata(value: Any) -> dict[str, Any]:
    decoded = _decode_json_dict(value, allow_none=False)
    assert decoded is not None
    return decoded


def _row_to_service(row: Any) -> PersistedService:
    key = row["key"]
    svc_id = row["id"]
    if key in CANONICAL_SERVICE_KEYS and svc_id != service_id_for_key(key):
        raise ValueError(f"Service UUID mismatch for canonical key {key!r}")
    return PersistedService(
        id=svc_id,
        key=key,
        name=row["name"],
        base_url=row["base_url"],
        health_endpoint=row["health_endpoint"],
        metrics_endpoint=row["metrics_endpoint"],
        priority=row["priority"],
        configured_rps_limit=_to_float_or_none(row["configured_rps_limit"]),  # type: ignore[arg-type]
        enabled=bool(row["enabled"]),
        profile_description=row["profile_description"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _row_to_experiment(row: Any) -> ExperimentRecord:
    return ExperimentRecord(
        id=row["id"],
        name=row["name"],
        scenario_key=row["scenario_key"],
        policy_mode=row["policy_mode"],
        status=row["status"],
        configuration=_decode_metadata(row["configuration"]),
        traffic_config=_decode_metadata(row["traffic_config"]),
        runner_id=row["runner_id"],
        started_at=row["started_at"],
        ended_at=row["ended_at"],
        created_at=row["created_at"],
        summary=_decode_json_dict(row["summary"], allow_none=True),
        failure_reason=row["failure_reason"],
    )


def _conn_transaction(conn: Any) -> Any:
    tx = getattr(conn, "transaction", None)
    return tx() if callable(tx) else nullcontext()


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
        service_id: Optional[UUID] = None,
        source: Optional[str] = None,
        scope: Optional[str] = None,
    ) -> List[MetricSampleRecord]:
        checked_limit = _validate_limit(limit)
        checked_from, checked_to = _validate_range(from_, to)
        if source is not None and source not in VALID_METRIC_SOURCES:
            raise ValueError(f"source must be one of {sorted(VALID_METRIC_SOURCES)}")
        if scope is not None and scope not in VALID_TELEMETRY_SCOPES:
            raise ValueError(f"scope must be one of {sorted(VALID_TELEMETRY_SCOPES)}")
        if service_id is not None:
            _validate_uuid(service_id, "service_id")

        clauses = [f"{column} = $1"]
        args: List[Any] = [subject_id]
        idx = 2
        if scope == "continuous":
            clauses.append("experiment_id IS NULL")
        elif scope == "experiment":
            clauses.append("experiment_id IS NOT NULL")
        if service_id is not None:
            clauses.append(f"service_id = ${idx}")
            args.append(service_id)
            idx += 1
        if source is not None:
            clauses.append(f"source = ${idx}")
            args.append(source)
            idx += 1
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
            f"ORDER BY observed_at DESC, id DESC "
            f"LIMIT ${idx}"
        )
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *args)
        records = [_row_to_record(row) for row in rows]
        records.reverse()
        return records

    async def list_by_experiment(
        self,
        experiment_id: UUID,
        from_: Optional[datetime] = None,
        to: Optional[datetime] = None,
        limit: int = DEFAULT_LIST_LIMIT,
        *,
        service_id: Optional[UUID] = None,
        source: Optional[str] = None,
    ) -> List[MetricSampleRecord]:
        return await self._list_by_column(
            "experiment_id",
            experiment_id,
            from_=from_,
            to=to,
            limit=limit,
            service_id=service_id,
            source=source,
        )

    async def list_by_service(
        self,
        service_id: UUID,
        from_: Optional[datetime] = None,
        to: Optional[datetime] = None,
        limit: int = DEFAULT_LIST_LIMIT,
        *,
        source: Optional[str] = None,
        scope: Optional[str] = None,
    ) -> List[MetricSampleRecord]:
        return await self._list_by_column(
            "service_id",
            service_id,
            from_=from_,
            to=to,
            limit=limit,
            source=source,
            scope=scope,
        )

    async def list_latest(
        self,
        *,
        experiment_id: Optional[UUID] = None,
        source: Optional[str] = None,
        scope: Optional[str] = None,
        limit: int = DEFAULT_LIST_LIMIT,
    ) -> List[MetricSampleRecord]:
        checked_limit = _validate_limit(limit)
        if experiment_id is not None:
            _validate_uuid(experiment_id, "experiment_id")
        if source is not None and source not in VALID_METRIC_SOURCES:
            raise ValueError(f"source must be one of {sorted(VALID_METRIC_SOURCES)}")
        if scope is not None and scope not in VALID_TELEMETRY_SCOPES:
            raise ValueError(f"scope must be one of {sorted(VALID_TELEMETRY_SCOPES)}")

        clauses: List[str] = []
        args: List[Any] = []
        idx = 1
        if experiment_id is not None:
            clauses.append(f"experiment_id = ${idx}")
            args.append(experiment_id)
            idx += 1
        elif scope == "continuous":
            clauses.append("experiment_id IS NULL")
        elif scope == "experiment":
            clauses.append("experiment_id IS NOT NULL")
        if source is not None:
            clauses.append(f"source = ${idx}")
            args.append(source)
            idx += 1

        where_sql = f"WHERE {' AND '.join(clauses)} " if clauses else ""
        args.append(checked_limit)
        sql = (
            f"SELECT DISTINCT ON (service_id, source) {_SELECT_COLUMNS} "
            f"FROM public.metric_samples "
            f"{where_sql}"
            f"ORDER BY service_id ASC NULLS LAST, source ASC, observed_at DESC, id DESC "
            f"LIMIT ${idx}"
        )
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *args)
        return [_row_to_record(row) for row in rows]

    async def summarize_by_experiment(self, experiment_id: UUID) -> Dict[str, Any]:
        _validate_uuid(experiment_id, "experiment_id")
        sql = (
            "SELECT "
            "COUNT(*)::int AS total_samples, "
            "COUNT(*) FILTER (WHERE is_stale)::int AS stale_samples, "
            "MIN(observed_at) AS first_observed_at, "
            "MAX(observed_at) AS last_observed_at "
            "FROM public.metric_samples "
            "WHERE experiment_id = $1"
        )
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, experiment_id)
        if row is None:
            return {
                "total_samples": 0,
                "stale_samples": 0,
                "first_observed_at": None,
                "last_observed_at": None,
            }
        return {
            "total_samples": int(row["total_samples"] or 0),
            "stale_samples": int(row["stale_samples"] or 0),
            "first_observed_at": row["first_observed_at"],
            "last_observed_at": row["last_observed_at"],
        }


_SERVICE_COLUMNS = """
    id,
    key,
    name,
    base_url,
    health_endpoint,
    metrics_endpoint,
    priority,
    configured_rps_limit,
    enabled,
    profile_description,
    created_at,
    updated_at
"""


class ServiceRepository:
    """Async repository for reading canonical service records from `public.services`."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool

    async def list_all(self) -> List[PersistedService]:
        sql = f"SELECT {_SERVICE_COLUMNS} FROM public.services ORDER BY key ASC"
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql)
        services = [_row_to_service(row) for row in rows]
        return services

    async def get_by_id(self, service_id: UUID) -> Optional[PersistedService]:
        checked_id = _validate_uuid(service_id, "service_id")
        sql = f"SELECT {_SERVICE_COLUMNS} FROM public.services WHERE id = $1"
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, checked_id)
        if row is None:
            return None
        svc = _row_to_service(row)
        if svc.id != checked_id:
            raise ValueError("Service UUID mismatch")
        return svc

    async def get_by_key(self, key: str) -> Optional[PersistedService]:
        if not isinstance(key, str) or not key.strip():
            raise ValueError("service key must be a non-empty string")
        sql = f"SELECT {_SERVICE_COLUMNS} FROM public.services WHERE key = $1"
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, key)
        if row is None:
            return None
        return _row_to_service(row)


_EXPERIMENT_COLUMNS = """
    id,
    name,
    scenario_key,
    policy_mode,
    status,
    configuration,
    traffic_config,
    runner_id,
    started_at,
    ended_at,
    created_at,
    summary,
    failure_reason
"""


class ExperimentRepository:
    """Async repository for creating, querying, and updating `public.experiments`."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool

    async def create(
        self,
        payload: ExperimentCreateInput,
        *,
        experiment_id: Optional[UUID] = None,
        created_at: Optional[datetime] = None,
    ) -> ExperimentRecord:
        exp_id = _validate_uuid(experiment_id, "experiment_id") if experiment_id is not None else uuid4()
        created_utc = (
            _ensure_utc(created_at, "created_at")
            if created_at is not None
            else datetime.now(timezone.utc)
        )
        assert created_utc is not None
        traffic_json = json.dumps(payload.traffic_config.model_dump(by_alias=True, exclude_none=True))
        config_json = json.dumps(payload.configuration)

        sql = (
            "INSERT INTO public.experiments ("
            "id, name, scenario_key, policy_mode, status, configuration, traffic_config, created_at"
            ") VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7::jsonb, $8) "
            f"RETURNING {_EXPERIMENT_COLUMNS}"
        )
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                sql,
                exp_id,
                payload.name,
                payload.scenario_key,
                payload.policy_mode,
                "queued",
                config_json,
                traffic_json,
                created_utc,
            )
        return _row_to_experiment(row)

    async def get_by_id(self, experiment_id: UUID) -> Optional[ExperimentRecord]:
        checked_id = _validate_uuid(experiment_id, "experiment_id")
        sql = f"SELECT {_EXPERIMENT_COLUMNS} FROM public.experiments WHERE id = $1"
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, checked_id)
        return _row_to_experiment(row) if row is not None else None

    async def get_active(self) -> Optional[ExperimentRecord]:
        sql = (
            f"SELECT {_EXPERIMENT_COLUMNS} FROM public.experiments "
            "WHERE status = ANY($1::text[]) "
            "ORDER BY created_at DESC, id DESC LIMIT 1"
        )
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(sql, sorted(ACTIVE_EXPERIMENT_STATUSES))
        return _row_to_experiment(row) if row is not None else None

    async def list_experiments(
        self,
        *,
        status: Optional[str] = None,
        scenario_key: Optional[str] = None,
        policy_mode: Optional[str] = None,
        limit: int = DEFAULT_EXPERIMENTS_LIMIT,
        offset: int = 0,
    ) -> List[ExperimentRecord]:
        checked_limit = _validate_limit(limit, max_limit=MAX_EXPERIMENTS_LIMIT)
        checked_offset = _validate_offset(offset)
        if status is not None and status not in VALID_EXPERIMENT_STATUSES:
            raise ValueError(f"invalid status: {status!r}")
        if scenario_key is not None and scenario_key not in VALID_SCENARIO_KEYS:
            raise ValueError(f"invalid scenario_key: {scenario_key!r}")
        if policy_mode is not None and policy_mode not in VALID_POLICY_MODES:
            raise ValueError(f"invalid policy_mode: {policy_mode!r}")

        clauses: List[str] = []
        args: List[Any] = []
        idx = 1
        if status is not None:
            clauses.append(f"status = ${idx}")
            args.append(status)
            idx += 1
        if scenario_key is not None:
            clauses.append(f"scenario_key = ${idx}")
            args.append(scenario_key)
            idx += 1
        if policy_mode is not None:
            clauses.append(f"policy_mode = ${idx}")
            args.append(policy_mode)
            idx += 1

        where_sql = f"WHERE {' AND '.join(clauses)} " if clauses else ""
        args.extend([checked_limit, checked_offset])
        sql = (
            f"SELECT {_EXPERIMENT_COLUMNS} FROM public.experiments "
            f"{where_sql}"
            f"ORDER BY created_at DESC, id DESC "
            f"LIMIT ${idx} OFFSET ${idx + 1}"
        )
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *args)
        return [_row_to_experiment(row) for row in rows]

    async def transition_status(
        self,
        experiment_id: UUID,
        target_status: str,
        *,
        runner_id: Optional[str] = None,
        occurred_at: Optional[datetime] = None,
        summary: Optional[Dict[str, Any]] = None,
        failure_reason: Optional[str] = None,
        evidence_incomplete: Optional[bool] = None,
        dropped_count: int = 0,
        rejected_count: int = 0,
        last_error: Optional[str] = None,
    ) -> ExperimentRecord:
        checked_id = _validate_uuid(experiment_id, "experiment_id")
        if target_status not in VALID_EXPERIMENT_STATUSES:
            raise ValueError(f"invalid status: {target_status!r}")
        now_utc = (
            _ensure_utc(occurred_at, "occurred_at")
            if occurred_at is not None
            else datetime.now(timezone.utc)
        )
        assert now_utc is not None

        async with self._pool.acquire() as conn:
            async with _conn_transaction(conn):
                current_row = await conn.fetchrow(
                    f"SELECT {_EXPERIMENT_COLUMNS} FROM public.experiments WHERE id = $1",
                    checked_id,
                )
                if current_row is None:
                    raise ExperimentNotFoundError(str(checked_id))
                current = _row_to_experiment(current_row)

                incomplete = bool(evidence_incomplete) or dropped_count > 0 or rejected_count > 0
                effective_status = (
                    "incomplete"
                    if (target_status == "completed" and incomplete)
                    else target_status
                )

                allowed = VALID_EXPERIMENT_TRANSITIONS[current.status]
                if effective_status not in allowed:
                    raise InvalidExperimentTransitionError(
                        f"Cannot transition experiment from {current.status!r} to {effective_status!r}"
                    )

                if (
                    effective_status in ACTIVE_EXPERIMENT_STATUSES
                    and current.status not in ACTIVE_EXPERIMENT_STATUSES
                ):
                    active_row = await conn.fetchrow(
                        "SELECT id FROM public.experiments "
                        "WHERE status = ANY($1::text[]) AND id <> $2 LIMIT 1",
                        sorted(ACTIVE_EXPERIMENT_STATUSES),
                        checked_id,
                    )
                    if active_row is not None:
                        raise ActiveExperimentConflictError(
                            "Another experiment is already active."
                        )

                next_runner_id = runner_id if runner_id is not None else current.runner_id
                next_started_at = current.started_at
                if effective_status == "running" and next_started_at is None:
                    next_started_at = now_utc
                next_ended_at = current.ended_at
                if effective_status in TERMINAL_EXPERIMENT_STATUSES and next_ended_at is None:
                    next_ended_at = now_utc

                merged_summary: Optional[Dict[str, Any]] = (
                    dict(current.summary) if current.summary is not None else None
                )
                if summary is not None:
                    merged_summary = {**(merged_summary or {}), **summary}
                if incomplete:
                    merged_summary = {
                        **(merged_summary or {}),
                        "evidenceIncomplete": True,
                        "droppedCount": dropped_count,
                        "rejectedCount": rejected_count,
                        "lastError": last_error,
                    }

                next_failure_reason = (
                    failure_reason if failure_reason is not None else current.failure_reason
                )
                summary_json = json.dumps(merged_summary) if merged_summary is not None else None

                update_sql = (
                    "UPDATE public.experiments SET "
                    "status = $2, "
                    "runner_id = $3, "
                    "started_at = $4, "
                    "ended_at = $5, "
                    "summary = $6::jsonb, "
                    "failure_reason = $7 "
                    "WHERE id = $1 "
                    f"RETURNING {_EXPERIMENT_COLUMNS}"
                )
                updated_row = await conn.fetchrow(
                    update_sql,
                    checked_id,
                    effective_status,
                    next_runner_id,
                    next_started_at,
                    next_ended_at,
                    summary_json,
                    next_failure_reason,
                )
        return _row_to_experiment(updated_row)

    async def mark_evidence_incomplete(
        self,
        experiment_id: UUID,
        *,
        dropped_count: int = 0,
        rejected_count: int = 0,
        last_error: Optional[str] = None,
    ) -> ExperimentRecord:
        checked_id = _validate_uuid(experiment_id, "experiment_id")
        async with self._pool.acquire() as conn:
            async with _conn_transaction(conn):
                current_row = await conn.fetchrow(
                    f"SELECT {_EXPERIMENT_COLUMNS} FROM public.experiments WHERE id = $1",
                    checked_id,
                )
                if current_row is None:
                    raise ExperimentNotFoundError(str(checked_id))
                current = _row_to_experiment(current_row)

                next_status = "incomplete" if current.status == "completed" else current.status
                merged_summary = {
                    **(current.summary or {}),
                    "evidenceIncomplete": True,
                    "droppedCount": max(0, int(dropped_count)),
                    "rejectedCount": max(0, int(rejected_count)),
                    "lastError": last_error,
                }
                update_sql = (
                    "UPDATE public.experiments SET "
                    "status = $2, "
                    "summary = $3::jsonb "
                    "WHERE id = $1 "
                    f"RETURNING {_EXPERIMENT_COLUMNS}"
                )
                updated_row = await conn.fetchrow(
                    update_sql,
                    checked_id,
                    next_status,
                    json.dumps(merged_summary),
                )
        return _row_to_experiment(updated_row)

    async def merge_summary(
        self,
        experiment_id: UUID,
        summary_patch: Dict[str, Any],
    ) -> ExperimentRecord:
        """Merge `summary_patch` into `summary` without altering experiment status or timestamps."""
        checked_id = _validate_uuid(experiment_id, "experiment_id")
        if not isinstance(summary_patch, dict):
            raise ValueError("summary_patch must be a dictionary")
        async with self._pool.acquire() as conn:
            async with _conn_transaction(conn):
                current_row = await conn.fetchrow(
                    f"SELECT {_EXPERIMENT_COLUMNS} FROM public.experiments WHERE id = $1",
                    checked_id,
                )
                if current_row is None:
                    raise ExperimentNotFoundError(str(checked_id))
                current = _row_to_experiment(current_row)
                merged_summary = {**(current.summary or {}), **summary_patch}
                update_sql = (
                    "UPDATE public.experiments SET summary = $2::jsonb "
                    "WHERE id = $1 "
                    f"RETURNING {_EXPERIMENT_COLUMNS}"
                )
                updated_row = await conn.fetchrow(
                    update_sql,
                    checked_id,
                    json.dumps(merged_summary),
                )
        return _row_to_experiment(updated_row)
