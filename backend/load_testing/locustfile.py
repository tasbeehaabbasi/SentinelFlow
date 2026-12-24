"""SentinelFlow Locust entry point (M5).

All workload traffic passes through the SentinelFlow Gateway data plane
(`http://127.0.0.1:8000/gateway/{serviceKey}/{downstreamPath}`).
Scenario config, weighting, load shapes, and contract validation live in
`scenarios.py`.
"""
from __future__ import annotations

import logging
import random
import time
from typing import Any, Dict, Optional, Tuple
from uuid import uuid4

from locust import HttpUser, LoadTestShape, events, task

try:
    from load_testing.scenarios import (
        ResponseValidationResult,
        ScenarioConfig,
        apply_exception_exit_code,
        compute_shape_tick,
        resolve_scenario_config,
        select_operation,
        validate_gateway_host,
        validate_response_payload,
    )
except ImportError:  # pragma: no cover - when launched directly inside backend/load_testing
    from scenarios import (  # type: ignore[import-not-found,no-redef]
        ResponseValidationResult,
        ScenarioConfig,
        apply_exception_exit_code,
        compute_shape_tick,
        resolve_scenario_config,
        select_operation,
        validate_gateway_host,
        validate_response_payload,
    )

logger = logging.getLogger(__name__)


class SentinelFlowUser(HttpUser):
    """Configurable SentinelFlow workload user targeting Gateway routes exclusively."""

    _instance_counter = 0

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        options = getattr(self.environment, "parsed_options", None)
        self._scenario_config = resolve_scenario_config(
            users=getattr(options, "num_users", None),
            spawn_rate=getattr(options, "spawn_rate", None),
            duration_seconds=getattr(options, "run_time", None),
        )
        validate_gateway_host(getattr(self, "host", None))
        seed = self._scenario_config.seed
        user_index = SentinelFlowUser._instance_counter
        SentinelFlowUser._instance_counter += 1
        self._rng = (
            random.Random(f"{seed}:{user_index}") if seed is not None else random.Random()
        )

    def wait_time(self) -> float:
        return self._rng.uniform(
            self._scenario_config.wait_min_seconds,
            self._scenario_config.wait_max_seconds,
        )

    def validate_response(
        self,
        response: Any,
        expected_service: str,
        expected_route: str,
        *,
        sent_request_id: Optional[str] = None,
    ) -> ResponseValidationResult:
        """Validate response headers/body for both 200 and non-200 HTTP statuses."""
        result = validate_response_payload(
            status_code=response.status_code,
            headers=getattr(response, "headers", {}),
            json_loader=response.json,
            expected_service=expected_service,
            expected_route=expected_route,
            sent_request_id=sent_request_id,
            allow_simulated_503=self._scenario_config.allow_simulated_503,
        )
        if result.ok:
            response.success()
        else:
            response.failure(result.reason or f"Unexpected HTTP {response.status_code}")
        return result

    @task
    def execute_workload(self) -> None:
        op = select_operation(self._scenario_config, self._rng)
        req_id = str(uuid4())
        request_kwargs: Dict[str, Any] = {
            "name": op.name,
            "headers": {"X-Request-ID": req_id},
            "catch_response": True,
            "timeout": 3.0,
        }
        if op.json_body is not None:
            request_kwargs["json"] = op.json_body
        if op.params is not None:
            request_kwargs["params"] = op.params

        with self.client.request(op.method, op.gateway_path, **request_kwargs) as response:
            self.validate_response(
                response,
                op.service_key,
                op.expected_route,
                sent_request_id=req_id,
            )


class SentinelFlowLoadShape(LoadTestShape):
    """Scenario-driven Locust load shape honoring `--users`, `--spawn-rate`, and `--run-time`."""

    use_common_options = True

    def __init__(self, config: Optional[ScenarioConfig] = None) -> None:
        super().__init__()
        self._explicit_config = config
        self._cached_config: Optional[ScenarioConfig] = None

    def _resolve_config(self) -> ScenarioConfig:
        if self._explicit_config is not None:
            return self._explicit_config
        if self._cached_config is None:
            runner = getattr(self, "runner", None)
            env = getattr(runner, "environment", None)
            options = getattr(env, "parsed_options", None)
            self._cached_config = resolve_scenario_config(
                users=getattr(options, "num_users", None),
                spawn_rate=getattr(options, "spawn_rate", None),
                duration_seconds=getattr(options, "run_time", None),
            )
        return self._cached_config

    def tick(self) -> Optional[Tuple[int, float]]:
        cfg = self._resolve_config()
        runner = getattr(self, "runner", None)
        env = getattr(runner, "environment", None)
        epoch = getattr(env, "sentinelflow_epoch_monotonic", None)
        if isinstance(epoch, (int, float)):
            elapsed = max(0.0, time.monotonic() - float(epoch))
        else:
            elapsed = self.get_run_time()
        return compute_shape_tick(cfg, elapsed)


@events.test_start.add_listener
def _validate_target_host(environment: Any, **_kwargs: Any) -> None:
    validate_gateway_host(getattr(environment, "host", None))
    epoch = time.monotonic()
    environment.sentinelflow_epoch_monotonic = epoch
    print(f"SENTINELFLOW_EPOCH={epoch:.6f}", flush=True)


@events.quitting.add_listener
def _preserve_exception_exit_code(environment: Any, **_kwargs: Any) -> None:
    apply_exception_exit_code(environment)
