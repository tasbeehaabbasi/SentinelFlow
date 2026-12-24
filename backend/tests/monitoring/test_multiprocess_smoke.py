"""Real multi-process integration smoke test (P2.5): 5 services + Gateway + Locust."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
from typing import Any, Dict, List
from uuid import UUID

import httpx
import pytest

from app.monitoring.degradation import LoopbackServiceControlClient
from app.predictor.coordinator import EXPECTED_PREDICTOR_MODEL_VERSION
from app.services.profiles import CANONICAL_SERVICE_KEYS

BACKEND_DIR = Path(__file__).resolve().parents[2]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _allocate_distinct_ports(count: int) -> List[int]:
    ports: List[int] = []
    sockets: List[socket.socket] = []
    try:
        for _ in range(count):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.bind(("127.0.0.1", 0))
            ports.append(int(s.getsockname()[1]))
            sockets.append(s)
    finally:
        for s in sockets:
            s.close()
    assert len(set(ports)) == count
    return ports


def _wait_http_ok(url: str, *, timeout: float = 30.0) -> Dict[str, Any]:
    deadline = time.monotonic() + timeout
    last_err: Any = None
    while time.monotonic() < deadline:
        try:
            r = httpx.get(url, timeout=3.0)
            if r.status_code == 200:
                return r.json()
        except Exception as exc:
            last_err = exc
        time.sleep(0.15)
    raise AssertionError(f"Timed out waiting for {url} (last_err={last_err!r})")


def _terminate_proc(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        try:
            proc.wait(timeout=5)
            return
        except subprocess.TimeoutExpired:
            pass
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def _wait_port_available(host: str, port: int, *, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    last_error: Any = None
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.25)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((host, port))
            except OSError as exc:
                last_error = exc
                time.sleep(0.1)
            else:
                return
    raise AssertionError(
        f"Port {host}:{port} did not become available "
        f"(last_error={last_error!r})"
    )


def test_real_multiprocess_five_services_gateway_locust_recovery_and_restart_reconciliation(
    tmp_path: Path,
):
    pytest.importorskip("sklearn")
    ports = _allocate_distinct_ports(11)
    svc_http_ports = {k: ports[i] for i, k in enumerate(CANONICAL_SERVICE_KEYS)}
    svc_ctrl_ports = {k: ports[5 + i] for i, k in enumerate(CANONICAL_SERVICE_KEYS)}
    gw_port = ports[10]
    secret = secrets.token_urlsafe(32)

    state_file = tmp_path / "exp_state.json"
    state_file.write_text("{}", encoding="utf-8")

    # Lightweight file-backed test persistence harness so a separate uvicorn Gateway process
    # can run without live Supabase credentials while exercising real HTTP, TCP control,
    # MonitoringCollector, BufferedMetricPersistenceSink, and SubprocessLocustRunner.
    harness_path = tmp_path / "gw_harness.py"
    harness_path.write_text(
        '''
from __future__ import annotations
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4

from app.gateway.config import GatewayConfig
from app.main import create_app
from app.monitoring.models import (
    ACTIVE_EXPERIMENT_STATUSES,
    VALID_EXPERIMENT_TRANSITIONS,
    ExperimentCreateInput,
    ExperimentRecord,
    MetricSampleRecord,
    service_id_for_key,
)
from app.monitoring.repositories import (
    ActiveExperimentConflictError,
    ExperimentNotFoundError,
    InvalidExperimentTransitionError,
)
from app.predictor.contracts import PredictionResult
from app.services.profiles import CANONICAL_SERVICE_KEYS

STATE_PATH = Path(os.environ["SENTINELFLOW_SMOKE_STATE_FILE"])


class FileBackedExperimentRepo:
    def _load(self) -> Dict[str, Any]:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))

    def _save(self, data: Dict[str, Any]) -> None:
        STATE_PATH.write_text(json.dumps(data), encoding="utf-8")

    def _to_rec(self, raw: Dict[str, Any]) -> ExperimentRecord:
        return ExperimentRecord.model_validate(raw)

    async def create(self, payload: ExperimentCreateInput) -> ExperimentRecord:
        data = self._load()
        rec = ExperimentRecord(
            id=uuid4(),
            name=payload.name,
            scenario_key=payload.scenario_key,
            policy_mode=payload.policy_mode,
            status="queued",
            configuration=dict(payload.configuration),
            traffic_config=payload.traffic_config.model_dump(by_alias=True),
            created_at=datetime.now(timezone.utc),
        )
        data[str(rec.id)] = rec.model_dump(mode="json")
        self._save(data)
        return rec

    async def get_by_id(self, experiment_id: UUID) -> Optional[ExperimentRecord]:
        raw = self._load().get(str(experiment_id))
        return self._to_rec(raw) if raw is not None else None

    async def get_active(self) -> Optional[ExperimentRecord]:
        for raw in self._load().values():
            rec = self._to_rec(raw)
            if rec.status in ACTIVE_EXPERIMENT_STATUSES:
                return rec
        return None

    async def list_experiments(self, **_kwargs: Any) -> List[ExperimentRecord]:
        return [self._to_rec(v) for v in self._load().values()]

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
        data = self._load()
        raw = data.get(str(experiment_id))
        if raw is None:
            raise ExperimentNotFoundError(str(experiment_id))
        cur = self._to_rec(raw)
        incomplete = bool(evidence_incomplete) or dropped_count > 0 or rejected_count > 0
        eff = "incomplete" if (target_status == "completed" and incomplete) else target_status
        if eff not in VALID_EXPERIMENT_TRANSITIONS[cur.status]:
            raise InvalidExperimentTransitionError(f"Illegal {cur.status} -> {eff}")
        merged = {**(cur.summary or {}), **(summary or {})} if (cur.summary or summary) else None
        upd = cur.model_copy(
            update={
                "status": eff,
                "runner_id": runner_id or cur.runner_id,
                "summary": merged,
                "failure_reason": failure_reason or cur.failure_reason,
                "started_at": cur.started_at or (datetime.now(timezone.utc) if eff == "running" else None),
                "ended_at": cur.ended_at or (datetime.now(timezone.utc) if eff in {"completed", "failed", "cancelled", "incomplete"} else None),
            }
        )
        data[str(experiment_id)] = upd.model_dump(mode="json")
        self._save(data)
        return upd

    async def merge_summary(self, experiment_id: UUID, summary_patch: Dict[str, Any]) -> ExperimentRecord:
        data = self._load()
        raw = data.get(str(experiment_id))
        if raw is None:
            raise ExperimentNotFoundError(str(experiment_id))
        cur = self._to_rec(raw)
        upd = cur.model_copy(update={"summary": {**(cur.summary or {}), **summary_patch}})
        data[str(experiment_id)] = upd.model_dump(mode="json")
        self._save(data)
        return upd


class InMemoryMetricRepo:
    def __init__(self) -> None:
        self.rows: List[MetricSampleRecord] = []

    async def insert_batch(self, records: List[MetricSampleRecord]) -> int:
        self.rows.extend(records)
        return len(records)

    async def summarize_by_experiment(self, experiment_id: UUID) -> Dict[str, Any]:
        matching = [r for r in self.rows if r.experiment_id == experiment_id]
        times = [r.observed_at for r in matching]
        return {
            "total_samples": len(matching),
            "stale_samples": sum(1 for r in matching if r.is_stale),
            "first_observed_at": min(times) if times else None,
            "last_observed_at": max(times) if times else None,
        }

    async def list_latest(self, *, experiment_id: Optional[UUID] = None, source: Optional[str] = None, limit: int = 500):
        rows = [
            r for r in self.rows
            if (experiment_id is None or r.experiment_id == experiment_id)
            and (source is None or r.source == source)
        ]
        return rows[-limit:]


class InMemoryPredictionRepo:
    def __init__(self) -> None:
        self.rows: List[PredictionResult] = []

    async def insert_prediction(self, prediction: PredictionResult) -> bool:
        self.rows.append(prediction)
        return True

    async def list_latest(self, *, experiment_id: Optional[UUID] = None, limit: int = 500, offset: int = 0):
        rows = [
            row for row in self.rows
            if experiment_id is None or row.experiment_id == experiment_id
        ]
        latest = {}
        for row in rows:
            latest[row.service_id] = row
        return list(latest.values())[offset:offset + limit]


class InMemoryServiceRepo:
    async def list_services(self):
        return []


metric_repo = InMemoryMetricRepo()
prediction_repo = InMemoryPredictionRepo()
app = create_app(
    config=GatewayConfig.from_env(),
    experiment_repository=FileBackedExperimentRepo(),
    metric_repository=metric_repo,
    service_repository=InMemoryServiceRepo(),
    metric_writer=metric_repo,
    prediction_repository=prediction_repo,
)
''',
        encoding="utf-8",
    )

    shared_env = os.environ.copy()
    shared_env.pop("DATABASE_URL", None)
    shared_env["SENTINELFLOW_INTERNAL_CONTROL_SECRET"] = secret
    shared_env["SENTINELFLOW_PORT"] = str(gw_port)
    shared_env["SENTINELFLOW_SMOKE_STATE_FILE"] = str(state_file)
    shared_env["PYTHONPATH"] = f"{BACKEND_DIR}{os.pathsep}{tmp_path}"
    for key in CANONICAL_SERVICE_KEYS:
        upper = key.upper()
        shared_env[f"SENTINELFLOW_{upper}_PORT"] = str(svc_http_ports[key])
        shared_env[f"SENTINELFLOW_{upper}_CONTROL_PORT"] = str(svc_ctrl_ports[key])
        shared_env[f"SENTINELFLOW_{upper}_URL"] = f"http://127.0.0.1:{svc_http_ports[key]}"

    services_log = tmp_path / "services.log"
    gw1_log = tmp_path / "gw1.log"
    gw2_log = tmp_path / "gw2.log"
    svc_log_fh = services_log.open("w", encoding="utf-8")
    gw1_log_fh = gw1_log.open("w", encoding="utf-8")
    gw2_log_fh = gw2_log.open("w", encoding="utf-8")

    services_proc = subprocess.Popen(
        [sys.executable, "-m", "app.services.runner"],
        cwd=str(BACKEND_DIR),
        env=shared_env,
        stdout=svc_log_fh,
        stderr=subprocess.STDOUT,
        text=True,
    )
    gw_proc: subprocess.Popen[str] | None = None
    gw_proc_2: subprocess.Popen[str] | None = None
    try:
        # 1. Verify all 5 downstream services start and respond on HTTP.
        for key in CANONICAL_SERVICE_KEYS:
            h = _wait_http_ok(f"http://127.0.0.1:{svc_http_ports[key]}/health")
            assert h["serviceKey"] == key and h["status"] == "healthy"

        # 2. Start Gateway in a separate process.
        gw_proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "gw_harness:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(gw_port),
                "--log-level",
                "warning",
            ],
            cwd=str(BACKEND_DIR),
            env=shared_env,
            stdout=gw1_log_fh,
            stderr=subprocess.STDOUT,
            text=True,
        )
        gw_base = f"http://127.0.0.1:{gw_port}"
        gw_health = _wait_http_ok(f"{gw_base}/api/v1/health")
        assert gw_health["status"] == "healthy"

        # 3. Create & start a real 20s recovery experiment (baseline 0-5s, degraded 5-16s, recovery 16-20s).
        create_resp = httpx.post(
            f"{gw_base}/api/v1/experiments",
            json={
                "name": "P2.5 Multiproc Recovery Smoke",
                "scenarioKey": "recovery",
                "policyMode": "fixed",
                "trafficConfig": {
                    "users": 4,
                    "spawnRate": 4,
                    "durationSeconds": 20,
                    "targetService": "heavy_compute",
                },
            },
            timeout=5.0,
        )
        assert create_resp.status_code == 201, create_resp.text
        exp_id = create_resp.json()["id"]

        start_resp = httpx.post(f"{gw_base}/api/v1/experiments/{exp_id}/start", timeout=20.0)
        assert start_resp.status_code == 200, start_resp.text
        assert start_resp.json()["status"] == "running"

        # Observe baseline -> degraded -> restored transitions on heavy_compute!
        heavy_status_url = f"http://127.0.0.1:{svc_http_ports['heavy_compute']}/status"
        initial_status = httpx.get(heavy_status_url, timeout=2.0).json()
        assert initial_status["degradationActive"] is False

        saw_degraded = False
        saw_restored = False
        terminal_exp: Dict[str, Any] | None = None
        deadline = time.monotonic() + 35.0
        while time.monotonic() < deadline:
            svc_st = httpx.get(heavy_status_url, timeout=2.0).json()
            if svc_st["degradationActive"] is True:
                saw_degraded = True
            elif saw_degraded and svc_st["degradationActive"] is False:
                saw_restored = True

            exp_st = httpx.get(f"{gw_base}/api/v1/experiments/{exp_id}", timeout=2.0).json()
            if exp_st["status"] in {"completed", "failed", "cancelled", "incomplete"}:
                terminal_exp = exp_st
                break
            time.sleep(0.5)

        assert terminal_exp is not None, "Experiment did not reach terminal state in time"
        assert terminal_exp["status"] == "completed", terminal_exp
        assert saw_degraded is True
        assert saw_restored is True
        assert httpx.get(heavy_status_url, timeout=2.0).json()["degradationActive"] is False

        results = httpx.get(f"{gw_base}/api/v1/experiments/{exp_id}/results", timeout=5.0).json()
        assert results["restorationStatus"] == "restored"
        assert results["metricSummary"]["totalSamples"] > 0
        assert secret not in json.dumps(results)

        predictions_response = httpx.get(
            f"{gw_base}/api/v1/predictions/latest?experimentId={exp_id}",
            timeout=5.0,
        )
        assert predictions_response.status_code == 200, predictions_response.text
        predictions = predictions_response.json()["predictions"]
        assert predictions
        assert all(item["experimentId"] == exp_id for item in predictions)
        assert all(item["status"] in {"available", "unavailable", "failed"} for item in predictions)
        assert all("inputFeatures" not in item for item in predictions)
        available = [item for item in predictions if item["status"] == "available"]
        assert available
        assert all(
            item["modelVersion"] == EXPECTED_PREDICTOR_MODEL_VERSION
            for item in available
        )

        # 4. Controlled Gateway restart with an intentionally orphaned lease on `worker`.
        _terminate_proc(gw_proc)
        gw_proc = None

        ctrl_client = LoopbackServiceControlClient(
            control_ports=svc_ctrl_ports,
            control_secret=secret,
            timeout_seconds=1.0,
        )
        asyncio.run(ctrl_client.activate("worker", UUID(exp_id)))
        worker_status_url = f"http://127.0.0.1:{svc_http_ports['worker']}/status"
        assert httpx.get(worker_status_url, timeout=2.0).json()["degradationActive"] is True

        _wait_port_available("127.0.0.1", gw_port)
        gw_proc_2 = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "gw_harness:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(gw_port),
                "--log-level",
                "warning",
            ],
            cwd=str(BACKEND_DIR),
            env=shared_env,
            stdout=gw2_log_fh,
            stderr=subprocess.STDOUT,
            text=True,
        )
        _wait_http_ok(f"{gw_base}/api/v1/health")
        assert httpx.get(worker_status_url, timeout=2.0).json()["degradationActive"] is False
    finally:
        if gw_proc is not None:
            _terminate_proc(gw_proc)
        if gw_proc_2 is not None:
            _terminate_proc(gw_proc_2)
        _terminate_proc(services_proc)
        svc_log_fh.close()
        gw1_log_fh.close()
        gw2_log_fh.close()

    # Confirm no secret leaked in child process logs and all processes terminated.
    assert services_proc.poll() is not None
    for log_path in (services_log, gw1_log, gw2_log):
        assert secret not in log_path.read_text(encoding="utf-8", errors="replace")
