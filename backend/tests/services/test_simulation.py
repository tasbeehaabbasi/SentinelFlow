"""Unit tests for service simulation, trailing 10s metrics, saturation, and degradation."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from app.services.profiles import DEFAULT_SERVICE_PROFILES
from app.services.simulation import ServiceSimulator


class FakeClock:
    def __init__(self, mono: float = 100.0) -> None:
        self.mono = mono
        self.utc = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)

    def monotonic(self) -> float:
        return self.mono

    def utc_now(self) -> datetime:
        return self.utc

    def advance(self, seconds: float) -> None:
        self.mono += seconds
        self.utc += timedelta(seconds=seconds)


def test_metrics_before_any_workload_uses_null_for_latency_and_error_rate():
    clock = FakeClock()
    sim = ServiceSimulator(
        DEFAULT_SERVICE_PROFILES["identity"],
        monotonic_clock=clock.monotonic,
        utc_clock=clock.utc_now,
    )

    metrics = sim.get_metrics_snapshot()
    assert metrics["serviceKey"] == "identity"
    assert metrics["source"] == "service"
    assert metrics["sampleCount"] == 0
    assert metrics["latencyMs"] is None
    assert metrics["errorRate"] is None
    assert metrics["rps"] == 0.0
    assert metrics["queueDepth"] is None
    assert metrics["isStale"] is False
    assert metrics["cpu"] == DEFAULT_SERVICE_PROFILES["identity"].idle_cpu_percent
    assert metrics["observedAt"] == "2026-12-06T12:00:00Z"
    assert metrics["windowStart"] == "2026-12-06T11:59:50Z"
    assert metrics["windowEnd"] == "2026-12-06T12:00:00Z"


def test_trailing_ten_second_window_computes_p95_rps_and_error_rate():
    clock = FakeClock()
    sim = ServiceSimulator(
        DEFAULT_SERVICE_PROFILES["query"],
        monotonic_clock=clock.monotonic,
        utc_clock=clock.utc_now,
    )

    # Record 20 samples over 2 seconds: durations 10..200 ms, 2 errors
    for idx in range(20):
        sim.begin_workload_request()
        clock.advance(0.1)
        sim.complete_workload_request(duration_ms=(idx + 1) * 10.0, is_error=(idx < 2))

    metrics = sim.get_metrics_snapshot()
    assert metrics["sampleCount"] == 20
    assert metrics["rps"] == 2.0  # 20 completed requests / 10s window
    assert metrics["errorRate"] == 0.1  # 2 / 20
    # 95th percentile of [10, 20, ..., 200] at index 0.95 * 19 = 18.05 -> 190 + 0.05*10 = 190.5
    assert metrics["latencyMs"] == 190.5

    # Advance 10.1 seconds so all 20 samples expire outside trailing 10s window
    clock.advance(10.1)
    expired_metrics = sim.get_metrics_snapshot()
    assert expired_metrics["sampleCount"] == 0
    assert expired_metrics["latencyMs"] is None
    assert expired_metrics["errorRate"] is None
    assert expired_metrics["rps"] == 0.0


def test_reproducible_seeded_behavior():
    clock_a = FakeClock()
    clock_b = FakeClock()
    prof_a = replace(DEFAULT_SERVICE_PROFILES["core_api"], random_seed=42)
    prof_b = replace(DEFAULT_SERVICE_PROFILES["core_api"], random_seed=42)

    sim_a = ServiceSimulator(prof_a, monotonic_clock=clock_a.monotonic, utc_clock=clock_a.utc_now)
    sim_b = ServiceSimulator(prof_b, monotonic_clock=clock_b.monotonic, utc_clock=clock_b.utc_now)

    plans_a = [sim_a.begin_workload_request() for _ in range(10)]
    plans_b = [sim_b.begin_workload_request() for _ in range(10)]
    assert plans_a == plans_b


def test_load_induced_saturation_raises_latency_cpu_and_errors():
    clock = FakeClock()
    prof = replace(
        DEFAULT_SERVICE_PROFILES["heavy_compute"],
        latency_jitter_ms=0.0,
        saturation_concurrency=2,
        saturation_latency_ms_per_req=100.0,
        saturation_error_rate_step=0.10,
        idle_cpu_percent=20.0,
        cpu_per_inflight=10.0,
    )
    sim = ServiceSimulator(prof, monotonic_clock=clock.monotonic, utc_clock=clock.utc_now)

    plan_1 = sim.begin_workload_request()  # in_flight=1 <= 2
    plan_2 = sim.begin_workload_request()  # in_flight=2 <= 2
    plan_3 = sim.begin_workload_request()  # in_flight=3 (excess=1)
    plan_4 = sim.begin_workload_request()  # in_flight=4 (excess=2)

    assert plan_1.saturated is False
    assert plan_2.saturated is False
    assert plan_3.saturated is True
    assert plan_4.saturated is True
    assert plan_3.latency_ms == prof.base_latency_ms + 100.0
    assert plan_4.latency_ms == prof.base_latency_ms + 200.0
    assert plan_4.error_probability > plan_2.error_probability

    metrics = sim.get_metrics_snapshot()
    # raw_cpu = 20 + 4*10 + 2*(10*0.5) = 70.0
    assert metrics["cpu"] == 70.0
    status = sim.get_status_snapshot()
    assert status["saturated"] is True
    assert status["operationalStatus"] == "degraded"


def test_health_never_reports_degraded_even_under_degradation():
    clock = FakeClock()
    prof = replace(DEFAULT_SERVICE_PROFILES["worker"], degraded=True, ready=True)
    sim = ServiceSimulator(prof, monotonic_clock=clock.monotonic, utc_clock=clock.utc_now)

    health = sim.get_health_snapshot()
    assert health["status"] == "healthy"
    status = sim.get_status_snapshot()
    assert status["operationalStatus"] == "degraded"
    assert status["degradationActive"] is True

    unready_prof = replace(DEFAULT_SERVICE_PROFILES["worker"], ready=False)
    unready_sim = ServiceSimulator(
        unready_prof, monotonic_clock=clock.monotonic, utc_clock=clock.utc_now
    )
    assert unready_sim.get_health_snapshot()["status"] == "unavailable"


def test_scheduled_degradation_one_shot_starts_only_on_first_workload():
    clock = FakeClock(mono=1000.0)
    prof = replace(
        DEFAULT_SERVICE_PROFILES["heavy_compute"],
        latency_jitter_ms=0.0,
        degrade_after_seconds=5.0,
        degrade_duration_seconds=4.0,
        degrade_repeat=False,
        random_seed=1,
    )
    sim = ServiceSimulator(prof, monotonic_clock=clock.monotonic, utc_clock=clock.utc_now)

    # Probe endpoints before any workload request must NOT start the degradation timer.
    assert sim.get_status_snapshot()["scheduleState"] == "armed"
    clock.advance(20.0)
    assert sim.get_health_snapshot()["status"] == "healthy"
    assert sim.get_metrics_snapshot()["sampleCount"] == 0
    assert sim.get_status_snapshot()["scheduleState"] == "armed"
    assert sim.get_status_snapshot()["degradationActive"] is False

    # First workload request starts the timer at t=1020.0
    first_plan = sim.begin_workload_request()
    assert first_plan.degraded_active is False
    sim.complete_workload_request(duration_ms=first_plan.latency_ms, is_error=False)
    assert sim.get_status_snapshot()["scheduleState"] == "waiting"

    # t + 4.9s: still waiting
    clock.advance(4.9)
    p = sim.begin_workload_request()
    assert p.degraded_active is False
    sim.complete_workload_request(duration_ms=p.latency_ms, is_error=False)

    # t + 5.0s: enters active degradation for 4.0s (until t + 9.0s)
    clock.advance(0.1)
    p_deg = sim.begin_workload_request()
    assert p_deg.degraded_active is True
    assert p_deg.latency_ms == prof.base_latency_ms + prof.degraded_extra_latency_ms
    assert sim.get_status_snapshot()["scheduleState"] == "degraded"
    assert sim.get_metrics_snapshot()["cpu"] >= prof.degraded_cpu_floor
    sim.complete_workload_request(duration_ms=p_deg.latency_ms, is_error=False)

    # t + 8.9s: still degraded
    clock.advance(3.9)
    p_still = sim.begin_workload_request()
    assert p_still.degraded_active is True
    sim.complete_workload_request(duration_ms=p_still.latency_ms, is_error=False)

    # t + 9.0s: automatically recovered (one-shot stays recovered)
    clock.advance(0.1)
    p_rec = sim.begin_workload_request()
    assert p_rec.degraded_active is False
    assert sim.get_status_snapshot()["scheduleState"] == "recovered"
    sim.complete_workload_request(duration_ms=p_rec.latency_ms, is_error=False)

    # Much later: still recovered in one-shot mode
    clock.advance(10.0)
    p_later = sim.begin_workload_request()
    assert p_later.degraded_active is False
    assert sim.get_status_snapshot()["scheduleState"] == "recovered"
    sim.complete_workload_request(duration_ms=p_later.latency_ms, is_error=False)


def test_scheduled_degradation_repeat_mode_cycles_every_n_plus_m():
    clock = FakeClock(mono=500.0)
    prof = replace(
        DEFAULT_SERVICE_PROFILES["worker"],
        latency_jitter_ms=0.0,
        degrade_after_seconds=5.0,
        degrade_duration_seconds=3.0,
        degrade_repeat=True,
        random_seed=7,
    )
    sim = ServiceSimulator(prof, monotonic_clock=clock.monotonic, utc_clock=clock.utc_now)

    # Start schedule on first workload request at t=500.0 (period = 8.0s)
    p0 = sim.begin_workload_request()
    assert p0.degraded_active is False
    sim.complete_workload_request(duration_ms=p0.latency_ms, is_error=False)

    # Cycle 0 degraded at +5.0s
    clock.advance(5.0)
    p1 = sim.begin_workload_request()
    assert p1.degraded_active is True
    sim.complete_workload_request(duration_ms=p1.latency_ms, is_error=False)

    # Cycle 0 recovered at +8.0s
    clock.advance(3.0)
    p2 = sim.begin_workload_request()
    assert p2.degraded_active is False
    sim.complete_workload_request(duration_ms=p2.latency_ms, is_error=False)

    # Cycle 1 degraded again at +13.0s (8 + 5)
    clock.advance(5.0)
    p3 = sim.begin_workload_request()
    assert p3.degraded_active is True
    sim.complete_workload_request(duration_ms=p3.latency_ms, is_error=False)

    # Cycle 1 recovered at +16.0s (8 + 8)
    clock.advance(3.0)
    p4 = sim.begin_workload_request()
    assert p4.degraded_active is False
    sim.complete_workload_request(duration_ms=p4.latency_ms, is_error=False)


@pytest.mark.asyncio
async def test_execute_workload_with_injectable_sleep_records_observations():
    clock = FakeClock(mono=10.0)
    prof = replace(
        DEFAULT_SERVICE_PROFILES["identity"],
        latency_jitter_ms=0.0,
        base_error_rate=0.0,
        random_seed=1,
    )
    sim = ServiceSimulator(prof, monotonic_clock=clock.monotonic, utc_clock=clock.utc_now)
    slept_durations = []

    async def fake_sleep(seconds: float) -> None:
        slept_durations.append(seconds)
        clock.advance(seconds)

    res = await sim.execute_workload(sleep_fn=fake_sleep)
    assert res.status_code == 200
    assert res.is_error is False
    assert slept_durations == [pytest.approx(prof.base_latency_ms / 1000.0)]

    metrics = sim.get_metrics_snapshot()
    assert metrics["sampleCount"] == 1
    assert metrics["latencyMs"] == pytest.approx(prof.base_latency_ms, abs=0.01)
    assert metrics["errorRate"] == 0.0
