"""Extra simulation tests: unready workloads, cancellation cleanup, runtime hook."""
from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from app.services.profiles import DEFAULT_SERVICE_PROFILES
from app.services.simulation import ServiceSimulator


def _sim(key="identity", **overrides):
    values = {"latency_jitter_ms": 0.0, "base_error_rate": 0.0, "random_seed": 1}
    values.update(overrides)
    return ServiceSimulator(replace(DEFAULT_SERVICE_PROFILES[key], **values))


@pytest.mark.asyncio
async def test_unready_service_rejects_workload_without_recording():
    sim = _sim(ready=False)

    async def sleep(seconds: float) -> None:
        raise AssertionError("must not sleep when unready")

    result = await sim.execute_workload(sleep_fn=sleep)
    assert result.status_code == 503 and result.is_error is True
    assert sim.get_metrics_snapshot()["sampleCount"] == 0
    assert sim.get_status_snapshot()["inFlight"] == 0


@pytest.mark.asyncio
async def test_cancelled_request_releases_slot_and_is_not_an_error():
    sim = _sim()

    async def cancelling_sleep(seconds: float) -> None:
        raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        await sim.execute_workload(sleep_fn=cancelling_sleep)

    status = sim.get_status_snapshot()
    assert status["inFlight"] == 0
    assert status["totalErrors"] == 0
    assert sim.get_metrics_snapshot()["sampleCount"] == 0


def test_runtime_degraded_hook_is_test_only_override():
    sim = _sim(degraded=True)
    assert sim.get_status_snapshot()["degradationActive"] is True

    sim.set_runtime_degraded(False)  # override beats profile.degraded
    assert sim.get_status_snapshot()["degradationActive"] is False

    sim.set_runtime_degraded(True)
    plan = sim.begin_workload_request()
    assert plan.degraded_active is True

    sim.set_runtime_degraded(None)  # back to profile value
    assert sim.get_status_snapshot()["degradationActive"] is True