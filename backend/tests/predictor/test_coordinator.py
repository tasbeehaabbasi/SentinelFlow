from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

from app.monitoring.models import CANONICAL_SERVICE_KEYS, MetricSampleRecord, service_id_for_key
from app.predictor.contracts import PredictionInput, PredictionResult
from app.predictor.coordinator import (
    EXPECTED_PREDICTOR_MODEL_VERSION,
    PredictionCoordinator,
    _PredictionCycle,
)


def _utc(offset_seconds: float = 0.0) -> datetime:
    return datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc) + timedelta(
        seconds=offset_seconds
    )


def _records(
    experiment_id: UUID,
    *,
    cycle_at: datetime,
    cpu: float | None = 62.5,
    stale: bool = False,
    service_experiment_id: UUID | None = None,
    service_key: str = "identity",
) -> tuple[MetricSampleRecord, MetricSampleRecord]:
    service_id = service_id_for_key(service_key)
    start = cycle_at - timedelta(seconds=10)
    observed_service = cycle_at - timedelta(milliseconds=100)
    common = {
        "experiment_id": experiment_id,
        "service_id": service_id,
        "window_start": start,
        "window_end": cycle_at,
        "is_stale": stale,
    }
    service = MetricSampleRecord(
        **{**common, "experiment_id": service_experiment_id or experiment_id},
        source="service",
        observed_at=cycle_at,
        cpu=cpu,
        metadata={
            "cycle_at": cycle_at.isoformat(),
            "service_observed_at": observed_service.isoformat(),
        },
    )
    gateway = MetricSampleRecord(
        **common,
        source="gateway",
        observed_at=cycle_at,
        latency_ms=180.0,
        rps=24.0,
        error_rate=0.01,
        queue_depth=3,
        metadata={
            "cycle_at": cycle_at.isoformat(),
            "experiment_window_complete": True,
        },
    )
    return service, gateway


class _Predictor:
    is_ready = True
    model_version = EXPECTED_PREDICTOR_MODEL_VERSION

    def __init__(self) -> None:
        self.inputs: list[PredictionInput] = []

    def predict(self, prediction_input: PredictionInput) -> PredictionResult:
        self.inputs.append(prediction_input)
        return PredictionResult(
            experiment_id=prediction_input.experiment_id,
            service_id=prediction_input.service_id,
            created_at=_utc(1),
            observation_window_start=prediction_input.observation_window_start,
            observation_window_end=prediction_input.observation_window_end,
            model_version=self.model_version,
            status="available",
            risk_score=0.62,
            input_features=prediction_input.to_input_features_dict(),
        )


def _cycle(
    records: tuple[MetricSampleRecord, ...],
    experiment_id: UUID,
    cycle_at: datetime,
) -> _PredictionCycle:
    return _PredictionCycle(
        experiment_id=experiment_id,
        cycle_at=cycle_at,
        targets=(SimpleNamespace(key="identity", enabled=True),),
        records=records,
    )


def test_coordinator_builds_canonical_experiment_prediction():
    experiment_id = uuid4()
    cycle_at = _utc()
    predictor = _Predictor()
    coordinator = PredictionCoordinator(
        predictor=predictor,
        repository=None,
        clock=lambda: _utc(0.5),
    )

    result = coordinator._predict(
        _cycle(_records(experiment_id, cycle_at=cycle_at), experiment_id, cycle_at),
        SimpleNamespace(key="identity", enabled=True),
    )

    assert result.status == "available"
    assert result.risk_score == 0.62
    assert result.experiment_id == experiment_id
    assert result.service_id == service_id_for_key("identity")
    assert result.model_version == EXPECTED_PREDICTOR_MODEL_VERSION
    assert predictor.inputs[0].to_input_features_dict() == {
        "cpu": 62.5,
        "latencyMs": 180.0,
        "rps": 24.0,
        "errorRate": 0.01,
        "queueDepth": 3,
    }
    assert predictor.inputs[0].observation_window_start == cycle_at - timedelta(seconds=10)
    assert predictor.inputs[0].observation_window_end == cycle_at


def test_stale_missing_and_mismatched_metrics_never_produce_a_score():
    experiment_id = uuid4()
    cycle_at = _utc()
    predictor = _Predictor()
    coordinator = PredictionCoordinator(
        predictor=predictor,
        repository=None,
        clock=lambda: _utc(0.5),
    )

    stale_result = coordinator._predict(
        _cycle(
            _records(experiment_id, cycle_at=cycle_at, stale=True),
            experiment_id,
            cycle_at,
        ),
        SimpleNamespace(key="identity", enabled=True),
    )
    missing_result = coordinator._predict(
        _cycle(
            _records(experiment_id, cycle_at=cycle_at, cpu=None),
            experiment_id,
            cycle_at,
        ),
        SimpleNamespace(key="identity", enabled=True),
    )
    other_experiment_id = uuid4()
    mismatched_result = coordinator._predict(
        _cycle(
            _records(
                experiment_id,
                cycle_at=cycle_at,
                service_experiment_id=other_experiment_id,
            ),
            experiment_id,
            cycle_at,
        ),
        SimpleNamespace(key="identity", enabled=True),
    )

    for result in (stale_result, missing_result, mismatched_result):
        assert result.status == "unavailable"
        assert result.risk_score is None
        assert result.reason
    assert not predictor.inputs


def test_invalid_target_does_not_enter_or_terminate_prediction_worker():
    experiment_id = uuid4()
    incomplete: list[tuple[UUID, str]] = []
    coordinator = PredictionCoordinator(
        predictor=None,
        repository=None,
        evidence_incomplete_callback=lambda exp_id, reason: incomplete.append(
            (exp_id, reason)
        ),
    )
    async def scenario() -> None:
        coordinator.start_experiment(experiment_id, _utc())
        coordinator.start()
        coordinator.submit_cycle(
            experiment_id=experiment_id,
            cycle_at=_utc(),
            targets=(SimpleNamespace(key="not-a-service", enabled=True),),
            records=(),
        )
        await asyncio.sleep(0)
        assert coordinator.stats()["invalidTargets"] == 1
        assert coordinator.stats()["queueSize"] == 0
        assert coordinator._task is not None and not coordinator._task.done()
        assert incomplete == []
        await coordinator.stop()

    asyncio.run(scenario())


def test_cycle_overflow_marks_experiment_evidence_incomplete():
    experiment_id = uuid4()
    incomplete: list[tuple[UUID, str]] = []
    coordinator = PredictionCoordinator(
        predictor=None,
        repository=None,
        queue_capacity=1,
        evidence_incomplete_callback=lambda exp_id, reason: incomplete.append(
            (exp_id, reason)
        ),
    )
    coordinator.start_experiment(experiment_id, _utc())
    target = SimpleNamespace(key="identity", enabled=True)
    for offset in (0, 1):
        coordinator.submit_cycle(
            experiment_id=experiment_id,
            cycle_at=_utc(offset),
            targets=(target,),
            records=(),
        )

    assert coordinator.stats()["droppedCycles"] == 1
    assert incomplete == [(experiment_id, "Prediction cycle queue is full.")]


def test_stopping_with_pending_cycles_marks_evidence_incomplete_synchronously():
    experiment_id = uuid4()
    incomplete: list[tuple[UUID, str]] = []
    coordinator = PredictionCoordinator(
        predictor=None,
        repository=None,
        evidence_incomplete_callback=lambda exp_id, reason: incomplete.append(
            (exp_id, reason)
        ),
    )
    target = SimpleNamespace(key="identity", enabled=True)
    coordinator.start_experiment(experiment_id, _utc())
    coordinator.submit_cycle(
        experiment_id=experiment_id,
        cycle_at=_utc(),
        targets=(target,),
        records=(),
    )

    coordinator.stop_experiment(experiment_id)

    assert incomplete == [
        (experiment_id, "Pending prediction cycles remained when the experiment stopped.")
    ]


class _RecordingPredictionRepository:
    def __init__(self, persisted: bool = True) -> None:
        self.persisted = persisted
        self.results: list[Any] = []

    async def insert_prediction(self, prediction: PredictionResult) -> bool:
        self.results.append(prediction)
        return self.persisted


def test_callback_runs_only_after_successful_persistence_and_not_for_duplicate():
    experiment_id = uuid4()
    cycle_at = _utc()
    predictor = _Predictor()
    callback_results: list[PredictionResult] = []

    async def scenario() -> None:
        for persisted in (True, False):
            repo = _RecordingPredictionRepository(persisted=persisted)
            coordinator = PredictionCoordinator(
                predictor=predictor,
                repository=repo,
                prediction_callback=callback_results.append,
                clock=lambda: _utc(0.5),
            )
            coordinator.start_experiment(experiment_id, cycle_at)
            coordinator.start()
            records = _records(experiment_id, cycle_at=cycle_at)
            coordinator.submit_cycle(
                experiment_id=experiment_id,
                cycle_at=cycle_at,
                targets=(SimpleNamespace(key="identity", enabled=True),),
                records=records,
            )
            await asyncio.sleep(0.05)
            await coordinator.stop()
            if persisted:
                assert len(callback_results) == 1
                assert callback_results[0].experiment_id == experiment_id
            else:
                assert len(callback_results) == 1

    asyncio.run(scenario())


class _FailingPredictionRepository(_RecordingPredictionRepository):
    async def insert_prediction(self, prediction: PredictionResult) -> bool:
        self.results.append(prediction)
        raise RuntimeError("prediction write failed")


def _assert_prediction_persistence_failure_holds(
    repository: _RecordingPredictionRepository | None, expected_reason: str
) -> None:
    experiment_id = uuid4()
    cycle_at = _utc()
    predictor = _Predictor()
    callback_results: list[PredictionResult] = []
    incomplete: list[tuple[UUID, str]] = []

    async def scenario() -> None:
        evidence_marked = asyncio.Event()

        def mark_incomplete(exp_id: UUID, reason: str) -> None:
            incomplete.append((exp_id, reason))
            evidence_marked.set()

        coordinator = PredictionCoordinator(
            predictor=predictor,
            repository=repository,
            prediction_callback=callback_results.append,
            evidence_incomplete_callback=mark_incomplete,
            clock=lambda: _utc(0.5),
        )
        coordinator.start_experiment(experiment_id, cycle_at)
        coordinator.start()
        try:
            coordinator.submit_cycle(
                experiment_id=experiment_id,
                cycle_at=cycle_at,
                targets=(SimpleNamespace(key="identity", enabled=True),),
                records=_records(experiment_id, cycle_at=cycle_at),
            )
            await asyncio.wait_for(evidence_marked.wait(), timeout=5.0)
        finally:
            await coordinator.stop()

        assert len(predictor.inputs) == 1
        assert coordinator.stats()["predictionCounts"]["available"] == 1
        assert coordinator.stats()["persistenceFailures"] == 1
        assert incomplete == [(experiment_id, expected_reason)]
        assert callback_results == []
        if repository is not None:
            assert len(repository.results) == 1
            assert repository.results[0].status == "available"
            assert repository.results[0].risk_score == 0.62

    asyncio.run(scenario())


def test_missing_prediction_repository_marks_evidence_incomplete_and_skips_callback():
    _assert_prediction_persistence_failure_holds(
        None, "Prediction persistence is unavailable."
    )


def test_prediction_write_exception_marks_evidence_incomplete_and_skips_callback():
    _assert_prediction_persistence_failure_holds(
        _FailingPredictionRepository(), "Prediction persistence failed: RuntimeError"
    )


def test_callback_exception_is_isolated_from_prediction_worker():
    experiment_id = uuid4()
    cycle_at = _utc()
    repo = _RecordingPredictionRepository(persisted=True)

    def failing_callback(_prediction: PredictionResult) -> None:
        raise RuntimeError("controller failed")

    async def scenario() -> None:
        coordinator = PredictionCoordinator(
            predictor=_Predictor(),
            repository=repo,
            prediction_callback=failing_callback,
            clock=lambda: _utc(0.5),
        )
        coordinator.start_experiment(experiment_id, cycle_at)
        coordinator.start()
        coordinator.submit_cycle(
            experiment_id=experiment_id,
            cycle_at=cycle_at,
            targets=(SimpleNamespace(key="identity", enabled=True),),
            records=_records(experiment_id, cycle_at=cycle_at),
        )
        await asyncio.sleep(0.05)
        assert repo.results
        assert coordinator.stats()["queueSize"] == 0
        await coordinator.stop()

    asyncio.run(scenario())



class _BatchPredictionRepository:
    def __init__(self, *, fail: bool = False, partial: bool = False) -> None:
        self.fail = fail
        self.partial = partial
        self.batches: list[list[PredictionResult]] = []
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.single_calls = 0

    async def insert_predictions(self, results: list[PredictionResult]) -> set[UUID]:
        self.batches.append(list(results))
        self.entered.set()
        await self.release.wait()
        if self.fail:
            raise RuntimeError("batch write failed")
        inserted = results[::2] if self.partial else results
        return {result.id for result in inserted}

    async def insert_prediction(self, result: PredictionResult) -> bool:
        self.single_calls += 1
        return True


def _submit_five_services(
    coordinator: PredictionCoordinator, experiment_id: UUID, offset: float = 0
) -> None:
    coordinator.submit_cycle(
        experiment_id=experiment_id,
        cycle_at=_utc(offset),
        targets=tuple(SimpleNamespace(key=key, enabled=True) for key in CANONICAL_SERVICE_KEYS),
        records=tuple(
            row
            for key in CANONICAL_SERVICE_KEYS
            for row in _records(experiment_id, cycle_at=_utc(offset), service_key=key)
        ),
    )


def test_five_service_cycle_batches_once_and_dispatches_only_returned_ids():
    async def scenario() -> None:
        experiment_id = uuid4()
        repo = _BatchPredictionRepository(partial=True)
        callbacks: list[PredictionResult] = []
        predictor = _Predictor()
        coordinator = PredictionCoordinator(
            predictor=predictor,
            repository=repo,
            prediction_callback=callbacks.append,
            clock=lambda: _utc(0.5),
        )
        coordinator.start_experiment(experiment_id, _utc())
        coordinator.start()
        try:
            _submit_five_services(coordinator, experiment_id)
            await asyncio.wait_for(repo.entered.wait(), timeout=5.0)
            assert len(predictor.inputs) == 5
            assert len(repo.batches) == 1
            assert {result.service_id for result in repo.batches[0]} == {
                service_id_for_key(key) for key in CANONICAL_SERVICE_KEYS
            }
            assert all(result.experiment_id == experiment_id for result in repo.batches[0])
            assert all(result.status == "available" for result in repo.batches[0])
            assert callbacks == []  # No callback while the statement is in flight.
        finally:
            repo.release.set()
            await coordinator.stop()
        assert repo.single_calls == 0
        assert callbacks == repo.batches[0][::2]  # Duplicates produce no callback.
        assert coordinator.stats()["persistenceFailures"] == 0

    asyncio.run(scenario())


def test_batch_write_failure_marks_all_rows_incomplete_without_retry_or_callback():
    async def scenario() -> None:
        experiment_id = uuid4()
        repo = _BatchPredictionRepository(fail=True)
        incomplete: list[tuple[UUID, str]] = []
        callbacks: list[PredictionResult] = []
        coordinator = PredictionCoordinator(
            predictor=_Predictor(),
            repository=repo,
            prediction_callback=callbacks.append,
            evidence_incomplete_callback=lambda exp_id, reason: incomplete.append((exp_id, reason)),
            clock=lambda: _utc(0.5),
        )
        coordinator.start_experiment(experiment_id, _utc())
        coordinator.start()
        try:
            _submit_five_services(coordinator, experiment_id)
            await asyncio.wait_for(repo.entered.wait(), timeout=5.0)
        finally:
            repo.release.set()
            await coordinator.stop()
        assert len(repo.batches) == 1
        assert len(repo.batches[0]) == 5
        assert repo.single_calls == 0
        assert coordinator.stats()["persistenceFailures"] == 5
        assert incomplete == [(experiment_id, "Prediction persistence failed: RuntimeError")]
        assert callbacks == []

    asyncio.run(scenario())


def test_batch_completion_after_stop_does_not_dispatch_into_next_experiment():
    async def scenario() -> None:
        experiment_id = uuid4()
        repo = _BatchPredictionRepository()
        callbacks: list[PredictionResult] = []
        coordinator = PredictionCoordinator(
            predictor=_Predictor(),
            repository=repo,
            prediction_callback=callbacks.append,
            clock=lambda: _utc(0.5),
        )
        coordinator.start_experiment(experiment_id, _utc())
        coordinator.start()
        try:
            _submit_five_services(coordinator, experiment_id)
            await asyncio.wait_for(repo.entered.wait(), timeout=5.0)
            coordinator.stop_experiment(experiment_id)
            coordinator.start_experiment(uuid4(), _utc())
        finally:
            repo.release.set()
            await coordinator.stop()
        assert len(repo.batches) == 1
        assert callbacks == []
        assert coordinator.stats()["persistenceFailures"] == 0

    asyncio.run(scenario())


def test_natural_completion_drains_queued_and_inflight_cycles_without_callbacks():
    async def scenario() -> None:
        experiment_id = uuid4()
        repo = _BatchPredictionRepository()
        callbacks = []
        incomplete = []
        coordinator = PredictionCoordinator(
            predictor=_Predictor(),
            repository=repo,
            prediction_callback=callbacks.append,
            evidence_incomplete_callback=lambda eid, reason: incomplete.append((eid, reason)),
            clock=lambda: _utc(0.5),
        )
        coordinator.start_experiment(experiment_id, _utc())
        coordinator.start()
        try:
            _submit_five_services(coordinator, experiment_id)
            await asyncio.wait_for(repo.entered.wait(), timeout=5.0)
            _submit_five_services(coordinator, experiment_id)
            finishing = asyncio.create_task(coordinator.finish_experiment(experiment_id))
            await asyncio.sleep(0)
            assert not finishing.done()
            assert coordinator.stats()["activeExperimentId"] is None
            # Submission after closing the input is not accepted.
            _submit_five_services(coordinator, experiment_id)
            repo.release.set()
            await asyncio.wait_for(finishing, timeout=5.0)
            assert len(repo.batches) == 2
            assert sum(len(batch) for batch in repo.batches) == 10
            assert callbacks == []
            assert incomplete == []
            assert coordinator.stats()["queueSize"] == 0
            assert coordinator.stats()["skippedCyclesAfterExperimentStop"] == 0
            # Next experiment is not blocked by a completed drain.
            coordinator.start_experiment(uuid4(), _utc())
        finally:
            repo.release.set()
            await coordinator.stop()

    asyncio.run(scenario())


def test_natural_completion_timeout_keeps_evidence_incomplete_and_callbacks_closed():
    async def scenario() -> None:
        experiment_id = uuid4()
        repo = _BatchPredictionRepository()
        callbacks = []
        incomplete = []
        coordinator = PredictionCoordinator(
            predictor=_Predictor(),
            repository=repo,
            prediction_callback=callbacks.append,
            evidence_incomplete_callback=lambda eid, reason: incomplete.append((eid, reason)),
            clock=lambda: _utc(0.5),
            stop_timeout_seconds=0.05,
        )
        coordinator.start_experiment(experiment_id, _utc())
        coordinator.start()
        try:
            _submit_five_services(coordinator, experiment_id)
            await asyncio.wait_for(repo.entered.wait(), timeout=5.0)
            assert coordinator.stats()["queueSize"] == 0  # In flight, not queued.
            await coordinator.finish_experiment(experiment_id)
            assert incomplete == [(
                experiment_id, "Prediction evidence finalization did not finish within its bound."
            )]
            assert callbacks == []
            repo.release.set()
            await asyncio.wait_for(coordinator._queue.join(), timeout=5.0)
            assert callbacks == []
        finally:
            repo.release.set()
            await coordinator.stop()

    asyncio.run(scenario())


def test_prediction_backlog_coalesces_only_waiting_cycles_and_preserves_freshness():
    async def scenario() -> None:
        experiment_id = uuid4()
        repo = _BatchPredictionRepository(partial=True)
        callbacks = []
        now = [_utc(0.5)]
        coordinator = PredictionCoordinator(
            predictor=_Predictor(), repository=repo,
            prediction_callback=callbacks.append, clock=lambda: now[0],
        )
        coordinator.start_experiment(experiment_id, _utc())
        coordinator.start()
        try:
            _submit_five_services(coordinator, experiment_id)
            await asyncio.wait_for(repo.entered.wait(), timeout=5.0)
            # Simulate a slow DB write while the 1 Hz collector keeps sampling.
            for offset in range(1, 8):
                _submit_five_services(coordinator, experiment_id, offset)
            now[0] = _utc(7.5)
            assert coordinator.stats()["queueSize"] == 7
            assert callbacks == []
            repo.release.set()
            await asyncio.wait_for(coordinator._queue.join(), timeout=5.0)
            assert [len(batch) for batch in repo.batches] == [5, 25, 10]
            results = [result for batch in repo.batches for result in batch]
            assert [result.observation_window_end for result in results] == [
                _utc(offset) for offset in range(8) for _ in range(5)
            ]
            assert all(result.status == "unavailable" and result.risk_score is None
                       for result in results[5:25])
            assert all(result.status == "available" for result in results[25:])
            assert callbacks == [result for batch in repo.batches for result in batch[::2]]
            assert coordinator.stats()["droppedCycles"] == 0
            assert coordinator.stats()["queueSize"] == 0
        finally:
            repo.release.set()
            await coordinator.stop()

    asyncio.run(scenario())


def test_coalesced_write_failure_marks_all_rows_and_never_dispatches():
    async def scenario() -> None:
        experiment_id = uuid4()
        repo = _BatchPredictionRepository(fail=True)
        incomplete = []
        callbacks = []
        coordinator = PredictionCoordinator(
            predictor=_Predictor(), repository=repo,
            prediction_callback=callbacks.append,
            evidence_incomplete_callback=lambda eid, reason: incomplete.append((eid, reason)),
            clock=lambda: _utc(2.5),
        )
        coordinator.start_experiment(experiment_id, _utc())
        for offset in range(3):
            _submit_five_services(coordinator, experiment_id, offset)
        repo.release.set()
        coordinator.start()
        try:
            await asyncio.wait_for(coordinator._queue.join(), timeout=5.0)
            assert [len(batch) for batch in repo.batches] == [15]
            assert coordinator.stats()["persistenceFailures"] == 15
            assert incomplete == [(experiment_id, "Prediction persistence failed: RuntimeError")]
            assert callbacks == []
        finally:
            await coordinator.stop()

    asyncio.run(scenario())


def test_coalesced_tail_drains_without_callbacks_during_natural_completion():
    async def scenario() -> None:
        experiment_id = uuid4()
        repo = _BatchPredictionRepository()
        callbacks = []
        incomplete = []
        coordinator = PredictionCoordinator(
            predictor=_Predictor(), repository=repo,
            prediction_callback=callbacks.append,
            evidence_incomplete_callback=lambda eid, reason: incomplete.append((eid, reason)),
            clock=lambda: _utc(2.5),
        )
        coordinator.start_experiment(experiment_id, _utc())
        for offset in range(3):
            _submit_five_services(coordinator, experiment_id, offset)
        coordinator.start()
        try:
            await asyncio.wait_for(repo.entered.wait(), timeout=5.0)
            finishing = asyncio.create_task(coordinator.finish_experiment(experiment_id))
            await asyncio.sleep(0)
            assert not finishing.done()
            repo.release.set()
            await asyncio.wait_for(finishing, timeout=5.0)
            assert [len(batch) for batch in repo.batches] == [15]
            assert callbacks == []
            assert incomplete == []
            assert coordinator.stats()["queueSize"] == 0
            assert coordinator.stats()["skippedCyclesAfterExperimentStop"] == 0
        finally:
            repo.release.set()
            await coordinator.stop()

    asyncio.run(scenario())


def test_coalescing_skips_closed_experiment_and_handles_stop_sentinel():
    async def scenario() -> None:
        old_id, new_id = uuid4(), uuid4()
        repo = _BatchPredictionRepository()
        callbacks = []
        coordinator = PredictionCoordinator(
            predictor=_Predictor(), repository=repo, prediction_callback=callbacks.append,
            clock=lambda: _utc(1.5),
        )
        coordinator.start_experiment(old_id, _utc())
        _submit_five_services(coordinator, old_id)
        coordinator.stop_experiment(old_id)
        coordinator.start_experiment(new_id, _utc())
        _submit_five_services(coordinator, new_id)
        _submit_five_services(coordinator, new_id, 1)
        repo.release.set()
        coordinator.start()
        # stop() enqueues the sentinel before the worker first runs.
        await coordinator.stop()
        await asyncio.wait_for(coordinator._queue.join(), timeout=5.0)
        assert [len(batch) for batch in repo.batches] == [10]
        assert all(result.experiment_id == new_id for result in callbacks)
        assert len(callbacks) == 10
        assert coordinator.stats()["skippedCyclesAfterExperimentStop"] == 1

    asyncio.run(scenario())
