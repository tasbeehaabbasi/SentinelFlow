"""P0-P2 regression, security, concurrency, and startup reconciliation tests (M5.1)."""
from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime, timezone
import json
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4

import pytest

from app.monitoring.degradation import (
    DegradationOrchestrationError,
    DegradationOrchestrator,
    InMemoryServiceControlClient,
    LoopbackServiceControlClient,
)
from app.monitoring.lifecycle import (
    ExperimentLifecycle,
    ExperimentLifecycleStartupError,
)
from app.monitoring.runner import ManagedLocustProcess
from app.monitoring.models import (
    ACTIVE_EXPERIMENT_STATUSES,
    VALID_EXPERIMENT_TRANSITIONS,
    ExperimentRecord,
    PersistenceStatus,
)
from app.services.profiles import CANONICAL_SERVICE_KEYS, DEFAULT_SERVICE_PROFILES
from app.services.simulation import ServiceSimulator

_SECRET = "sflow_ctrl_9b41e2f0a8d74c15b6e3c9102f4d8e7a"


def _make_exp(
    *,
    scenario_key: str = "degraded_service",
    status: str = "queued",
    target_service: str = "heavy_compute",
    degrade_after_seconds: Optional[float] = 0.0,
    degrade_duration_seconds: Optional[float] = None,
    duration_seconds: int = 30,
    exp_id: Optional[UUID] = None,
) -> ExperimentRecord:
    tc: Dict[str, Any] = {
        "users": 10,
        "spawnRate": 5.0,
        "durationSeconds": duration_seconds,
        "targetService": target_service,
    }
    if degrade_after_seconds is not None:
        tc["degradeAfterSeconds"] = degrade_after_seconds
    if degrade_duration_seconds is not None:
        tc["degradeDurationSeconds"] = degrade_duration_seconds
    return ExperimentRecord(
        id=exp_id or uuid4(),
        name=f"p2-{scenario_key}",
        scenario_key=scenario_key,  # type: ignore[arg-type]
        policy_mode="fixed",
        status=status,  # type: ignore[arg-type]
        traffic_config=tc,
        created_at=datetime.now(timezone.utc),
    )


class _Repo:
    def __init__(self) -> None:
        self.records: Dict[UUID, ExperimentRecord] = {}

    def add(self, exp: ExperimentRecord) -> ExperimentRecord:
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
        assert effective in VALID_EXPERIMENT_TRANSITIONS[current.status]
        merged = {**(current.summary or {}), **(summary or {})} if (current.summary or summary) else None
        if incomplete:
            merged = {**(merged or {}), "evidenceIncomplete": True}
        updated = current.model_copy(
            update={
                "status": effective,
                "runner_id": runner_id or current.runner_id,
                "summary": merged,
                "failure_reason": failure_reason or current.failure_reason,
            }
        )
        self.records[experiment_id] = updated
        return updated

    async def merge_summary(self, experiment_id: UUID, summary_patch: Dict[str, Any]) -> ExperimentRecord:
        current = self.records[experiment_id]
        merged = {**(current.summary or {}), **summary_patch}
        updated = current.model_copy(update={"summary": merged})
        self.records[experiment_id] = updated
        return updated


class _Collector:
    def __init__(self, *, fail_stop: bool = False) -> None:
        self.active_experiment_id: Optional[UUID] = None
        self.running = False
        self.fail_stop = fail_stop
        self.incomplete_ids: set[UUID] = set()

    async def start(self, experiment_id: UUID) -> None:
        self.active_experiment_id = experiment_id
        self.running = True

    async def stop(self) -> None:
        self.running = False
        self.active_experiment_id = None
        if self.fail_stop:
            raise RuntimeError("collector stop exploded")

    def is_experiment_incomplete(self, experiment_id: UUID) -> bool:
        return experiment_id in self.incomplete_ids

    def stats(self) -> Any:
        return type("Stats", (), {"cycles_completed": 2, "rows_submitted": 20})()


class _Sink:
    def status_for_experiment(self, _experiment_id: UUID) -> PersistenceStatus:
        return PersistenceStatus(
            db_connected=True,
            buffer_size=0,
            buffer_capacity=2000,
            dropped_count=0,
            rejected_count=0,
            evidence_incomplete=False,
        )

    def status(self) -> PersistenceStatus:
        return self.status_for_experiment(uuid4())


class _EpochProc:
    def __init__(self, shared_epoch: Optional[float] = None) -> None:
        self.runner_id = "locust-epoch-1"
        self.pid = 7777
        self.returncode: Optional[int] = None
        self.shared_epoch_monotonic = shared_epoch
        self.terminated = False
        self._done = asyncio.get_running_loop().create_future()

    def finish(self, code: int) -> None:
        if not self._done.done():
            self.returncode = code
            self._done.set_result(code)

    async def wait(self) -> int:
        return await self._done

    async def terminate(self, timeout_seconds: float = 5.0) -> int:
        self.terminated = True
        self.finish(0)
        return 0


class _EpochRunner:
    def __init__(self, shared_epoch: Optional[float] = None) -> None:
        self.shared_epoch = shared_epoch
        self.procs: List[_EpochProc] = []

    async def start(self, _spec: Any) -> _EpochProc:
        proc = _EpochProc(shared_epoch=self.shared_epoch)
        self.procs.append(proc)
        return proc


def _sims() -> Dict[str, ServiceSimulator]:
    return {
        k: ServiceSimulator(replace(DEFAULT_SERVICE_PROFILES[k], latency_jitter_ms=0.0, base_error_rate=0.0))
        for k in CANONICAL_SERVICE_KEYS
    }


@pytest.mark.asyncio
async def test_duplicate_sequential_and_concurrent_prepare_rejected_without_orphaning():
    sims = _sims()
    orch = DegradationOrchestrator(control_client=InMemoryServiceControlClient(sims))
    exp = _make_exp(degrade_after_seconds=1.0, degrade_duration_seconds=5.0)

    await orch.prepare(exp)
    await orch.arm(exp.id)

    # Sequential duplicate prepare for same ID is rejected without touching active run/timer.
    with pytest.raises(DegradationOrchestrationError, match="already prepared"):
        await orch.prepare(exp)

    # Second experiment targeting same or different service is also rejected while active.
    exp2 = _make_exp(target_service="heavy_compute")
    with pytest.raises(DegradationOrchestrationError, match="already active"):
        await orch.prepare(exp2)

    await orch.cleanup(exp.id)

    # Concurrent duplicate prepare for the same ID: only one succeeds.
    exp3 = _make_exp()
    r1, r2 = await asyncio.gather(
        orch.prepare(exp3),
        orch.prepare(exp3),
        return_exceptions=True,
    )
    errors = [r for r in (r1, r2) if isinstance(r, DegradationOrchestrationError)]
    assert len(errors) == 1
    await orch.cleanup(exp3.id)


@pytest.mark.asyncio
async def test_unresolved_lease_retained_blocks_conflict_and_retries_without_rewriting_outcome():
    sims = _sims()
    inner = InMemoryServiceControlClient(sims)

    class _FlakyRestoreClient:
        def __init__(self) -> None:
            self.fail_restore = True
            self.timeout_activate = False

        async def get_state(self, service_key: str) -> Dict[str, Any]:
            return await inner.get_state(service_key)

        async def activate(self, service_key: str, experiment_id: UUID) -> Dict[str, Any]:
            if self.timeout_activate:
                # Simulate service receiving activate before client timed out.
                await inner.activate(service_key, experiment_id)
                raise TimeoutError("ack lost")
            return await inner.activate(service_key, experiment_id)

        async def restore(self, service_key: str, experiment_id: UUID) -> Dict[str, Any]:
            if self.fail_restore:
                raise ConnectionError("service unreachable")
            return await inner.restore(service_key, experiment_id)

    flaky = _FlakyRestoreClient()
    orch = DegradationOrchestrator(control_client=flaky)
    repo = _Repo()
    collector = _Collector(fail_stop=True)
    runner = _EpochRunner(shared_epoch=500.0)
    lifecycle = ExperimentLifecycle(
        repository=repo,
        collector=collector,
        persistence_sink=_Sink(),
        runner=runner,
        degradation_orchestrator=orch,
    )

    exp1 = repo.add(_make_exp(degrade_after_seconds=0.0, duration_seconds=30))
    await lifecycle.start(exp1.id)
    assert sims["heavy_compute"].get_status_snapshot()["degradationActive"] is True

    # Natural exit=0 while collector.stop() AND restore() BOTH fail:
    # Experiment remains "completed", while restorationStatus is "failed" and lease is retained!
    runner.procs[0].finish(0)
    await asyncio.sleep(0.03)
    rec1 = await repo.get_by_id(exp1.id)
    assert rec1 is not None
    assert rec1.status == "completed"
    assert rec1.summary is not None
    assert rec1.summary["degradation"]["restorationStatus"] == "failed"
    assert rec1.summary["degradation"]["restoreError"] == "restore_failed: ConnectionError"
    assert exp1.id in orch.unresolved_experiment_ids()

    # Conflicting experiment on heavy_compute is blocked while unresolved lease exists.
    exp_conflict = repo.add(_make_exp(target_service="heavy_compute", degrade_after_seconds=0.0))
    with pytest.raises(Exception):
        await lifecycle.start(exp_conflict.id)

    # Concurrent cleanup calls on exp1 are safe and do not lose unresolved state.
    c1, c2 = await asyncio.gather(orch.cleanup(exp1.id), orch.cleanup(exp1.id))
    assert c1 is not None and c2 is not None
    assert exp1.id in orch.unresolved_experiment_ids()

    # Service becomes reachable -> retry_restoration positively confirms & preserves outcome!
    flaky.fail_restore = False
    retried = await lifecycle.retry_restoration(exp1.id)
    assert retried["restorationStatus"] == "restored"
    assert retried["restored"] is True
    assert "restore_failed: ConnectionError" in retried["restoreErrorHistory"]
    assert exp1.id not in orch.unresolved_experiment_ids()
    assert sims["heavy_compute"].get_status_snapshot()["degradationActive"] is False

    rec1_after = await repo.get_by_id(exp1.id)
    assert rec1_after is not None and rec1_after.status == "completed"
    assert rec1_after.summary["degradation"]["restorationStatus"] == "restored"

    # Activation timeout where ack was lost -> cleanup still restores the acquired lease!
    flaky.timeout_activate = True
    exp_ack_lost = _make_exp(degrade_after_seconds=0.0)
    await orch.prepare(exp_ack_lost)
    with pytest.raises(TimeoutError):
        await orch.arm(exp_ack_lost.id)
    assert sims["heavy_compute"].get_degradation_lease_state()["activeExperimentId"] == str(exp_ack_lost.id)
    cleaned = await orch.cleanup(exp_ack_lost.id)
    assert cleaned is not None and cleaned["restorationStatus"] == "restored"
    assert sims["heavy_compute"].get_degradation_lease_state()["activeExperimentId"] is None


@pytest.mark.asyncio
async def test_shared_epoch_from_runner_aligns_degradation_schedule():
    sims = _sims()
    now = [1000.0]
    orch = DegradationOrchestrator(
        control_client=InMemoryServiceControlClient(sims),
        clock=lambda: now[0],
    )
    repo = _Repo()
    # Runner reports shared child epoch = 1002.5 (2.5s after parent start began).
    runner = _EpochRunner(shared_epoch=1002.5)
    lifecycle = ExperimentLifecycle(
        repository=repo,
        collector=_Collector(),
        persistence_sink=_Sink(),
        runner=runner,
        degradation_orchestrator=orch,
        clock=lambda: now[0],
    )
    exp = repo.add(
        _make_exp(
            scenario_key="recovery",
            target_service="heavy_compute",
            degrade_after_seconds=5.0,
            degrade_duration_seconds=11.0,
            duration_seconds=20,
        )
    )
    await lifecycle.start(exp.id)
    state = orch._runs[exp.id]
    assert state.start_monotonic == 1002.5
    await lifecycle.stop(exp.id)


@pytest.mark.asyncio
async def test_loopback_client_rejects_malformed_and_mismatched_control_responses():
    async def serve_one(payload_bytes: bytes) -> int:
        async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await reader.readline()
            writer.write(payload_bytes)
            await writer.drain()
            writer.close()

        srv = await asyncio.start_server(handler, host="127.0.0.1", port=0)
        return srv, int(srv.sockets[0].getsockname()[1])

    bad_responses = [
        b'{"version": true, "ok": true}\n',
        b'{"version": 1.0, "ok": true}\n',
        b'{"version": 1, "ok": "yes", "action": "get_state"}\n',
        b'{"version": 1, "ok": true, "action": "activate", "serviceKey": "heavy_compute", "degradationActive": true}\n',
        b'{"version": 1, "ok": true, "action": "get_state", "state": {}}\n',
        b'{"version": 1, "ok": true, "action": "get_state", "state": {"serviceKey": "identity", "degradationActive": false, "configuredDegraded": false, "runtimeOverride": null, "scheduleState": "disabled", "activeExperimentId": null}}\n',
        b'{"version": 1, "ok": true, "action": "get_state"}',  # unterminated frame
    ]
    for raw in bad_responses:
        srv, port = await serve_one(raw)
        try:
            client = LoopbackServiceControlClient(
                control_ports={"heavy_compute": port},
                control_secret=_SECRET,
                timeout_seconds=0.5,
            )
            with pytest.raises((RuntimeError, DegradationOrchestrationError)):
                await client.get_state("heavy_compute")
        finally:
            srv.close()
            await srv.wait_closed()


@pytest.mark.asyncio
async def test_startup_orphan_lease_reconciliation_preserves_active_and_handles_unreachables():
    sims = _sims()
    repo = _Repo()

    # 1. Orphaned lease on heavy_compute (terminal completed experiment)
    orphan_exp = repo.add(_make_exp(status="completed", target_service="heavy_compute"))
    sims["heavy_compute"].activate_experiment_degradation(orphan_exp.id)

    # 2. Legitimate active lease on worker (running experiment)
    active_exp = repo.add(_make_exp(status="running", target_service="worker"))
    sims["worker"].activate_experiment_degradation(active_exp.id)

    # 3. Unreachable service (query throws ConnectionError)
    inner = InMemoryServiceControlClient(sims)

    class _PartialReachableClient:
        async def get_state(self, service_key: str) -> Dict[str, Any]:
            if service_key == "query":
                raise ConnectionError("query down")
            return await inner.get_state(service_key)

        async def activate(self, service_key: str, experiment_id: UUID) -> Dict[str, Any]:
            return await inner.activate(service_key, experiment_id)

        async def restore(self, service_key: str, experiment_id: UUID) -> Dict[str, Any]:
            return await inner.restore(service_key, experiment_id)

    orch = DegradationOrchestrator(control_client=_PartialReachableClient())
    lifecycle = ExperimentLifecycle(
        repository=repo,
        collector=_Collector(),
        persistence_sink=_Sink(),
        runner=_EpochRunner(),
        degradation_orchestrator=orch,
    )

    report = await lifecycle.reconcile_service_leases()
    assert report is not None
    assert report["status"] == "reconciled_with_unresolved"
    assert {"serviceKey": "heavy_compute", "experimentId": str(orphan_exp.id)} in report["restored"]
    assert {"serviceKey": "worker", "experimentId": str(active_exp.id)} in report["activePreserved"]
    assert any(u["serviceKey"] == "query" for u in report["unresolved"])

    # Verify orphan restored, active preserved, and summary merged safely!
    assert sims["heavy_compute"].get_status_snapshot()["degradationActive"] is False
    assert sims["worker"].get_status_snapshot()["degradationActive"] is True
    assert repo.records[orphan_exp.id].summary["degradation"]["reconciledOnStartup"] is True

    # Repeated reconciliation is safe and idempotent.
    report2 = await lifecycle.reconcile_service_leases()
    assert report2 is not None and report2["restored"] == []
    assert sims["worker"].get_status_snapshot()["degradationActive"] is True

    # Persistence unavailable (repository=None): conservatively does NOT blindly restore worker!
    orch_no_db = DegradationOrchestrator(control_client=inner)
    report_no_db = await orch_no_db.reconcile_orphaned_leases(repository=None)
    assert report_no_db["status"] == "reconciled_with_unresolved"
    assert sims["worker"].get_status_snapshot()["degradationActive"] is True
    assert active_exp.id in orch_no_db.unresolved_experiment_ids()


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario_key", ["degraded_service", "recovery"])
@pytest.mark.parametrize(
    "bad_epoch",
    [None, "not-a-float", True, False, float("nan"), float("inf"), float("-inf"), -1.0],
)
async def test_missing_or_invalid_shared_epoch_fails_degradation_startup_and_cleans_up(
    scenario_key: str,
    bad_epoch: Any,
):
    sims = _sims()
    clock_calls = [0]

    def fail_if_fallback_clock() -> float:
        clock_calls[0] += 1
        return 9999.0

    orch = DegradationOrchestrator(
        control_client=InMemoryServiceControlClient(sims),
        clock=fail_if_fallback_clock,
    )
    repo = _Repo()
    collector = _Collector()
    runner = _EpochRunner(shared_epoch=bad_epoch)
    lifecycle = ExperimentLifecycle(
        repository=repo,
        collector=collector,
        persistence_sink=_Sink(),
        runner=runner,
        degradation_orchestrator=orch,
        clock=fail_if_fallback_clock,
    )

    exp = repo.add(
        _make_exp(
            scenario_key=scenario_key,
            target_service="heavy_compute",
            degrade_after_seconds=5.0,
            degrade_duration_seconds=11.0 if scenario_key == "recovery" else None,
            duration_seconds=20,
        )
    )
    with pytest.raises(ExperimentLifecycleStartupError, match="Shared Locust experiment epoch"):
        await lifecycle.start(exp.id)

    # Independent Gateway clock fallback must never be used.
    assert clock_calls[0] == 0
    # Experiment must never reach running; finalized as failed with cleanup done.
    rec = await repo.get_by_id(exp.id)
    assert rec is not None
    assert rec.status == "failed"
    assert rec.failure_reason == "experiment_start_failed: SharedExperimentEpochError"
    assert rec.summary is not None
    assert rec.summary["degradation"]["activated"] is False
    assert rec.summary["degradation"]["restorationStatus"] == "restored"
    # Locust terminated, collector stopped, and no active timers or leases remain.
    assert len(runner.procs) == 1 and runner.procs[0].terminated is True
    assert collector.running is False
    assert orch.active_experiment_ids() == ()
    assert sims["heavy_compute"].get_status_snapshot()["degradationActive"] is False
    assert sims["heavy_compute"].get_degradation_lease_state()["activeExperimentId"] is None


@pytest.mark.asyncio
async def test_epoch_failure_cleanup_attempts_restoration_if_activation_may_have_occurred():
    sims = _sims()
    inner = InMemoryServiceControlClient(sims)
    restore_calls: List[str] = []

    class _TrackingClient:
        async def get_state(self, service_key: str) -> Dict[str, Any]:
            return await inner.get_state(service_key)

        async def activate(self, service_key: str, experiment_id: UUID) -> Dict[str, Any]:
            return await inner.activate(service_key, experiment_id)

        async def restore(self, service_key: str, experiment_id: UUID) -> Dict[str, Any]:
            restore_calls.append(service_key)
            return await inner.restore(service_key, experiment_id)

    orch = DegradationOrchestrator(control_client=_TrackingClient())
    repo = _Repo()
    collector = _Collector()
    runner = _EpochRunner(shared_epoch=None)
    lifecycle = ExperimentLifecycle(
        repository=repo,
        collector=collector,
        persistence_sink=_Sink(),
        runner=runner,
        degradation_orchestrator=orch,
    )

    exp = repo.add(
        _make_exp(
            scenario_key="degraded_service",
            target_service="heavy_compute",
            degrade_after_seconds=0.0,
            duration_seconds=20,
        )
    )
    # Simulate an edge case where activation_attempted/lease_held was set before arm/epoch failure
    orig_prepare = orch.prepare

    async def prepare_and_mark_attempted(experiment: Any) -> Any:
        plan = await orig_prepare(experiment)
        sims["heavy_compute"].activate_experiment_degradation(experiment.id)
        orch._runs[experiment.id].activation_attempted = True
        orch._runs[experiment.id].lease_held = True
        return plan

    orch.prepare = prepare_and_mark_attempted  # type: ignore[method-assign]

    with pytest.raises(ExperimentLifecycleStartupError, match="Shared Locust experiment epoch"):
        await lifecycle.start(exp.id)

    assert restore_calls == ["heavy_compute"]
    assert sims["heavy_compute"].get_status_snapshot()["degradationActive"] is False
    assert sims["heavy_compute"].get_degradation_lease_state()["activeExperimentId"] is None
    assert runner.procs[0].terminated is True
    assert collector.running is False


@pytest.mark.asyncio
async def test_normal_scenario_does_not_require_shared_epoch():
    sims = _sims()
    orch = DegradationOrchestrator(control_client=InMemoryServiceControlClient(sims))
    repo = _Repo()
    collector = _Collector()
    runner = _EpochRunner(shared_epoch=None)
    lifecycle = ExperimentLifecycle(
        repository=repo,
        collector=collector,
        persistence_sink=_Sink(),
        runner=runner,
        degradation_orchestrator=orch,
    )

    exp = repo.add(
        ExperimentRecord(
            id=uuid4(),
            name="normal-no-epoch",
            scenario_key="normal",
            policy_mode="fixed",
            status="queued",
            traffic_config={"users": 5, "spawnRate": 2.0, "durationSeconds": 20},
            created_at=datetime.now(timezone.utc),
        )
    )
    started = await lifecycle.start(exp.id)
    assert started.status == "running"
    stopped = await lifecycle.stop(exp.id)
    assert stopped.status == "cancelled"


@pytest.mark.asyncio
async def test_managed_locust_process_rejects_malformed_epoch_lines_and_captures_valid():
    class _FakeStream:
        def __init__(self, lines: List[bytes]) -> None:
            self._lines = list(lines)

        async def readline(self) -> bytes:
            if not self._lines:
                return b""
            return self._lines.pop(0)

    class _FakeSubproc:
        def __init__(self, lines: List[bytes]) -> None:
            self.pid = 9001
            self.returncode: Optional[int] = None
            self.stdout = _FakeStream(lines)
            self.stderr = _FakeStream([])

        async def wait(self) -> int:
            return 0

        def terminate(self) -> None:
            self.returncode = 0

        def kill(self) -> None:
            self.returncode = -9

    bad_proc = ManagedLocustProcess(
        _FakeSubproc([b"SENTINELFLOW_EPOCH=nan\n", b"SENTINELFLOW_EPOCH=-5.0\n", b"SENTINELFLOW_EPOCH=inf\n"])
    )
    await bad_proc._await_drains(timeout_seconds=1.0)
    assert bad_proc.shared_epoch_monotonic is None

    good_proc = ManagedLocustProcess(_FakeSubproc([b"SENTINELFLOW_EPOCH=1234.567890\n"]))
    await good_proc._await_drains(timeout_seconds=1.0)
    assert good_proc.shared_epoch_monotonic == pytest.approx(1234.567890)
