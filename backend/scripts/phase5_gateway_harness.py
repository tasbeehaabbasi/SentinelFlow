"""Local isolated Gateway harness for executable Phase 5 experiments."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from app.controller.models import ControllerDecision
from app.gateway.config import GatewayConfig
from app.main import create_app
from app.monitoring.models import (
    ACTIVE_EXPERIMENT_STATUSES,
    VALID_EXPERIMENT_TRANSITIONS,
    ExperimentCreateInput,
    ExperimentRecord,
    MetricSampleRecord,
)
from app.monitoring.repositories import (
    ExperimentNotFoundError,
    InvalidExperimentTransitionError,
)


STATE_PATH = Path(os.environ["SENTINELFLOW_PHASE5_STATE_FILE"])


def _load() -> dict[str, Any]:
    if not STATE_PATH.exists():
        return {}
    return json.loads(STATE_PATH.read_text(encoding="utf-8"))


def _save(data: dict[str, Any]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


class FileBackedExperimentRepository:
    async def create(self, payload: ExperimentCreateInput) -> ExperimentRecord:
        data = _load()
        record = ExperimentRecord(
            id=uuid4(),
            name=payload.name,
            scenario_key=payload.scenario_key,
            policy_mode=payload.policy_mode,
            status="queued",
            configuration=dict(payload.configuration),
            traffic_config=payload.traffic_config.model_dump(by_alias=True),
            created_at=datetime.now(timezone.utc),
        )
        data[str(record.id)] = record.model_dump(mode="json")
        _save(data)
        return record

    async def get_by_id(self, experiment_id: UUID) -> ExperimentRecord | None:
        raw = _load().get(str(experiment_id))
        return ExperimentRecord.model_validate(raw) if raw is not None else None

    async def get_active(self) -> ExperimentRecord | None:
        for raw in _load().values():
            record = ExperimentRecord.model_validate(raw)
            if record.status in ACTIVE_EXPERIMENT_STATUSES:
                return record
        return None

    async def list_experiments(
        self,
        *,
        status: str | None = None,
        scenario_key: str | None = None,
        policy_mode: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ExperimentRecord]:
        rows = [
            ExperimentRecord.model_validate(raw)
            for raw in _load().values()
        ]
        if status is not None:
            rows = [row for row in rows if row.status == status]
        if scenario_key is not None:
            rows = [row for row in rows if row.scenario_key == scenario_key]
        if policy_mode is not None:
            rows = [row for row in rows if row.policy_mode == policy_mode]
        return rows[offset:offset + limit]

    async def transition_status(
        self,
        experiment_id: UUID,
        target_status: str,
        *,
        runner_id: str | None = None,
        summary: dict[str, Any] | None = None,
        failure_reason: str | None = None,
        evidence_incomplete: bool | None = None,
        dropped_count: int = 0,
        rejected_count: int = 0,
        last_error: str | None = None,
    ) -> ExperimentRecord:
        data = _load()
        raw = data.get(str(experiment_id))
        if raw is None:
            raise ExperimentNotFoundError(str(experiment_id))
        current = ExperimentRecord.model_validate(raw)
        incomplete = bool(evidence_incomplete) or dropped_count > 0 or rejected_count > 0
        effective = (
            "incomplete"
            if target_status == "completed" and incomplete
            else target_status
        )
        if effective not in VALID_EXPERIMENT_TRANSITIONS[current.status]:
            raise InvalidExperimentTransitionError(
                f"Illegal {current.status} -> {effective}"
            )
        merged = (
            {**(current.summary or {}), **(summary or {})}
            if current.summary is not None or summary is not None
            else None
        )
        updated = current.model_copy(
            update={
                "status": effective,
                "runner_id": runner_id or current.runner_id,
                "started_at": (
                    current.started_at
                    or (
                        datetime.now(timezone.utc)
                        if effective in {"starting", "running", "stopping"}
                        else None
                    )
                ),
                "ended_at": (
                    current.ended_at
                    or (
                        datetime.now(timezone.utc)
                        if effective in {"completed", "failed", "cancelled", "incomplete"}
                        else None
                    )
                ),
                "summary": merged,
                "failure_reason": failure_reason or current.failure_reason,
            }
        )
        data[str(experiment_id)] = updated.model_dump(mode="json")
        _save(data)
        return updated

    async def mark_evidence_incomplete(
        self,
        experiment_id: UUID,
        **_kwargs: Any,
    ) -> ExperimentRecord:
        data = _load()
        raw = data.get(str(experiment_id))
        if raw is None:
            raise ExperimentNotFoundError(str(experiment_id))
        record = ExperimentRecord.model_validate(raw)
        updated = record.model_copy(
            update={
                "summary": {
                    **(record.summary or {}),
                    "evidenceIncomplete": True,
                }
            }
        )
        data[str(experiment_id)] = updated.model_dump(mode="json")
        _save(data)
        return updated


class InMemoryMetricRepository:
    def __init__(self) -> None:
        self.rows: list[MetricSampleRecord] = []

    async def insert_batch(self, records: list[MetricSampleRecord]) -> int:
        self.rows.extend(records)
        return len(records)

    async def summarize_by_experiment(
        self, experiment_id: UUID
    ) -> dict[str, Any]:
        matching = [
            row for row in self.rows
            if row.experiment_id == experiment_id
        ]
        timestamps = [row.observed_at for row in matching]
        return {
            "total_samples": len(matching),
            "stale_samples": sum(1 for row in matching if row.is_stale),
            "first_observed_at": min(timestamps) if timestamps else None,
            "last_observed_at": max(timestamps) if timestamps else None,
        }

    async def list_latest(
        self,
        *,
        experiment_id: UUID | None = None,
        source: str | None = None,
        limit: int = 500,
    ) -> list[MetricSampleRecord]:
        rows = [
            row for row in self.rows
            if experiment_id is None or row.experiment_id == experiment_id
        ]
        if source is not None:
            rows = [row for row in rows if row.source == source]
        return rows[-limit:]

    async def list_by_experiment(
        self,
        experiment_id: UUID,
        from_: datetime | None = None,
        to: datetime | None = None,
        limit: int = 500,
        *,
        service_id: UUID | None = None,
        source: str | None = None,
    ) -> list[MetricSampleRecord]:
        rows = [
            row for row in self.rows
            if row.experiment_id == experiment_id
        ]
        if service_id is not None:
            rows = [row for row in rows if row.service_id == service_id]
        if source is not None:
            rows = [row for row in rows if row.source == source]
        if from_ is not None:
            rows = [row for row in rows if row.observed_at >= from_]
        if to is not None:
            rows = [row for row in rows if row.observed_at <= to]
        return rows[:limit]


class InMemoryPredictionRepository:
    def __init__(self) -> None:
        self.rows: list[Any] = []

    async def insert_prediction(self, prediction: Any) -> bool:
        logical_key = (
            prediction.experiment_id,
            prediction.service_id,
            prediction.observation_window_start,
            prediction.observation_window_end,
        )
        if any(
            (
                row.experiment_id,
                row.service_id,
                row.observation_window_start,
                row.observation_window_end,
            ) == logical_key
            for row in self.rows
        ):
            return False
        self.rows.append(prediction)
        return True

    async def list_latest(
        self,
        *,
        experiment_id: UUID | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> list[Any]:
        rows = [
            row for row in self.rows
            if experiment_id is None or row.experiment_id == experiment_id
        ]
        latest: dict[UUID, Any] = {}
        for row in rows:
            latest[row.service_id] = row
        return list(latest.values())[offset:offset + limit]

    async def list_by_experiment(
        self,
        experiment_id: UUID,
        *,
        from_: datetime | None = None,
        to: datetime | None = None,
        limit: int = 500,
        offset: int = 0,
        service_id: UUID | None = None,
    ) -> list[Any]:
        rows = [
            row for row in self.rows
            if row.experiment_id == experiment_id
        ]
        if service_id is not None:
            rows = [row for row in rows if row.service_id == service_id]
        if from_ is not None:
            rows = [row for row in rows if row.observation_window_end >= from_]
        if to is not None:
            rows = [row for row in rows if row.observation_window_end <= to]
        return rows[offset:offset + limit]


class InMemoryControlEventRepository:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    async def insert_control_event(self, decision: ControllerDecision) -> bool:
        self.rows.append({
            "id": str(decision.id),
            "eventType": "policy_proposed",
            "severity": "info",
            "status": "proposed",
            "createdAt": decision.created_at.isoformat(),
            "experimentId": str(decision.experiment_id) if decision.experiment_id else None,
            "serviceId": str(decision.service_id),
            "predictionId": str(decision.prediction_id),
            "correlationId": str(decision.correlation_id) if decision.correlation_id else None,
            "reason": decision.reason,
            "previousPolicy": (
                {
                    "rateLimitRps": decision.previous_policy.rate_limit_rps,
                    "version": decision.previous_policy.version,
                }
                if decision.previous_policy is not None
                else None
            ),
            "proposedPolicy": (
                {
                    "rateLimitRps": decision.proposed_rate_limit_rps,
                    "version": decision.proposed_policy_version,
                }
                if decision.proposed_rate_limit_rps is not None
                else None
            ),
            "appliedPolicy": None,
        })
        return True

    async def update_applied_policy(
        self,
        event_id: UUID,
        *,
        applied_rate_rps: float | None,
        applied_version: int | None,
        outcome_status: str,
    ) -> bool:
        for row in self.rows:
            if row["id"] == str(event_id):
                row["status"] = outcome_status
                if applied_rate_rps is not None:
                    row["appliedPolicy"] = {
                        "rateLimitRps": applied_rate_rps,
                        "version": applied_version,
                    }
                return True
        return False

    async def list_latest(
        self,
        *,
        experiment_id: UUID | None = None,
        service_id: UUID | None = None,
        severity: str | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        rows = list(self.rows)
        if experiment_id is not None:
            rows = [row for row in rows if row["experimentId"] == str(experiment_id)]
        if service_id is not None:
            rows = [row for row in rows if row["serviceId"] == str(service_id)]
        if severity is not None:
            rows = [row for row in rows if row["severity"] == severity]
        return rows[offset:offset + limit]

    async def list_by_experiment(
        self,
        experiment_id: UUID,
        *,
        service_id: UUID | None = None,
        severity: str | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        return await self.list_latest(
            experiment_id=experiment_id,
            service_id=service_id,
            severity=severity,
            limit=limit,
            offset=offset,
        )


experiment_repository = FileBackedExperimentRepository()
metric_repository = InMemoryMetricRepository()
prediction_repository = InMemoryPredictionRepository()
control_event_repository = InMemoryControlEventRepository()

app = create_app(
    config=GatewayConfig.from_env(),
    experiment_repository=experiment_repository,
    metric_repository=metric_repository,
    metric_writer=metric_repository,
    prediction_repository=prediction_repository,
    control_event_repository=control_event_repository,
)
