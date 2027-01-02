"""Background monitoring metrics collector (Member 1).

Coordinates periodic sampling across enabled service `/metrics` endpoints and
gateway rolling-window/queue-depth sources, validates records, stamps a shared
cycle timestamp, and hands batches to a `MetricPersistenceSink`.
"""
from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import (
    Any,
    Callable,
    Dict,
    Iterable,
    List,
    Optional,
    Protocol,
    Sequence,
    Set,
    runtime_checkable,
)
from uuid import UUID

from app.monitoring.models import (
    MetricPersistenceSink,
    MetricSampleRecord,
    service_id_for_key,
)
from app.monitoring.sources import (
    GatewayReading,
    ServiceFetchResult,
    ServiceTarget,
    build_unavailable_service_record,
)
from app.monitoring.validator import build_gateway_record, validate_service_metrics


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(value: datetime, field_name: str) -> datetime:
    if not isinstance(value, datetime):
        raise ValueError(f"{field_name} must return a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must return a timezone-aware datetime")
    return value.astimezone(timezone.utc)


def _with_cycle_at(record: MetricSampleRecord, cycle_at_iso: str) -> MetricSampleRecord:
    updated_metadata = {**record.metadata, "cycle_at": cycle_at_iso}
    return record.model_copy(update={"metadata": updated_metadata})


def _sanitize_error(context: str, exc: BaseException) -> str:
    return f"{context}: {type(exc).__name__}"


@runtime_checkable
class ServiceMetricsReader(Protocol):
    """Minimal async interface for fetching service `/metrics` payloads."""

    async def fetch_all(
        self, targets: Iterable[ServiceTarget]
    ) -> Sequence[ServiceFetchResult]: ...


@runtime_checkable
class GatewayMetricsReader(Protocol):
    """Minimal sync interface for reading per-service gateway snapshots."""

    def read(self, service_key: str, now: datetime) -> GatewayReading: ...


@dataclass(frozen=True)
class CollectorStats:
    """Snapshot of `MonitoringCollector` runtime counters and recent status."""

    cycles_completed: int
    rows_submitted: int
    unavailable_rows: int
    validation_rejections: int
    submit_errors: int
    last_cycle_at: Optional[datetime]
    last_error: Optional[str]
    gateway_read_errors: int = 0
    evidence_incomplete: bool = False
    cycle_observer_errors: int = 0


class MonitoringCollector:
    """Periodic monitoring collector driving service and gateway sampling."""

    def __init__(
        self,
        *,
        service_source: ServiceMetricsReader,
        gateway_source: Optional[GatewayMetricsReader],
        sink: MetricPersistenceSink,
        targets_provider: Callable[[], Iterable[ServiceTarget]],
        interval_seconds: float = 1.0,
        clock: Optional[Callable[[], datetime]] = None,
        service_id_resolver: Callable[[str], UUID] = service_id_for_key,
        cycle_observer: Optional[Any] = None,
        service_only: bool = False,
    ) -> None:
        if service_source is None or not callable(
            getattr(service_source, "fetch_all", None)
        ):
            raise ValueError("service_source must provide a callable fetch_all method")
        if (gateway_source is None and not service_only) or (
            gateway_source is not None and not callable(getattr(gateway_source, "read", None))
        ):
            raise ValueError("gateway_source must provide a callable read method")
        if sink is None or not callable(getattr(sink, "submit", None)):
            raise ValueError("sink must provide a callable submit method")
        if not callable(targets_provider):
            raise ValueError("targets_provider must be callable")
        if (
            isinstance(interval_seconds, bool)
            or not isinstance(interval_seconds, (int, float))
            or not math.isfinite(float(interval_seconds))
            or float(interval_seconds) <= 0.0
        ):
            raise ValueError("interval_seconds must be a positive finite number")
        if clock is not None and not callable(clock):
            raise ValueError("clock must be callable or None")
        if not callable(service_id_resolver):
            raise ValueError("service_id_resolver must be callable")

        self._service_source = service_source
        self._gateway_source = gateway_source
        self._service_only = service_only
        self._sink = sink
        self._targets_provider = targets_provider
        self._interval_seconds = float(interval_seconds)
        self._clock: Callable[[], datetime] = clock if clock is not None else _utc_now
        self._service_id_resolver = service_id_resolver
        self._cycle_observer = cycle_observer

        self._experiment_id: Optional[UUID] = None
        self._task: Optional[asyncio.Task[None]] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._stopping: bool = False

        self._cycles_completed: int = 0
        self._rows_submitted: int = 0
        self._unavailable_rows: int = 0
        self._validation_rejections: int = 0
        self._submit_errors: int = 0
        self._gateway_read_errors: int = 0
        self._cycle_observer_errors: int = 0
        self._evidence_incomplete: bool = False
        self._incomplete_experiments: Set[UUID] = set()
        self._last_cycle_at: Optional[datetime] = None
        self._last_error: Optional[str] = None

    @property
    def running(self) -> bool:
        """Return True while the background collection task is active."""
        return (
            self._task is not None
            and not self._task.done()
            and not self._stopping
        )

    @property
    def active_experiment_id(self) -> Optional[UUID]:
        """Return the active experiment UUID when running, otherwise None."""
        return self._experiment_id

    def stats(self) -> CollectorStats:
        """Return a snapshot of collector counters and sanitized error status."""
        return CollectorStats(
            cycles_completed=self._cycles_completed,
            rows_submitted=self._rows_submitted,
            unavailable_rows=self._unavailable_rows,
            validation_rejections=self._validation_rejections,
            submit_errors=self._submit_errors,
            last_cycle_at=self._last_cycle_at,
            last_error=self._last_error,
            gateway_read_errors=self._gateway_read_errors,
            evidence_incomplete=self._evidence_incomplete,
            cycle_observer_errors=self._cycle_observer_errors,
        )

    def is_experiment_incomplete(self, experiment_id: UUID) -> bool:
        """Return True if collection/validation/submission loss affected `experiment_id`."""
        return experiment_id in self._incomplete_experiments

    def _mark_incomplete(
        self,
        experiment_id: Optional[UUID],
        reason: Optional[str] = None,
    ) -> None:
        self._evidence_incomplete = True
        if experiment_id is not None:
            self._incomplete_experiments.add(experiment_id)
            mark_fn = getattr(self._sink, "mark_evidence_incomplete", None)
            if callable(mark_fn):
                try:
                    mark_fn(experiment_id=experiment_id, reason=reason)
                except TypeError:
                    # Keep supporting persistence sinks that implemented the
                    # pre-isolation, reason-only hook.
                    try:
                        mark_fn(reason=reason)
                    except Exception:
                        pass
                except Exception:
                    pass

    async def start(self, experiment_id: UUID) -> None:
        """Start the background collection loop for `experiment_id`."""
        if not isinstance(experiment_id, UUID):
            raise ValueError("experiment_id must be a UUID")
        if self.running:
            raise RuntimeError("MonitoringCollector is already running")

        self._experiment_id = experiment_id
        self._stopping = False
        started_at = _ensure_utc(self._clock(), "clock")
        begin_window = getattr(self._gateway_source, "begin_experiment", None)
        if callable(begin_window):
            begin_window(experiment_id, started_at)
        observer_start = getattr(self._cycle_observer, "start_experiment", None)
        if callable(observer_start):
            try:
                observer_start(experiment_id, started_at)
            except Exception as exc:
                self._cycle_observer_errors += 1
                self._record_error("prediction_experiment_start_failed", exc)
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(
            self._run_loop(), name="monitoring-collector"
        )

    async def finish_experiment(self) -> None:
        """Stop collecting and drain accepted prediction evidence on natural completion."""
        await self.stop(drain_predictions=True)

    async def stop(self, *, drain_predictions: bool = False) -> None:
        """Cancel collection; only natural completion drains predictor work."""
        task = self._task
        experiment_id = self._experiment_id
        self._stopping = True
        if self._stop_event is not None:
            self._stop_event.set()

        if task is not None:
            if not task.done():
                task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            self._task = None

        if experiment_id is not None:
            end_window = getattr(self._gateway_source, "end_experiment", None)
            if callable(end_window):
                try:
                    end_window(experiment_id)
                except Exception as exc:
                    self._record_error("gateway_experiment_stop_failed", exc)
            observer_stop = getattr(self._cycle_observer, "stop_experiment", None)
            observer_finish = getattr(self._cycle_observer, "finish_experiment", None)
            try:
                if drain_predictions and callable(observer_finish):
                    await observer_finish(experiment_id)
                elif callable(observer_stop):
                    observer_stop(experiment_id)
            except Exception as exc:
                self._cycle_observer_errors += 1
                self._record_error("prediction_experiment_stop_failed", exc)
                self._mark_incomplete(
                    experiment_id, "Prediction observer finalization failed."
                )
                if callable(observer_stop):
                    try:
                        observer_stop(experiment_id)
                    except Exception:
                        pass
        self._stop_event = None
        self._experiment_id = None

    def _record_error(self, context: str, exc: BaseException) -> None:
        self._last_error = _sanitize_error(context, exc)

    async def run_cycle(
        self, experiment_id: Optional[UUID] = None
    ) -> list[MetricSampleRecord]:
        """Collect one cycle of service + gateway rows and submit them to the sink."""
        if experiment_id is not None and not isinstance(experiment_id, UUID):
            raise ValueError("experiment_id must be a UUID")

        active_experiment_id = (
            experiment_id if experiment_id is not None else self._experiment_id
        )
        now_utc = _ensure_utc(self._clock(), "clock")
        cycle_at_iso = now_utc.isoformat()

        raw_targets = self._targets_provider()
        enabled_targets: List[ServiceTarget] = [
            target
            for target in raw_targets
            if getattr(target, "enabled", False) is True
        ]

        results_by_key: Dict[str, ServiceFetchResult] = {}
        if enabled_targets:
            try:
                fetch_results = await self._service_source.fetch_all(enabled_targets)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._record_error("service_fetch_failed", exc)
            else:
                for item in fetch_results:
                    item_key = getattr(item, "service_key", None)
                    if isinstance(item_key, str) and item_key not in results_by_key:
                        results_by_key[item_key] = item

        validation_now_utc = _ensure_utc(self._clock(), "clock")
        rows: List[MetricSampleRecord] = []

        for target in enabled_targets:
            key = getattr(target, "key", None)
            if not isinstance(key, str) or not key.strip():
                self._validation_rejections += 1
                self._last_error = "invalid_service_key"
                self._mark_incomplete(active_experiment_id, reason=self._last_error)
                continue

            try:
                service_id = self._service_id_resolver(key)
            except Exception as exc:
                self._validation_rejections += 1
                self._record_error("service_id_resolver_failed", exc)
                self._mark_incomplete(active_experiment_id, reason=self._last_error)
                continue

            if not isinstance(service_id, UUID):
                self._validation_rejections += 1
                self._last_error = "invalid_service_id"
                self._mark_incomplete(active_experiment_id, reason=self._last_error)
                continue

            result = results_by_key.get(key)
            if (self._service_only and result is not None and result.ok
                    and (result.payload or {}).get("serviceKey") != key):
                self._validation_rejections += 1
                service_row = build_unavailable_service_record(
                    service_id=service_id, experiment_id=active_experiment_id,
                    observed_at=now_utc, reason="service_identity_mismatch",
                )
            else:
                service_row = self._collect_service_row(
                    service_id=service_id,
                    experiment_id=active_experiment_id,
                    now_utc=now_utc,
                    collected_at=validation_now_utc,
                    fetch_result=result,
                )
            rows.append(_with_cycle_at(service_row, cycle_at_iso))

            if self._gateway_source is not None:
                gateway_row = self._collect_gateway_row(
                    key=key,
                    service_id=service_id,
                    experiment_id=active_experiment_id,
                    now_utc=now_utc,
                )
                if gateway_row is not None:
                    rows.append(_with_cycle_at(gateway_row, cycle_at_iso))

        try:
            self._sink.submit(rows)
        except Exception as exc:
            self._submit_errors += 1
            self._record_error("sink_submit_failed", exc)
            self._mark_incomplete(active_experiment_id, reason=self._last_error)
        else:
            self._rows_submitted += len(rows)

        if active_experiment_id is not None and self._cycle_observer is not None:
            submit_cycle = getattr(self._cycle_observer, "submit_cycle", None)
            if callable(submit_cycle):
                try:
                    submit_cycle(
                        experiment_id=active_experiment_id,
                        cycle_at=now_utc,
                        targets=tuple(enabled_targets),
                        records=tuple(rows),
                    )
                except Exception as exc:
                    self._cycle_observer_errors += 1
                    self._record_error("prediction_cycle_dispatch_failed", exc)

        self._cycles_completed += 1
        self._last_cycle_at = now_utc
        return rows

    def _collect_service_row(
        self,
        *,
        service_id: UUID,
        experiment_id: Optional[UUID],
        now_utc: datetime,
        collected_at: Optional[datetime] = None,
        fetch_result: Optional[ServiceFetchResult],
    ) -> MetricSampleRecord:
        if fetch_result is None:
            self._unavailable_rows += 1
            return build_unavailable_service_record(
                service_id=service_id,
                experiment_id=experiment_id,
                observed_at=now_utc,
                reason="unexpected_error",
            )

        if getattr(fetch_result, "ok", False) is True:
            validation_clock = collected_at if collected_at is not None else now_utc
            try:
                validation = validate_service_metrics(
                    getattr(fetch_result, "payload", None),
                    service_id=service_id,
                    experiment_id=experiment_id,
                    collected_at=validation_clock,
                )
            except Exception as exc:
                self._record_error("service_validation_failed", exc)
                self._validation_rejections += 1
                self._mark_incomplete(experiment_id, reason=self._last_error)
                return build_unavailable_service_record(
                    service_id=service_id,
                    experiment_id=experiment_id,
                    observed_at=now_utc,
                    reason="invalid_payload",
                )

            if validation.record is not None:
                updated_metadata = {
                    **validation.record.metadata,
                    "service_observed_at": validation.record.observed_at.isoformat(),
                }
                return validation.record.model_copy(
                    update={
                        "observed_at": now_utc,
                        "metadata": updated_metadata,
                    }
                )

            self._validation_rejections += 1
            self._last_error = "service_validation_rejected"
            self._mark_incomplete(experiment_id, reason=self._last_error)
            return build_unavailable_service_record(
                service_id=service_id,
                experiment_id=experiment_id,
                observed_at=now_utc,
                reason="invalid_payload",
            )

        raw_reason = getattr(fetch_result, "reason", None)
        reason = (
            raw_reason
            if isinstance(raw_reason, str) and raw_reason.strip()
            else "unexpected_error"
        )
        self._unavailable_rows += 1
        return build_unavailable_service_record(
            service_id=service_id,
            experiment_id=experiment_id,
            observed_at=now_utc,
            reason=reason,
        )

    def _collect_gateway_row(
        self,
        *,
        key: str,
        service_id: UUID,
        experiment_id: Optional[UUID],
        now_utc: datetime,
    ) -> Optional[MetricSampleRecord]:
        try:
            read_for_experiment = getattr(
                self._gateway_source, "read_for_experiment", None
            )
            if experiment_id is not None and callable(read_for_experiment):
                reading = read_for_experiment(key, now_utc, experiment_id)
            else:
                reading = self._gateway_source.read(key, now_utc)
        except Exception as exc:
            self._gateway_read_errors += 1
            self._record_error("gateway_read_failed", exc)
            self._mark_incomplete(experiment_id, reason=self._last_error)
            return None

        raw_reason = getattr(reading, "reason", None)
        snapshot_value = getattr(reading, "snapshot", None)
        if isinstance(raw_reason, str) and raw_reason.strip():
            safe_reason = f"gateway_read_failed: {raw_reason.strip()[:80]}"
            self._gateway_read_errors += 1
            self._last_error = safe_reason
            self._mark_incomplete(experiment_id, reason=safe_reason)
            if snapshot_value is None:
                return None

        raw_observed_at = getattr(reading, "observed_at", None)
        observed_at = (
            raw_observed_at if isinstance(raw_observed_at, datetime) else now_utc
        )

        try:
            validation = build_gateway_record(
                snapshot_value,
                service_id=service_id,
                experiment_id=experiment_id,
                observed_at=observed_at,
                queue_depth=getattr(reading, "queue_depth", None),
            )
        except Exception as exc:
            self._record_error("gateway_validation_failed", exc)
            self._validation_rejections += 1
            self._mark_incomplete(experiment_id, reason=self._last_error)
            return None

        if validation.record is None:
            self._validation_rejections += 1
            self._last_error = "gateway_validation_rejected"
            self._mark_incomplete(experiment_id, reason=self._last_error)
            return None

        record = validation.record
        metadata = dict(record.metadata)
        metadata["experiment_window_complete"] = bool(
            getattr(reading, "experiment_window_complete", True)
        )
        if isinstance(raw_reason, str) and raw_reason.strip():
            metadata["gateway_read_reason"] = raw_reason.strip()[:120]
        return record.model_copy(update={"metadata": metadata})

    async def _run_loop(self) -> None:
        next_deadline = time.monotonic()
        while not self._stopping:
            try:
                await self.run_cycle()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._record_error("collector_cycle_error", exc)
                self._mark_incomplete(self._experiment_id, reason=self._last_error)

            if self._stopping:
                break

            now_mono = time.monotonic()
            next_deadline += self._interval_seconds
            if next_deadline <= now_mono:
                next_deadline = now_mono
                await asyncio.sleep(0)
                continue

            delay = next_deadline - now_mono
            if self._stop_event is None:
                await asyncio.sleep(delay)
            else:
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
                    break
                except (asyncio.TimeoutError, TimeoutError):
                    pass
