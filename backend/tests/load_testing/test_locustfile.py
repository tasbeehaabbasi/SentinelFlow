"""Focused unit tests for SentinelFlow Locust scenarios and response validation (M5)."""
from __future__ import annotations

import json
import random
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.monitoring.models import ExperimentRecord
from app.monitoring.runner import (
    LocustRunSpec,
    build_locust_command,
    build_locust_env,
)
from load_testing.scenarios import (
    APPROVED_OPERATIONS,
    CANONICAL_SCENARIOS,
    apply_exception_exit_code,
    compute_shape_tick,
    resolve_scenario_config,
    select_operation,
    validate_gateway_host,
    validate_response_payload,
)


class _FakeLocustResponse:
    """Minimal mock mimicking Locust's ResponseContextManager for unit tests."""

    def __init__(
        self,
        *,
        status_code: int,
        headers: dict[str, str] | None = None,
        body: Any = None,
        raw_text: str | None = None,
    ) -> None:
        self.status_code = status_code
        self.headers = headers or {}
        self._body = body
        self._raw_text = raw_text
        self.success_calls = 0
        self.failure_reasons: list[str] = []

    def json(self) -> Any:
        if self._raw_text is not None:
            return json.loads(self._raw_text)
        return self._body

    def success(self) -> None:
        self.success_calls += 1

    def failure(self, reason: str) -> None:
        self.failure_reasons.append(reason)


def _valid_workload_body(
    service: str = "identity",
    route: str = "/verify",
    *,
    status: str = "ok",
    request_id: str,
    degraded: bool = False,
    saturated: bool = False,
) -> dict[str, Any]:
    return {
        "serviceKey": service,
        "route": route,
        "status": status,
        "durationMs": 12.5,
        "degraded": degraded,
        "saturated": saturated,
        "requestId": request_id,
    }


def _apply_validate(
    resp: _FakeLocustResponse,
    expected_service: str = "identity",
    expected_route: str = "/verify",
    *,
    sent_request_id: str | None = None,
    allow_simulated_503: bool = True,
):
    result = validate_response_payload(
        status_code=resp.status_code,
        headers=resp.headers,
        json_loader=resp.json,
        expected_service=expected_service,
        expected_route=expected_route,
        sent_request_id=sent_request_id,
        allow_simulated_503=allow_simulated_503,
    )
    if result.ok:
        resp.success()
    else:
        resp.failure(result.reason or "failed")
    return result


@pytest.mark.parametrize("scenario_key", CANONICAL_SCENARIOS)
def test_all_six_scenarios_are_selectable_and_use_approved_gateway_routes(scenario_key: str):
    cfg = resolve_scenario_config(
        {
            "SENTINELFLOW_SCENARIO_KEY": scenario_key,
            "SENTINELFLOW_TRAFFIC_USERS": "20",
            "SENTINELFLOW_TRAFFIC_SPAWN_RATE": "4",
            "SENTINELFLOW_TRAFFIC_DURATION_SECONDS": "60",
            "SENTINELFLOW_LOAD_SEED": "123",
        }
    )
    assert cfg.scenario_key == scenario_key
    assert cfg.users == 20
    assert cfg.spawn_rate == 4.0
    assert cfg.duration_seconds == 60
    assert len(cfg.operation_weights) == 6

    expected_ops = {
        ("identity", "POST", "/gateway/identity/verify", "/verify"),
        ("core_api", "POST", "/gateway/core_api/process", "/process"),
        ("core_api", "GET", "/gateway/core_api/items", "/items"),
        ("query", "GET", "/gateway/query/search", "/search"),
        ("worker", "POST", "/gateway/worker/jobs", "/jobs"),
        ("heavy_compute", "POST", "/gateway/heavy_compute/compute", "/compute"),
    }
    actual_ops = {
        (op.service_key, op.method, op.gateway_path, op.expected_route)
        for op, _w in cfg.operation_weights
    }
    assert actual_ops == expected_ops
    for op in APPROVED_OPERATIONS:
        assert op.gateway_path == f"/gateway/{op.service_key}{op.expected_route}"
        assert op.expected_route != "/work"
        assert op.expected_route not in {"/health", "/metrics", "/status"}


def test_scenario_shapes_repeatability_and_invalid_configuration_rejection():
    # Repeatability: identical seed produces identical operation sequence.
    cfg = resolve_scenario_config(
        {
            "SENTINELFLOW_SCENARIO_KEY": "degraded_service",
            "SENTINELFLOW_TARGET_SERVICE": "worker",
            "SENTINELFLOW_LOAD_SEED": "77",
        }
    )
    seq_a = [select_operation(cfg, random.Random("77:0")).operation_key for _ in range(25)]
    seq_b = [select_operation(cfg, random.Random("77:0")).operation_key for _ in range(25)]
    assert seq_a == seq_b
    worker_weight = next(w for op, w in cfg.operation_weights if op.service_key == "worker")
    assert worker_weight >= 6

    # Shape stages progress deterministically and end at durationSeconds.
    ramp_cfg = resolve_scenario_config(
        {
            "SENTINELFLOW_SCENARIO_KEY": "ramp_up",
            "SENTINELFLOW_TRAFFIC_USERS": "20",
            "SENTINELFLOW_TRAFFIC_SPAWN_RATE": "5",
            "SENTINELFLOW_TRAFFIC_DURATION_SECONDS": "100",
        }
    )
    assert compute_shape_tick(ramp_cfg, 0.0) == (5, 5.0)
    assert compute_shape_tick(ramp_cfg, 30.0) == (10, 5.0)
    assert compute_shape_tick(ramp_cfg, 60.0) == (15, 5.0)
    assert compute_shape_tick(ramp_cfg, 80.0) == (20, 5.0)
    assert compute_shape_tick(ramp_cfg, 100.0) is None

    burst_cfg = resolve_scenario_config(
        {
            "SENTINELFLOW_SCENARIO_KEY": "burst",
            "SENTINELFLOW_TRAFFIC_USERS": "40",
            "SENTINELFLOW_TRAFFIC_SPAWN_RATE": "5",
            "SENTINELFLOW_TRAFFIC_DURATION_SECONDS": "100",
        }
    )
    assert compute_shape_tick(burst_cfg, 5.0)[0] == 10
    assert compute_shape_tick(burst_cfg, 40.0) == (40, 40.0)
    assert compute_shape_tick(burst_cfg, 85.0)[0] == 14
    assert compute_shape_tick(burst_cfg, 100.0) is None

    recovery_cfg = resolve_scenario_config(
        {
            "SENTINELFLOW_SCENARIO_KEY": "recovery",
            "SENTINELFLOW_TRAFFIC_USERS": "40",
            "SENTINELFLOW_TRAFFIC_SPAWN_RATE": "4",
            "SENTINELFLOW_TRAFFIC_DURATION_SECONDS": "100",
        }
    )
    assert compute_shape_tick(recovery_cfg, 10.0)[0] == 12
    assert compute_shape_tick(recovery_cfg, 40.0)[0] == 40
    assert compute_shape_tick(recovery_cfg, 65.0)[0] == 20
    assert compute_shape_tick(recovery_cfg, 90.0)[0] == 10

    # Invalid configuration & direct service host rejection.
    with pytest.raises(ValueError, match="SENTINELFLOW_SCENARIO_KEY"):
        resolve_scenario_config({"SENTINELFLOW_SCENARIO_KEY": "bogus"})
    with pytest.raises(ValueError, match="SENTINELFLOW_TARGET_SERVICE"):
        resolve_scenario_config({"SENTINELFLOW_TARGET_SERVICE": "billing"})
    with pytest.raises(ValueError, match="users"):
        resolve_scenario_config({"SENTINELFLOW_TRAFFIC_USERS": "0"})
    with pytest.raises(ValueError, match="spawnRate"):
        resolve_scenario_config({"SENTINELFLOW_TRAFFIC_SPAWN_RATE": "-1"})
    with pytest.raises(ValueError, match="port 8000"):
        validate_gateway_host("http://127.0.0.1:8001")
    validate_gateway_host("http://127.0.0.1:8000")


def test_validate_response_executes_for_200_malformed_json_and_request_id_checks():
    req_id = str(uuid4())

    # Valid 200 response
    ok_resp = _FakeLocustResponse(
        status_code=200,
        headers={"X-Request-ID": req_id.upper()},
        body=_valid_workload_body("identity", "/verify", request_id=req_id),
    )
    ok_res = _apply_validate(ok_resp, "identity", "/verify", sent_request_id=req_id)
    assert ok_res.ok is True and ok_res.classification == "forwarded_ok"
    assert ok_resp.success_calls == 1 and ok_resp.failure_reasons == []

    # Malformed JSON on 200 (previously unreachable!)
    bad_json = _FakeLocustResponse(
        status_code=200,
        headers={"X-Request-ID": req_id},
        raw_text="{invalid-json",
    )
    assert _apply_validate(bad_json, "identity", "/verify", sent_request_id=req_id).ok is False
    assert bad_json.failure_reasons

    # Missing required field on 200
    missing_field = _valid_workload_body("identity", "/verify", request_id=req_id)
    del missing_field["durationMs"]
    missing_resp = _FakeLocustResponse(status_code=200, headers={"X-Request-ID": req_id}, body=missing_field)
    assert _apply_validate(missing_resp, "identity", "/verify", sent_request_id=req_id).ok is False
    assert "durationMs" in missing_resp.failure_reasons[0]

    # Wrong serviceKey / route / status
    wrong_svc = _FakeLocustResponse(
        status_code=200,
        headers={"X-Request-ID": req_id},
        body=_valid_workload_body("query", "/verify", request_id=req_id),
    )
    assert _apply_validate(wrong_svc, "identity", "/verify", sent_request_id=req_id).ok is False

    wrong_status = _FakeLocustResponse(
        status_code=200,
        headers={"X-Request-ID": req_id},
        body=_valid_workload_body("identity", "/verify", status="error", request_id=req_id),
    )
    assert _apply_validate(wrong_status, "identity", "/verify", sent_request_id=req_id).ok is False

    # Request ID correlation checks (missing header, sent mismatch, body mismatch)
    no_hdr = _FakeLocustResponse(
        status_code=200,
        headers={},
        body=_valid_workload_body("identity", "/verify", request_id=req_id),
    )
    assert _apply_validate(no_hdr, "identity", "/verify", sent_request_id=req_id).ok is False

    wrong_hdr = _FakeLocustResponse(
        status_code=200,
        headers={"X-Request-ID": str(uuid4())},
        body=_valid_workload_body("identity", "/verify", request_id=req_id),
    )
    assert _apply_validate(wrong_hdr, "identity", "/verify", sent_request_id=req_id).ok is False

    body_mismatch = _FakeLocustResponse(
        status_code=200,
        headers={"X-Request-ID": req_id},
        body=_valid_workload_body("identity", "/verify", request_id=str(uuid4())),
    )
    assert _apply_validate(body_mismatch, "identity", "/verify", sent_request_id=req_id).ok is False


def test_validate_response_distinguishes_simulated_503_from_gateway_502_503_504_errors():
    req_id = str(uuid4())

    # 1. Expected simulated downstream 503 ("status": "error") -> accepted (success).
    sim_503 = _FakeLocustResponse(
        status_code=503,
        headers={"X-Request-ID": req_id},
        body=_valid_workload_body(
            "heavy_compute",
            "/compute",
            status="error",
            request_id=req_id,
            degraded=True,
            saturated=True,
        ),
    )
    sim_res = _apply_validate(sim_503, "heavy_compute", "/compute", sent_request_id=req_id)
    assert sim_res.ok is True and sim_res.classification == "simulated_downstream_503"
    assert sim_503.success_calls == 1 and sim_503.failure_reasons == []

    # Invalid simulated 503 (e.g. status="ok" or mismatched route) still fails!
    bad_sim_503 = _FakeLocustResponse(
        status_code=503,
        headers={"X-Request-ID": req_id},
        body=_valid_workload_body("heavy_compute", "/compute", status="ok", request_id=req_id),
    )
    assert _apply_validate(bad_sim_503, "heavy_compute", "/compute", sent_request_id=req_id).ok is False

    # 2. Gateway-generated 503 (QUEUE_FULL / SERVICE_UNAVAILABLE), 502, 504, 429 -> gateway_error & failed.
    for status_code, code in (
        (503, "QUEUE_FULL"),
        (503, "SERVICE_UNAVAILABLE"),
        (502, "UPSTREAM_CONNECTION_FAILED"),
        (504, "UPSTREAM_TIMEOUT"),
        (429, "QUEUE_TIMEOUT"),
    ):
        gw_err = _FakeLocustResponse(
            status_code=status_code,
            headers={"X-Request-ID": req_id},
            body={
                "error": {
                    "code": code,
                    "message": "Gateway error.",
                    "requestId": req_id,
                    "details": {},
                }
            },
        )
        res = _apply_validate(gw_err, "heavy_compute", "/compute", sent_request_id=req_id)
        assert res.ok is False
        assert res.classification == "gateway_error"
        assert res.gateway_error_code == code
        assert code in gw_err.failure_reasons[0]

    # Gateway error envelope with mismatched requestId -> contract violation.
    bad_gw_err = _FakeLocustResponse(
        status_code=502,
        headers={"X-Request-ID": req_id},
        body={"error": {"code": "UPSTREAM_CONNECTION_FAILED", "message": "x", "requestId": str(uuid4())}},
    )
    bad_res = _apply_validate(bad_gw_err, "heavy_compute", "/compute", sent_request_id=req_id)
    assert bad_res.ok is False and bad_res.classification == "contract_violation"


def test_runner_command_env_integration_and_locustfile_loads_cleanly_in_subprocess(tmp_path: Path):
    locustfile = tmp_path / "locustfile.py"
    locustfile.write_text("# stub\n", encoding="utf-8")
    exp = ExperimentRecord(
        id=uuid4(),
        name="Recovery check",
        scenario_key="recovery",
        policy_mode="fixed",
        status="queued",
        traffic_config={
            "users": 24,
            "spawnRate": 6,
            "durationSeconds": 120,
            "targetService": "core_api",
        },
        configuration={"seed": 99},
        created_at=datetime.now(timezone.utc),
    )
    spec = LocustRunSpec.from_experiment(
        exp, gateway_base_url="http://127.0.0.1:8000", locustfile_path=locustfile
    )
    cmd = build_locust_command(spec, python_executable="python")
    env = build_locust_env(spec, base_env={})

    assert "--exit-code-on-error" in cmd and "0" in cmd
    cfg = resolve_scenario_config(env)
    assert cfg.scenario_key == "recovery"
    assert cfg.users == 24
    assert cfg.spawn_rate == 6.0
    assert cfg.duration_seconds == 120
    assert cfg.target_service == "core_api"
    assert cfg.seed == 99

    # Verify quitting listener preserves non-zero exit when unexpected task exceptions happen,
    # while leaving exit code intact when only normal HTTP errors exist.
    env_no_exc = SimpleNamespace(runner=SimpleNamespace(exceptions={}), process_exit_code=None)
    apply_exception_exit_code(env_no_exc)
    assert env_no_exc.process_exit_code is None

    env_with_exc = SimpleNamespace(runner=SimpleNamespace(exceptions={"err": 1}), process_exit_code=0)
    apply_exception_exit_code(env_with_exc)
    assert env_with_exc.process_exit_code == 2

    # Verify real locustfile.py imports cleanly in an isolated subprocess (where Locust runs)
    load_dir = Path(__file__).resolve().parents[2] / "load_testing"
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import locustfile; assert hasattr(locustfile, 'SentinelFlowUser') and hasattr(locustfile, 'SentinelFlowLoadShape')",
        ],
        cwd=str(load_dir),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
