"""Comprehensive M5.1 tests for DegradationOrchestrator, timing, and lifecycle integration."""
from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime, timezone
import json
import time
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import httpx
import pytest

from app.gateway.config import GatewayConfig
from app.gateway.registry import ServiceRegistry
from app.main import create_app
from app.monitoring.degradation import (
    DegradationOrchestrationError,
    DegradationOrchestrator,
    InMemoryServiceControlClient,
    LoopbackServiceControlClient,
    resolve_degradation_plan,
)
from app.monitoring.lifecycle import (
    ExperimentLifecycle,
    ExperimentLifecycleStartupError,
)
from app.monitoring.models import (
    ACTIVE_EXPERIMENT_STATUSES,
    VALID_EXPERIMENT_TRANSITIONS,
    ExperimentCreateInput,
    ExperimentRecord,
    PersistenceStatus,
)
from app.monitoring.repositories import InvalidExperimentTransitionError
from app.monitoring.runner import LocustRunSpec, RunnerStartupError, build_locust_env
from app.services.control import InternalControlServer
from app.services.profiles import DEFAULT_SERVICE_PROFILES, CANONICAL_SERVICE_KEYS
from app.services.simulation import ServiceSimulator
from load_testing.scenarios import compute_shape_tick, resolve_scenario_config

_TEST_SECRET = "sflow_ctrl_81d3f4a0e9c24b71a6d5e0f318c7b2a9"


def _make_experiment(
    *,
    scenario_key: str = "degraded_service",
    policy_mode: str = "fixed",
    users: int = 10,
    spawn_rate: float = 5.0,
    duration_seconds: int = 30,
    target_service: Optional[str] = None,
    degrade_after_seconds: Optional[float] = None,
    degrade_duration_seconds: Optional[float] = None,
    exp_id: Optional[UUID] = None,
) -> ExperimentRecord:
    tc: Dict[str, Any] = {
        "users": users,
        "spawnRate": spawn_rate,
        "durationSeconds": duration_seconds,
    }
    if target_service is not None:
        tc["targetService"] = target_service
    if degrade_after_seconds is not None:
        tc["degradeAfterSeconds"] = degrade_after_seconds
    if degrade_duration_seconds is not None:
        tc["degradeDurationSeconds"] = degrade_duration_seconds
    return ExperimentRecord(
        id=exp_id or uuid4(),
        name=f"test-{scenario_key}",
        scenario_key=scenario_key,  # type: ignore[arg-type]
        policy_mode=policy_mode,  # type: ignore[arg-type]
        status="queued",
        traffic_config=tc,
        created_at=datetime.now(timezone.utc),
    )


class _StubRepo:
    def __init__(self) -> None:
        self.records: Dict[UUID, ExperimentRecord] = {}
        self.events: List[str] = []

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
        if effective not in VALID_EXPERIMENT_TRANSITIONS[current.status]:
            raise InvalidExperimentTransitionError(
                f"Illegal {current.status} -> {effective}"
            )
        self.events.append(f"repo.transition:{effective}")
        merged_summary = dict(current.summary) if current.summary is not None else None
        if summary is not None:
            merged_summary = {**(merged_summary or {}), **summary}
        if incomplete:
            merged_summary = {
                **(merged_summary or {}),
                "evidenceIncomplete": True,
                "droppedCount": dropped_count,
                "rejectedCount": rejected_count,
            }
        updated = current.model_copy(
            update={
                "status": effective,
                "runner_id": runner_id or current.runner_id,
                "summary": merged_summary,
                "failure_reason": failure_reason or current.failure_reason,
            }
        )
        self.records[experiment_id] = updated
        return updated


class _StubCollector:
    def __init__(self, events: Optional[List[str]] = None) -> None:
        self.active_experiment_id: Optional[UUID] = None
        self.running: bool = False
        self.events = events if events is not None else []
        self.incomplete_ids: set[UUID] = set()

    async def start(self, experiment_id: UUID) -> None:
        self.events.append("collector.start")
        self.active_experiment_id = experiment_id
        self.running = True

    async def stop(self) -> None:
        self.events.append("collector.stop")
        self.running = False
        self.active_experiment_id = None

    def is_experiment_incomplete(self, experiment_id: UUID) -> bool:
        return experiment_id in self.incomplete_ids

    def stats(self) -> Any:
        return type("Stats", (), {"cycles_completed": 3, "rows_submitted": 30})()


class _StubSink:
    def status_for_experiment(self, _experiment_id: UUID) -> PersistenceStatus:
        return PersistenceStatus(
            db_connected=True,
            buffer_size=0,
            buffer_capacity=2000,
            dropped_count=0,
            rejected_count=0,
            last_flush_at=None,
            last_error=None,
            evidence_incomplete=False,
        )

    def status(self) -> PersistenceStatus:
        return self.status_for_experiment(uuid4())


class _StubProc:
    def __init__(self, runner_id: str = "locust-stub-1") -> None:
        self.runner_id = runner_id
        self.pid = 42424
        self.returncode: Optional[int] = None
        self.shared_epoch_monotonic: Optional[float] = time.monotonic()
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


class _StubRunner:
    def __init__(
        self,
        *,
        events: Optional[List[str]] = None,
        fail_startup: bool = False,
    ) -> None:
        self.events = events if events is not None else []
        self.fail_startup = fail_startup
        self.specs: List[LocustRunSpec] = []
        self.procs: List[_StubProc] = []

    async def start(self, spec: LocustRunSpec) -> _StubProc:
        self.events.append("runner.start")
        self.specs.append(spec)
        if self.fail_startup:
            raise RunnerStartupError("simulated locust startup failure")
        proc = _StubProc(f"locust-{len(self.procs) + 1}")
        self.procs.append(proc)
        return proc


async def _wait_until(predicate, *, timeout: float = 1.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.01)
    assert predicate()


def _all_simulators(**overrides: Dict[str, Any]) -> Dict[str, ServiceSimulator]:
    sims: Dict[str, ServiceSimulator] = {}
    for key in CANONICAL_SERVICE_KEYS:
        kwargs: Dict[str, Any] = {
            "latency_jitter_ms": 0.0,
            "base_error_rate": 0.0,
            "random_seed": 11,
        }
        kwargs.update(overrides.get(key, {}))
        sims[key] = ServiceSimulator(replace(DEFAULT_SERVICE_PROFILES[key], **kwargs))
    return sims


def test_scenario_timing_validation_and_recovery_shape_parity():
    # degraded_service defaults: heavy_compute, 5.0s delay, duration=None (until stop)
    exp_deg = _make_experiment(scenario_key="degraded_service", duration_seconds=20)
    plan_deg = resolve_degradation_plan(exp_deg)
    assert plan_deg is not None
    assert plan_deg.target_service == "heavy_compute"
    assert plan_deg.delay_seconds == 5.0
    assert plan_deg.degrade_duration_seconds is None

    # Explicit delay=0.0 is preserved (not overwritten by default 5.0!)
    exp_zero = _make_experiment(
        scenario_key="degraded_service",
        duration_seconds=10,
        target_service="worker",
        degrade_after_seconds=0.0,
        degrade_duration_seconds=4.0,
    )
    plan_zero = resolve_degradation_plan(exp_zero)
    assert plan_zero is not None
    assert plan_zero.target_service == "worker"
    assert plan_zero.delay_seconds == 0.0
    assert plan_zero.degrade_duration_seconds == 4.0

    # Recovery requires >= 20s and produces 25%-80% degradation matching Locust load shape.
    with pytest.raises(ValueError, match="durationSeconds >= 20"):
        ExperimentCreateInput.model_validate(
            {
                "name": "too short recovery",
                "scenarioKey": "recovery",
                "policyMode": "fixed",
                "trafficConfig": {"users": 10, "spawnRate": 5, "durationSeconds": 19},
            }
        )

    exp_rec = _make_experiment(scenario_key="recovery", users=20, duration_seconds=40)
    plan_rec = resolve_degradation_plan(exp_rec)
    assert plan_rec is not None
    assert plan_rec.delay_seconds == 10.0  # 25% of 40s
    assert plan_rec.degrade_duration_seconds == 22.0  # 55% of 40s -> ends at 32.0s (80%)

    locust_cfg = resolve_scenario_config(
        {
            "SENTINELFLOW_SCENARIO_KEY": "recovery",
            "SENTINELFLOW_TRAFFIC_USERS": "20",
            "SENTINELFLOW_TRAFFIC_SPAWN_RATE": "5",
            "SENTINELFLOW_TRAFFIC_DURATION_SECONDS": "40",
        }
    )
    # 0-25% baseline (not degraded): 30% users = 6
    assert compute_shape_tick(locust_cfg, 5.0) == (6, 5.0)
    # 25-55% degraded overload (after delay_seconds=10): 100% users = 20
    assert compute_shape_tick(locust_cfg, plan_rec.delay_seconds) == (20, 20.0)
    # 55-80% reduced traffic still degraded: 50% users = 10
    assert compute_shape_tick(locust_cfg, 25.0) == (10, 20.0)
    # >= 80% restored recovery observation (at delay+duration=32): 25% users = 5
    restore_at = plan_rec.delay_seconds + float(plan_rec.degrade_duration_seconds)
    assert restore_at == 32.0
    assert compute_shape_tick(locust_cfg, restore_at) == (5, 5.0)

    # Reject invalid timing combinations without clamping.
    for bad_tc in [
        {"users": 5, "spawnRate": 2, "durationSeconds": 10, "degradeAfterSeconds": 10},
        {"users": 5, "spawnRate": 2, "durationSeconds": 20, "degradeAfterSeconds": -1},
        {"users": 5, "spawnRate": 2, "durationSeconds": 20, "degradeDurationSeconds": 0},
    ]:
        with pytest.raises(ValueError):
            ExperimentCreateInput.model_validate(
                {
                    "name": "bad degraded",
                    "scenarioKey": "degraded_service",
                    "policyMode": "fixed",
                    "trafficConfig": bad_tc,
                }
            )
    with pytest.raises(ValueError, match="recovery"):
        ExperimentCreateInput.model_validate(
            {
                "name": "bad recovery",
                "scenarioKey": "recovery",
                "policyMode": "fixed",
                "trafficConfig": {
                    "users": 10,
                    "spawnRate": 2,
                    "durationSeconds": 30,
                    "degradeAfterSeconds": 10,
                    "degradeDurationSeconds": 20,
                },
            }
        )
    # Non-degradation scenarios reject degradation timing parameters.
    with pytest.raises(ValueError, match="degraded_service"):
        ExperimentCreateInput.model_validate(
            {
                "name": "bad normal",
                "scenarioKey": "normal",
                "policyMode": "fixed",
                "trafficConfig": {
                    "users": 5,
                    "spawnRate": 2,
                    "durationSeconds": 30,
                    "degradeAfterSeconds": 5,
                },
            }
        )


@pytest.mark.asyncio
async def test_delayed_activation_automatic_expiry_and_non_target_isolation():
    sims = _all_simulators()
    client = InMemoryServiceControlClient(sims)
    orchestrator = DegradationOrchestrator(control_client=client)
    exp = _make_experiment(
        scenario_key="degraded_service",
        target_service="heavy_compute",
        degrade_after_seconds=0.05,
        degrade_duration_seconds=0.06,
        duration_seconds=20,
    )

    await orchestrator.prepare(exp)
    assert sims["heavy_compute"].get_status_snapshot()["degradationActive"] is False
    await orchestrator.arm(exp.id)

    # Immediately after arm: still in baseline delay, not degraded yet.
    assert sims["heavy_compute"].get_status_snapshot()["degradationActive"] is False

    # After delay: heavy_compute degraded, non-target services unaffected.
    await _wait_until(lambda: sims["heavy_compute"].get_status_snapshot()["degradationActive"] is True)
    for other in ("identity", "core_api", "query", "worker"):
        assert sims[other].get_status_snapshot()["degradationActive"] is False
        assert sims[other].get_degradation_lease_state()["activeExperimentId"] is None

    # After expiry: automatically restored cleanly with no active lease remaining.
    await _wait_until(lambda: sims["heavy_compute"].get_status_snapshot()["degradationActive"] is False)
    assert sims["heavy_compute"].get_degradation_lease_state()["activeExperimentId"] is None

    summary = await orchestrator.cleanup(exp.id)
    assert summary is not None
    assert summary["activated"] is True
    assert summary["restored"] is True
    assert summary["previousDegradedActive"] is False
    assert orchestrator.active_experiment_ids() == ()


@pytest.mark.asyncio
async def test_manual_stop_before_and_during_degradation_preserves_static_and_override_states():
    # Case A: manual stop during baseline delay -> never activates, timers cancelled, no leak.
    sims_a = _all_simulators()
    orch_a = DegradationOrchestrator(control_client=InMemoryServiceControlClient(sims_a))
    repo_a = _StubRepo()
    collector_a = _StubCollector()
    runner_a = _StubRunner()
    lifecycle_a = ExperimentLifecycle(
        repository=repo_a,
        collector=collector_a,
        persistence_sink=_StubSink(),
        runner=runner_a,
        degradation_orchestrator=orch_a,
    )
    exp_a = repo_a.add(
        _make_experiment(
            scenario_key="degraded_service",
            target_service="heavy_compute",
            degrade_after_seconds=0.5,
            duration_seconds=30,
        )
    )
    await lifecycle_a.start(exp_a.id)
    stopped_a = await lifecycle_a.stop(exp_a.id)
    assert stopped_a.status == "cancelled"
    await asyncio.sleep(0.06)
    assert sims_a["heavy_compute"].get_status_snapshot()["degradationActive"] is False
    assert orch_a.active_experiment_ids() == ()

    # Case B: statically degraded service + manual stop mid-degradation -> stays degraded=True!
    sims_b = _all_simulators(worker={"degraded": True})
    orch_b = DegradationOrchestrator(control_client=InMemoryServiceControlClient(sims_b))
    repo_b = _StubRepo()
    lifecycle_b = ExperimentLifecycle(
        repository=repo_b,
        collector=_StubCollector(),
        persistence_sink=_StubSink(),
        runner=_StubRunner(),
        degradation_orchestrator=orch_b,
    )
    exp_b = repo_b.add(
        _make_experiment(
            scenario_key="degraded_service",
            target_service="worker",
            degrade_after_seconds=0.0,
            degrade_duration_seconds=5.0,
            duration_seconds=30,
        )
    )
    await lifecycle_b.start(exp_b.id)
    assert sims_b["worker"].get_degradation_lease_state()["activeExperimentId"] == str(exp_b.id)
    stopped_b = await lifecycle_b.stop(exp_b.id)
    assert stopped_b.status == "cancelled"
    assert sims_b["worker"].get_status_snapshot()["degradationActive"] is True
    assert sims_b["worker"].get_degradation_lease_state()["activeExperimentId"] is None
    assert stopped_b.summary["degradation"]["previousDegradedActive"] is True
    assert stopped_b.summary["degradation"]["restored"] is True
    assert orch_b.active_experiment_ids() == ()

    # Case C: runtime override=False on statically degraded service restored exactly!
    sims_c = _all_simulators(query={"degraded": True})
    sims_c["query"].set_runtime_degraded(False)
    orch_c = DegradationOrchestrator(control_client=InMemoryServiceControlClient(sims_c))
    repo_c = _StubRepo()
    lifecycle_c = ExperimentLifecycle(
        repository=repo_c,
        collector=_StubCollector(),
        persistence_sink=_StubSink(),
        runner=_StubRunner(),
        degradation_orchestrator=orch_c,
    )
    exp_c = repo_c.add(
        _make_experiment(
            scenario_key="degraded_service",
            target_service="query",
            degrade_after_seconds=0.0,
            duration_seconds=30,
        )
    )
    await lifecycle_c.start(exp_c.id)
    assert sims_c["query"].get_status_snapshot()["degradationActive"] is True
    await lifecycle_c.stop(exp_c.id)
    assert sims_c["query"].get_status_snapshot()["degradationActive"] is False
    assert sims_c["query"].get_degradation_lease_state()["runtimeOverride"] is False


@pytest.mark.asyncio
async def test_startup_failure_after_lease_acquisition_and_runner_crash_restore_cleanly():
    sims = _all_simulators()
    orch = DegradationOrchestrator(control_client=InMemoryServiceControlClient(sims))
    repo = _StubRepo()
    collector = _StubCollector(repo.events)
    failing_runner = _StubRunner(events=repo.events, fail_startup=True)
    lifecycle = ExperimentLifecycle(
        repository=repo,
        collector=collector,
        persistence_sink=_StubSink(),
        runner=failing_runner,
        degradation_orchestrator=orch,
    )

    # 1. Startup failure before runner readiness -> never acquires lease, cleans up prepare() state.
    exp_fail = repo.add(
        _make_experiment(
            scenario_key="degraded_service",
            target_service="heavy_compute",
            degrade_after_seconds=0.0,
            duration_seconds=30,
        )
    )
    with pytest.raises(ExperimentLifecycleStartupError):
        await lifecycle.start(exp_fail.id)

    rec_fail = await repo.get_by_id(exp_fail.id)
    assert rec_fail is not None and rec_fail.status == "failed"
    assert sims["heavy_compute"].get_status_snapshot()["degradationActive"] is False
    assert sims["heavy_compute"].get_degradation_lease_state()["activeExperimentId"] is None
    assert orch.active_experiment_ids() == ()
    assert rec_fail.summary is not None
    assert rec_fail.summary["degradation"]["activated"] is False
    assert rec_fail.summary["degradation"]["restored"] is True
    assert collector.running is False

    # 2. Runner non-zero crash during active degradation -> restored + partial evidence saved.
    crash_runner = _StubRunner()
    lifecycle2 = ExperimentLifecycle(
        repository=repo,
        collector=collector,
        persistence_sink=_StubSink(),
        runner=crash_runner,
        degradation_orchestrator=orch,
    )
    exp_crash = repo.add(
        _make_experiment(
            scenario_key="degraded_service",
            target_service="heavy_compute",
            degrade_after_seconds=0.0,
            degrade_duration_seconds=10.0,
            duration_seconds=30,
        )
    )
    await lifecycle2.start(exp_crash.id)
    assert sims["heavy_compute"].get_status_snapshot()["degradationActive"] is True
    collector.incomplete_ids.add(exp_crash.id)
    crash_runner.procs[0].finish(2)
    await asyncio.sleep(0.03)

    rec_crash = await repo.get_by_id(exp_crash.id)
    assert rec_crash is not None and rec_crash.status == "failed"
    assert rec_crash.summary["evidenceIncomplete"] is True
    assert rec_crash.summary["degradation"]["restored"] is True
    assert sims["heavy_compute"].get_status_snapshot()["degradationActive"] is False
    assert sims["heavy_compute"].get_degradation_lease_state()["activeExperimentId"] is None
    assert orch.active_experiment_ids() == ()


@pytest.mark.asyncio
async def test_startup_ordering_and_normal_scenario_never_invokes_control():
    class _SpyControlClient:
        def __init__(self, events: List[str], inner: InMemoryServiceControlClient) -> None:
            self.events = events
            self.inner = inner
            self.calls: List[str] = []

        async def get_state(self, service_key: str) -> Dict[str, Any]:
            self.calls.append(f"get_state:{service_key}")
            self.events.append("control.get_state")
            return await self.inner.get_state(service_key)

        async def activate(self, service_key: str, experiment_id: UUID) -> Dict[str, Any]:
            self.calls.append(f"activate:{service_key}")
            self.events.append("control.activate")
            return await self.inner.activate(service_key, experiment_id)

        async def restore(self, service_key: str, experiment_id: UUID) -> Dict[str, Any]:
            self.calls.append(f"restore:{service_key}")
            self.events.append("control.restore")
            return await self.inner.restore(service_key, experiment_id)

    sims = _all_simulators()
    repo = _StubRepo()
    spy = _SpyControlClient(repo.events, InMemoryServiceControlClient(sims))
    collector = _StubCollector(repo.events)
    runner = _StubRunner(events=repo.events)
    orch = DegradationOrchestrator(control_client=spy)
    lifecycle = ExperimentLifecycle(
        repository=repo,
        collector=collector,
        persistence_sink=_StubSink(),
        runner=runner,
        degradation_orchestrator=orch,
    )

    # Normal scenario must never touch service control channel even when control client exists.
    exp_normal = repo.add(_make_experiment(scenario_key="normal", duration_seconds=20))
    await lifecycle.start(exp_normal.id)
    assert spy.calls == []
    runner.procs[0].finish(0)
    await asyncio.sleep(0.02)
    assert spy.calls == []
    assert (await repo.get_by_id(exp_normal.id)).status == "completed"

    # Normal scenario also runs cleanly with NO control secret / NO control client at all.
    lifecycle_no_ctrl = ExperimentLifecycle(
        repository=repo,
        collector=_StubCollector(),
        persistence_sink=_StubSink(),
        runner=_StubRunner(),
        degradation_orchestrator=DegradationOrchestrator(control_client=None),
    )
    exp_burst = repo.add(_make_experiment(scenario_key="burst", duration_seconds=20))
    await lifecycle_no_ctrl.start(exp_burst.id)
    await lifecycle_no_ctrl.stop(exp_burst.id)

    # Verify exact startup ordering on immediate-activate degraded_service:
    # starting -> get_state -> collector.start -> runner.start -> control.activate -> running
    repo.events.clear()
    exp_deg = repo.add(
        _make_experiment(
            scenario_key="degraded_service",
            target_service="heavy_compute",
            degrade_after_seconds=0.0,
            duration_seconds=30,
        )
    )
    await lifecycle.start(exp_deg.id)
    assert repo.events == [
        "repo.transition:starting",
        "control.get_state",
        "collector.start",
        "runner.start",
        "control.activate",
        "repo.transition:running",
    ]
    # Locust child env must NOT inherit internal control secret.
    child_env = build_locust_env(
        runner.specs[-1],
        base_env={"SENTINELFLOW_INTERNAL_CONTROL_SECRET": _TEST_SECRET},
    )
    assert "SENTINELFLOW_INTERNAL_CONTROL_SECRET" not in child_env
    await lifecycle.stop(exp_deg.id)


@pytest.mark.asyncio
async def test_service_disappearance_control_timeout_and_restoration_failure_do_not_block_cleanup():
    # 1. Service disappearance (closed port -> ConnectionError) rejects start cleanly.
    sim = _all_simulators()["heavy_compute"]
    server = InternalControlServer(
        simulator=sim,
        service_key="heavy_compute",
        control_port=0,
        control_secret=_TEST_SECRET,
        io_timeout_seconds=0.3,
    )
    port = await server.start()
    await server.stop()  # Gone before experiment starts

    loopback_client = LoopbackServiceControlClient(
        control_ports={"heavy_compute": port},
        control_secret=_TEST_SECRET,
        timeout_seconds=0.25,
    )
    repo = _StubRepo()
    collector = _StubCollector()
    runner = _StubRunner()
    lifecycle = ExperimentLifecycle(
        repository=repo,
        collector=collector,
        persistence_sink=_StubSink(),
        runner=runner,
        degradation_orchestrator=DegradationOrchestrator(control_client=loopback_client),
    )
    exp_down = repo.add(_make_experiment(scenario_key="degraded_service", duration_seconds=30))
    with pytest.raises(ExperimentLifecycleStartupError):
        await lifecycle.start(exp_down.id)
    assert (await repo.get_by_id(exp_down.id)).status == "failed"
    assert collector.running is False

    # 2. Control-channel timeout: server accepts socket but stalls without replying.
    async def stall_handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await asyncio.sleep(0.5)
        writer.close()

    stalled_server = await asyncio.start_server(stall_handler, host="127.0.0.1", port=0)
    stalled_port = int(stalled_server.sockets[0].getsockname()[1])
    try:
        timeout_client = LoopbackServiceControlClient(
            control_ports={"heavy_compute": stalled_port},
            control_secret=_TEST_SECRET,
            timeout_seconds=0.05,
        )
        with pytest.raises(TimeoutError, match="timed out"):
            await timeout_client.get_state("heavy_compute")
    finally:
        stalled_server.close()
        await stalled_server.wait_closed()

    # 3. Mid-run restoration failure does NOT block Locust termination, collector stop, or DB finalization!
    class _FailingRestoreClient:
        def __init__(self, inner: InMemoryServiceControlClient) -> None:
            self.inner = inner

        async def get_state(self, service_key: str) -> Dict[str, Any]:
            return await self.inner.get_state(service_key)

        async def activate(self, service_key: str, experiment_id: UUID) -> Dict[str, Any]:
            return await self.inner.activate(service_key, experiment_id)

        async def restore(self, service_key: str, experiment_id: UUID) -> Dict[str, Any]:
            raise ConnectionError("service process disappeared during run")

    sims = _all_simulators()
    orch_fail_restore = DegradationOrchestrator(
        control_client=_FailingRestoreClient(InMemoryServiceControlClient(sims))
    )
    runner_fail_restore = _StubRunner()
    collector_fail_restore = _StubCollector()
    lifecycle_fail_restore = ExperimentLifecycle(
        repository=repo,
        collector=collector_fail_restore,
        persistence_sink=_StubSink(),
        runner=runner_fail_restore,
        degradation_orchestrator=orch_fail_restore,
    )
    exp_mid_down = repo.add(
        _make_experiment(
            scenario_key="degraded_service",
            target_service="heavy_compute",
            degrade_after_seconds=0.0,
            duration_seconds=30,
        )
    )
    await lifecycle_fail_restore.start(exp_mid_down.id)
    stopped = await lifecycle_fail_restore.stop(exp_mid_down.id)
    assert stopped.status == "cancelled"
    assert runner_fail_restore.procs[0].terminated is True
    assert collector_fail_restore.running is False
    assert orch_fail_restore.active_experiment_ids() == ()
    assert stopped.summary["degradation"]["restoreError"] == "restore_failed: ConnectionError"
    assert _TEST_SECRET not in json.dumps(stopped.summary)


@pytest.mark.asyncio
async def test_real_loopback_control_socket_end_to_end_with_experiment_lifecycle():
    sims = _all_simulators()
    servers: Dict[str, InternalControlServer] = {}
    control_ports: Dict[str, int] = {}
    for key, sim in sims.items():
        srv = InternalControlServer(
            simulator=sim,
            service_key=key,
            control_port=0,
            control_secret=_TEST_SECRET,
            io_timeout_seconds=1.0,
        )
        control_ports[key] = await srv.start()
        servers[key] = srv

    try:
        client = LoopbackServiceControlClient(
            control_ports=control_ports,
            control_secret=_TEST_SECRET,
            timeout_seconds=1.0,
        )
        orch = DegradationOrchestrator(control_client=client)
        repo = _StubRepo()
        collector = _StubCollector()
        runner = _StubRunner()
        lifecycle = ExperimentLifecycle(
            repository=repo,
            collector=collector,
            persistence_sink=_StubSink(),
            runner=runner,
            degradation_orchestrator=orch,
        )

        # Full delayed degradation -> auto expiry -> natural completion over real TCP loopback sockets!
        exp = repo.add(
            _make_experiment(
                scenario_key="recovery",
                target_service="heavy_compute",
                degrade_after_seconds=0.10,
                degrade_duration_seconds=0.20,
                duration_seconds=20,
            )
        )
        await lifecycle.start(exp.id)
        assert sims["heavy_compute"].get_status_snapshot()["degradationActive"] is False

        await _wait_until(lambda: sims["heavy_compute"].get_status_snapshot()["degradationActive"] is True)
        assert sims["heavy_compute"].get_degradation_lease_state()["activeExperimentId"] == str(exp.id)

        await _wait_until(lambda: sims["heavy_compute"].get_status_snapshot()["degradationActive"] is False)
        assert sims["heavy_compute"].get_degradation_lease_state()["activeExperimentId"] is None

        runner.procs[0].finish(0)
        await _wait_until(lambda: repo.records[exp.id].status == "completed")
        done = await repo.get_by_id(exp.id)
        assert done is not None and done.status == "completed"
        assert done.summary is not None
        assert done.summary["degradation"]["activated"] is True
        assert done.summary["degradation"]["restored"] is True
        assert orch.active_experiment_ids() == ()

        # Incomplete terminal state (collector incomplete) also leaves zero leases or timers.
        exp_inc = repo.add(
            _make_experiment(
                scenario_key="degraded_service",
                target_service="worker",
                degrade_after_seconds=0.0,
                duration_seconds=30,
            )
        )
        await lifecycle.start(exp_inc.id)
        assert sims["worker"].get_degradation_lease_state()["activeExperimentId"] == str(exp_inc.id)
        collector.incomplete_ids.add(exp_inc.id)
        runner.procs[-1].finish(0)
        await _wait_until(lambda: repo.records[exp_inc.id].status == "incomplete")
        inc_rec = await repo.get_by_id(exp_inc.id)
        assert inc_rec is not None and inc_rec.status == "incomplete"
        assert sims["worker"].get_status_snapshot()["degradationActive"] is False
        assert sims["worker"].get_degradation_lease_state()["activeExperimentId"] is None
        assert orch.active_experiment_ids() == ()
    finally:
        for srv in servers.values():
            await srv.stop()


def test_create_app_wires_degradation_orchestrator_and_fails_closed_without_secret(monkeypatch):
    monkeypatch.delenv("SENTINELFLOW_INTERNAL_CONTROL_SECRET", raising=False)
    cfg_no_secret = GatewayConfig.from_env({})
    repo = _StubRepo()
    runner = _StubRunner()
    app = create_app(
        config=cfg_no_secret,
        experiment_repository=repo,
        locust_runner=runner,
        http_transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"status": "ok"})),
    )
    with TestClient(app) as client:
        assert app.state.degradation_orchestrator.has_control_client is False
        # Normal scenario works without control secret
        exp_norm = repo.add(_make_experiment(scenario_key="normal", duration_seconds=20))
        r_start = client.post(f"/api/v1/experiments/{exp_norm.id}/start")
        assert r_start.status_code == 200
        r_stop = client.post(f"/api/v1/experiments/{exp_norm.id}/stop")
        assert r_stop.status_code == 200

        # degraded_service fails closed when internal control secret is missing
        exp_deg = repo.add(_make_experiment(scenario_key="degraded_service", duration_seconds=20))
        r_fail = client.post(f"/api/v1/experiments/{exp_deg.id}/start")
        assert r_fail.status_code == 500
        assert repo.records[exp_deg.id].status == "failed"

    # With control secret configured, LoopbackServiceControlClient is constructed without leaking secret in repr.
    cfg_with_secret = GatewayConfig.from_env(
        {"SENTINELFLOW_INTERNAL_CONTROL_SECRET": _TEST_SECRET}
    )
    assert _TEST_SECRET not in repr(cfg_with_secret)
    app_sec = create_app(
        config=cfg_with_secret,
        experiment_repository=repo,
        locust_runner=runner,
    )
    with TestClient(app_sec):
        assert app_sec.state.degradation_orchestrator.has_control_client is True
        # No public HTTP degradation-control endpoint on the gateway either.
        routes = {getattr(r, "path", "") for r in app_sec.routes}
        assert all("degrad" not in p for p in routes)
