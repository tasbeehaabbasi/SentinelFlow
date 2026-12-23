"""Tests for ControlEventRepository — mock-based, no real database required."""
from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Dict, Optional
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest

from app.controller.models import (
    ControllerDecision,
    ControllerDecisionState,
    PolicySnapshot,
)
from app.controller.repositories import (
    MAX_EVENTS_LIMIT,
    ControlEventRepository,
    _row_to_api_dict,
    _validate_limit,
    _validate_offset,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _utc() -> datetime:
    return datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)


def _make_reduce_decision(
    *,
    service_key: str = "identity",
    exp_id: Optional[UUID] = None,
    service_id: Optional[UUID] = None,
    prediction_id: Optional[UUID] = None,
    previous_rate: float = 80.0,
    proposed_rate: float = 64.0,
    version: int = 1,
) -> ControllerDecision:
    return ControllerDecision(
        id=uuid4(),
        experiment_id=exp_id or uuid4(),
        service_id=service_id or uuid4(),
        service_key=service_key,
        prediction_id=prediction_id or uuid4(),
        model_version="sf-degradation-gradient_boosting-f888a052b6-calibrated-sigmoid-81fd296c9e",
        risk_policy_version="v1-trd-defaults-proposed",
        previous_policy=PolicySnapshot(
            service_key=service_key, rate_limit_rps=previous_rate, version=version - 1
        ),
        decision_state=ControllerDecisionState.REDUCE,
        reason="Risk score 0.800 >= 0.70 threshold: proposing 20% reduction to 64.00 RPS.",
        created_at=_utc(),
        proposed_rate_limit_rps=proposed_rate,
        proposed_policy_version=version,
        risk_score_used=0.80,
    )


def _make_unavailable_decision(
    *,
    service_key: str = "identity",
    exp_id: Optional[UUID] = None,
    service_id: Optional[UUID] = None,
) -> ControllerDecision:
    return ControllerDecision(
        id=uuid4(),
        experiment_id=exp_id or uuid4(),
        service_id=service_id or uuid4(),
        service_key=service_key,
        prediction_id=None,
        model_version=None,
        risk_policy_version="v1-trd-defaults-proposed",
        previous_policy=None,
        decision_state=ControllerDecisionState.UNAVAILABLE,
        reason="Prediction unavailable: missing metrics.",
        created_at=_utc(),
        proposed_rate_limit_rps=None,
        proposed_policy_version=None,
        risk_score_used=None,
    )


def _make_mock_pool(*, return_row: bool = True) -> Any:
    """Build a mock asyncpg pool that records the SQL and args of each call."""
    mock_conn = AsyncMock()
    if return_row:
        mock_row = MagicMock()
        mock_row.__getitem__ = lambda self, key: uuid4() if key == "id" else None
        mock_conn.fetchrow.return_value = mock_row
    else:
        mock_conn.fetchrow.return_value = None
    mock_conn.fetch.return_value = []

    @asynccontextmanager
    async def _acquire() -> AsyncIterator[Any]:
        yield mock_conn

    mock_pool = MagicMock()
    mock_pool.acquire = _acquire
    return mock_pool, mock_conn


# ---------------------------------------------------------------------------
# Tests: insert_control_event
# ---------------------------------------------------------------------------


class TestInsertControlEvent:
    @pytest.mark.asyncio
    async def test_insert_control_event_calls_pool(self) -> None:
        pool, conn = _make_mock_pool()
        repo = ControlEventRepository(pool)
        decision = _make_reduce_decision()
        result = await repo.insert_control_event(decision)

        # fetchrow must have been called once
        conn.fetchrow.assert_called_once()
        assert result is True

    @pytest.mark.asyncio
    async def test_insert_decision_with_reduce_state(self) -> None:
        pool, conn = _make_mock_pool()
        repo = ControlEventRepository(pool)
        decision = _make_reduce_decision(proposed_rate=64.0, version=1)
        await repo.insert_control_event(decision)

        # Inspect the SQL args (positional)
        call_args = conn.fetchrow.call_args
        sql: str = call_args.args[0]
        args = call_args.args[1:]

        # event_type for REDUCE should be 'policy_proposed'
        assert "policy_proposed" in args, f"Expected policy_proposed in {args}"
        # severity for REDUCE should be 'warning'
        assert "warning" in args, f"Expected warning in {args}"
        # status for REDUCE should be 'proposed'
        assert "proposed" in args, f"Expected proposed in {args}"

        # proposed_policy should be non-None JSON with the proposed (reduced) rate.
        # Collect all JSON args that have rateLimitRps and pick the one matching 64.0.
        policy_args = []
        for arg in args:
            if isinstance(arg, str):
                try:
                    parsed = json.loads(arg)
                    if "rateLimitRps" in parsed:
                        policy_args.append(parsed)
                except (json.JSONDecodeError, TypeError):
                    pass
        # There should be two policy JSONs: previous (80.0) and proposed (64.0)
        assert len(policy_args) >= 2, f"Expected at least 2 policy JSON args, got {policy_args}"
        rates = {p["rateLimitRps"] for p in policy_args}
        assert 64.0 in rates, f"Expected proposed rate 64.0 in {rates}"
        assert 80.0 in rates, f"Expected previous rate 80.0 in {rates}"

    @pytest.mark.asyncio
    async def test_insert_decision_with_unavailable_state(self) -> None:
        pool, conn = _make_mock_pool()
        repo = ControlEventRepository(pool)
        decision = _make_unavailable_decision()
        await repo.insert_control_event(decision)

        call_args = conn.fetchrow.call_args
        args = call_args.args[1:]

        # event_type for UNAVAILABLE should be 'input_unavailable'
        assert "input_unavailable" in args
        # severity for UNAVAILABLE should be 'warning'
        assert "warning" in args
        # status for UNAVAILABLE should be 'failed'
        assert "failed" in args

    @pytest.mark.asyncio
    async def test_insert_returns_false_when_no_row_returned(self) -> None:
        pool, conn = _make_mock_pool(return_row=False)
        repo = ControlEventRepository(pool)
        decision = _make_reduce_decision()
        result = await repo.insert_control_event(decision)
        assert result is False

    @pytest.mark.asyncio
    async def test_insert_uses_none_for_placeholder_experiment(self) -> None:
        """When experiment_id is the placeholder zero UUID, it should be stored as NULL."""
        pool, conn = _make_mock_pool()
        repo = ControlEventRepository(pool)
        # Build a decision with the placeholder UUID
        placeholder_exp = UUID("00000000-0000-0000-0000-000000000000")
        decision = _make_reduce_decision(exp_id=placeholder_exp)
        await repo.insert_control_event(decision)

        call_args = conn.fetchrow.call_args
        args = call_args.args[1:]  # skip SQL string

        # The experiment_id positional arg (index 1 in $2 position) should be None
        assert args[1] is None, f"Expected None for placeholder experiment, got {args[1]}"


# ---------------------------------------------------------------------------
# Tests: list_by_experiment query construction
# ---------------------------------------------------------------------------


class TestListByExperiment:
    @pytest.mark.asyncio
    async def test_list_by_experiment_builds_correct_query(self) -> None:
        pool, conn = _make_mock_pool()
        repo = ControlEventRepository(pool)
        exp_id = uuid4()
        await repo.list_by_experiment(exp_id, limit=10, offset=0)

        conn.fetch.assert_called_once()
        call_args = conn.fetch.call_args
        sql: str = call_args.args[0]
        args = call_args.args[1:]

        assert "control_events" in sql
        assert "experiment_id" in sql
        assert exp_id in args
        assert 10 in args
        assert 0 in args

    @pytest.mark.asyncio
    async def test_list_by_experiment_with_service_filter(self) -> None:
        pool, conn = _make_mock_pool()
        repo = ControlEventRepository(pool)
        exp_id = uuid4()
        svc_id = uuid4()
        await repo.list_by_experiment(exp_id, service_id=svc_id, limit=5)

        call_args = conn.fetch.call_args
        sql: str = call_args.args[0]
        args = call_args.args[1:]

        assert svc_id in args

    @pytest.mark.asyncio
    async def test_list_latest_no_filters(self) -> None:
        pool, conn = _make_mock_pool()
        repo = ControlEventRepository(pool)
        await repo.list_latest(limit=20)

        conn.fetch.assert_called_once()
        call_args = conn.fetch.call_args
        sql: str = call_args.args[0]

        assert "control_events" in sql
        # No WHERE clause when no filters
        assert "WHERE" not in sql or sql.strip().endswith("DESC")


# ---------------------------------------------------------------------------
# Tests: _row_to_api_dict
# ---------------------------------------------------------------------------


class TestRowToApiDict:
    def test_row_to_api_dict_shape(self) -> None:
        """_row_to_api_dict must produce the documented camelCase API shape."""
        row_id = uuid4()
        exp_id = uuid4()
        svc_id = uuid4()
        pred_id = uuid4()
        corr_id = uuid4()
        created_at = _utc()

        row: Dict[str, Any] = {
            "id": row_id,
            "event_type": "policy_proposed",
            "severity": "warning",
            "status": "proposed",
            "created_at": created_at,
            "experiment_id": exp_id,
            "service_id": svc_id,
            "prediction_id": pred_id,
            "correlation_id": corr_id,
            "reason": "Test reduction proposal.",
            "previous_policy": json.dumps({"rateLimitRps": 80.0, "version": 0}),
            "proposed_policy": json.dumps({"rateLimitRps": 64.0, "version": 1}),
            "applied_policy": None,
        }

        result = _row_to_api_dict(row)

        assert result["id"] == str(row_id)
        assert result["eventType"] == "policy_proposed"
        assert result["severity"] == "warning"
        assert result["status"] == "proposed"
        assert result["experimentId"] == str(exp_id)
        assert result["serviceId"] == str(svc_id)
        assert result["predictionId"] == str(pred_id)
        assert result["correlationId"] == str(corr_id)
        assert result["reason"] == "Test reduction proposal."
        assert result["previousPolicy"]["rateLimitRps"] == 80.0
        assert result["proposedPolicy"]["rateLimitRps"] == 64.0
        assert result["appliedPolicy"] is None

    def test_row_to_api_dict_null_optionals(self) -> None:
        """Null optional fields should map to None, not raise."""
        row: Dict[str, Any] = {
            "id": uuid4(),
            "event_type": "input_unavailable",
            "severity": "warning",
            "status": "failed",
            "created_at": _utc(),
            "experiment_id": None,
            "service_id": None,
            "prediction_id": None,
            "correlation_id": None,
            "reason": "No experiment.",
            "previous_policy": None,
            "proposed_policy": None,
            "applied_policy": None,
        }
        result = _row_to_api_dict(row)
        assert result["experimentId"] is None
        assert result["serviceId"] is None
        assert result["predictionId"] is None
        assert result["correlationId"] is None
        assert result["previousPolicy"] is None
        assert result["proposedPolicy"] is None


# ---------------------------------------------------------------------------
# Tests: input validation
# ---------------------------------------------------------------------------


class TestInputValidation:
    def test_validate_limit_rejects_invalid(self) -> None:
        with pytest.raises(ValueError):
            _validate_limit(0)
        with pytest.raises(ValueError):
            _validate_limit(MAX_EVENTS_LIMIT + 1)
        with pytest.raises(ValueError):
            _validate_limit(True)  # bool is not a valid int for this
        with pytest.raises(ValueError):
            _validate_limit("100")  # type: ignore[arg-type]

    def test_validate_limit_accepts_valid(self) -> None:
        assert _validate_limit(1) == 1
        assert _validate_limit(500) == 500
        assert _validate_limit(MAX_EVENTS_LIMIT) == MAX_EVENTS_LIMIT

    def test_validate_offset_rejects_negative(self) -> None:
        with pytest.raises(ValueError):
            _validate_offset(-1)
        with pytest.raises(ValueError):
            _validate_offset(True)
        with pytest.raises(ValueError):
            _validate_offset("0")  # type: ignore[arg-type]

    def test_validate_offset_accepts_zero_and_positive(self) -> None:
        assert _validate_offset(0) == 0
        assert _validate_offset(100) == 100


class TestUpdateAppliedPolicy:
    @pytest.mark.asyncio
    async def test_update_applied_policy_calls_pool(self) -> None:
        mock_conn = AsyncMock()
        mock_conn.fetchrow.return_value = {"id": uuid4()}
        mock_pool = MagicMock()
        mock_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

        repo = ControlEventRepository(mock_pool)
        result = await repo.update_applied_policy(
            uuid4(),
            applied_rate_rps=64.0,
            applied_version=1,
            outcome_status="applied",
        )
        assert result is True
        sql_call = mock_conn.fetchrow.call_args[0][0]
        assert "UPDATE" in sql_call

    @pytest.mark.asyncio
    async def test_update_applied_policy_invalid_status_raises(self) -> None:
        mock_pool = MagicMock()
        repo = ControlEventRepository(mock_pool)
        with pytest.raises(ValueError, match="outcome_status"):
            await repo.update_applied_policy(
                uuid4(),
                applied_rate_rps=64.0,
                applied_version=1,
                outcome_status="bad_value",
            )

    @pytest.mark.asyncio
    async def test_update_returns_false_when_no_row(self) -> None:
        mock_conn = AsyncMock()
        mock_conn.fetchrow.return_value = None
        mock_pool = MagicMock()
        mock_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

        repo = ControlEventRepository(mock_pool)
        result = await repo.update_applied_policy(
            uuid4(),
            applied_rate_rps=None,
            applied_version=None,
            outcome_status="rejected",
        )
        assert result is False
