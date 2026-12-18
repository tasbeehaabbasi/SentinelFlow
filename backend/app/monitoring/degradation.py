"""Experiment-scoped service degradation orchestration (M5.1).

Coordinates scheduled activation and guaranteed restoration of runtime
degradation in long-lived simulated service processes over the authenticated
internal loopback control channel, without restarting services or adding public
HTTP control routes.
"""
from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass, field
import json
import logging
import math
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Protocol, Tuple, runtime_checkable
from uuid import UUID, uuid4

from app.services.control import (
    CONTROL_HOST,
    DEFAULT_CONTROL_IO_TIMEOUT_SECONDS,
    MAX_CONTROL_MESSAGE_BYTES,
    PROTOCOL_VERSION,
    build_signed_control_payload,
    validate_control_secret,
)
from .models import (
    ACTIVE_EXPERIMENT_STATUSES,
    CANONICAL_SERVICE_KEYS,
    DEFAULT_DEGRADED_AFTER_SECONDS,
    DEFAULT_DEGRADATION_TARGET_SERVICE,
    MIN_RECOVERY_DURATION_SECONDS,
)

logger = logging.getLogger(__name__)

VALID_RESTORATION_STATUSES = frozenset({"not_required", "pending", "restored", "failed"})


class DegradationOrchestrationError(Exception):
    """Raised when experiment degradation setup, timing, or lease acquisition fails."""


@dataclass(frozen=True)
class DegradationPlan:
    """Resolved schedule for a `degraded_service` or `recovery` experiment."""

    experiment_id: UUID
    scenario_key: str
    target_service: str
    delay_seconds: float
    degrade_duration_seconds: Optional[float]
    total_duration_seconds: int


def resolve_degradation_plan(
    experiment: Any,
    *,
    registry: Any = None,
) -> Optional[DegradationPlan]:
    """Resolve and validate the degradation plan for `experiment`.

    Returns `None` for scenarios other than `degraded_service` and `recovery`.
    Rejects non-finite, negative, or out-of-range timing values and disabled/unknown
    target services without clamping.
    """
    scenario = str(getattr(experiment, "scenario_key", ""))
    traffic = dict(getattr(experiment, "traffic_config", {}) or {})
    raw_after = traffic.get("degradeAfterSeconds", traffic.get("degrade_after_seconds"))
    raw_dur = traffic.get(
        "degradeDurationSeconds", traffic.get("degrade_duration_seconds")
    )
    raw_total = traffic.get("durationSeconds", traffic.get("duration_seconds"))
    raw_target = traffic.get("targetService", traffic.get("target_service"))

    if scenario not in {"degraded_service", "recovery"}:
        if raw_after is not None or raw_dur is not None:
            raise DegradationOrchestrationError(
                f"Degradation timing is unsupported for scenario {scenario!r}."
            )
        return None

    if (
        isinstance(raw_total, bool)
        or not isinstance(raw_total, int)
        or raw_total < 1
    ):
        raise DegradationOrchestrationError("Experiment durationSeconds must be >= 1.")

    target = (
        DEFAULT_DEGRADATION_TARGET_SERVICE
        if raw_target is None
        else str(raw_target).strip()
    )
    if target not in CANONICAL_SERVICE_KEYS:
        raise DegradationOrchestrationError(
            f"Unknown targetService {target!r} for degradation orchestration."
        )
    if registry is not None:
        rec = registry.get(target)
        if rec is None:
            raise DegradationOrchestrationError(
                f"Target service {target!r} is missing from the ServiceRegistry."
            )
        if not getattr(rec, "enabled", False):
            raise DegradationOrchestrationError(
                f"Target service {target!r} is disabled in the ServiceRegistry."
            )

    if raw_after is not None:
        if isinstance(raw_after, bool) or not isinstance(raw_after, (int, float)):
            raise DegradationOrchestrationError("degradeAfterSeconds must be a number.")
        after_val = float(raw_after)
        if not math.isfinite(after_val) or after_val < 0.0:
            raise DegradationOrchestrationError(
                f"degradeAfterSeconds must be finite and >= 0, got {raw_after!r}."
            )
    else:
        after_val = None

    if raw_dur is not None:
        if isinstance(raw_dur, bool) or not isinstance(raw_dur, (int, float)):
            raise DegradationOrchestrationError("degradeDurationSeconds must be a number.")
        dur_val = float(raw_dur)
        if not math.isfinite(dur_val) or dur_val <= 0.0:
            raise DegradationOrchestrationError(
                f"degradeDurationSeconds must be finite and > 0, got {raw_dur!r}."
            )
    else:
        dur_val = None

    total = float(raw_total)
    if scenario == "degraded_service":
        resolved_after = (
            DEFAULT_DEGRADED_AFTER_SECONDS if after_val is None else after_val
        )
        if resolved_after >= total:
            raise DegradationOrchestrationError(
                f"degradeAfterSeconds ({resolved_after}s) must be < durationSeconds ({raw_total}s)."
            )
        return DegradationPlan(
            experiment_id=experiment.id,
            scenario_key=scenario,
            target_service=target,
            delay_seconds=resolved_after,
            degrade_duration_seconds=dur_val,
            total_duration_seconds=raw_total,
        )

    # recovery scenario
    if raw_total < MIN_RECOVERY_DURATION_SECONDS:
        raise DegradationOrchestrationError(
            f"recovery experiments require durationSeconds >= {MIN_RECOVERY_DURATION_SECONDS}."
        )
    resolved_after = round(total * 0.25, 3) if after_val is None else after_val
    resolved_dur = round(total * 0.55, 3) if dur_val is None else dur_val
    if resolved_after <= 0.0:
        raise DegradationOrchestrationError(
            "recovery experiments require degradeAfterSeconds > 0 for baseline observation."
        )
    if resolved_after + resolved_dur >= total:
        raise DegradationOrchestrationError(
            "recovery experiments require degradeAfterSeconds + degradeDurationSeconds < durationSeconds "
            "to observe post-degradation recovery."
        )
    return DegradationPlan(
        experiment_id=experiment.id,
        scenario_key=scenario,
        target_service=target,
        delay_seconds=resolved_after,
        degrade_duration_seconds=resolved_dur,
        total_duration_seconds=raw_total,
    )


@runtime_checkable
class ServiceControlClient(Protocol):
    """Abstract client for internal service degradation state and leases."""

    async def get_state(self, service_key: str) -> Dict[str, Any]: ...

    async def activate(self, service_key: str, experiment_id: UUID) -> Dict[str, Any]: ...

    async def restore(self, service_key: str, experiment_id: UUID) -> Dict[str, Any]: ...


class LoopbackServiceControlClient:
    """Authenticated asyncio loopback TCP client talking to service control listeners."""

    def __init__(
        self,
        *,
        control_ports: Mapping[str, int],
        control_secret: str,
        timeout_seconds: float = DEFAULT_CONTROL_IO_TIMEOUT_SECONDS,
    ) -> None:
        self._secret = validate_control_secret(control_secret)
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(float(timeout_seconds))
            or float(timeout_seconds) <= 0.0
        ):
            raise ValueError("timeout_seconds must be finite and > 0")
        self._timeout = float(timeout_seconds)
        self._ports: Dict[str, int] = dict(control_ports)
        for key, port in self._ports.items():
            if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
                raise ValueError(f"Invalid control port for {key!r}: {port!r}")

    async def get_state(self, service_key: str) -> Dict[str, Any]:
        return await self._send(service_key, action="get_state", experiment_id=None)

    async def activate(self, service_key: str, experiment_id: UUID) -> Dict[str, Any]:
        return await self._send(
            service_key, action="activate", experiment_id=str(experiment_id)
        )

    async def restore(self, service_key: str, experiment_id: UUID) -> Dict[str, Any]:
        return await self._send(
            service_key, action="restore", experiment_id=str(experiment_id)
        )

    async def _send(
        self, service_key: str, *, action: str, experiment_id: Optional[str]
    ) -> Dict[str, Any]:
        if service_key not in self._ports:
            raise DegradationOrchestrationError(
                f"No internal control port configured for service {service_key!r}."
            )
        port = self._ports[service_key]
        payload = build_signed_control_payload(
            self._secret,
            action=action,
            service_key=service_key,
            experiment_id=experiment_id,
            nonce=uuid4().hex,
            version=PROTOCOL_VERSION,
        )
        wire_bytes = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")

        reader: Optional[asyncio.StreamReader] = None
        writer: Optional[asyncio.StreamWriter] = None
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(CONTROL_HOST, port),
                timeout=self._timeout,
            )
            writer.write(wire_bytes)
            await asyncio.wait_for(writer.drain(), timeout=self._timeout)
            raw_reply = await asyncio.wait_for(
                reader.readline(),
                timeout=self._timeout,
            )
        except (asyncio.TimeoutError, TimeoutError) as exc:
            raise TimeoutError(
                f"Control channel timed out for {service_key!r} ({action})."
            ) from exc
        except (ConnectionError, OSError) as exc:
            raise ConnectionError(
                f"Control channel unreachable for {service_key!r}: {type(exc).__name__}"
            ) from exc
        finally:
            if writer is not None:
                with contextlib.suppress(Exception):
                    writer.close()
                    await asyncio.wait_for(writer.wait_closed(), timeout=self._timeout)

        if not raw_reply or len(raw_reply) > MAX_CONTROL_MESSAGE_BYTES:
            raise RuntimeError(
                f"Invalid control response framing from service {service_key!r}."
            )
        if not raw_reply.endswith(b"\n"):
            raise RuntimeError(
                f"Unterminated control response frame from service {service_key!r}."
            )
        try:
            parsed = json.loads(raw_reply.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(
                f"Malformed JSON control response from service {service_key!r}."
            ) from exc
        validate_control_response(
            parsed,
            expected_action=action,
            expected_service_key=service_key,
            expected_experiment_id=experiment_id,
        )
        return parsed


def validate_control_response(
    parsed: Any,
    *,
    expected_action: str,
    expected_service_key: str,
    expected_experiment_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Strictly validate control-channel response schema, types, and identity correlation."""
    if not isinstance(parsed, dict):
        raise RuntimeError("Control response must be a JSON object.")
    version = parsed.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version != PROTOCOL_VERSION:
        raise RuntimeError("Control response protocol version mismatch.")
    ok = parsed.get("ok")
    if not isinstance(ok, bool):
        raise RuntimeError("Control response 'ok' field must be a boolean.")

    if not ok:
        code = parsed.get("code")
        error = parsed.get("error")
        if not isinstance(code, str) or not code.strip() or not isinstance(error, str):
            raise RuntimeError("Control error response missing valid 'code' or 'error'.")
        resp_svc = parsed.get("serviceKey")
        if resp_svc is not None and resp_svc != expected_service_key:
            raise RuntimeError("Control error response serviceKey mismatch.")
        return parsed

    resp_action = parsed.get("action")
    if resp_action != expected_action:
        raise RuntimeError(
            f"Control response action mismatch: expected {expected_action!r}, got {resp_action!r}."
        )
    if expected_action == "get_state":
        state = parsed.get("state")
        validate_baseline_service_state(state, expected_service_key=expected_service_key)
        return parsed

    resp_svc = parsed.get("serviceKey")
    if resp_svc != expected_service_key:
        raise RuntimeError(
            f"Control response serviceKey mismatch: expected {expected_service_key!r}, got {resp_svc!r}."
        )
    resp_exp = parsed.get("experimentId")
    if expected_experiment_id is not None:
        try:
            normalized_resp_exp = str(UUID(str(resp_exp))) if resp_exp is not None else None
        except (ValueError, TypeError) as exc:
            raise RuntimeError("Control response experimentId is not a valid UUID.") from exc
        if normalized_resp_exp != str(UUID(str(expected_experiment_id))):
            raise RuntimeError("Control response experimentId mismatch.")

    if not isinstance(parsed.get("degradationActive"), bool):
        raise RuntimeError("Control response 'degradationActive' must be a boolean.")
    if expected_action == "restore":
        if parsed.get("activeExperimentId") is not None:
            raise RuntimeError("Control restore response still reports an active lease.")
    return parsed


def validate_baseline_service_state(
    svc_state: Any,
    *,
    expected_service_key: str,
) -> Dict[str, Any]:
    """Validate `get_state` payload structure and types before using it."""
    if not isinstance(svc_state, dict) or not svc_state:
        raise DegradationOrchestrationError(
            f"Service {expected_service_key!r} returned a missing or malformed state payload."
        )
    if svc_state.get("serviceKey") != expected_service_key:
        raise DegradationOrchestrationError(
            f"Service state key mismatch: expected {expected_service_key!r}, got {svc_state.get('serviceKey')!r}."
        )
    if not isinstance(svc_state.get("degradationActive"), bool):
        raise DegradationOrchestrationError("Service state 'degradationActive' must be a boolean.")
    if not isinstance(svc_state.get("configuredDegraded"), bool):
        raise DegradationOrchestrationError("Service state 'configuredDegraded' must be a boolean.")
    runtime_override = svc_state.get("runtimeOverride")
    if runtime_override is not None and not isinstance(runtime_override, bool):
        raise DegradationOrchestrationError("Service state 'runtimeOverride' must be bool or null.")
    schedule_state = svc_state.get("scheduleState")
    if schedule_state not in {"disabled", "armed", "waiting", "degraded", "recovered"}:
        raise DegradationOrchestrationError(
            f"Service state 'scheduleState' is invalid: {schedule_state!r}."
        )
    holder = svc_state.get("activeExperimentId")
    if holder is not None:
        if not isinstance(holder, str) or not holder.strip():
            raise DegradationOrchestrationError("Service state 'activeExperimentId' must be a UUID or null.")
        try:
            UUID(holder.strip())
        except ValueError as exc:
            raise DegradationOrchestrationError(
                "Service state 'activeExperimentId' is not a valid UUID."
            ) from exc
    return svc_state


class InMemoryServiceControlClient:
    """In-memory `ServiceControlClient` adapter wrapping local `ServiceSimulator` objects."""

    def __init__(self, simulators: Mapping[str, Any]) -> None:
        self._simulators = dict(simulators)

    async def get_state(self, service_key: str) -> Dict[str, Any]:
        sim = self._simulators.get(service_key)
        if sim is None:
            raise ConnectionError(f"Service {service_key!r} simulator unavailable.")
        return {
            "version": PROTOCOL_VERSION,
            "ok": True,
            "action": "get_state",
            "state": sim.get_degradation_lease_state(),
        }

    async def activate(self, service_key: str, experiment_id: UUID) -> Dict[str, Any]:
        sim = self._simulators.get(service_key)
        if sim is None:
            raise ConnectionError(f"Service {service_key!r} simulator unavailable.")
        res = dict(sim.activate_experiment_degradation(experiment_id))
        res["version"] = PROTOCOL_VERSION
        return res

    async def restore(self, service_key: str, experiment_id: UUID) -> Dict[str, Any]:
        sim = self._simulators.get(service_key)
        if sim is None:
            raise ConnectionError(f"Service {service_key!r} simulator unavailable.")
        res = dict(sim.restore_experiment_degradation(experiment_id))
        res["version"] = PROTOCOL_VERSION
        return res


@dataclass
class _RunDegradationState:
    plan: DegradationPlan
    previous_degraded_active: bool
    previous_runtime_override: Optional[bool]
    activated: bool = False
    activation_attempted: bool = False
    restored: bool = False
    restoration_status: str = "pending"
    lease_held: bool = False
    cancelled: bool = False
    error: Optional[str] = None
    restore_error: Optional[str] = None
    restore_error_history: List[str] = field(default_factory=list)
    timer_task: Optional[asyncio.Task[None]] = None
    start_monotonic: Optional[float] = None


class DegradationOrchestrator:
    """Experiment-scoped coordinator managing service degradation schedules and leases."""

    def __init__(
        self,
        *,
        control_client: Optional[ServiceControlClient],
        registry: Any = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._control_client = control_client
        self._registry = registry
        self._clock = clock
        self._op_lock = asyncio.Lock()
        self._runs: Dict[UUID, _RunDegradationState] = {}
        self._unresolved: Dict[UUID, _RunDegradationState] = {}
        self._last_reconciliation_report: Optional[Dict[str, Any]] = None

    @property
    def has_control_client(self) -> bool:
        return self._control_client is not None

    @property
    def last_reconciliation_report(self) -> Optional[Dict[str, Any]]:
        return self._last_reconciliation_report

    def active_experiment_ids(self) -> Tuple[UUID, ...]:
        """Return experiment IDs currently tracked with active runs/timers."""
        return tuple(self._runs.keys())

    def unresolved_experiment_ids(self) -> Tuple[UUID, ...]:
        """Return experiment IDs whose service lease restoration failed and awaits retry."""
        return tuple(self._unresolved.keys())

    def unresolved_services(self) -> Dict[str, UUID]:
        """Return `{service_key: experiment_id}` for unresolved degradation leases."""
        return {
            state.plan.target_service: exp_id
            for exp_id, state in self._unresolved.items()
        }

    def snapshot_summary(self, experiment_id: UUID) -> Optional[Dict[str, Any]]:
        """Return sanitized orchestration metadata for an experiment summary."""
        state = self._runs.get(experiment_id) or self._unresolved.get(experiment_id)
        if state is None:
            return None
        return self._build_summary(state)

    def _build_summary(self, state: _RunDegradationState) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "targetService": state.plan.target_service,
            "scenarioKey": state.plan.scenario_key,
            "degradeAfterSeconds": state.plan.delay_seconds,
            "degradeDurationSeconds": state.plan.degrade_duration_seconds,
            "previousDegradedActive": state.previous_degraded_active,
            "activated": state.activated,
            "restored": state.restored,
            "restorationStatus": state.restoration_status,
        }
        if state.error is not None:
            payload["error"] = state.error
        if state.restore_error is not None:
            payload["restoreError"] = state.restore_error
        if state.restore_error_history:
            payload["restoreErrorHistory"] = list(state.restore_error_history)
        return payload

    def validate_plan(self, experiment: Any) -> Optional[DegradationPlan]:
        return resolve_degradation_plan(experiment, registry=self._registry)

    async def prepare(self, experiment: Any) -> Optional[DegradationPlan]:
        """Validate plan, ensure no duplicate/conflicting run or unresolved lease, and capture baseline."""
        plan = self.validate_plan(experiment)
        if plan is None:
            return None

        if self._control_client is None:
            raise DegradationOrchestrationError(
                "Internal service control authentication (SENTINELFLOW_INTERNAL_CONTROL_SECRET) "
                "is required for degraded_service and recovery experiments."
            )

        async with self._op_lock:
            if plan.experiment_id in self._runs:
                raise DegradationOrchestrationError(
                    f"Experiment {plan.experiment_id} degradation run is already prepared."
                )
            existing_other = [eid for eid in self._runs if eid != plan.experiment_id]
            if existing_other:
                raise DegradationOrchestrationError(
                    "Another experiment degradation orchestration is already active."
                )
            for unresolved_id, unresolved_state in self._unresolved.items():
                if unresolved_state.plan.target_service == plan.target_service:
                    raise DegradationOrchestrationError(
                        f"Service {plan.target_service!r} has an unresolved degradation lease "
                        f"from experiment {unresolved_id}; retry restoration before starting a new run."
                    )

            try:
                reply = await self._control_client.get_state(plan.target_service)
                validate_control_response(
                    reply,
                    expected_action="get_state",
                    expected_service_key=plan.target_service,
                )
            except DegradationOrchestrationError:
                raise
            except Exception as exc:
                raise DegradationOrchestrationError(
                    f"Failed to query baseline degradation state for {plan.target_service!r}: "
                    f"{type(exc).__name__}"
                ) from exc

            svc_state = validate_baseline_service_state(
                reply.get("state"),
                expected_service_key=plan.target_service,
            )
            holder = svc_state.get("activeExperimentId")
            if holder is not None and str(holder) != str(plan.experiment_id):
                raise DegradationOrchestrationError(
                    f"Service {plan.target_service!r} already holds a degradation lease for another experiment."
                )

            self._runs[plan.experiment_id] = _RunDegradationState(
                plan=plan,
                previous_degraded_active=bool(svc_state["degradationActive"]),
                previous_runtime_override=svc_state.get("runtimeOverride"),
                restored=False,
                restoration_status="pending",
            )
            return plan

    async def arm(
        self,
        experiment_id: UUID,
        *,
        start_monotonic: Optional[float] = None,
    ) -> None:
        """Activate immediately if delay == 0 and start monotonic schedule timers."""
        async with self._op_lock:
            state = self._runs.get(experiment_id)
            if state is None or state.cancelled:
                return
            plan = state.plan
            if start_monotonic is None:
                resolved_start = self._clock()
            else:
                if isinstance(start_monotonic, bool) or not isinstance(
                    start_monotonic, (int, float)
                ):
                    raise DegradationOrchestrationError(
                        "start_monotonic must be a finite non-negative number."
                    )
                resolved_start = float(start_monotonic)
                if not math.isfinite(resolved_start) or resolved_start < 0.0:
                    raise DegradationOrchestrationError(
                        "start_monotonic must be finite and >= 0."
                    )
            state.start_monotonic = resolved_start
            if plan.delay_seconds == 0.0:
                await self._activate_locked(state)
                if plan.degrade_duration_seconds is None:
                    return
                state.timer_task = asyncio.create_task(
                    self._run_schedule_loop(experiment_id, state),
                    name=f"degrade-timer-{experiment_id}",
                )
                return

            state.timer_task = asyncio.create_task(
                self._run_schedule_loop(experiment_id, state),
                name=f"degrade-timer-{experiment_id}",
            )

    async def _activate_locked(self, state: _RunDegradationState) -> None:
        if state.cancelled or self._control_client is None:
            return
        state.activation_attempted = True
        reply = await self._control_client.activate(
            state.plan.target_service, state.plan.experiment_id
        )
        validate_control_response(
            reply,
            expected_action="activate",
            expected_service_key=state.plan.target_service,
            expected_experiment_id=str(state.plan.experiment_id),
        )
        if not reply.get("ok"):
            code = reply.get("code", "CONTROL_ERROR")
            state.error = f"activate_failed: {code}"
            raise DegradationOrchestrationError(
                f"Failed to activate degradation on {state.plan.target_service!r}: {code}"
            )
        state.activated = True
        state.lease_held = True
        state.restored = False
        state.restoration_status = "pending"

    async def _restore_locked(self, state: _RunDegradationState) -> bool:
        def _record_restore_err(msg: str) -> None:
            state.restore_error = msg
            state.restoration_status = "failed"
            if msg not in state.restore_error_history:
                state.restore_error_history.append(msg)

        if self._control_client is None:
            if not state.activated and not state.lease_held and not state.activation_attempted:
                return False
            _record_restore_err("restore_failed: no_control_client")
            return False

        try:
            reply = await self._control_client.restore(
                state.plan.target_service, state.plan.experiment_id
            )
            validate_control_response(
                reply,
                expected_action="restore",
                expected_service_key=state.plan.target_service,
                expected_experiment_id=str(state.plan.experiment_id),
            )
        except Exception as exc:
            _record_restore_err(f"restore_failed: {type(exc).__name__}")
            return False

        if not reply.get("ok"):
            code = reply.get("code", "CONTROL_ERROR")
            _record_restore_err(f"restore_failed: {code}")
            return False

        state.lease_held = False
        state.restored = True
        state.restoration_status = "restored"
        return True

    async def _run_schedule_loop(
        self, experiment_id: UUID, state: _RunDegradationState
    ) -> None:
        plan = state.plan
        t0 = state.start_monotonic if state.start_monotonic is not None else self._clock()
        try:
            if plan.delay_seconds > 0.0:
                await self._sleep_until(t0 + plan.delay_seconds, state)
                async with self._op_lock:
                    if state.cancelled:
                        return
                    try:
                        await self._activate_locked(state)
                    except Exception as exc:
                        state.error = f"activate_failed: {type(exc).__name__}"
                        return

            if plan.degrade_duration_seconds is not None:
                expire_at = t0 + plan.delay_seconds + plan.degrade_duration_seconds
                await self._sleep_until(expire_at, state)
                async with self._op_lock:
                    if state.cancelled or not state.lease_held:
                        return
                    await self._restore_locked(state)
        except asyncio.CancelledError:
            raise

    async def _sleep_until(self, deadline: float, state: _RunDegradationState) -> None:
        while not state.cancelled:
            remaining = deadline - self._clock()
            if remaining <= 0.0:
                return
            await asyncio.sleep(min(remaining, 0.2))

    async def cleanup(self, experiment_id: UUID) -> Optional[Dict[str, Any]]:
        """Cancel pending timers, positively attempt restoration, and clear run tracking."""
        state = self._runs.get(experiment_id)
        if state is None:
            unresolved = self._unresolved.get(experiment_id)
            return self._build_summary(unresolved) if unresolved is not None else None

        state.cancelled = True
        timer = state.timer_task
        state.timer_task = None
        if timer is not None and not timer.done() and asyncio.current_task() is not timer:
            timer.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await timer

        async with self._op_lock:
            state = self._runs.get(experiment_id)
            if state is None:
                unresolved = self._unresolved.get(experiment_id)
                return self._build_summary(unresolved) if unresolved is not None else None

            if (
                state.lease_held
                or state.activation_attempted
                or (state.activated and not state.restored)
            ):
                ok = await self._restore_locked(state)
                if ok:
                    self._unresolved.pop(experiment_id, None)
                    self._runs.pop(experiment_id, None)
                else:
                    self._runs.pop(experiment_id, None)
                    self._unresolved[experiment_id] = state
            else:
                state.restored = True
                state.restoration_status = "restored"
                self._runs.pop(experiment_id, None)
            return self._build_summary(state)

    async def retry_restoration(self, experiment_id: UUID) -> Dict[str, Any]:
        """Retry restoration for an unresolved lease, preserving error history on failure."""
        async with self._op_lock:
            state = self._unresolved.get(experiment_id) or self._runs.get(experiment_id)
            if state is None:
                raise DegradationOrchestrationError(
                    f"No unresolved degradation lease tracked for experiment {experiment_id}."
                )
            ok = await self._restore_locked(state)
            if ok:
                self._unresolved.pop(experiment_id, None)
            else:
                self._unresolved[experiment_id] = state
            return self._build_summary(state)

    async def reconcile_orphaned_leases(
        self,
        *,
        repository: Any = None,
    ) -> Dict[str, Any]:
        """Inspect all five services on startup and restore only confirmed orphaned leases."""
        if self._control_client is None:
            report: Dict[str, Any] = {
                "status": "skipped_no_control_client",
                "restored": [],
                "activePreserved": [],
                "unresolved": [],
                "idle": [],
            }
            self._last_reconciliation_report = report
            return report

        restored_list: List[Dict[str, str]] = []
        preserved_list: List[Dict[str, str]] = []
        unresolved_list: List[Dict[str, str]] = []
        idle_list: List[str] = []

        async with self._op_lock:
            for service_key in CANONICAL_SERVICE_KEYS:
                try:
                    reply = await self._control_client.get_state(service_key)
                    validate_control_response(
                        reply,
                        expected_action="get_state",
                        expected_service_key=service_key,
                    )
                    svc_state = validate_baseline_service_state(
                        reply.get("state"),
                        expected_service_key=service_key,
                    )
                except Exception as exc:
                    reason = f"get_state_failed: {type(exc).__name__}"
                    unresolved_list.append({"serviceKey": service_key, "reason": reason})
                    logger.warning(
                        "Startup lease reconciliation could not query service=%s reason=%s",
                        service_key,
                        reason,
                    )
                    continue

                holder = svc_state.get("activeExperimentId")
                if holder is None:
                    idle_list.append(service_key)
                    continue

                holder_uuid = UUID(str(holder))
                get_by_id = getattr(repository, "get_by_id", None)
                if repository is None or not callable(get_by_id):
                    reason = "persistence_unavailable_for_ownership_check"
                    unresolved_list.append(
                        {
                            "serviceKey": service_key,
                            "experimentId": str(holder_uuid),
                            "reason": reason,
                        }
                    )
                    self._record_unresolved_orphan_locked(
                        service_key=service_key,
                        experiment_id=holder_uuid,
                        previous_degraded_active=bool(svc_state["degradationActive"]),
                        previous_runtime_override=svc_state.get("runtimeOverride"),
                        error=reason,
                    )
                    continue

                try:
                    exp_record = await get_by_id(holder_uuid)
                except Exception as exc:
                    reason = f"ownership_lookup_failed: {type(exc).__name__}"
                    unresolved_list.append(
                        {
                            "serviceKey": service_key,
                            "experimentId": str(holder_uuid),
                            "reason": reason,
                        }
                    )
                    self._record_unresolved_orphan_locked(
                        service_key=service_key,
                        experiment_id=holder_uuid,
                        previous_degraded_active=bool(svc_state["degradationActive"]),
                        previous_runtime_override=svc_state.get("runtimeOverride"),
                        error=reason,
                    )
                    continue

                if (
                    exp_record is not None
                    and getattr(exp_record, "status", None) in ACTIVE_EXPERIMENT_STATUSES
                ):
                    preserved_list.append(
                        {"serviceKey": service_key, "experimentId": str(holder_uuid)}
                    )
                    continue

                # Confirmed orphaned: restore and persist summary note if repository supports merge_summary.
                try:
                    restore_reply = await self._control_client.restore(service_key, holder_uuid)
                    validate_control_response(
                        restore_reply,
                        expected_action="restore",
                        expected_service_key=service_key,
                        expected_experiment_id=str(holder_uuid),
                    )
                except Exception as exc:
                    reason = f"restore_failed: {type(exc).__name__}"
                    unresolved_list.append(
                        {
                            "serviceKey": service_key,
                            "experimentId": str(holder_uuid),
                            "reason": reason,
                        }
                    )
                    self._record_unresolved_orphan_locked(
                        service_key=service_key,
                        experiment_id=holder_uuid,
                        previous_degraded_active=bool(svc_state["degradationActive"]),
                        previous_runtime_override=svc_state.get("runtimeOverride"),
                        error=reason,
                    )
                    continue

                if not restore_reply.get("ok"):
                    reason = f"restore_failed: {restore_reply.get('code', 'CONTROL_ERROR')}"
                    unresolved_list.append(
                        {
                            "serviceKey": service_key,
                            "experimentId": str(holder_uuid),
                            "reason": reason,
                        }
                    )
                    self._record_unresolved_orphan_locked(
                        service_key=service_key,
                        experiment_id=holder_uuid,
                        previous_degraded_active=bool(svc_state["degradationActive"]),
                        previous_runtime_override=svc_state.get("runtimeOverride"),
                        error=reason,
                    )
                    continue

                self._unresolved.pop(holder_uuid, None)
                restored_list.append(
                    {"serviceKey": service_key, "experimentId": str(holder_uuid)}
                )
                logger.info(
                    "Startup reconciliation restored orphaned lease service=%s experiment_id=%s",
                    service_key,
                    holder_uuid,
                )

            overall_status = (
                "reconciled_with_unresolved" if unresolved_list else "reconciled"
            )
            report = {
                "status": overall_status,
                "restored": restored_list,
                "activePreserved": preserved_list,
                "unresolved": unresolved_list,
                "idle": idle_list,
            }
            self._last_reconciliation_report = report
            return report

    def _record_unresolved_orphan_locked(
        self,
        *,
        service_key: str,
        experiment_id: UUID,
        previous_degraded_active: bool,
        previous_runtime_override: Optional[bool],
        error: str,
    ) -> None:
        existing = self._unresolved.get(experiment_id)
        if existing is not None:
            existing.restore_error = error
            existing.restoration_status = "failed"
            if error not in existing.restore_error_history:
                existing.restore_error_history.append(error)
            return
        self._unresolved[experiment_id] = _RunDegradationState(
            plan=DegradationPlan(
                experiment_id=experiment_id,
                scenario_key="degraded_service",
                target_service=service_key,
                delay_seconds=0.0,
                degrade_duration_seconds=None,
                total_duration_seconds=1,
            ),
            previous_degraded_active=previous_degraded_active,
            previous_runtime_override=previous_runtime_override,
            activated=True,
            activation_attempted=True,
            restored=False,
            restoration_status="failed",
            lease_held=True,
            restore_error=error,
            restore_error_history=[error],
        )
