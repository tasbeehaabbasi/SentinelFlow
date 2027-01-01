from __future__ import annotations

import asyncio
import json
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.controller.repositories import ControlEventRepository, PolicyStateRepository


class _Connection:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.return_row: dict[str, Any] | None = {"id": uuid4()}
        self.rows: list[Any] = []

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        self.calls.append(("fetchrow", (sql, *args)))
        return self.return_row

    async def fetch(self, sql: str, *args: Any) -> list[Any]:
        self.calls.append(("fetch", (sql, *args)))
        return self.rows

    async def execute(self, sql: str, *args: Any) -> str:
        self.calls.append(("execute", (sql, *args)))
        return "UPDATE"

    def transaction(self) -> "_Transaction":
        return _Transaction()


class _Transaction:
    async def __aenter__(self) -> "_Transaction":
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        return None


class _Acquire:
    def __init__(self, connection: _Connection) -> None:
        self.connection = connection

    async def __aenter__(self) -> _Connection:
        return self.connection

    async def __aexit__(self, *exc_info: Any) -> None:
        return None


class _Pool:
    def __init__(self, connection: _Connection) -> None:
        self.connection = connection

    def acquire(self) -> _Acquire:
        return _Acquire(self.connection)


@pytest.mark.asyncio
async def test_insert_runtime_proposal_persists_non_active_snapshot() -> None:
    connection = _Connection()
    repo = PolicyStateRepository(_Pool(connection))
    service_id = uuid4()
    experiment_id = uuid4()

    inserted = await repo.insert_runtime_proposal(
        service_id=service_id,
        experiment_id=experiment_id,
        version=2,
        rate_limit_rps=64.0,
        priority="critical",
    )

    assert inserted is True
    call_kind, payload = connection.calls[0]
    assert call_kind == "fetchrow"
    fetchrow_sql = payload[0]
    fetchrow_args = payload[1:]
    assert "INSERT INTO public.policy_states" in fetchrow_sql
    assert "'runtime'" in fetchrow_sql
    assert "false" in fetchrow_sql
    assert "ON CONFLICT (" in fetchrow_sql
    assert "COALESCE(experiment_id, '00000000-0000-0000-0000-000000000000'::uuid)" in fetchrow_sql
    assert "DO UPDATE SET" in fetchrow_sql
    assert "WHERE public.policy_states.is_active = false" in fetchrow_sql
    assert fetchrow_args[1] == service_id
    assert fetchrow_args[2] == experiment_id


@pytest.mark.asyncio
async def test_insert_runtime_proposal_returns_false_if_conflict_is_active_row() -> None:
    connection = _Connection()
    connection.return_row = None  # WHERE is_active = false suppresses overwrite
    repo = PolicyStateRepository(_Pool(connection))

    inserted = await repo.insert_runtime_proposal(
        service_id=uuid4(),
        experiment_id=uuid4(),
        version=2,
        rate_limit_rps=64.0,
        priority="critical",
    )

    assert inserted is False


@pytest.mark.asyncio
async def test_activate_runtime_policy_deactivates_and_inserts_active_snapshot() -> None:
    connection = _Connection()
    repo = PolicyStateRepository(_Pool(connection))
    service_id = uuid4()

    activated = await repo.activate_runtime_policy(
        service_id=service_id,
        experiment_id=None,
        version=3,
        rate_limit_rps=48.0,
        priority="normal",
    )

    assert activated is True
    assert any("SET is_active = false" in call[1][0] for call in connection.calls)
    insert_calls = [
        call for call in connection.calls
        if "INSERT INTO public.policy_states" in call[1][0]
    ]
    assert len(insert_calls) == 1
    sql = insert_calls[0][1][0]
    assert "true" in sql
    assert "ON CONFLICT (" in sql
    assert "COALESCE(experiment_id, '00000000-0000-0000-0000-000000000000'::uuid)" in sql
    assert "is_active = true" in sql


@pytest.mark.asyncio
async def test_list_active_maps_database_rows_to_api_shape() -> None:
    now = "2026-12-23T12:00:00Z"
    row = {
        "id": uuid4(),
        "service_id": uuid4(),
        "experiment_id": uuid4(),
        "policy_type": "runtime",
        "version": 4,
        "rate_limit_rps": 40,
        "queue_capacity": 200,
        "priority": "critical",
        "configuration": json.dumps({"source": "controller"}),
        "created_at": now,
        "created_by": "controller",
        "is_active": True,
        "key": "identity",
    }
    connection = _Connection()
    connection.rows = [row]
    repo = PolicyStateRepository(_Pool(connection))

    active = await repo.list_active()

    assert len(active) == 1
    assert active[0]["serviceKey"] == "identity"
    assert active[0]["rateLimitRps"] == 40.0
    assert active[0]["gatewayAcknowledged"] is True


@pytest.mark.asyncio
async def test_restore_baseline_policy_deactivates_previous_and_inserts_baseline_active() -> None:
    connection = _Connection()
    repo = PolicyStateRepository(_Pool(connection))
    service_id = uuid4()
    experiment_id = uuid4()

    restored = await repo.restore_baseline_policy(
        service_id=service_id,
        experiment_id=experiment_id,
        version=5,
        rate_limit_rps=20.0,
        priority="low",
        queue_capacity=200,
    )

    assert restored is True
    assert any("SET is_active = false" in call[1][0] for call in connection.calls)
    insert_calls = [
        call for call in connection.calls
        if "INSERT INTO public.policy_states" in call[1][0]
    ]
    assert len(insert_calls) == 1
    sql = insert_calls[0][1][0]
    assert "'baseline'" in sql
    assert "'controller'" in sql
    assert "is_active = true" in sql
    assert "ON CONFLICT (" in sql


@pytest.mark.asyncio
async def test_insert_baseline_restoration_event_persists_policy_applied_record() -> None:
    connection = _Connection()
    repo = ControlEventRepository(_Pool(connection))
    experiment_id = uuid4()
    service_id = uuid4()

    persisted = await repo.insert_baseline_restoration_event(
        experiment_id=experiment_id,
        service_id=service_id,
        previous_rate_rps=8.192,
        previous_version=4,
        restored_rate_rps=20.0,
        restored_version=5,
    )

    assert persisted is True
    insert_calls = [
        call for call in connection.calls
        if "INSERT INTO public.control_events" in call[1][0]
    ]
    assert len(insert_calls) == 1
    sql = insert_calls[0][1][0]
    assert "'policy_applied'" in sql
    assert "'info'" in sql
    assert "'applied'" in sql
    args = insert_calls[0][1][1:]
    assert isinstance(args[0], UUID)
    assert args[1] == experiment_id
    assert args[2] == service_id
    assert "baseline policy restored" in args[4].lower()
    assert json.loads(args[5]) == {"rateLimitRps": 8.192, "version": 4}
    assert json.loads(args[6]) == {"rateLimitRps": 20.0, "version": 5}
    details = json.loads(args[7])
    assert details["restoration"] is True
    assert details["decisionState"] == "baseline_restored"


@pytest.mark.asyncio
async def test_list_max_versions_maps_highest_persisted_version_per_service() -> None:
    connection = _Connection()
    connection.rows = [
        {"key": "heavy_compute", "max_version": 5},
        {"key": "identity", "max_version": 2},
        {"key": "worker", "max_version": None},
    ]
    repo = PolicyStateRepository(_Pool(connection))

    versions = await repo.list_max_versions()

    assert versions == {"heavy_compute": 5, "identity": 2}
