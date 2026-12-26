"""Focused unit tests for ExperimentLifecycle and runner supervision."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set
from uuid import UUID, uuid4

import pytest

from app.monitoring.lifecycle import (
    ExperimentLifecycle,
    ExperimentLifecycleStartupError,
)
from app.monitoring.models import (
    ACTIVE_EXPERIMENT_STATUSES,
    TERMINAL_EXPERIMENT_STATUSES,
    VALID_EXPERIMENT_TRANSITIONS,
    ExperimentRecord,
    PersistenceStatus,
)
from app.monitoring.repositories import (
    ActiveExperimentConflictError,
    ExperimentNotFoundError,
    InvalidExperimentTransitionError,
)
from app.monitoring.runner import LocustRunSpec, RunnerStartupError


class _FakeExperimentRepo:
    def __init__(self) -> None:
        self.records: Dict[UUID, ExperimentRecord] = {}
        self.transitions: List[tuple[UUID, str]] = []

    def seed(self, *, status: str = "queued", name: str = "Exp") -> ExperimentRecord:
        exp = ExperimentRecord(
            id=uuid4(),
            name=name,
            scenario_key="burst",
            policy_mode="fixed",
            status=status,  # type: ignore[arg-type]
            traffic_config={"users": 10, "spawnRate": 2, "durationSeconds": 30},
            created_at=datetime.now(timezone.utc),
        )
        self.records[exp.id] = exp
        return exp

    async def get_by_id(self, experiment_id: UUID) -> Optional[ExperimentRecord]:
        return self.records.get(experiment_id)

    async def get_active(self) -> Optional[ExperimentRecord]:
        for rec in self.records.values():
            if rec.status in ACTIVE_EXPERIMENT_STATUSES:
                return rec
        return None

    async def transition_status(
        self,
        experiment_id: UUID,
        target_status: str,
        *,
        runner_id: Optional[str] = None,
        summary: Optional[Dict[str, Any]] = None,
        failure_reason: Optional[str] = None,
        evidence_incomplete: Optional[bool] = None,
        dropped_count: int = 0,
        rejected_count: int = 0,
        last_error: Optional[str] = None,
    ) -> ExperimentRecord:
        current = self.records[experiment_id]
        incomplete = bool(evidence_incomplete) or dropped_count > 0 or rejected_count > 0
        effective = (
            "incomplete"
            if (target_status == "completed" and incomplete)
            else target_status
        )
        if effective not in VALID_EXPERIMENT_TRANSITIONS[current.status]:
            raise InvalidExperimentTransitionError(
                f"Illegal {current.status} -> {effective}"
            )
        if (
            effective in ACTIVE_EXPERIMENT_STATUSES
            and current.status not in ACTIVE_EXPERIMENT_STATUSES
        ):
            for other in self.records.values():
                if other.id != experiment_id and other.status in ACTIVE_EXPERIMENT_STATUSES:
                    raise ActiveExperimentConflictError("Another experiment active")

        now = datetime.now(timezone.utc)
        merged_summary = dict(current.summary) if current.summary is not None else None
        if summary is not None:
            merged_summary = {**(merged_summary or {}), **summary}
        if incomplete:
            merged_summary = {
                **(merged_summary or {}),
                "evidenceIncomplete": True,
                "droppedCount": dropped_count,
                "rejectedCount": rejected_count,
                "lastError": last_error,
            }
        updated = current.model_copy(
            update={
                "status": effective,
                "runner_id": runner_id if runner_id is not None else current.runner_id,
                "started_at": now if effective == "running" and current.started_at is None else current.started_at,
                "ended_at": now if effective in TERMINAL_EXPERIMENT_STATUSES and current.ended_at is None else current.ended_at,
                "summary": merged_summary,
                "failure_reason": failure_reason if failure_reason is not None else current.failure_reason,
            }
        )
        self.records[experiment_id] = updated
        self.transitions.append((experiment_id, effective))
        return updated


class _FakeCollector:
    def __init__(self, *, fail_on_start: bool = False) -> None:
        self.fail_on_start = fail_on_start
        self.active_experiment_id: Optional[UUID] = None
        self.running = False
        self.stop_calls = 0
        self.incomplete_ids: Set[UUID] = set()

    async def start(self, experiment_id: UUID) -> None:
        if self.fail_on_start:
            raise RuntimeError("collector start failure")
        self.active_experiment_id = experiment_id
        self.running = True

    async def stop(self) -> None:
        self.stop_calls += 1
        self.running = False
        self.active_experiment_id = None

    def is_experiment_incomplete(self, experiment_id: UUID) -> bool:
        return experiment_id in self.incomplete_ids


class _FakeSink:
    def __init__(self) -> None:
        self.incomplete_ids: Set[UUID] = set()
        self.dropped: Dict[UUID, int] = {}

    def status(self) -> PersistenceStatus:
        return self.status_for_experiment(uuid4())

    def status_for_experiment(self, experiment_id: UUID) -> PersistenceStatus:
        return PersistenceStatus(
            db_connected=True,
            buffer_size=0,
            buffer_capacity=2000,
            dropped_count=self.dropped.get(experiment_id, 0),
            rejected_count=0,
            evidence_incomplete=experiment_id in self.incomplete_ids,
            last_error="buffer dropped" if experiment_id in self.incomplete_ids else None,
            last_flush_at=None,
        )


class _FakeProc:
    def __init__(self, runner_id: str = "locust-999", pid: int = 999) -> None:
        self.runner_id = runner_id
        self.pid = pid
        self.returncode: Optional[int] = None
        self._done = asyncio.Event()
        self.terminated = False

    def finish(self, code: int = 0) -> None:
        self.returncode = code
        self._done.set()

    async def wait(self) -> int:
        await self._done.wait()
        assert self.returncode is not None
        return self.returncode

    async def terminate(self, timeout_seconds: float = 5.0) -> int:
        self.terminated = True
        if self.returncode is None:
            self.finish(0)
        return int(self.returncode or 0)


class _FakeRunner:
    def __init__(self, *, fail_startup: bool = False) -> None:
        self.fail_startup = fail_startup
        self.specs: List[LocustRunSpec] = []
        self.procs: List[_FakeProc] = []

    async def start(self, spec: LocustRunSpec) -> _FakeProc:
        self.specs.append(spec)
        if self.fail_startup:
            raise RunnerStartupError("locust failed startup confirmation")
        proc = _FakeProc(runner_id=f"locust-{1000 + len(self.procs)}", pid=1000 + len(self.procs))
        self.procs.append(proc)
        return proc


@pytest.mark.asyncio
async def test_start_confirms_runner_before_running_and_natural_completion_marks_completed():
    repo = _FakeExperimentRepo()
    collector = _FakeCollector()
    sink = _FakeSink()
    runner = _FakeRunner()
    lifecycle = ExperimentLifecycle(
        repository=repo, collector=collector, persistence_sink=sink, runner=runner
    )
    exp = repo.seed(status="queued")

    running = await lifecycle.start(exp.id)
    assert running.status == "running"
    assert running.runner_id == "locust-1000"
    assert running.started_at is not None
    assert collector.active_experiment_id == exp.id
    assert runner.specs[0].experiment_id == exp.id
    assert runner.specs[0].gateway_base_url == "http://127.0.0.1:8000"

    # Idempotent start while actively running.
    again = await lifecycle.start(exp.id)
    assert again.status == "running"
    assert len(runner.procs) == 1

    # Simulate natural timed completion (exit code 0).
    runner.procs[0].finish(0)
    await asyncio.sleep(0.02)

    final = await repo.get_by_id(exp.id)
    assert final is not None
    assert final.status == "completed"
    assert final.ended_at is not None
    assert collector.running is False
    assert repo.transitions == [(exp.id, "starting"), (exp.id, "running"), (exp.id, "completed")]


@pytest.mark.asyncio
async def test_operator_stop_marks_cancelled_and_is_idempotent():
    repo = _FakeExperimentRepo()
    collector = _FakeCollector()
    sink = _FakeSink()
    runner = _FakeRunner()
    lifecycle = ExperimentLifecycle(
        repository=repo, collector=collector, persistence_sink=sink, runner=runner
    )
    exp = repo.seed(status="queued")

    await lifecycle.start(exp.id)
    stopped = await lifecycle.stop(exp.id)
    assert stopped.status == "cancelled"
    assert stopped.ended_at is not None
    assert runner.procs[0].terminated is True
    assert collector.running is False

    # Stop is idempotent on already cancelled run and on queued run.
    stopped_again = await lifecycle.stop(exp.id)
    assert stopped_again.status == "cancelled"
    queued_exp = repo.seed(status="queued")
    assert (await lifecycle.stop(queued_exp.id)).status == "queued"


@pytest.mark.asyncio
async def test_insufficient_evidence_marks_incomplete_on_natural_exit_and_operator_stop():
    repo = _FakeExperimentRepo()
    collector = _FakeCollector()
    sink = _FakeSink()
    runner = _FakeRunner()
    lifecycle = ExperimentLifecycle(
        repository=repo, collector=collector, persistence_sink=sink, runner=runner
    )

    # Case A: natural completion after sink dropped samples -> incomplete.
    exp_a = repo.seed(status="queued")
    await lifecycle.start(exp_a.id)
    sink.incomplete_ids.add(exp_a.id)
    sink.dropped[exp_a.id] = 4
    runner.procs[0].finish(0)
    await asyncio.sleep(0.02)
    rec_a = await repo.get_by_id(exp_a.id)
    assert rec_a is not None
    assert rec_a.status == "incomplete"
    assert rec_a.summary is not None and rec_a.summary["droppedCount"] == 4

    # Case B: operator stop after collector recorded incomplete -> incomplete.
    exp_b = repo.seed(status="queued")
    await lifecycle.start(exp_b.id)
    collector.incomplete_ids.add(exp_b.id)
    stopped_b = await lifecycle.stop(exp_b.id)
    assert stopped_b.status == "incomplete"
    assert stopped_b.summary is not None and stopped_b.summary["evidenceIncomplete"] is True


@pytest.mark.asyncio
async def test_runner_startup_failure_and_unexpected_crash_mark_failed_and_preserve_partial_evidence():
    repo = _FakeExperimentRepo()
    collector = _FakeCollector()
    sink = _FakeSink()
    failing_runner = _FakeRunner(fail_startup=True)
    lifecycle = ExperimentLifecycle(
        repository=repo, collector=collector, persistence_sink=sink, runner=failing_runner
    )

    exp_fail_start = repo.seed(status="queued")
    with pytest.raises(ExperimentLifecycleStartupError):
        await lifecycle.start(exp_fail_start.id)
    rec_start = await repo.get_by_id(exp_fail_start.id)
    assert rec_start is not None
    assert rec_start.status == "failed"
    assert collector.running is False
    assert lifecycle.active_experiment_id is None

    # Unexpected runner crash preserves partial evidence completeness.
    crash_runner = _FakeRunner()
    lifecycle2 = ExperimentLifecycle(
        repository=repo, collector=collector, persistence_sink=sink, runner=crash_runner
    )
    exp_crash = repo.seed(status="queued")
    await lifecycle2.start(exp_crash.id)
    collector.incomplete_ids.add(exp_crash.id)
    crash_runner.procs[0].finish(2)
    await asyncio.sleep(0.02)

    rec_crash = await repo.get_by_id(exp_crash.id)
    assert rec_crash is not None
    assert rec_crash.status == "failed"
    assert rec_crash.failure_reason == "runner_exited_nonzero: code_2"
    assert rec_crash.summary is not None and rec_crash.summary["evidenceIncomplete"] is True
    assert collector.running is False


@pytest.mark.asyncio
async def test_single_active_enforcement_recovery_and_backend_shutdown_cleanup():
    repo = _FakeExperimentRepo()
    collector = _FakeCollector()
    sink = _FakeSink()
    runner = _FakeRunner()
    lifecycle = ExperimentLifecycle(
        repository=repo, collector=collector, persistence_sink=sink, runner=runner
    )

    exp1 = repo.seed(status="queued", name="First")
    exp2 = repo.seed(status="queued", name="Second")
    await lifecycle.start(exp1.id)

    with pytest.raises(ActiveExperimentConflictError):
        await lifecycle.start(exp2.id)
    with pytest.raises(ExperimentNotFoundError):
        await lifecycle.start(uuid4())

    # Backend shutdown terminates active child, stops collector, and marks failed.
    shut = await lifecycle.shutdown()
    assert shut is not None
    assert shut.status == "failed"
    assert shut.failure_reason == "application_shutdown_before_experiment_finalized"
    assert runner.procs[0].terminated is True
    assert collector.running is False

    # Startup recovery finalizes orphaned DB active records.
    orphan = repo.seed(status="running", name="Orphan")
    recovered = await lifecycle.recover_interrupted()
    assert recovered is not None and recovered.id == orphan.id
    assert recovered.status == "failed"
    assert recovered.failure_reason == "application_restarted_before_experiment_finalized"


@pytest.mark.asyncio
async def test_start_running_transition_timeout_retries_once_when_still_starting():
    repo = _FakeExperimentRepo()
    collector = _FakeCollector()
    sink = _FakeSink()
    runner = _FakeRunner()
    exp = repo.seed(status="queued", name="RetryOnce")

    orig_transition = repo.transition_status
    running_attempts = 0

    async def timeout_once_on_running(experiment_id: UUID, target_status: str, **kwargs: Any) -> ExperimentRecord:
        nonlocal running_attempts
        if target_status == "running":
            running_attempts += 1
            if running_attempts == 1:
                raise TimeoutError("asyncpg command timeout")
        return await orig_transition(experiment_id, target_status, **kwargs)

    repo.transition_status = timeout_once_on_running  # type: ignore[method-assign]
    lifecycle = ExperimentLifecycle(
        repository=repo, collector=collector, persistence_sink=sink, runner=runner
    )

    started = await lifecycle.start(exp.id)
    assert running_attempts == 2
    assert len(runner.procs) == 1
    assert started.status == "running"
    assert started.runner_id == runner.procs[0].runner_id
    assert collector.running is True
    await lifecycle.shutdown()


@pytest.mark.asyncio
async def test_start_running_transition_timeout_succeeds_when_readback_already_running_with_same_runner():
    repo = _FakeExperimentRepo()
    collector = _FakeCollector()
    sink = _FakeSink()
    runner = _FakeRunner()
    exp = repo.seed(status="queued", name="AlreadyCommitted")

    orig_transition = repo.transition_status
    running_attempts = 0

    async def commit_then_timeout(experiment_id: UUID, target_status: str, **kwargs: Any) -> ExperimentRecord:
        nonlocal running_attempts
        if target_status == "running":
            running_attempts += 1
            await orig_transition(experiment_id, target_status, **kwargs)
            raise TimeoutError("response lost after commit")
        return await orig_transition(experiment_id, target_status, **kwargs)

    repo.transition_status = commit_then_timeout  # type: ignore[method-assign]
    lifecycle = ExperimentLifecycle(
        repository=repo, collector=collector, persistence_sink=sink, runner=runner
    )

    started = await lifecycle.start(exp.id)
    assert running_attempts == 1
    assert len(runner.procs) == 1
    assert started.status == "running"
    assert started.runner_id == runner.procs[0].runner_id
    assert collector.running is True
    await lifecycle.shutdown()


@pytest.mark.asyncio
async def test_start_running_transition_timeout_rejects_unexpected_runner_or_incompatible_status():
    for scenario in ("wrong_runner", "incompatible_status"):
        repo = _FakeExperimentRepo()
        collector = _FakeCollector()
        sink = _FakeSink()
        runner = _FakeRunner()
        exp = repo.seed(status="queued", name=scenario)

        orig_transition = repo.transition_status
        running_attempts = 0

        async def bad_state_after_timeout(
            experiment_id: UUID, target_status: str, **kwargs: Any
        ) -> ExperimentRecord:
            nonlocal running_attempts
            if target_status == "running":
                running_attempts += 1
                if scenario == "wrong_runner":
                    await orig_transition(experiment_id, "running", runner_id="other-runner-999")
                else:
                    await orig_transition(experiment_id, "failed", failure_reason="external_abort")
                raise TimeoutError("timeout after state divergence")
            return await orig_transition(experiment_id, target_status, **kwargs)

        repo.transition_status = bad_state_after_timeout  # type: ignore[method-assign]
        lifecycle = ExperimentLifecycle(
            repository=repo, collector=collector, persistence_sink=sink, runner=runner
        )

        with pytest.raises(ExperimentLifecycleStartupError):
            await lifecycle.start(exp.id)
        assert running_attempts == 1
        assert len(runner.procs) == 1
        assert runner.procs[0].terminated is True
        assert collector.running is False


@pytest.mark.asyncio
async def test_start_running_transition_timeout_does_not_retry_on_readback_failure():
    repo = _FakeExperimentRepo()
    collector = _FakeCollector()
    sink = _FakeSink()
    runner = _FakeRunner()
    exp = repo.seed(status="queued", name="ReadbackFailure")

    orig_transition = repo.transition_status
    running_attempts = 0

    async def timeout_running(experiment_id: UUID, target_status: str, **kwargs: Any) -> ExperimentRecord:
        nonlocal running_attempts
        if target_status == "running":
            running_attempts += 1
            raise TimeoutError("timeout on running")
        return await orig_transition(experiment_id, target_status, **kwargs)

    orig_get_by_id = repo.get_by_id
    read_calls = 0

    async def fail_readback(experiment_id: UUID) -> Optional[ExperimentRecord]:
        nonlocal read_calls
        read_calls += 1
        if read_calls >= 2:
            raise TimeoutError("timeout on readback")
        return await orig_get_by_id(experiment_id)

    repo.transition_status = timeout_running  # type: ignore[method-assign]
    repo.get_by_id = fail_readback  # type: ignore[method-assign]
    lifecycle = ExperimentLifecycle(
        repository=repo, collector=collector, persistence_sink=sink, runner=runner
    )

    with pytest.raises(ExperimentLifecycleStartupError):
        await lifecycle.start(exp.id)
    assert running_attempts == 1
    assert len(runner.procs) == 1
    assert runner.procs[0].terminated is True
    assert collector.running is False


@pytest.mark.asyncio
async def test_start_running_transition_retry_exhaustion_cleans_up_process_and_collector():
    repo = _FakeExperimentRepo()
    collector = _FakeCollector()
    sink = _FakeSink()
    runner = _FakeRunner()
    exp = repo.seed(status="queued", name="RetryExhausted")

    orig_transition = repo.transition_status
    running_attempts = 0

    async def always_timeout_running(
        experiment_id: UUID, target_status: str, **kwargs: Any
    ) -> ExperimentRecord:
        nonlocal running_attempts
        if target_status == "running":
            running_attempts += 1
            raise TimeoutError("persistent timeout")
        return await orig_transition(experiment_id, target_status, **kwargs)

    repo.transition_status = always_timeout_running  # type: ignore[method-assign]
    lifecycle = ExperimentLifecycle(
        repository=repo, collector=collector, persistence_sink=sink, runner=runner
    )

    with pytest.raises(ExperimentLifecycleStartupError):
        await lifecycle.start(exp.id)
    assert running_attempts == 2
    assert len(runner.procs) == 1
    assert runner.procs[0].terminated is True
    assert collector.running is False
    rec = await repo.get_by_id(exp.id)
    assert rec is not None and rec.status == "failed"
    assert rec.failure_reason == "experiment_start_failed: TimeoutError"


@pytest.mark.asyncio
async def test_failed_startup_after_controller_registration_closes_controller_and_resets_limits():
    from app.controller.authorization import AutomaticEnforcementGate
    from app.controller.controller import AdaptiveController, EXPECTED_MODEL_VERSION
    from app.controller.integration import ControllerIntegration
    from app.gateway.policy import PolicyVersionTracker
    from app.gateway.registry import ServiceRegistry
    from app.monitoring.models import service_id_for_key
    from app.predictor.contracts import PredictionResult
    from tests.gateway.fake_traffic import FakeTrafficManager

    for failure_stage in ("collector_fail", "runner_fail"):
        repo = _FakeExperimentRepo()
        collector = _FakeCollector(fail_on_start=(failure_stage == "collector_fail"))
        sink = _FakeSink()
        runner = _FakeRunner(fail_startup=(failure_stage == "runner_fail"))

        reg = ServiceRegistry.from_defaults()
        tm = FakeTrafficManager.from_config({s.key: s.configured_rps_limit for s in reg.list()})
        tracker = PolicyVersionTracker()
        ctrl = AdaptiveController(
            registry=reg,
            traffic_manager=tm,
            version_tracker=tracker,
            expected_model_version=EXPECTED_MODEL_VERSION,
        )
        integration = ControllerIntegration(
            ctrl,
            lambda _sid: "identity",
            authorization_gate=AutomaticEnforcementGate(enabled=False),
            registry=reg,
            traffic_manager=tm,
        )
        lifecycle = ExperimentLifecycle(
            repository=repo,
            collector=collector,
            persistence_sink=sink,
            runner=runner,
            controller_integration=integration,
        )

        # Simulate stale non-baseline rate before failed startup.
        tm.update_service_policy("identity", 64.0)
        exp = repo.seed(status="queued", name=f"Fail-{failure_stage}")
        exp = exp.model_copy(update={"policy_mode": "adaptive"})
        repo.records[exp.id] = exp

        with pytest.raises(ExperimentLifecycleStartupError):
            await lifecycle.start(exp.id)

        assert ctrl.is_experiment_open(exp.id) is False
        assert exp.id in integration._closed_experiment_ids
        assert tm.snapshot("identity").refill_rate == pytest.approx(80.0)

        # Late predictions for the failed run must be ignored/blocked as closed.
        now = datetime.now(timezone.utc)
        pred = PredictionResult(
            experiment_id=exp.id,
            service_id=service_id_for_key("identity"),
            created_at=now,
            observation_window_start=now,
            observation_window_end=now,
            model_version=EXPECTED_MODEL_VERSION,
            status="available",
            risk_score=0.80,
            input_features={
                "cpu": 50.0,
                "latencyMs": 120.0,
                "rps": 20.0,
                "errorRate": 0.01,
                "queueDepth": 1,
            },
        )
        late = await integration.apply_phase4_policy_proposal(pred, service_key="identity")
        assert late.decision_state.value == "unavailable"
        assert "closed" in late.reason.lower()
