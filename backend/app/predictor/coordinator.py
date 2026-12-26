"""Non-blocking coordinator for Monitoring cycles and predictor evidence."""

from __future__ import annotations

import asyncio
import logging
import math
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional, Sequence
from uuid import UUID

from app.monitoring.models import CANONICAL_SERVICE_KEYS, MetricSampleRecord, service_id_for_key
from app.monitoring.sources import ServiceTarget
from app.predictor.contracts import PredictionInput, PredictionResult

logger = logging.getLogger(__name__)

EXPECTED_PREDICTOR_MODEL_VERSION = (
    "sf-degradation-gradient_boosting-f888a052b6-calibrated-sigmoid-81fd296c9e"
)
PREDICTION_WINDOW_SECONDS = 10.0
MAX_METRIC_AGE_SECONDS = 3.0
FUTURE_TOLERANCE_SECONDS = 1.0
WINDOW_BOUNDARY_TOLERANCE_SECONDS = 1.0
DEFAULT_CYCLE_QUEUE_SIZE = 64
MAX_PERSIST_BATCH_CYCLES = 5
DEFAULT_STOP_TIMEOUT_SECONDS = 5.0


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _aware_utc(value: Any) -> Optional[datetime]:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        return None
    return value.astimezone(timezone.utc)


def _parse_metadata_timestamp(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(
            value.strip().replace("Z", "+00:00").replace("z", "+00:00")
        )
    except ValueError:
        return None
    return _aware_utc(parsed)


@dataclass(frozen=True)
class _PredictionCycle:
    experiment_id: UUID
    cycle_at: datetime
    targets: tuple[ServiceTarget, ...]
    records: tuple[MetricSampleRecord, ...]


class PredictionCoordinator:
    """Build and persist one prediction per enabled service and collected cycle."""

    def __init__(
        self,
        *,
        predictor: Optional[Any],
        repository: Optional[Any],
        expected_model_version: str = EXPECTED_PREDICTOR_MODEL_VERSION,
        dependency_error: Optional[str] = None,
        evidence_incomplete_callback: Optional[Callable[[UUID, str], None]] = None,
        prediction_callback: Optional[Callable[["PredictionResult"], None]] = None,
        queue_capacity: int = DEFAULT_CYCLE_QUEUE_SIZE,
        stop_timeout_seconds: float = DEFAULT_STOP_TIMEOUT_SECONDS,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        if queue_capacity < 1:
            raise ValueError("queue_capacity must be >= 1")
        if not math.isfinite(stop_timeout_seconds) or stop_timeout_seconds <= 0.0:
            raise ValueError("stop_timeout_seconds must be finite and > 0")
        if not callable(clock):
            raise ValueError("clock must be callable")
        if prediction_callback is not None and not callable(prediction_callback):
            raise ValueError("prediction_callback must be callable or None")
        self._predictor = predictor
        self._repository = repository
        self._expected_model_version = expected_model_version
        self._dependency_error = dependency_error
        self._evidence_incomplete_callback = evidence_incomplete_callback
        self._prediction_callback = prediction_callback
        self._queue: asyncio.Queue[Optional[_PredictionCycle]] = asyncio.Queue(
            maxsize=queue_capacity
        )
        self._stop_timeout_seconds = stop_timeout_seconds
        self._clock = clock
        self._active_experiment_id: Optional[UUID] = None
        self._draining_experiment_id: Optional[UUID] = None
        self._processing_experiment_id: Optional[UUID] = None
        self._task: Optional[asyncio.Task[None]] = None
        self._stopping = False
        self._prediction_counts = {"available": 0, "unavailable": 0, "failed": 0}
        self._reason_counts: dict[str, int] = {}
        self._persistence_failures = 0
        self._dropped_cycles = 0
        self._skipped_cycles_after_stop = 0
        self._inference_errors = 0
        self._invalid_targets = 0
        self._last_processing_latency_ms: Optional[float] = None
        self._total_processing_latency_ms = 0.0
        self._processed_predictions = 0
        self._last_warning_at = 0.0
        self._seen_prediction_ids: set[UUID] = set()
        self._callback_tasks: set[asyncio.Task[Any]] = set()

    def set_prediction_callback(
        self, callback: Optional[Callable[["PredictionResult"], None]]
    ) -> None:
        """Set or replace the post-persist callback after construction.

        Thread-safe for the asyncio event loop: the assignment is atomic in CPython.
        Call before the worker task processes its first cycle, or accept that the
        first cycle may not trigger the callback.
        """
        if callback is not None and not callable(callback):
            raise ValueError("callback must be callable or None")
        self._prediction_callback = callback

    @property
    def ready(self) -> bool:
        return self._predictor_ready()

    @property
    def model_version(self) -> Optional[str]:
        if not self._predictor_ready():
            return None
        return getattr(self._predictor, "model_version", None)

    def _predictor_ready(self) -> bool:
        return bool(
            self._predictor is not None
            and getattr(self._predictor, "is_ready", False)
            and getattr(self._predictor, "model_version", None)
            == self._expected_model_version
        )

    def start(self) -> None:
        """Start the one lifespan-owned background prediction worker."""
        if self._task is not None and not self._task.done():
            return
        self._stopping = False
        self._task = asyncio.create_task(self._run(), name="prediction-coordinator")

    def start_experiment(self, experiment_id: UUID, _started_at: datetime) -> None:
        if not isinstance(experiment_id, UUID):
            raise ValueError("experiment_id must be a UUID")
        if self._draining_experiment_id is not None:
            raise RuntimeError("Prediction coordinator is finalizing an experiment")
        if self._active_experiment_id not in (None, experiment_id):
            raise RuntimeError("Prediction coordinator already has an active experiment")
        self._active_experiment_id = experiment_id

    def stop_experiment(self, experiment_id: UUID) -> None:
        if self._active_experiment_id == experiment_id:
            if self._queue.qsize() > 0 or self._processing_experiment_id == experiment_id:
                self._mark_evidence_incomplete(
                    experiment_id,
                    "Pending prediction cycles remained when the experiment stopped.",
                )
            self._active_experiment_id = None

    async def finish_experiment(self, experiment_id: UUID) -> None:
        """Drain accepted evidence at natural completion; never dispatch late actions."""
        if self._active_experiment_id != experiment_id:
            return
        # Disable submissions and callbacks before the first await.
        self._active_experiment_id = None
        self._draining_experiment_id = experiment_id
        try:
            await asyncio.wait_for(self._queue.join(), timeout=self._stop_timeout_seconds)
        except (TimeoutError, asyncio.CancelledError) as exc:
            self._mark_evidence_incomplete(
                experiment_id, "Prediction evidence finalization did not finish within its bound."
            )
            if isinstance(exc, asyncio.CancelledError):
                raise
        finally:
            self._draining_experiment_id = None

    def submit_cycle(
        self,
        *,
        experiment_id: UUID,
        cycle_at: datetime,
        targets: Sequence[ServiceTarget],
        records: Sequence[MetricSampleRecord],
    ) -> None:
        if self._stopping or self._active_experiment_id != experiment_id:
            return
        cycle_utc = _aware_utc(cycle_at)
        if cycle_utc is None:
            raise ValueError("cycle_at must be timezone-aware")
        canonical_targets = []
        for target in targets:
            if not getattr(target, "enabled", False):
                continue
            key = getattr(target, "key", None)
            if not isinstance(key, str) or key not in CANONICAL_SERVICE_KEYS:
                self._invalid_targets += 1
                self._warn_limited(
                    "Ignoring non-canonical prediction target (experiment=%s).",
                    str(experiment_id),
                )
                continue
            canonical_targets.append(target)
        cycle = _PredictionCycle(
            experiment_id=experiment_id,
            cycle_at=cycle_utc,
            targets=tuple(canonical_targets),
            records=tuple(records),
        )
        try:
            self._queue.put_nowait(cycle)
        except asyncio.QueueFull:
            self._dropped_cycles += 1
            self._mark_evidence_incomplete(
                experiment_id, "Prediction cycle queue is full."
            )
            self._warn_limited(
                "Prediction cycle queue is full; cycle dropped (experiment=%s).",
                str(experiment_id),
            )

    def stats(self) -> dict[str, Any]:
        return {
            "ready": self.ready,
            "modelVersion": self.model_version,
            "activeExperimentId": (
                str(self._active_experiment_id) if self._active_experiment_id else None
            ),
            "queueSize": self._queue.qsize(),
            "predictionCounts": dict(self._prediction_counts),
            "unavailableOrFailedReasons": dict(self._reason_counts),
            "processingLatencyMs": {
                "last": self._last_processing_latency_ms,
                "mean": (
                    self._total_processing_latency_ms / self._processed_predictions
                    if self._processed_predictions
                    else None
                ),
            },
            "persistenceFailures": self._persistence_failures,
            "droppedCycles": self._dropped_cycles,
            "skippedCyclesAfterExperimentStop": self._skipped_cycles_after_stop,
            "inferenceErrors": self._inference_errors,
            "invalidTargets": self._invalid_targets,
            "dependencyError": self._dependency_error,
        }

    async def stop(self) -> None:
        """Stop the worker within a bound; never block collector or request shutdown indefinitely."""
        task = self._task
        if task is None:
            return
        self._stopping = True
        try:
            self._queue.put_nowait(None)
        except asyncio.QueueFull:
            task.cancel()
        try:
            await asyncio.wait_for(task, timeout=self._stop_timeout_seconds)
        except (asyncio.TimeoutError, TimeoutError):
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        except asyncio.CancelledError:
            pass
        for callback_task in tuple(self._callback_tasks):
            if not callback_task.done():
                callback_task.cancel()
        if self._callback_tasks:
            await asyncio.gather(*tuple(self._callback_tasks), return_exceptions=True)
        self._callback_tasks.clear()
        self._task = None

    def _warn_limited(self, message: str, *args: Any) -> None:
        now = time.monotonic()
        if self._last_warning_at == 0.0 or now - self._last_warning_at >= 60.0:
            logger.warning(message, *args)
            self._last_warning_at = now

    def _consume_callback_exception(self, task: asyncio.Task[Any]) -> None:
        try:
            task.exception()
        except Exception as exc:
            self._warn_limited(
                "Prediction callback task failed (%s).",
                type(exc).__name__,
            )

    def _callback_task_finished(self, task: asyncio.Task[Any]) -> None:
        self._callback_tasks.discard(task)
        if not task.cancelled():
            self._consume_callback_exception(task)

    async def _run(self) -> None:
        while True:
            first = await self._queue.get()
            cycles = [first]
            # Do not wait to fill a batch. Coalesce only cycles already queued
            # when a write has taken longer than the monitoring interval.
            if first is not None and callable(getattr(self._repository, "insert_predictions", None)):
                while len(cycles) < MAX_PERSIST_BATCH_CYCLES:
                    try:
                        item = self._queue.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                    cycles.append(item)
                    if item is None:
                        break
            try:
                # Capture the eligible experiment before the first await. Do
                # not mix an old stopped experiment with a new experiment.
                eligible = self._active_experiment_id or self._draining_experiment_id
                entries: list[tuple[_PredictionCycle, list[PredictionResult]]] = []
                for cycle in cycles:
                    if cycle is None:
                        break
                    if cycle.experiment_id != eligible or cycle.experiment_id not in (
                        self._active_experiment_id, self._draining_experiment_id
                    ):
                        self._skipped_cycles_after_stop += 1
                        self._mark_evidence_incomplete(
                            cycle.experiment_id,
                            "Queued prediction cycle was skipped after experiment stop.",
                        )
                        continue
                    self._processing_experiment_id = cycle.experiment_id
                    entries.append((cycle, await self._build_results(cycle)))
                if len(entries) == 1:
                    await self._persist_cycle(*entries[0])
                elif entries:
                    await self._persist_pending_cycles(entries)
            except (Exception, asyncio.CancelledError):
                for cycle in cycles:
                    if cycle is not None:
                        self._mark_evidence_incomplete(
                            cycle.experiment_id, "Prediction cycle processing was interrupted."
                        )
                raise
            finally:
                self._processing_experiment_id = None
                for _ in cycles:
                    self._queue.task_done()
            if cycles[-1] is None:
                return

    async def _build_results(self, cycle: _PredictionCycle) -> list[PredictionResult]:
        results: list[PredictionResult] = []
        for target in cycle.targets:
            started = time.perf_counter()
            try:
                result = await asyncio.to_thread(self._predict, cycle, target)
            except Exception as exc:
                self._inference_errors += 1
                result = self._failure_result(cycle, target, f"Inference error: {type(exc).__name__}")
            elapsed_ms = max(0.0, (time.perf_counter() - started) * 1000.0)
            self._last_processing_latency_ms = elapsed_ms
            self._total_processing_latency_ms += elapsed_ms
            self._processed_predictions += 1
            self._prediction_counts[result.status] += 1
            if result.reason:
                self._reason_counts[result.reason] = self._reason_counts.get(result.reason, 0) + 1
            results.append(result)
        return results

    async def _persist_pending_cycles(
        self, entries: Sequence[tuple[_PredictionCycle, list[PredictionResult]]]
    ) -> None:
        """Commit already-queued cycles together, retaining each evidence identity."""
        results = [result for _, cycle_results in entries for result in cycle_results]
        if not results:
            return
        try:
            inserted_ids = await self._repository.insert_predictions(results)
        except Exception as exc:
            self._record_persistence_failure(entries[0][0], len(results), exc)
            return
        for cycle, cycle_results in entries:
            for result in cycle_results:
                if result.id in inserted_ids:
                    self._dispatch_persisted(cycle, result)

    async def _persist_cycle(
        self, cycle: _PredictionCycle, results: Sequence[PredictionResult]
    ) -> None:
        if not results:
            return
        if self._repository is None:
            self._persistence_failures += len(results)
            self._mark_evidence_incomplete(
                cycle.experiment_id, "Prediction persistence is unavailable."
            )
            self._warn_limited(
                "Prediction persistence unavailable (experiment=%s).",
                str(cycle.experiment_id),
            )
            return

        # Keep the single-row interface for existing injected repositories.
        if callable(getattr(self._repository, "insert_predictions", None)):
            await self._persist_pending_cycles([(cycle, list(results))])
            return

        for result in results:
            try:
                persisted = await self._repository.insert_prediction(result)
            except Exception as exc:
                self._record_persistence_failure(cycle, 1, exc)
                continue
            if persisted is True:
                self._dispatch_persisted(cycle, result)

    def _record_persistence_failure(
        self, cycle: _PredictionCycle, count: int, exc: Exception
    ) -> None:
        self._persistence_failures += count
        self._mark_evidence_incomplete(
            cycle.experiment_id,
            f"Prediction persistence failed: {type(exc).__name__}",
        )
        self._warn_limited(
            "Prediction persistence failed (%s, experiment=%s).",
            type(exc).__name__,
            str(cycle.experiment_id),
        )

    def _dispatch_persisted(
        self, cycle: _PredictionCycle, result: PredictionResult
    ) -> None:
        # A committed row is evidence, not authorization to dispatch after stop.
        # The controller also independently rejects closed-experiment callbacks.
        if self._active_experiment_id != cycle.experiment_id:
            return
        if result.id in self._seen_prediction_ids:
            return
        self._seen_prediction_ids.add(result.id)
        if self._prediction_callback is not None:
            try:
                callback_result = self._prediction_callback(result)
                if asyncio.iscoroutine(callback_result):
                    callback_task = asyncio.create_task(
                        callback_result,
                        name=f"prediction-controller-{result.id}",
                    )
                    self._callback_tasks.add(callback_task)
                    callback_task.add_done_callback(self._callback_task_finished)
            except Exception as exc:
                self._warn_limited(
                    "Prediction callback raised (%s, experiment=%s, service=%s).",
                    type(exc).__name__,
                    str(cycle.experiment_id),
                    str(result.service_id),
                )

    def _failure_result(
        self,
        cycle: _PredictionCycle,
        target: ServiceTarget,
        reason: str,
    ) -> PredictionResult:
        service_id = service_id_for_key(str(getattr(target, "key", "")))
        return PredictionResult(
            experiment_id=cycle.experiment_id,
            service_id=service_id,
            created_at=_aware_utc(self._clock()) or cycle.cycle_at,
            observation_window_start=cycle.cycle_at
            - timedelta(seconds=PREDICTION_WINDOW_SECONDS),
            observation_window_end=cycle.cycle_at,
            model_version=self.model_version,
            status="failed",
            risk_score=None,
            risk_label=None,
            input_features={},
            reason=reason,
        )

    def _predict(self, cycle: _PredictionCycle, target: ServiceTarget) -> PredictionResult:
        key = getattr(target, "key", None)
        if not isinstance(key, str) or key not in CANONICAL_SERVICE_KEYS:
            raise ValueError("Registry target is not a canonical service")
        service_id = service_id_for_key(key)
        cycle_at = cycle.cycle_at
        default_start = cycle_at - timedelta(seconds=PREDICTION_WINDOW_SECONDS)
        service_rows = [
            row
            for row in cycle.records
            if row.service_id == service_id and row.source == "service"
        ]
        gateway_rows = [
            row
            for row in cycle.records
            if row.service_id == service_id and row.source == "gateway"
        ]

        service_row = service_rows[0] if len(service_rows) == 1 else None
        gateway_row = gateway_rows[0] if len(gateway_rows) == 1 else None
        window_start = (
            gateway_row.window_start
            if gateway_row is not None and gateway_row.window_start is not None
            else service_row.window_start
            if service_row is not None and service_row.window_start is not None
            else default_start
        )
        window_end = (
            gateway_row.window_end
            if gateway_row is not None and gateway_row.window_end is not None
            else service_row.window_end
            if service_row is not None and service_row.window_end is not None
            else cycle_at
        )
        if window_start > window_end:
            window_start, window_end = default_start, cycle_at

        unavailable_reason = self._validate_pair(
            cycle,
            service_id,
            service_rows,
            gateway_rows,
            service_row,
            gateway_row,
        )
        input_features = {
            "cpu": service_row.cpu if service_row is not None else None,
            "latencyMs": gateway_row.latency_ms if gateway_row is not None else None,
            "rps": gateway_row.rps if gateway_row is not None else None,
            "errorRate": gateway_row.error_rate if gateway_row is not None else None,
            "queueDepth": gateway_row.queue_depth if gateway_row is not None else None,
        }
        if unavailable_reason is None and any(value is None for value in input_features.values()):
            unavailable_reason = "Required Monitoring feature is missing."

        if unavailable_reason is not None:
            return self._unavailable_result(
                cycle,
                service_id,
                window_start,
                window_end,
                input_features,
                unavailable_reason,
            )

        assert service_row is not None and gateway_row is not None
        raw_service_observed = _parse_metadata_timestamp(
            service_row.metadata.get("service_observed_at")
        )
        raw_gateway_observed = _aware_utc(gateway_row.observed_at)
        observed_at = min(
            dt for dt in (raw_service_observed, raw_gateway_observed) if dt is not None
        )
        now = _aware_utc(self._clock())
        is_stale = service_row.is_stale or gateway_row.is_stale
        if now is not None:
            age = (now - observed_at).total_seconds()
            is_stale = is_stale or age > MAX_METRIC_AGE_SECONDS or age < -FUTURE_TOLERANCE_SECONDS
        prediction_input = PredictionInput(
            service_id=service_id,
            experiment_id=cycle.experiment_id,
            observation_window_start=window_start,
            observation_window_end=window_end,
            observed_at=observed_at,
            is_stale=is_stale,
            cpu=service_row.cpu,
            latency_ms=gateway_row.latency_ms,
            rps=gateway_row.rps,
            error_rate=gateway_row.error_rate,
            queue_depth=gateway_row.queue_depth,
        )

        if self._predictor is None:
            return self._unavailable_result(
                cycle,
                service_id,
                window_start,
                window_end,
                input_features,
                self._dependency_error or "Predictor is unavailable.",
            )
        if (
            getattr(self._predictor, "model_version", None)
            != self._expected_model_version
        ):
            return self._failure_result(
                cycle,
                target,
                "Configured predictor model version does not match the approved artifact.",
            )
        try:
            result = self._predictor.predict(prediction_input)
        except Exception as exc:
            self._inference_errors += 1
            return self._failure_result(
                cycle,
                target,
                f"Inference error: {type(exc).__name__}",
            )
        if result.experiment_id != cycle.experiment_id or result.service_id != service_id:
            return self._failure_result(
                cycle,
                target,
                "Predictor returned mismatched experiment or service identity.",
            )
        if result.status != "available" and result.risk_score is not None:
            return self._failure_result(
                cycle,
                target,
                "Predictor returned a risk score for an unavailable result.",
            )
        if result.model_version != self._expected_model_version:
            return self._failure_result(
                cycle,
                target,
                "Predictor returned a mismatched model version.",
            )
        return result

    def _validate_pair(
        self,
        cycle: _PredictionCycle,
        service_id: UUID,
        service_rows: list[MetricSampleRecord],
        gateway_rows: list[MetricSampleRecord],
        service_row: Optional[MetricSampleRecord],
        gateway_row: Optional[MetricSampleRecord],
    ) -> Optional[str]:
        if service_row is None or gateway_row is None:
            if len(service_rows) > 1 or len(gateway_rows) > 1:
                return "Duplicate service or Gateway metrics for the sampling cycle."
            return "Service metrics are missing." if service_row is None else "Gateway metrics are missing."
        for label, row in (("service", service_row), ("Gateway", gateway_row)):
            if row.experiment_id != cycle.experiment_id:
                return f"{label} metrics belong to a different experiment."
            if row.service_id != service_id:
                return f"{label} metrics belong to a different service."
            row_cycle = _parse_metadata_timestamp(row.metadata.get("cycle_at"))
            if row_cycle is None or row_cycle != cycle.cycle_at:
                return f"{label} metrics do not match the sampling cycle."
            row_observed = _aware_utc(row.observed_at)
            if row_observed is None or row_observed != cycle.cycle_at:
                return f"{label} observation timestamp does not match the sampling cycle."
        if service_row.is_stale or gateway_row.is_stale:
            return "Service or Gateway metrics are marked stale."
        if gateway_row.metadata.get("experiment_window_complete") is not True:
            return "A complete 10-second experiment-specific Gateway window is not available."

        service_start = _aware_utc(service_row.window_start)
        service_end = _aware_utc(service_row.window_end)
        gateway_start = _aware_utc(gateway_row.window_start)
        gateway_end = _aware_utc(gateway_row.window_end)
        if None in (service_start, service_end, gateway_start, gateway_end):
            return "Service or Gateway observation window is incomplete."
        assert service_start is not None and service_end is not None
        assert gateway_start is not None and gateway_end is not None
        tolerance = WINDOW_BOUNDARY_TOLERANCE_SECONDS
        if (
            abs((service_start - gateway_start).total_seconds()) > tolerance
            or abs((service_end - gateway_end).total_seconds()) > tolerance
        ):
            return "Service and Gateway observation windows do not match."
        gateway_duration = (gateway_end - gateway_start).total_seconds()
        if abs(gateway_duration - PREDICTION_WINDOW_SECONDS) > tolerance:
            return "Gateway metrics do not cover the required trailing 10-second window."
        service_duration = (service_end - service_start).total_seconds()
        if abs(service_duration - PREDICTION_WINDOW_SECONDS) > tolerance:
            return "Service metrics do not cover the required trailing 10-second window."
        if abs((gateway_end - cycle.cycle_at).total_seconds()) > tolerance:
            return "Gateway observation window does not end at the sampling cycle."

        service_observed = _parse_metadata_timestamp(
            service_row.metadata.get("service_observed_at")
        )
        if service_observed is None:
            return "Service observation timestamp is missing or invalid."
        now = _aware_utc(self._clock())
        if now is not None:
            age_seconds = (now - service_observed).total_seconds()
            if age_seconds > MAX_METRIC_AGE_SECONDS:
                return "Service metrics are stale."
            if age_seconds < -FUTURE_TOLERANCE_SECONDS:
                return "Service metrics timestamp is too far in the future."
        return None

    def _mark_evidence_incomplete(self, experiment_id: UUID, reason: str) -> None:
        callback = self._evidence_incomplete_callback
        if callback is None:
            return
        try:
            callback(experiment_id, reason)
        except Exception as exc:
            self._warn_limited(
                "Unable to mark prediction evidence incomplete (%s, experiment=%s).",
                type(exc).__name__,
                str(experiment_id),
            )

    def _unavailable_result(
        self,
        cycle: _PredictionCycle,
        service_id: UUID,
        window_start: datetime,
        window_end: datetime,
        input_features: dict[str, Any],
        reason: str,
    ) -> PredictionResult:
        return PredictionResult(
            experiment_id=cycle.experiment_id,
            service_id=service_id,
            created_at=_aware_utc(self._clock()) or cycle.cycle_at,
            observation_window_start=window_start,
            observation_window_end=window_end,
            model_version=self.model_version,
            status="unavailable",
            risk_score=None,
            risk_label=None,
            input_features=input_features,
            reason=reason,
        )
