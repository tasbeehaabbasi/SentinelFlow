"""Managed Locust subprocess runner for M5 experiment lifecycle orchestration.

Launches Locust in headless mode targeting the SentinelFlow Gateway data plane,
positively confirms startup before returning control to `ExperimentLifecycle`,
drains stdio streams without pipe deadlocks, and terminates/kills child
processes cleanly on Windows and POSIX systems.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import os
import sys
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Mapping, Optional, Protocol, Sequence, runtime_checkable
from uuid import UUID

from .models import (
    CANONICAL_SERVICE_KEYS,
    VALID_POLICY_MODES,
    VALID_SCENARIO_KEYS,
)

logger = logging.getLogger(__name__)

DEFAULT_LOCUSTFILE_PATH = Path(__file__).resolve().parents[2] / "load_testing" / "locustfile.py"
DEFAULT_STARTUP_CONFIRM_SECONDS = 0.5
DEFAULT_STARTUP_TIMEOUT_SECONDS = 10.0
DEFAULT_TERMINATE_TIMEOUT_SECONDS = 5.0
_STARTUP_LOG_MARKERS = (
    "starting locust",
    "ramping to",
    "spawning",
    "run time limit set",
    "users at the rate",
)


class RunnerStartupError(Exception):
    """Raised when the Locust child process cannot be started or fails startup confirmation."""


@dataclass(frozen=True)
class LocustRunSpec:
    """Validated parameters passed to one headless Locust experiment execution."""

    experiment_id: UUID
    scenario_key: str
    policy_mode: str
    users: int
    spawn_rate: float
    duration_seconds: int
    gateway_base_url: str
    locustfile_path: Path = DEFAULT_LOCUSTFILE_PATH
    target_service: Optional[str] = None
    degrade_after_seconds: Optional[float] = None
    degrade_duration_seconds: Optional[float] = None
    configuration: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.experiment_id, UUID):
            raise ValueError("experiment_id must be a UUID")
        if self.scenario_key not in VALID_SCENARIO_KEYS:
            raise ValueError(
                f"scenario_key must be one of {VALID_SCENARIO_KEYS}, got {self.scenario_key!r}"
            )
        if self.policy_mode not in VALID_POLICY_MODES:
            raise ValueError(
                f"policy_mode must be one of {VALID_POLICY_MODES}, got {self.policy_mode!r}"
            )
        if self.target_service is not None and self.target_service not in CANONICAL_SERVICE_KEYS:
            raise ValueError(
                f"target_service must be one of {CANONICAL_SERVICE_KEYS}, got {self.target_service!r}"
            )
        if self.users < 1:
            raise ValueError("users must be >= 1")
        if not math.isfinite(self.spawn_rate) or self.spawn_rate <= 0.0:
            raise ValueError("spawn_rate must be finite and > 0")
        if self.duration_seconds < 1:
            raise ValueError("duration_seconds must be >= 1")
        if not self.gateway_base_url.startswith(("http://", "https://")):
            raise ValueError("gateway_base_url must be an http:// or https:// URL")

    @classmethod
    def from_experiment(
        cls,
        experiment: Any,
        *,
        gateway_base_url: str,
        locustfile_path: Optional[Path] = None,
    ) -> "LocustRunSpec":
        """Build a `LocustRunSpec` from an `ExperimentRecord`."""
        traffic = dict(getattr(experiment, "traffic_config", {}) or {})
        raw_users = traffic.get("users")
        raw_spawn_rate = traffic.get("spawnRate", traffic.get("spawn_rate"))
        raw_duration = traffic.get("durationSeconds", traffic.get("duration_seconds"))
        if raw_users is None or raw_spawn_rate is None or raw_duration is None:
            raise ValueError("experiment traffic_config is missing required fields")
        return cls(
            experiment_id=experiment.id,
            scenario_key=str(experiment.scenario_key),
            policy_mode=str(experiment.policy_mode),
            users=int(raw_users),
            spawn_rate=float(raw_spawn_rate),
            duration_seconds=int(raw_duration),
            gateway_base_url=gateway_base_url.rstrip("/"),
            locustfile_path=locustfile_path or DEFAULT_LOCUSTFILE_PATH,
            target_service=traffic.get("targetService", traffic.get("target_service")),
            degrade_after_seconds=traffic.get(
                "degradeAfterSeconds", traffic.get("degrade_after_seconds")
            ),
            degrade_duration_seconds=traffic.get(
                "degradeDurationSeconds", traffic.get("degrade_duration_seconds")
            ),
            configuration=dict(getattr(experiment, "configuration", {}) or {}),
        )


@runtime_checkable
class ManagedRunnerProcess(Protocol):
    """Minimal process handle returned by a `LocustRunner` after startup confirmation."""

    @property
    def runner_id(self) -> str: ...

    @property
    def pid(self) -> Optional[int]: ...

    @property
    def returncode(self) -> Optional[int]: ...

    async def wait(self) -> int: ...

    async def terminate(self, timeout_seconds: float = DEFAULT_TERMINATE_TIMEOUT_SECONDS) -> int: ...


@runtime_checkable
class LocustRunner(Protocol):
    """Interface for launching and confirming one managed Locust run."""

    async def start(self, spec: LocustRunSpec) -> ManagedRunnerProcess: ...


def normalize_gateway_base_url(host: str, port: int) -> str:
    """Return a client-reachable loopback URL when the server binds wildcard addresses."""
    normalized_host = host.strip()
    if normalized_host in {"", "0.0.0.0", "::", "[::]"}:
        normalized_host = "127.0.0.1"
    elif ":" in normalized_host and not normalized_host.startswith("["):
        normalized_host = f"[{normalized_host}]"
    return f"http://{normalized_host}:{port}"


def build_locust_command(
    spec: LocustRunSpec,
    *,
    python_executable: Optional[str] = None,
) -> List[str]:
    """Build the headless Locust CLI command targeting the Gateway data plane."""
    exe = python_executable or sys.executable
    spawn_str = (
        str(int(spec.spawn_rate))
        if float(spec.spawn_rate).is_integer()
        else str(spec.spawn_rate)
    )
    command = [
        exe,
        "-m",
        "locust",
        "-f",
        str(spec.locustfile_path),
        "--headless",
        "--host",
        spec.gateway_base_url,
        "--users",
        str(spec.users),
        "--spawn-rate",
        spawn_str,
        "--run-time",
        f"{spec.duration_seconds}s",
        "--only-summary",
        "--exit-code-on-error",
        "0",
    ]
    csv_dir = os.environ.get("SENTINELFLOW_LOCUST_CSV_DIR", "").strip()
    if csv_dir:
        prefix = Path(csv_dir).expanduser() / str(spec.experiment_id)
        prefix.parent.mkdir(parents=True, exist_ok=True)
        command.extend(["--csv", str(prefix), "--csv-full-history"])
    return command


def build_locust_env(
    spec: LocustRunSpec,
    base_env: Optional[Mapping[str, str]] = None,
) -> Dict[str, str]:
    """Build child process environment with non-secret experiment metadata only."""
    env = dict(os.environ if base_env is None else base_env)
    env.pop("SENTINELFLOW_INTERNAL_CONTROL_SECRET", None)
    env["PYTHONUNBUFFERED"] = "1"
    env["SENTINELFLOW_EXPERIMENT_ID"] = str(spec.experiment_id)
    env["SENTINELFLOW_SCENARIO_KEY"] = spec.scenario_key
    env["SENTINELFLOW_POLICY_MODE"] = spec.policy_mode
    env["SENTINELFLOW_GATEWAY_URL"] = spec.gateway_base_url
    env["SENTINELFLOW_TRAFFIC_USERS"] = str(spec.users)
    env["SENTINELFLOW_TRAFFIC_SPAWN_RATE"] = str(spec.spawn_rate)
    env["SENTINELFLOW_TRAFFIC_DURATION_SECONDS"] = str(spec.duration_seconds)
    if spec.target_service is not None:
        env["SENTINELFLOW_TARGET_SERVICE"] = spec.target_service
    if spec.degrade_after_seconds is not None:
        env["SENTINELFLOW_DEGRADE_AFTER_SECONDS"] = str(spec.degrade_after_seconds)
    if spec.degrade_duration_seconds is not None:
        env["SENTINELFLOW_DEGRADE_DURATION_SECONDS"] = str(spec.degrade_duration_seconds)
    raw_seed = spec.configuration.get("seed")
    if raw_seed is not None and not isinstance(raw_seed, bool):
        env["SENTINELFLOW_LOAD_SEED"] = str(raw_seed)
    return env


class ManagedLocustProcess:
    """Async wrapper around an `asyncio.subprocess.Process` with safe Windows cleanup."""

    def __init__(
        self,
        proc: Any,
        *,
        runner_id: Optional[str] = None,
        startup_markers: Sequence[str] = _STARTUP_LOG_MARKERS,
    ) -> None:
        self._proc = proc
        pid = getattr(proc, "pid", None)
        self._runner_id = runner_id or (f"locust-{pid}" if pid is not None else "locust-unknown")
        self._startup_markers = tuple(m.lower() for m in startup_markers)
        self._ready_event = asyncio.Event()
        self._epoch_event = asyncio.Event()
        self._shared_epoch_monotonic: Optional[float] = None
        self._output_tail: Deque[str] = deque(maxlen=40)
        self._drain_tasks: List[asyncio.Task[None]] = []
        self._terminate_lock = asyncio.Lock()

        for stream_name in ("stdout", "stderr"):
            stream = getattr(proc, stream_name, None)
            if stream is not None:
                self._drain_tasks.append(
                    asyncio.create_task(
                        self._drain_stream(stream),
                        name=f"{self._runner_id}-{stream_name}",
                    )
                )

    @property
    def runner_id(self) -> str:
        return self._runner_id

    @property
    def pid(self) -> Optional[int]:
        return getattr(self._proc, "pid", None)

    @property
    def returncode(self) -> Optional[int]:
        return getattr(self._proc, "returncode", None)

    @property
    def shared_epoch_monotonic(self) -> Optional[float]:
        return self._shared_epoch_monotonic

    def output_summary(self) -> str:
        """Return bounded recent child output lines for sanitized diagnostics."""
        return " | ".join(self._output_tail)

    async def _drain_stream(self, stream: Any) -> None:
        try:
            while True:
                line = await stream.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if text:
                    self._output_tail.append(text[:240])
                    if text.startswith("SENTINELFLOW_EPOCH="):
                        raw_epoch = text.split("=", 1)[1].strip()
                        try:
                            parsed_epoch = float(raw_epoch)
                            if math.isfinite(parsed_epoch) and parsed_epoch >= 0.0:
                                self._shared_epoch_monotonic = parsed_epoch
                                self._epoch_event.set()
                                self._ready_event.set()
                        except ValueError:
                            pass
                    lowered = text.lower()
                    if any(marker in lowered for marker in self._startup_markers):
                        self._ready_event.set()
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    async def confirm_startup(
        self,
        *,
        confirm_window_seconds: float = DEFAULT_STARTUP_CONFIRM_SECONDS,
        startup_timeout_seconds: float = DEFAULT_STARTUP_TIMEOUT_SECONDS,
    ) -> None:
        """Positively confirm the child launched cleanly and remained alive or emitted readiness."""
        if self.pid is None or self.pid <= 0:
            raise RunnerStartupError("Subprocess started without a valid PID.")

        wait_task = asyncio.create_task(self._proc.wait())
        ready_task = asyncio.create_task(self._ready_event.wait())
        try:
            done, _ = await asyncio.wait(
                {wait_task, ready_task},
                timeout=confirm_window_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if wait_task in done:
                code = wait_task.result()
                await self._await_drains(timeout_seconds=0.5)
                raise RunnerStartupError(
                    f"Runner exited prematurely during startup with code {code}."
                )
            if ready_task in done and self.returncode is None:
                if not self._epoch_event.is_set():
                    epoch_wait = max(
                        0.25, startup_timeout_seconds - confirm_window_seconds
                    )
                    try:
                        await asyncio.wait_for(
                            self._epoch_event.wait(),
                            timeout=epoch_wait,
                        )
                    except (asyncio.TimeoutError, TimeoutError):
                        pass
                if not self._epoch_event.is_set():
                    raise RunnerStartupError(
                        "Shared experiment epoch was not emitted during startup."
                    )
                return

            # No marker yet, but process survived confirm_window_seconds; allow up to
            # startup_timeout_seconds total if stderr/stdout pipes exist, otherwise confirm alive.
            if not self._drain_tasks:
                if self.returncode is not None:
                    raise RunnerStartupError(
                        f"Runner exited prematurely during startup with code {self.returncode}."
                    )
                return

            remaining = max(0.0, startup_timeout_seconds - confirm_window_seconds)
            if remaining > 0.0 and not ready_task.done():
                done2, _ = await asyncio.wait(
                    {wait_task, ready_task},
                    timeout=remaining,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if wait_task in done2:
                    code = wait_task.result()
                    await self._await_drains(timeout_seconds=0.5)
                    raise RunnerStartupError(
                        f"Runner exited during startup confirmation with code {code}."
                    )
                if ready_task in done2 and self.returncode is None and not self._epoch_event.is_set():
                    with contextlib.suppress(asyncio.TimeoutError, TimeoutError):
                        await asyncio.wait_for(self._epoch_event.wait(), timeout=0.5)

            if self.returncode is not None:
                raise RunnerStartupError(
                    f"Runner exited during startup confirmation with code {self.returncode}."
                )
            # Give asyncio.subprocess one bounded scheduling opportunity to publish
            # the child exit code before accepting a process as alive.
            for _ in range(10):
                await asyncio.sleep(0.05)
                if wait_task.done():
                    code = wait_task.result()
                    await self._await_drains(timeout_seconds=0.5)
                    raise RunnerStartupError(
                        f"Runner exited prematurely during startup with code {code}."
                    )
                if self.returncode is not None:
                    raise RunnerStartupError(
                        f"Runner exited during startup confirmation with code {self.returncode}."
                    )
        finally:
            for pending in (wait_task, ready_task):
                if not pending.done():
                    pending.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await pending

    async def wait(self) -> int:
        """Wait for the child process to exit and drain any remaining output."""
        code = int(await self._proc.wait())
        await self._await_drains(timeout_seconds=1.0)
        return code

    async def terminate(
        self, timeout_seconds: float = DEFAULT_TERMINATE_TIMEOUT_SECONDS
    ) -> int:
        """Terminate the child process cleanly, falling back to kill on timeout."""
        async with self._terminate_lock:
            if self.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    self._proc.terminate()
                try:
                    await asyncio.wait_for(self._proc.wait(), timeout=timeout_seconds)
                except (asyncio.TimeoutError, TimeoutError):
                    if self.returncode is None:
                        with contextlib.suppress(ProcessLookupError):
                            self._proc.kill()
                        await self._proc.wait()
            await self._await_drains(timeout_seconds=1.0)
            code = self.returncode
            return int(code) if code is not None else -1

    async def _await_drains(self, *, timeout_seconds: float) -> None:
        if not self._drain_tasks:
            return
        pending = [t for t in self._drain_tasks if not t.done()]
        if not pending:
            return
        done, still_pending = await asyncio.wait(pending, timeout=timeout_seconds)
        for task in done:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                task.result()
        for task in still_pending:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task


class SubprocessLocustRunner:
    """Concrete `LocustRunner` launching headless Locust child processes."""

    def __init__(
        self,
        *,
        python_executable: Optional[str] = None,
        startup_confirm_seconds: float = DEFAULT_STARTUP_CONFIRM_SECONDS,
        startup_timeout_seconds: float = DEFAULT_STARTUP_TIMEOUT_SECONDS,
        terminate_timeout_seconds: float = DEFAULT_TERMINATE_TIMEOUT_SECONDS,
        process_spawner: Optional[Callable[..., Any]] = None,
        command_builder: Optional[Callable[[LocustRunSpec], Sequence[str]]] = None,
    ) -> None:
        self._python_executable = python_executable
        self._startup_confirm_seconds = startup_confirm_seconds
        self._startup_timeout_seconds = startup_timeout_seconds
        self._terminate_timeout_seconds = terminate_timeout_seconds
        self._process_spawner = process_spawner or asyncio.create_subprocess_exec
        self._command_builder = command_builder

    async def start(self, spec: LocustRunSpec) -> ManagedLocustProcess:
        """Spawn Locust subprocess, confirm startup, or clean up and raise `RunnerStartupError`."""
        if not spec.locustfile_path.is_file():
            raise RunnerStartupError(
                f"Locustfile not found: {spec.locustfile_path.name}"
            )

        cmd = (
            list(self._command_builder(spec))
            if self._command_builder is not None
            else build_locust_command(spec, python_executable=self._python_executable)
        )
        env = build_locust_env(spec)
        cwd = str(spec.locustfile_path.parent)

        spawn_kwargs: Dict[str, Any] = {
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.PIPE,
            "stdin": asyncio.subprocess.DEVNULL,
            "cwd": cwd,
            "env": env,
        }
        if os.name == "nt":
            creationflags = getattr(
                __import__("subprocess"), "CREATE_NEW_PROCESS_GROUP", 0
            )
            if creationflags:
                spawn_kwargs["creationflags"] = creationflags

        try:
            proc = await self._process_spawner(*cmd, **spawn_kwargs)
        except Exception as exc:
            raise RunnerStartupError(
                f"Failed to launch Locust process: {type(exc).__name__}"
            ) from exc

        managed = ManagedLocustProcess(proc)
        try:
            await managed.confirm_startup(
                confirm_window_seconds=self._startup_confirm_seconds,
                startup_timeout_seconds=self._startup_timeout_seconds,
            )
        except Exception:
            await managed.terminate(timeout_seconds=self._terminate_timeout_seconds)
            raise

        logger.info(
            "Confirmed Locust startup runner_id=%s experiment_id=%s scenario=%s",
            managed.runner_id,
            spec.experiment_id,
            spec.scenario_key,
        )
        return managed
