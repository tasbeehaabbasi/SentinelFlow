"""Tests for the managed Locust subprocess runner (M5 foundation)."""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from uuid import uuid4

import pytest

from app.monitoring.models import ExperimentRecord
from app.monitoring.runner import (
    LocustRunSpec,
    RunnerStartupError,
    SubprocessLocustRunner,
    build_locust_command,
    build_locust_env,
    normalize_gateway_base_url,
)
from datetime import datetime, timezone


def _make_spec(tmp_path: Path, **overrides) -> LocustRunSpec:
    locustfile = tmp_path / "locustfile.py"
    locustfile.write_text("# test locustfile\n", encoding="utf-8")
    defaults = {
        "experiment_id": uuid4(),
        "scenario_key": "burst",
        "policy_mode": "fixed",
        "users": 15,
        "spawn_rate": 3.0,
        "duration_seconds": 60,
        "gateway_base_url": "http://127.0.0.1:8000",
        "locustfile_path": locustfile,
        "target_service": "core_api",
        "degrade_after_seconds": 10.0,
        "degrade_duration_seconds": 20.0,
    }
    defaults.update(overrides)
    return LocustRunSpec(**defaults)


def test_locust_command_env_and_url_normalization(tmp_path: Path):
    spec = _make_spec(tmp_path)
    cmd = build_locust_command(spec, python_executable="python")
    assert cmd[:4] == ["python", "-m", "locust", "-f"]
    assert str(spec.locustfile_path) in cmd
    assert "--headless" in cmd
    assert "--host" in cmd and "http://127.0.0.1:8000" in cmd
    assert "--users" in cmd and "15" in cmd
    assert "--spawn-rate" in cmd and "3" in cmd
    assert "--run-time" in cmd and "60s" in cmd
    assert "--exit-code-on-error" in cmd and "0" in cmd

    env = build_locust_env(spec, base_env={"PATH": "x"})
    assert env["SENTINELFLOW_EXPERIMENT_ID"] == str(spec.experiment_id)
    assert env["SENTINELFLOW_SCENARIO_KEY"] == "burst"
    assert env["SENTINELFLOW_POLICY_MODE"] == "fixed"
    assert env["SENTINELFLOW_TARGET_SERVICE"] == "core_api"
    assert env["SENTINELFLOW_DEGRADE_AFTER_SECONDS"] == "10.0"
    assert env["SENTINELFLOW_DEGRADE_DURATION_SECONDS"] == "20.0"

    assert normalize_gateway_base_url("0.0.0.0", 8000) == "http://127.0.0.1:8000"
    assert normalize_gateway_base_url("127.0.0.1", 8000) == "http://127.0.0.1:8000"

    with pytest.raises(ValueError, match="scenario_key"):
        _make_spec(tmp_path, scenario_key="invalid_scenario")
    with pytest.raises(ValueError, match="policy_mode"):
        _make_spec(tmp_path, policy_mode="manual")
    with pytest.raises(ValueError, match="target_service"):
        _make_spec(tmp_path, target_service="unknown_service")

    exp = ExperimentRecord(
        id=spec.experiment_id,
        name="Burst fixed",
        scenario_key="burst",
        policy_mode="fixed",
        status="queued",
        traffic_config={
            "users": 10,
            "spawnRate": 2,
            "durationSeconds": 45,
            "targetService": "worker",
        },
        configuration={"seed": 42},
        created_at=datetime.now(timezone.utc),
    )
    from_exp = LocustRunSpec.from_experiment(
        exp, gateway_base_url="http://127.0.0.1:8000", locustfile_path=spec.locustfile_path
    )
    assert from_exp.users == 10
    assert from_exp.spawn_rate == 2.0
    assert from_exp.duration_seconds == 45
    assert from_exp.target_service == "worker"
    assert build_locust_env(from_exp, base_env={})["SENTINELFLOW_LOAD_SEED"] == "42"


def test_locust_command_writes_csv_when_output_directory_is_configured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _make_spec(tmp_path)
    csv_dir = tmp_path / "phase5-csv"
    monkeypatch.setenv("SENTINELFLOW_LOCUST_CSV_DIR", str(csv_dir))
    cmd = build_locust_command(spec, python_executable="python")
    csv_index = cmd.index("--csv")
    assert cmd[csv_index + 1].endswith(str(spec.experiment_id))
    assert "--csv-full-history" in cmd


@pytest.mark.asyncio
async def test_subprocess_runner_confirms_startup_and_terminates_cleanly(tmp_path: Path):
    spec = _make_spec(tmp_path)
    runner = SubprocessLocustRunner(
        startup_confirm_seconds=0.1,
        startup_timeout_seconds=1.5,
        terminate_timeout_seconds=2.0,
        command_builder=lambda _s: [
            sys.executable,
            "-u",
            "-c",
            "import sys, time; sys.stderr.write('Starting Locust 2.48.0\\n'); sys.stderr.flush(); print('SENTINELFLOW_EPOCH=100.0', flush=True); time.sleep(30)",
        ],
    )

    proc = await runner.start(spec)
    try:
        assert proc.pid is not None and proc.pid > 0
        assert proc.runner_id == f"locust-{proc.pid}"
        assert proc.returncode is None
        assert proc.shared_epoch_monotonic == pytest.approx(100.0)
    finally:
        exit_code = await proc.terminate(timeout_seconds=2.0)

    assert proc.returncode is not None
    assert isinstance(exit_code, int)


@pytest.mark.asyncio
async def test_subprocess_runner_waits_for_shared_epoch_after_readiness_marker(tmp_path: Path):
    spec = _make_spec(tmp_path)
    runner = SubprocessLocustRunner(
        startup_confirm_seconds=0.1,
        startup_timeout_seconds=1.5,
        terminate_timeout_seconds=2.0,
        command_builder=lambda _s: [
            sys.executable,
            "-u",
            "-c",
            (
                "import sys, time; "
                "sys.stderr.write('Starting Locust\\n'); sys.stderr.flush(); "
                "time.sleep(0.35); print('SENTINELFLOW_EPOCH=123.45', flush=True); "
                "time.sleep(30)"
            ),
        ],
    )

    proc = await runner.start(spec)
    try:
        assert proc.shared_epoch_monotonic == pytest.approx(123.45)
    finally:
        await proc.terminate(timeout_seconds=2.0)


@pytest.mark.asyncio
async def test_subprocess_runner_detects_early_exit_as_startup_failure(tmp_path: Path):
    spec = _make_spec(tmp_path)
    runner = SubprocessLocustRunner(
        startup_confirm_seconds=0.5,
        startup_timeout_seconds=1.0,
        command_builder=lambda _s: [
            sys.executable,
            "-c",
            "import sys; sys.stderr.write('boom\\n'); sys.exit(2)",
        ],
    )

    with pytest.raises(RunnerStartupError, match="exited"):
        await runner.start(spec)


@pytest.mark.asyncio
async def test_subprocess_runner_rejects_missing_locustfile(tmp_path: Path):
    spec = _make_spec(tmp_path, locustfile_path=tmp_path / "missing_locustfile.py")
    runner = SubprocessLocustRunner()

    with pytest.raises(RunnerStartupError, match="not found"):
        await runner.start(spec)


@pytest.mark.asyncio
async def test_subprocess_runner_kills_unresponsive_child_after_timeout(tmp_path: Path):
    spec = _make_spec(tmp_path)

    class _StubbornProc:
        def __init__(self) -> None:
            self.pid = 43210
            self.returncode = None
            self.stdout = None
            self.stderr = None
            self.terminated = False
            self.killed = False
            self._done = asyncio.Event()

        def terminate(self) -> None:
            self.terminated = True

        def kill(self) -> None:
            self.killed = True
            self.returncode = -9
            self._done.set()

        async def wait(self) -> int:
            await self._done.wait()
            assert self.returncode is not None
            return self.returncode

    async def fake_spawner(*_cmd, **_kwargs):
        return _StubbornProc()

    runner = SubprocessLocustRunner(
        startup_confirm_seconds=0.05,
        startup_timeout_seconds=0.1,
        terminate_timeout_seconds=0.05,
        process_spawner=fake_spawner,
    )

    proc = await runner.start(spec)
    code = await proc.terminate(timeout_seconds=0.05)
    assert code == -9
    assert proc.returncode == -9


@pytest.mark.asyncio
async def test_subprocess_runner_requires_shared_epoch_on_slow_startup_path(tmp_path: Path):
    spec = _make_spec(tmp_path)
    runner = SubprocessLocustRunner(
        startup_confirm_seconds=0.05,
        startup_timeout_seconds=0.6,
        terminate_timeout_seconds=2.0,
        command_builder=lambda _s: [
            sys.executable,
            "-u",
            "-c",
            (
                "import sys, time; "
                "time.sleep(0.15); "
                "sys.stderr.write('Starting Locust 2.48.0\\n'); sys.stderr.flush(); "
                "time.sleep(30)"
            ),
        ],
    )

    with pytest.raises(RunnerStartupError, match="epoch"):
        proc = await runner.start(spec)
        try:
            pytest.fail("Runner accepted startup without a shared epoch")
        finally:
            await proc.terminate(timeout_seconds=2.0)


@pytest.mark.asyncio
async def test_subprocess_runner_requires_shared_epoch_on_fast_startup_path(tmp_path: Path):
    spec = _make_spec(tmp_path)
    runner = SubprocessLocustRunner(
        startup_confirm_seconds=0.5,
        startup_timeout_seconds=0.6,
        terminate_timeout_seconds=2.0,
        command_builder=lambda _s: [
            sys.executable,
            "-u",
            "-c",
            "import sys, time; sys.stderr.write('Starting Locust 2.48.0\\n'); sys.stderr.flush(); time.sleep(30)",
        ],
    )

    with pytest.raises(RunnerStartupError, match="epoch"):
        proc = await runner.start(spec)
        try:
            pytest.fail("Runner accepted startup without a shared epoch")
        finally:
            await proc.terminate(timeout_seconds=2.0)


@pytest.mark.asyncio
async def test_subprocess_runner_confirms_slow_startup_when_epoch_is_emitted(tmp_path: Path):
    spec = _make_spec(tmp_path)
    runner = SubprocessLocustRunner(
        startup_confirm_seconds=0.05,
        startup_timeout_seconds=1.5,
        terminate_timeout_seconds=2.0,
        command_builder=lambda _s: [
            sys.executable,
            "-u",
            "-c",
            (
                "import sys, time; "
                "time.sleep(0.15); "
                "sys.stderr.write('Starting Locust 2.48.0\\n'); sys.stderr.flush(); "
                "time.sleep(0.10); "
                "print('SENTINELFLOW_EPOCH=456.78', flush=True); "
                "time.sleep(30)"
            ),
        ],
    )

    proc = await runner.start(spec)
    try:
        assert proc.shared_epoch_monotonic == pytest.approx(456.78)
    finally:
        await proc.terminate(timeout_seconds=2.0)


@pytest.mark.asyncio
@pytest.mark.parametrize("marker", ["", "SENTINELFLOW_EPOCH=nan", "SENTINELFLOW_EPOCH=-1"])
async def test_subprocess_runner_requires_valid_epoch_even_without_readiness(
    tmp_path: Path, marker: str,
):
    spec = _make_spec(tmp_path)
    children = []

    async def capture_spawner(*cmd, **kwargs):
        child = await asyncio.create_subprocess_exec(*cmd, **kwargs)
        children.append(child)
        return child

    runner = SubprocessLocustRunner(
        startup_confirm_seconds=0.05,
        startup_timeout_seconds=0.6,
        terminate_timeout_seconds=2.0,
        process_spawner=capture_spawner,
        command_builder=lambda _s: [
            sys.executable, "-u", "-c",
            f"import time; print({marker!r}, flush=True); time.sleep(30)",
        ],
    )

    with pytest.raises(RunnerStartupError, match="epoch"):
        proc = await runner.start(spec)
        try:
            pytest.fail("Runner accepted startup without a valid shared epoch")
        finally:
            await proc.terminate(timeout_seconds=2.0)
    assert len(children) == 1
    assert children[0].returncode is not None

@pytest.mark.asyncio
async def test_subprocess_runner_rejects_exit_after_readiness_before_epoch(tmp_path: Path):
    spec = _make_spec(tmp_path)
    runner = SubprocessLocustRunner(
        startup_confirm_seconds=0.05,
        startup_timeout_seconds=1.5,
        terminate_timeout_seconds=2.0,
        command_builder=lambda _s: [
            sys.executable, "-u", "-c",
            "import time; print('Starting Locust', flush=True); time.sleep(0.1); raise SystemExit(2)",
        ],
    )

    with pytest.raises(RunnerStartupError, match="exited"):
        proc = await runner.start(spec)
        try:
            pytest.fail("Runner accepted a process before it emitted a shared epoch")
        finally:
            await proc.terminate(timeout_seconds=2.0)
