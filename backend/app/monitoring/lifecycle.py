"""In-process experiment lifecycle orchestration with managed Locust supervision.

Coordinates `ExperimentRepository`, `MonitoringCollector`, `MetricPersistenceSink`,
and a `LocustRunner` child-process manager:
- `running` is recorded only after both collector startup and Locust runner
  startup confirmation succeed (`runner_id` persisted).
- Natural runner completion (`exit_code == 0`) finalizes to `completed` (or
  `incomplete` when evidence was lost).
- Operator-initiated stop finalizes to `cancelled` (or `incomplete` when
  evidence was lost), and is idempotent on queued/terminal experiments.
- Unexpected runner failure, startup failure, restart recovery, and backend
  shutdown finalize to `failed` while preserving partial evidence metadata.
"""
from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass, replace
import math
from pathlib import Path
import time
from typing import Any, Callable, Dict, Optional, Set
from uuid import UUID

from .degradation import DegradationOrchestrator

from .models import ACTIVE_EXPERIMENT_STATUSES, TERMINAL_EXPERIMENT_STATUSES, PersistenceStatus
from .repositories import (
    ActiveExperimentConflictError,
    ExperimentNotFoundError,
    InvalidExperimentTransitionError,
)
from .runner import DEFAULT_LOCUSTFILE_PATH, LocustRunSpec, LocustRunner, ManagedRunnerProcess


class ExperimentLifecycleStartupError(Exception):
    """Raised after startup cleanup has attempted to finalize a failed run."""


class SharedExperimentEpochError(RuntimeError):
    """Raised when a degradation experiment cannot establish the shared Locust epoch."""


class ExperimentLifecycleStopError(Exception):
    """Raised after shutdown cleanup has attempted to finalize a failed run."""


@dataclass(frozen=True)
class _EvidenceSnapshot:
    incomplete: bool
    dropped_count: int
    rejected_count: int
    last_error: Optional[str]


def _failure_reason(context: str, exc: BaseException) -> str:
    """Return a stable, non-sensitive failure reason for experiment history."""
    return f"{context}: {type(exc).__name__}"


def _require_shared_epoch_monotonic(proc: ManagedRunnerProcess) -> float:
    """Require a valid finite monotonic epoch captured from the Locust child process."""
    raw_epoch = getattr(proc, "shared_epoch_monotonic", None)
    if isinstance(raw_epoch, bool) or not isinstance(raw_epoch, (int, float)):
        raise SharedExperimentEpochError(
            "Shared Locust experiment epoch could not be established."
        )
    epoch = float(raw_epoch)
    if not math.isfinite(epoch) or epoch < 0.0:
        raise SharedExperimentEpochError(
            "Shared Locust experiment epoch is invalid or non-finite."
        )
    return epoch


class ExperimentLifecycle:
    """Coordinate experiment records, monitoring collector, and managed Locust runner."""

    def __init__(
        self,
        *,
        repository: Any,
        collector: Any,
        persistence_sink: Any,
        runner: LocustRunner,
        degradation_orchestrator: Optional[DegradationOrchestrator] = None,
        gateway_base_url: str = "http://127.0.0.1:8000",
        locustfile_path: Optional[Path] = None,
        clock: Callable[[], float] = time.monotonic,
        controller_integration: Optional[Any] = None,
        outcome_tracker: Optional[Any] = None,
    ) -> None:
        if runner is None or not callable(getattr(runner, "start", None)):
            raise ValueError("runner must provide a callable start method")
        self._repository = repository
        self._collector = collector
        self._persistence_sink = persistence_sink
        self._runner = runner
        self._degradation_orchestrator = degradation_orchestrator
        self._gateway_base_url = gateway_base_url.rstrip("/")
        self._locustfile_path = locustfile_path or DEFAULT_LOCUSTFILE_PATH
        self._clock = clock
        self._controller_integration = controller_integration
        self._outcome_tracker = outcome_tracker
        self._lock = asyncio.Lock()
        self._active_experiment_id: Optional[UUID] = None
        self._active_process: Optional[ManagedRunnerProcess] = None
        self._supervisor_task: Optional[asyncio.Task[None]] = None
        self._stop_requested_ids: Set[UUID] = set()

    @property
    def active_experiment_id(self) -> Optional[UUID]:
        return self._active_experiment_id

    @property
    def active_runner_id(self) -> Optional[str]:
        if self._active_process is None:
            return None
        return self._active_process.runner_id

    def _pop_request_outcomes(
        self, experiment_id: UUID, *, complete: bool
    ) -> Optional[Dict[str, Any]]:
        if self._outcome_tracker is None:
            return None
        pop_fn = getattr(self._outcome_tracker, "pop_experiment", None)
        snap_fn = getattr(self._outcome_tracker, "snapshot", None)
        outcomes = pop_fn(experiment_id) if callable(pop_fn) else (snap_fn(experiment_id) if callable(snap_fn) else None)
        if outcomes is None:
            return None
        return outcomes.to_dict(complete=complete)

    def _has_live_process(self) -> bool:
        return (
            self._active_process is not None
            and self._active_process.returncode is None
        )

    async def start(self, experiment_id: UUID) -> Any:
        """Start collector and confirm Locust startup before marking experiment running."""
        async with self._lock:
            current = await self._require_experiment(experiment_id)
            collector_active_id = getattr(self._collector, "active_experiment_id", None)
            if (
                current.status == "running"
                and self._active_experiment_id == experiment_id
                and self._has_live_process()
                and collector_active_id == experiment_id
                and bool(getattr(self._collector, "running", False))
            ):
                return current
            if current.status != "queued":
                raise InvalidExperimentTransitionError(
                    f"Cannot start experiment in {current.status!r} status"
                )

            active = await self._repository.get_active()
            if active is not None and active.id != experiment_id:
                raise ActiveExperimentConflictError("Another experiment is already active.")
            if bool(getattr(self._collector, "running", False)) or self._has_live_process():
                raise ActiveExperimentConflictError("Another experiment runner is already active.")

            spec = LocustRunSpec.from_experiment(
                current,
                gateway_base_url=self._gateway_base_url,
                locustfile_path=self._locustfile_path,
            )

            await self._repository.transition_status(experiment_id, "starting")
            collector_started = False
            controller_registered = False
            proc: Optional[ManagedRunnerProcess] = None
            try:
                plan = None
                if self._degradation_orchestrator is not None:
                    plan = await self._degradation_orchestrator.prepare(current)

                if self._controller_integration is not None:
                    try:
                        self._controller_integration.register_experiment_explicit(
                            experiment_id,
                            current.policy_mode,
                        )
                        controller_registered = True
                    except Exception:
                        pass

                if self._outcome_tracker is not None:
                    begin_outcomes = getattr(self._outcome_tracker, "begin_experiment", None)
                    if callable(begin_outcomes):
                        begin_outcomes(experiment_id)

                await self._collector.start(experiment_id)
                collector_started = True
                if self._collector is not None and (
                    getattr(self._collector, "active_experiment_id", None) != experiment_id
                    or not bool(getattr(self._collector, "running", False))
                ):
                    raise RuntimeError("collector did not remain active after startup")

                proc = await self._runner.start(spec)
                if not getattr(proc, "runner_id", None) or proc.returncode is not None:
                    raise RuntimeError("runner did not remain active after startup")

                if self._degradation_orchestrator is not None and plan is not None:
                    epoch = _require_shared_epoch_monotonic(proc)
                    await self._degradation_orchestrator.arm(
                        experiment_id,
                        start_monotonic=epoch,
                    )

                updated = await self._transition_to_running_with_timeout_recovery(
                    experiment_id,
                    proc,
                )
                self._stop_requested_ids.discard(experiment_id)
                self._active_experiment_id = experiment_id
                self._active_process = proc
                self._supervisor_task = asyncio.create_task(
                    self._supervise_process(experiment_id, proc),
                    name=f"experiment-supervisor-{experiment_id}",
                )
                return updated
            except Exception as exc:
                if proc is not None:
                    await self._terminate_process_safely(proc)
                degradation_summary = await self._cleanup_degradation_safely(experiment_id)
                if (
                    collector_started
                    or getattr(self._collector, "active_experiment_id", None) == experiment_id
                ):
                    await self._stop_collector_safely()
                if controller_registered or self._active_experiment_id == experiment_id:
                    self._clear_active_state(experiment_id)
                fail_outcomes = self._pop_request_outcomes(experiment_id, complete=False)
                fail_summary: Dict[str, Any] = {}
                if degradation_summary is not None:
                    fail_summary["degradation"] = degradation_summary
                if fail_outcomes is not None:
                    fail_summary["requestOutcomes"] = fail_outcomes
                await self._mark_failed_safely(
                    experiment_id,
                    failure_reason=_failure_reason("experiment_start_failed", exc),
                    summary=fail_summary or None,
                )
                if isinstance(exc, SharedExperimentEpochError):
                    raise ExperimentLifecycleStartupError(str(exc)) from exc
                raise ExperimentLifecycleStartupError("Experiment startup failed.") from exc

    async def stop(self, experiment_id: UUID) -> Any:
        """Stop runner + collector and finalize an operator-stopped experiment idempotently."""
        async with self._lock:
            current = await self._require_experiment(experiment_id)
            if current.status in TERMINAL_EXPERIMENT_STATUSES or current.status == "queued":
                return current

            self._stop_requested_ids.add(experiment_id)
            proc = (
                self._active_process
                if self._active_experiment_id == experiment_id
                else None
            )
            sup_task = (
                self._supervisor_task
                if self._active_experiment_id == experiment_id
                else None
            )
            collector_active_id = getattr(self._collector, "active_experiment_id", None)

            if current.status == "starting":
                exit_code = (
                    await self._terminate_process_safely(proc)
                    if proc is not None
                    else None
                )
                await self._cancel_supervisor_safely(sup_task)
                degradation_summary = await self._cleanup_degradation_safely(experiment_id)
                await self._stop_collector_safely()
                self._clear_active_state(experiment_id)
                evidence = self._evidence_for(experiment_id)
                target_status = "incomplete" if evidence.incomplete else "cancelled"
                summary_payload: Dict[str, Any] = {
                    "stoppedBy": "operator",
                    "stoppedDuring": "starting",
                    "exitCode": exit_code,
                }
                if degradation_summary is not None:
                    summary_payload["degradation"] = degradation_summary
                outcomes = self._pop_request_outcomes(
                    experiment_id, complete=not evidence.incomplete
                )
                if outcomes is not None:
                    summary_payload["requestOutcomes"] = outcomes
                return await self._repository.transition_status(
                    experiment_id,
                    target_status,
                    runner_id=proc.runner_id if proc is not None else current.runner_id,
                    summary=summary_payload,
                    evidence_incomplete=evidence.incomplete,
                    dropped_count=evidence.dropped_count,
                    rejected_count=evidence.rejected_count,
                    last_error=evidence.last_error,
                )

            if current.status == "running":
                current = await self._repository.transition_status(experiment_id, "stopping")
            if current.status != "stopping":
                raise InvalidExperimentTransitionError(
                    f"Cannot stop experiment in {current.status!r} status"
                )

            if proc is None and collector_active_id != experiment_id:
                degradation_summary = await self._cleanup_degradation_safely(experiment_id)
                return await self._fail_after_interruption(
                    experiment_id,
                    "experiment_runner_not_active",
                    summary=(
                        {"degradation": degradation_summary}
                        if degradation_summary is not None
                        else None
                    ),
                )

            try:
                exit_code = (
                    await self._terminate_process_safely(proc)
                    if proc is not None
                    else None
                )
                await self._cancel_supervisor_safely(sup_task)
                degradation_summary = await self._cleanup_degradation_safely(experiment_id)
                await self._collector.stop()
                finish_controller = getattr(
                    self._controller_integration, "finish_experiment", None
                )
                if callable(finish_controller):
                    with contextlib.suppress(Exception):
                        await finish_controller(experiment_id)
                self._clear_active_state(experiment_id)
                evidence = self._evidence_for(experiment_id)
                target_status = "incomplete" if evidence.incomplete else "cancelled"
                runner_id = proc.runner_id if proc is not None else current.runner_id
                stop_summary: Dict[str, Any] = {
                    "stoppedBy": "operator",
                    "runnerId": runner_id,
                    "exitCode": exit_code,
                }
                if degradation_summary is not None:
                    stop_summary["degradation"] = degradation_summary
                outcomes = self._pop_request_outcomes(
                    experiment_id, complete=not evidence.incomplete
                )
                if outcomes is not None:
                    stop_summary["requestOutcomes"] = outcomes
                return await self._repository.transition_status(
                    experiment_id,
                    target_status,
                    runner_id=runner_id,
                    summary=stop_summary,
                    evidence_incomplete=evidence.incomplete,
                    dropped_count=evidence.dropped_count,
                    rejected_count=evidence.rejected_count,
                    last_error=evidence.last_error,
                )
            except Exception as exc:
                if proc is not None:
                    await self._terminate_process_safely(proc)
                await self._cancel_supervisor_safely(sup_task)
                degradation_summary = await self._cleanup_degradation_safely(experiment_id)
                await self._stop_collector_safely()
                self._clear_active_state(experiment_id)
                await self._mark_failed_safely(
                    experiment_id,
                    failure_reason=_failure_reason("experiment_stop_failed", exc),
                    summary=(
                        {"degradation": degradation_summary}
                        if degradation_summary is not None
                        else None
                    ),
                )
                raise ExperimentLifecycleStopError("Experiment stop failed.") from exc

    async def _supervise_process(
        self, experiment_id: UUID, proc: ManagedRunnerProcess
    ) -> None:
        """Watch child process exit for natural completion or unexpected crash."""
        try:
            exit_code = await proc.wait()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            async with self._lock:
                if experiment_id in self._stop_requested_ids or self._active_process is not proc:
                    return
                degradation_summary = await self._cleanup_degradation_safely(experiment_id)
                await self._stop_collector_safely()
                self._clear_active_state(experiment_id)
                await self._mark_failed_safely(
                    experiment_id,
                    failure_reason=_failure_reason("experiment_runner_wait_failed", exc),
                    summary=(
                        {"degradation": degradation_summary}
                        if degradation_summary is not None
                        else None
                    ),
                )
            return

        async with self._lock:
            if experiment_id in self._stop_requested_ids or self._active_process is not proc:
                return
            finalization_error = None
            if exit_code == 0:
                # Close the enforcement boundary before any remote cleanup or
                # persistence awaits; pending writes may still finish.
                begin_finalization = getattr(
                    self._controller_integration, "begin_finalization", None
                )
                if callable(begin_finalization):
                    try:
                        begin_finalization(experiment_id)
                    except Exception as exc:
                        finalization_error = _failure_reason("controller_finalization_failed", exc)
                        with contextlib.suppress(Exception):
                            self._controller_integration.close_experiment(experiment_id)
            current = await self._repository.get_by_id(experiment_id)
            if (
                current is None
                or current.status in TERMINAL_EXPERIMENT_STATUSES
                or current.status == "stopping"
            ):
                await self._cleanup_degradation_safely(experiment_id)
                await self._stop_collector_safely()
                self._clear_active_state(experiment_id)
                return

            degradation_summary = await self._cleanup_degradation_safely(experiment_id)
            if exit_code == 0:
                # Only a successful natural runner exit drains evidence.
                # Operator stop, startup failure and runner crash remain fail-closed.
                finish_collector = getattr(self._collector, "finish_experiment", None)
                if callable(finish_collector):
                    try:
                        await finish_collector()
                    except Exception as exc:
                        finalization_error = _failure_reason("collector_finalization_failed", exc)
                        await self._stop_collector_safely()
                else:
                    # Legacy stop() is best-effort cleanup, not an evidence-drain
                    # contract. Preserve its existing semantics and use the
                    # collector/sink evidence snapshot to determine completeness.
                    await self._stop_collector_safely()
                finish_controller = getattr(
                    self._controller_integration, "finish_experiment", None
                )
                if callable(finish_controller):
                    try:
                        await finish_controller(experiment_id)
                    except Exception as exc:
                        finalization_error = _failure_reason("controller_finalization_failed", exc)
                try:
                    if not await self._wait_for_metric_evidence(experiment_id):
                        finalization_error = "Metric evidence remained buffered at finalization."
                except Exception as exc:
                    finalization_error = _failure_reason("metric_finalization_failed", exc)
            else:
                await self._stop_collector_safely()
            self._clear_active_state(experiment_id)
            evidence = self._evidence_for(experiment_id)
            if finalization_error:
                evidence = replace(
                    evidence, incomplete=True, last_error=finalization_error
                )
            stats_fn = getattr(self._collector, "stats", None)
            stats = stats_fn() if callable(stats_fn) else None
            summary_payload: Dict[str, Any] = {
                "runnerId": proc.runner_id,
                "exitCode": exit_code,
                "stoppedBy": "runner",
            }
            if stats is not None:
                summary_payload["cyclesCompleted"] = getattr(stats, "cycles_completed", 0)
                summary_payload["rowsSubmitted"] = getattr(stats, "rows_submitted", 0)
            if degradation_summary is not None:
                summary_payload["degradation"] = degradation_summary
            outcomes = self._pop_request_outcomes(
                experiment_id, complete=(exit_code == 0 and not evidence.incomplete)
            )
            if outcomes is not None:
                summary_payload["requestOutcomes"] = outcomes

            if exit_code == 0:
                target_status = "incomplete" if evidence.incomplete else "completed"
                await self._repository.transition_status(
                    experiment_id,
                    target_status,
                    runner_id=proc.runner_id,
                    summary=summary_payload,
                    evidence_incomplete=evidence.incomplete,
                    dropped_count=evidence.dropped_count,
                    rejected_count=evidence.rejected_count,
                    last_error=evidence.last_error,
                )
                return

            await self._repository.transition_status(
                experiment_id,
                "failed",
                runner_id=proc.runner_id,
                summary=summary_payload,
                failure_reason=f"runner_exited_nonzero: code_{exit_code}",
                evidence_incomplete=evidence.incomplete,
                dropped_count=evidence.dropped_count,
                rejected_count=evidence.rejected_count,
                last_error=evidence.last_error,
            )

    async def recover_interrupted(self) -> Optional[Any]:
        """Finalize any persisted active run left behind by a prior crashed process."""
        get_active = getattr(self._repository, "get_active", None)
        if not callable(get_active):
            return None
        async with self._lock:
            return await self._recover_interrupted_locked(get_active)

    async def retry_restoration(self, experiment_id: UUID) -> Dict[str, Any]:
        """Retry restoration of an unresolved service lease without changing experiment outcome."""
        if self._degradation_orchestrator is None:
            raise RuntimeError("DegradationOrchestrator is not configured.")
        async with self._lock:
            deg_summary = await self._degradation_orchestrator.retry_restoration(experiment_id)
            merge_fn = getattr(self._repository, "merge_summary", None)
            if callable(merge_fn):
                await merge_fn(experiment_id, {"degradation": deg_summary})
            return deg_summary

    async def reconcile_service_leases(self) -> Optional[Dict[str, Any]]:
        """Reconcile service-side leases against persisted experiment ownership on startup."""
        if self._degradation_orchestrator is None:
            return None
        async with self._lock:
            report = await self._degradation_orchestrator.reconcile_orphaned_leases(
                repository=self._repository
            )
            merge_fn = getattr(self._repository, "merge_summary", None)
            if callable(merge_fn):
                for entry in report.get("restored", []):
                    raw_id = entry.get("experimentId")
                    if not raw_id:
                        continue
                    with contextlib.suppress(Exception):
                        exp_uuid = UUID(str(raw_id))
                        exp = await self._repository.get_by_id(exp_uuid)
                        if exp is not None:
                            prev_deg = dict((exp.summary or {}).get("degradation") or {})
                            prev_deg.update(
                                {
                                    "targetService": entry.get("serviceKey"),
                                    "restored": True,
                                    "restorationStatus": "restored",
                                    "reconciledOnStartup": True,
                                }
                            )
                            await merge_fn(exp_uuid, {"degradation": prev_deg})
            return report

    async def shutdown(self) -> Optional[Any]:
        """Terminate child runner, stop collector, and finalize interrupted run on shutdown."""
        async with self._lock:
            experiment_id = self._active_experiment_id or getattr(
                self._collector, "active_experiment_id", None
            )
            proc = self._active_process
            sup_task = self._supervisor_task
            if not isinstance(experiment_id, UUID):
                get_active = getattr(self._repository, "get_active", None)
                if not callable(get_active):
                    return None
                return await self._recover_interrupted_locked(get_active)

            self._stop_requested_ids.add(experiment_id)
            if proc is not None:
                await self._terminate_process_safely(proc)
            await self._cancel_supervisor_safely(sup_task)
            degradation_summary = await self._cleanup_degradation_safely(experiment_id)
            await self._stop_collector_safely()
            finish_controller = getattr(
                self._controller_integration, "finish_experiment", None
            )
            if callable(finish_controller):
                with contextlib.suppress(Exception):
                    await finish_controller(experiment_id)
            self._clear_active_state(experiment_id)
            shutdown_outcomes = self._pop_request_outcomes(experiment_id, complete=False)
            shutdown_summary: Dict[str, Any] = {}
            if degradation_summary is not None:
                shutdown_summary["degradation"] = degradation_summary
            if shutdown_outcomes is not None:
                shutdown_summary["requestOutcomes"] = shutdown_outcomes
            return await self._fail_after_interruption(
                experiment_id,
                "application_shutdown_before_experiment_finalized",
                summary=shutdown_summary or None,
            )

    async def _recover_interrupted_locked(self, get_active: Any) -> Optional[Any]:
        active = await get_active()
        if active is None or active.status not in ACTIVE_EXPERIMENT_STATUSES:
            return None
        if (
            active.id == self._active_experiment_id
            and self._has_live_process()
            and active.id == getattr(self._collector, "active_experiment_id", None)
            and bool(getattr(self._collector, "running", False))
        ):
            return active
        return await self._fail_after_interruption(
            active.id,
            "application_restarted_before_experiment_finalized",
        )

    async def _transition_to_running_with_timeout_recovery(
        self,
        experiment_id: UUID,
        proc: ManagedRunnerProcess,
    ) -> Any:
        try:
            return await self._repository.transition_status(
                experiment_id,
                "running",
                runner_id=proc.runner_id,
            )
        except TimeoutError:
            persisted = await self._repository.get_by_id(experiment_id)
            if persisted is None:
                raise RuntimeError("Experiment record missing after running transition timeout.")
            if persisted.status == "running" and getattr(persisted, "runner_id", None) == proc.runner_id:
                return persisted
            if persisted.status == "starting":
                return await self._repository.transition_status(
                    experiment_id,
                    "running",
                    runner_id=proc.runner_id,
                )
            raise RuntimeError(
                f"Cannot retry running transition from persisted status {persisted.status!r}."
            )

    def _clear_active_state(self, experiment_id: UUID) -> None:
        if self._controller_integration is not None:
            try:
                self._controller_integration.close_experiment(experiment_id)
            except Exception:
                pass
        if self._active_experiment_id == experiment_id:
            self._active_experiment_id = None
            self._active_process = None
            self._supervisor_task = None

    async def _require_experiment(self, experiment_id: UUID) -> Any:
        record = await self._repository.get_by_id(experiment_id)
        if record is None:
            raise ExperimentNotFoundError(str(experiment_id))
        return record

    async def _terminate_process_safely(self, proc: ManagedRunnerProcess) -> Optional[int]:
        try:
            return await proc.terminate()
        except Exception:
            return getattr(proc, "returncode", None)

    async def _cancel_supervisor_safely(self, task: Optional[asyncio.Task[None]]) -> None:
        if task is None or task.done():
            return
        if asyncio.current_task() is task:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task

    async def _cleanup_degradation_safely(
        self, experiment_id: UUID
    ) -> Optional[Dict[str, Any]]:
        if self._degradation_orchestrator is None:
            return None
        try:
            return await self._degradation_orchestrator.cleanup(experiment_id)
        except Exception as exc:
            return {"restoreError": f"cleanup_failed: {type(exc).__name__}"}

    async def _stop_collector_safely(self) -> None:
        try:
            await self._collector.stop()
        except Exception:
            pass

    async def _mark_failed_safely(
        self,
        experiment_id: UUID,
        *,
        failure_reason: str,
        summary: Optional[Dict[str, Any]] = None,
    ) -> Optional[Any]:
        try:
            return await self._fail_after_interruption(
                experiment_id, failure_reason, summary=summary
            )
        except Exception:
            return None

    async def _fail_after_interruption(
        self,
        experiment_id: UUID,
        failure_reason: str,
        *,
        summary: Optional[Dict[str, Any]] = None,
    ) -> Any:
        current = await self._require_experiment(experiment_id)
        if current.status in TERMINAL_EXPERIMENT_STATUSES:
            return current
        evidence = self._evidence_for(experiment_id)
        return await self._repository.transition_status(
            experiment_id,
            "failed",
            summary=summary,
            failure_reason=failure_reason,
            evidence_incomplete=evidence.incomplete,
            dropped_count=evidence.dropped_count,
            rejected_count=evidence.rejected_count,
            last_error=evidence.last_error,
        )

    async def _wait_for_metric_evidence(self, experiment_id: UUID) -> bool:
        """Wait for the existing sink worker, never start a competing flush."""
        status_fn = getattr(self._persistence_sink, "status_for_experiment", None)
        if not callable(status_fn):
            return True
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 5.0
        while status_fn(experiment_id).buffer_size > 0:
            remaining = deadline - loop.time()
            if remaining <= 0:
                return False
            await asyncio.sleep(min(0.05, remaining))
        return True

    def _evidence_for(self, experiment_id: UUID) -> _EvidenceSnapshot:
        collector_incomplete_fn = getattr(self._collector, "is_experiment_incomplete", None)
        collector_incomplete = (
            bool(collector_incomplete_fn(experiment_id))
            if callable(collector_incomplete_fn)
            else False
        )

        status_fn = getattr(self._persistence_sink, "status_for_experiment", None)
        if callable(status_fn):
            status = status_fn(experiment_id)
        else:
            status = self._persistence_sink.status()
        if not isinstance(status, PersistenceStatus):
            raise RuntimeError("persistence sink returned an invalid status")
        return _EvidenceSnapshot(
            incomplete=collector_incomplete or status.evidence_incomplete,
            dropped_count=status.dropped_count,
            rejected_count=status.rejected_count,
            last_error=status.last_error,
        )
