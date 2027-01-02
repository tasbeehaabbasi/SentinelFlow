"""Async raw-SQL repositories for controller evidence persistence.

Implements control_events and policy_states table persistence per BACKEND_SCHEMA.md §3.5-3.6.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4

from app.controller.models import (
    ControllerDecision,
    ControllerDecisionState,
    EVENT_TYPE_FOR_DECISION,
    SEVERITY_FOR_DECISION,
)

DEFAULT_EVENTS_LIMIT = 500
MAX_EVENTS_LIMIT = 5000
DEFAULT_POLICY_STATES_LIMIT = 500
MAX_POLICY_STATES_LIMIT = 5000


def _format_utc(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc)


def _policy_json(rate_rps: Optional[float], version: Optional[int]) -> Optional[str]:
    if rate_rps is None:
        return None
    return json.dumps({"rateLimitRps": rate_rps, "version": version})


def _validate_limit(limit: int) -> int:
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ValueError("limit must be an integer")
    if not 1 <= limit <= MAX_EVENTS_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_EVENTS_LIMIT}")
    return limit


def _validate_offset(offset: int) -> int:
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("offset must be a non-negative integer")
    return offset


_CONTROL_EVENT_COLUMNS = """
    id, experiment_id, service_id, prediction_id, created_at,
    event_type, severity, status, reason,
    previous_policy, proposed_policy, applied_policy,
    correlation_id, details
"""


class ControlEventRepository:
    """Write and retrieve control_events rows."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool

    async def insert_control_event(self, decision: ControllerDecision) -> bool:
        """Insert one control event row from a ControllerDecision. Returns True if inserted."""
        event_type = EVENT_TYPE_FOR_DECISION.get(decision.decision_state, "risk_evaluated")
        severity = SEVERITY_FOR_DECISION.get(decision.decision_state, "info")

        # status field uses policyActionStatus enum
        if decision.decision_state in (ControllerDecisionState.REDUCE, ControllerDecisionState.RECOVER):
            status = "proposed"
        elif decision.decision_state in (ControllerDecisionState.UNAVAILABLE, ControllerDecisionState.FAILED):
            status = "failed"
        else:
            status = "proposed"  # hold/monitor = no-change proposal

        prev_policy_json = None
        if decision.previous_policy is not None:
            prev_policy_json = json.dumps({
                "rateLimitRps": decision.previous_policy.rate_limit_rps,
                "version": decision.previous_policy.version,
            })

        proposed_policy_json = None
        if decision.proposed_rate_limit_rps is not None:
            proposed_policy_json = json.dumps({
                "rateLimitRps": decision.proposed_rate_limit_rps,
                "version": decision.proposed_policy_version,
            })

        details = {
            "decisionState": decision.decision_state.value,
            "riskPolicyVersion": decision.risk_policy_version,
        }
        if decision.risk_score_used is not None:
            details["riskScoreUsed"] = decision.risk_score_used

        exp_id = decision.experiment_id
        # Use None for the placeholder "no experiment" UUID
        if str(exp_id) == "00000000-0000-0000-0000-000000000000":
            exp_id = None

        sql = """
        INSERT INTO public.control_events (
            id, experiment_id, service_id, prediction_id, created_at,
            event_type, severity, status, reason,
            previous_policy, proposed_policy, applied_policy,
            correlation_id, details
        ) VALUES (
            $1, $2, $3, $4, $5,
            $6, $7, $8, $9,
            $10::jsonb, $11::jsonb, NULL,
            $12, $13::jsonb
        )
        RETURNING id
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                sql,
                decision.id,
                exp_id,
                decision.service_id,
                decision.prediction_id,
                _format_utc(decision.created_at),
                event_type,
                severity,
                status,
                decision.reason,
                prev_policy_json,
                proposed_policy_json,
                decision.correlation_id,
                json.dumps(details),
            )
        return row is not None

    async def list_by_experiment(
        self,
        experiment_id: UUID,
        *,
        service_id: Optional[UUID] = None,
        severity: Optional[str] = None,
        limit: int = DEFAULT_EVENTS_LIMIT,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """Retrieve control events for an experiment as raw API-shape dicts."""
        checked_limit = _validate_limit(limit)
        checked_offset = _validate_offset(offset)

        clauses = ["experiment_id = $1"]
        args: List[Any] = [experiment_id]
        idx = 2
        if service_id is not None:
            clauses.append(f"service_id = ${idx}")
            args.append(service_id)
            idx += 1
        if severity is not None:
            clauses.append(f"severity = ${idx}")
            args.append(severity)
            idx += 1
        args.extend([checked_limit, checked_offset])

        sql = (
            f"SELECT {_CONTROL_EVENT_COLUMNS} FROM public.control_events "
            f"WHERE {' AND '.join(clauses)} "
            f"ORDER BY created_at ASC, id ASC "
            f"LIMIT ${idx} OFFSET ${idx + 1}"
        )
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *args)
        return [_row_to_api_dict(row) for row in rows]

    async def update_applied_policy(
        self,
        event_id: UUID,
        *,
        applied_rate_rps: Optional[float],
        applied_version: Optional[int],
        outcome_status: str,
    ) -> bool:
        """Update an existing control_event row's applied_policy and status after enforcement.

        ``outcome_status`` must be one of ``'applied'``, ``'rejected'``, or ``'failed'``.
        ``applied_rate_rps`` and ``applied_version`` are None when the proposal was rejected
        or when enforcement failed before returning a confirmed rate.
        Returns True if the row was found and updated.
        """
        if outcome_status not in ("applied", "rejected", "failed"):
            raise ValueError(f"outcome_status must be 'applied', 'rejected', or 'failed', got {outcome_status!r}")

        applied_policy_json: Optional[str] = None
        if applied_rate_rps is not None:
            applied_policy_json = json.dumps({
                "rateLimitRps": applied_rate_rps,
                "version": applied_version,
            })

        sql = """
        UPDATE public.control_events
        SET status = $2,
            applied_policy = $3::jsonb
        WHERE id = $1
        RETURNING id
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                sql,
                event_id,
                outcome_status,
                applied_policy_json,
            )
        return row is not None

    async def list_latest(
        self,
        *,
        experiment_id: Optional[UUID] = None,
        service_id: Optional[UUID] = None,
        severity: Optional[str] = None,
        limit: int = DEFAULT_EVENTS_LIMIT,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """Retrieve recent control events, optionally filtered."""
        checked_limit = _validate_limit(limit)
        checked_offset = _validate_offset(offset)

        clauses: List[str] = []
        args: List[Any] = []
        idx = 1
        if experiment_id is not None:
            clauses.append(f"experiment_id = ${idx}")
            args.append(experiment_id)
            idx += 1
        if service_id is not None:
            clauses.append(f"service_id = ${idx}")
            args.append(service_id)
            idx += 1
        if severity is not None:
            clauses.append(f"severity = ${idx}")
            args.append(severity)
            idx += 1

        where_sql = f"WHERE {' AND '.join(clauses)} " if clauses else ""
        args.extend([checked_limit, checked_offset])
        sql = (
            f"SELECT {_CONTROL_EVENT_COLUMNS} FROM public.control_events "
            f"{where_sql}"
            f"ORDER BY created_at DESC, id DESC "
            f"LIMIT ${idx} OFFSET ${idx + 1}"
        )
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *args)
        return [_row_to_api_dict(row) for row in rows]

    async def insert_baseline_restoration_event(
        self,
        *,
        experiment_id: Optional[UUID],
        service_id: UUID,
        previous_rate_rps: float,
        previous_version: int,
        restored_rate_rps: float,
        restored_version: int,
        reason: str = "Experiment finalized: baseline policy restored.",
    ) -> bool:
        """Persist an applied baseline-restoration control event."""
        exp_id = experiment_id
        if exp_id is not None and str(exp_id) == "00000000-0000-0000-0000-000000000000":
            exp_id = None
        prev_json = json.dumps({"rateLimitRps": previous_rate_rps, "version": previous_version})
        restored_json = json.dumps({"rateLimitRps": restored_rate_rps, "version": restored_version})
        details_json = json.dumps({"restoration": True, "decisionState": "baseline_restored"})
        sql = """
        INSERT INTO public.control_events (
            id, experiment_id, service_id, prediction_id, created_at,
            event_type, severity, status, reason,
            previous_policy, proposed_policy, applied_policy,
            correlation_id, details
        ) VALUES (
            $1, $2, $3, NULL, $4,
            'policy_applied', 'info', 'applied', $5,
            $6::jsonb, $7::jsonb, $7::jsonb,
            NULL, $8::jsonb
        )
        RETURNING id
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                sql,
                uuid4(),
                exp_id,
                service_id,
                _format_utc(datetime.now(timezone.utc)),
                reason,
                prev_json,
                restored_json,
                details_json,
            )
        return row is not None


class PolicyStateRepository:
    """Persist baseline and runtime policy snapshots without claiming application."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool

    async def insert_runtime_proposal(
        self,
        *,
        service_id: UUID,
        experiment_id: Optional[UUID],
        version: int,
        rate_limit_rps: float,
        priority: str,
        queue_capacity: int = 200,
    ) -> bool:
        sql = """
        INSERT INTO public.policy_states (
            id, service_id, experiment_id, policy_type, version,
            rate_limit_rps, queue_capacity, priority, configuration,
            created_at, created_by, is_active
        ) VALUES (
            $1, $2, $3, 'runtime', $4,
            $5, $6, $7, '{}'::jsonb,
            now(), 'controller', false
        )
        ON CONFLICT (
            service_id,
            COALESCE(experiment_id, '00000000-0000-0000-0000-000000000000'::uuid),
            version
        ) DO UPDATE SET
            rate_limit_rps = EXCLUDED.rate_limit_rps,
            queue_capacity = EXCLUDED.queue_capacity,
            priority = EXCLUDED.priority,
            created_at = now()
        WHERE public.policy_states.is_active = false
        RETURNING id
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                sql,
                uuid4(),
                service_id,
                experiment_id,
                version,
                rate_limit_rps,
                queue_capacity,
                priority,
            )
        return row is not None

    async def activate_runtime_policy(
        self,
        *,
        service_id: UUID,
        experiment_id: Optional[UUID],
        version: int,
        rate_limit_rps: float,
        priority: str,
        queue_capacity: int = 200,
    ) -> bool:
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    """
                    UPDATE public.policy_states
                    SET is_active = false
                    WHERE service_id = $1 AND is_active = true
                    """,
                    service_id,
                )
                row = await conn.fetchrow(
                    """
                    INSERT INTO public.policy_states (
                        id, service_id, experiment_id, policy_type, version,
                        rate_limit_rps, queue_capacity, priority, configuration,
                        created_at, created_by, is_active
                    ) VALUES (
                        $1, $2, $3, 'runtime', $4,
                        $5, $6, $7, '{}'::jsonb,
                        now(), 'controller', true
                    )
                    ON CONFLICT (
                        service_id,
                        COALESCE(experiment_id, '00000000-0000-0000-0000-000000000000'::uuid),
                        version
                    ) DO UPDATE SET
                        rate_limit_rps = EXCLUDED.rate_limit_rps,
                        queue_capacity = EXCLUDED.queue_capacity,
                        priority = EXCLUDED.priority,
                        is_active = true,
                        created_at = now()
                    RETURNING id
                    """,
                    uuid4(),
                    service_id,
                    experiment_id,
                    version,
                    rate_limit_rps,
                    queue_capacity,
                    priority,
                )
        return row is not None

    async def restore_baseline_policy(
        self,
        *,
        service_id: UUID,
        experiment_id: Optional[UUID],
        version: int,
        rate_limit_rps: float,
        priority: str,
        queue_capacity: int = 200,
    ) -> bool:
        """Deactivate any active runtime override and persist the active baseline snapshot."""
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    """
                    UPDATE public.policy_states
                    SET is_active = false
                    WHERE service_id = $1 AND is_active = true
                    """,
                    service_id,
                )
                row = await conn.fetchrow(
                    """
                    INSERT INTO public.policy_states (
                        id, service_id, experiment_id, policy_type, version,
                        rate_limit_rps, queue_capacity, priority, configuration,
                        created_at, created_by, is_active
                    ) VALUES (
                        $1, $2, $3, 'baseline', $4,
                        $5, $6, $7, '{}'::jsonb,
                        now(), 'controller', true
                    )
                    ON CONFLICT (
                        service_id,
                        COALESCE(experiment_id, '00000000-0000-0000-0000-000000000000'::uuid),
                        version
                    ) DO UPDATE SET
                        policy_type = 'baseline',
                        rate_limit_rps = EXCLUDED.rate_limit_rps,
                        queue_capacity = EXCLUDED.queue_capacity,
                        priority = EXCLUDED.priority,
                        is_active = true,
                        created_at = now()
                    RETURNING id
                    """,
                    uuid4(),
                    service_id,
                    experiment_id,
                    version,
                    rate_limit_rps,
                    queue_capacity,
                    priority,
                )
        return row is not None

    async def list_max_versions(self) -> Dict[str, int]:
        """Return the highest persisted policy version per service key."""
        sql = """
        SELECT s.key, MAX(ps.version) AS max_version
        FROM public.policy_states ps
        JOIN public.services s ON s.id = ps.service_id
        GROUP BY s.key
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql)
        return {
            str(row["key"]): int(row["max_version"])
            for row in rows
            if row["max_version"] is not None
        }

    async def list_active(self) -> List[Dict[str, Any]]:
        sql = """
        SELECT ps.id, ps.service_id, ps.experiment_id, ps.policy_type,
               ps.version, ps.rate_limit_rps, ps.queue_capacity, ps.priority,
               ps.configuration, ps.created_at, ps.created_by, ps.is_active,
               s.key
        FROM public.policy_states ps
        JOIN public.services s ON s.id = ps.service_id
        WHERE ps.is_active = true
        ORDER BY ps.created_at DESC, ps.id DESC
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql)
        result: List[Dict[str, Any]] = []
        for row in rows:
            created_at = row["created_at"]
            created_at_str = (
                created_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
                if isinstance(created_at, datetime)
                else str(created_at)
            )
            configuration = row["configuration"]
            if isinstance(configuration, str):
                configuration = json.loads(configuration)
            elif configuration is None:
                configuration = {}
            result.append({
                "id": str(row["id"]),
                "serviceId": str(row["service_id"]),
                "serviceKey": row["key"],
                "experimentId": str(row["experiment_id"]) if row["experiment_id"] else None,
                "policyType": row["policy_type"],
                "version": row["version"],
                "rateLimitRps": float(row["rate_limit_rps"]),
                "queueCapacity": row["queue_capacity"],
                "priority": row["priority"],
                "configuration": dict(configuration),
                "createdAt": created_at_str,
                "createdBy": row["created_by"],
                "isActive": bool(row["is_active"]),
                "gatewayAcknowledged": True,
            })
        return result


def _decode_json_or_none(value: Any) -> Optional[Dict[str, Any]]:
    if value is None:
        return None
    if isinstance(value, str):
        return json.loads(value)
    return dict(value)


def _row_to_api_dict(row: Any) -> Dict[str, Any]:
    created_at = row["created_at"]
    if isinstance(created_at, datetime):
        created_at_str = created_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    else:
        created_at_str = str(created_at)

    return {
        "id": str(row["id"]),
        "eventType": row["event_type"],
        "severity": row["severity"],
        "status": row["status"],
        "createdAt": created_at_str,
        "experimentId": str(row["experiment_id"]) if row["experiment_id"] else None,
        "serviceId": str(row["service_id"]) if row["service_id"] else None,
        "predictionId": str(row["prediction_id"]) if row["prediction_id"] else None,
        "correlationId": str(row["correlation_id"]) if row["correlation_id"] else None,
        "reason": row["reason"],
        "previousPolicy": _decode_json_or_none(row["previous_policy"]),
        "proposedPolicy": _decode_json_or_none(row["proposed_policy"]),
        "appliedPolicy": _decode_json_or_none(row["applied_policy"]),
    }
