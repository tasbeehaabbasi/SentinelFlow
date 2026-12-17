"""In-process experiment lifecycle orchestration for collector-backed runs.

This is the M5 foundation only: it owns experiment status transitions and the
monitoring collector lifecycle.  It deliberately does not launch Locust or
invent a runner identifier.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Optional
from uuid import UUID

from .models import ACTIVE_EXPERIMENT_STATUSES, TERMINAL_EXPERIMENT_STATUSES, PersistenceStatus
from .repositories import (
    ActiveExperimentConflictError,
    ExperimentNotFoundError,
    InvalidExperimentTransitionError,
)


class ExperimentLifecycleStartupError(Exception):
    """Raised after startup cleanup has attempted to finalize a failed run."""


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


class ExperimentLifecycle:
    """Coordinate experiment records with one injected monitoring collector.

    The repository remains the authority for legal transitions and active-run
    conflicts.  The local lock prevents same-process start/stop races while the
    collector is being changed.
    """

    def __init__(self, *, repository: Any, collector: Any, persistence_sink: Any) -> None:
        self._repository = repository
        self._collector = collector
        self._persistence_sink = persistence_sink
        self._lock = asyncio.Lock()

    async def start(self, experiment_id: UUID) -> Any:
        """Confirm collector startup, then mark one queued experiment running."""
        async with self._lock:
            current = await self._require_experiment(experiment_id)
            active_id = getattr(self._collector, "active_experiment_id", None)
            if (
                current.status == "running"
                and active_id == experiment_id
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
            if bool(getattr(self._collector, "running", False)):
                raise ActiveExperimentConflictError("Monitoring collector is already active.")

            await self._repository.transition_status(experiment_id, "starting")
            collector_started = False
            try:
                await self._collector.start(experiment_id)
                collector_started = True
                if (
                    getattr(self._collector, "active_experiment_id", None) != experiment_id
                    or not bool(getattr(self._collector, "running", False))
                ):
                    raise RuntimeError("collector did not remain active after startup")
                return await self._repository.transition_status(experiment_id, "running")
            except Exception as exc:
                if collector_started or getattr(self._collector, "active_experiment_id", None) == experiment_id:
                    await self._stop_collector_safely()
                await self._mark_failed_safely(
                    experiment_id,
                    failure_reason=_failure_reason("experiment_start_failed", exc),
                )
                raise ExperimentLifecycleStartupError("Experiment startup failed.") from exc

    async def stop(self, experiment_id: UUID) -> Any:
        """Stop collection and finalize a running experiment exactly once."""
        async with self._lock:
            current = await self._require_experiment(experiment_id)
            if current.status in TERMINAL_EXPERIMENT_STATUSES or current.status == "queued":
                return current

            if current.status == "starting":
                return await self._fail_after_interruption(
                    experiment_id,
                    "experiment_start_interrupted",
                )
            if current.status == "running":
                current = await self._repository.transition_status(experiment_id, "stopping")
            if current.status != "stopping":
                raise InvalidExperimentTransitionError(
                    f"Cannot stop experiment in {current.status!r} status"
                )

            if getattr(self._collector, "active_experiment_id", None) != experiment_id:
                return await self._fail_after_interruption(
                    experiment_id,
                    "monitoring_collector_not_active",
                )

            try:
                await self._collector.stop()
                evidence = self._evidence_for(experiment_id)
                return await self._repository.transition_status(
                    experiment_id,
                    "completed",
                    evidence_incomplete=evidence.incomplete,
                    dropped_count=evidence.dropped_count,
                    rejected_count=evidence.rejected_count,
                    last_error=evidence.last_error,
                )
            except Exception as exc:
                await self._stop_collector_safely()
                await self._mark_failed_safely(
                    experiment_id,
                    failure_reason=_failure_reason("experiment_stop_failed", exc),
                )
                raise ExperimentLifecycleStopError("Experiment stop failed.") from exc

    async def recover_interrupted(self) -> Optional[Any]:
        """Finalize a persisted active run after a process restart.

        This coordinator has no external runner to reattach to, so an active
        database record without the in-process collector is an interrupted run.
        """
        get_active = getattr(self._repository, "get_active", None)
        if not callable(get_active):
            return None
        async with self._lock:
            return await self._recover_interrupted_locked(get_active)

    async def shutdown(self) -> Optional[Any]:
        """Stop collection and finalize any in-process active run as failed."""
        async with self._lock:
            experiment_id = getattr(self._collector, "active_experiment_id", None)
            if not isinstance(experiment_id, UUID):
                get_active = getattr(self._repository, "get_active", None)
                if not callable(get_active):
                    return None
                return await self._recover_interrupted_locked(get_active)

            await self._stop_collector_safely()
            return await self._fail_after_interruption(
                experiment_id,
                "application_shutdown_before_experiment_finalized",
            )

    async def _recover_interrupted_locked(self, get_active: Any) -> Optional[Any]:
        active = await get_active()
        if active is None or active.status not in ACTIVE_EXPERIMENT_STATUSES:
            return None
        if (
            active.id == getattr(self._collector, "active_experiment_id", None)
            and bool(getattr(self._collector, "running", False))
        ):
            return active
        return await self._fail_after_interruption(
            active.id,
            "application_restarted_before_experiment_finalized",
        )

    async def _require_experiment(self, experiment_id: UUID) -> Any:
        record = await self._repository.get_by_id(experiment_id)
        if record is None:
            raise ExperimentNotFoundError(str(experiment_id))
        return record

    async def _stop_collector_safely(self) -> None:
        try:
            await self._collector.stop()
        except Exception:
            pass

    async def _mark_failed_safely(self, experiment_id: UUID, *, failure_reason: str) -> Optional[Any]:
        try:
            return await self._fail_after_interruption(experiment_id, failure_reason)
        except Exception:
            return None

    async def _fail_after_interruption(self, experiment_id: UUID, failure_reason: str) -> Any:
        current = await self._require_experiment(experiment_id)
        if current.status in TERMINAL_EXPERIMENT_STATUSES:
            return current
        evidence = self._evidence_for(experiment_id)
        return await self._repository.transition_status(
            experiment_id,
            "failed",
            failure_reason=failure_reason,
            evidence_incomplete=evidence.incomplete,
            dropped_count=evidence.dropped_count,
            rejected_count=evidence.rejected_count,
            last_error=evidence.last_error,
        )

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
