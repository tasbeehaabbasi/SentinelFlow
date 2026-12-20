"""Simulated service runtime behavior, trailing windows, and degradation state.

This module implements per-service workload simulation only:
- Injectable monotonic and UTC clocks for deterministic testing.
- Seeded random.Random for reproducible jitter and error outcomes.
- Trailing 10-second sliding window for p95 latency, RPS, and errorRate.
- Documented simulated CPU model (0-100%).
- Load-induced saturation based on in-flight concurrency.
- Scheduled degradation starting on the first workload request (ignoring
  /health, /metrics, and /status) with one-shot and repeating modes.
"""
from __future__ import annotations

import asyncio
import math
import random
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable, Deque, Dict, List, Optional
from uuid import UUID

from .profiles import ServiceProfile

WINDOW_SECONDS = 10.0


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _format_utc(dt: datetime) -> str:
    utc_dt = dt.astimezone(timezone.utc)
    return utc_dt.isoformat().replace("+00:00", "Z")


def _percentile(values: List[float], pct: float) -> float:
    """Compute linear-interpolated percentile (0-100) for a non-empty list."""
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (pct / 100.0) * (len(ordered) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return ordered[low]
    weight = rank - low
    return ordered[low] * (1.0 - weight) + ordered[high] * weight


@dataclass(frozen=True)
class RequestObservation:
    """Single completed workload request record in the trailing 10s window."""

    completed_at_monotonic: float
    duration_ms: float
    is_error: bool


@dataclass(frozen=True)
class WorkloadPlan:
    """Planned execution parameters for one simulated workload request."""

    latency_ms: float
    error_probability: float
    will_fail: bool
    degraded_active: bool
    saturated: bool
    in_flight_at_start: int


@dataclass(frozen=True)
class WorkloadResult:
    """Outcome of executing one simulated workload request."""

    service_key: str
    status_code: int
    duration_ms: float
    is_error: bool
    degraded_active: bool
    saturated: bool


@dataclass(frozen=True)
class DegradationEvaluation:
    """Evaluated degradation state at a point in monotonic time."""

    active: bool
    schedule_state: str  # "disabled" | "armed" | "waiting" | "degraded" | "recovered"
    cycle_index: Optional[int] = None


@dataclass(frozen=True)
class ExperimentDegradationLease:
    """Tracks one active experiment-scoped degradation lease on a simulator."""

    experiment_id: str
    previous_runtime_override: Optional[bool]
    previous_degraded_active: bool
    schedule_state_at_acquire: str
    acquired_at_monotonic: float


class ServiceSimulator:
    """Thread- and async-safe simulation state for one microservice profile."""

    def __init__(
        self,
        profile: ServiceProfile,
        *,
        monotonic_clock: Callable[[], float] = time.monotonic,
        utc_clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self.profile = profile
        self._monotonic = monotonic_clock
        self._utc = utc_clock
        self._rng = random.Random(profile.random_seed)
        self._lock = threading.Lock()
        self._started_at_monotonic = self._monotonic()
        self._first_workload_at_monotonic: Optional[float] = None
        self._in_flight = 0
        self._total_requests = 0
        self._total_errors = 0
        self._observations: Deque[RequestObservation] = deque()
        self._runtime_degraded_override: Optional[bool] = None
        self._degradation_lease: Optional[ExperimentDegradationLease] = None

    def set_runtime_degraded(self, degraded: Optional[bool]) -> None:
        """Structured internal hook for tests or future approved control hooks.

        Not exposed over any HTTP endpoint.
        """
        with self._lock:
            self._runtime_degraded_override = degraded

    def _normalize_lease_experiment_id(self, experiment_id: str | UUID) -> str:
        raw = str(experiment_id).strip() if experiment_id is not None else ""
        if not raw:
            raise ValueError("experiment_id must be a valid UUID")
        return str(UUID(raw))

    def get_degradation_lease_state(self) -> Dict[str, object]:
        """Return thread-safe snapshot of runtime degradation and any active lease."""
        with self._lock:
            now_mono = self._monotonic()
            deg = self._evaluate_degradation_locked(now_mono)
            lease = self._degradation_lease
            return {
                "serviceKey": self.profile.key,
                "degradationActive": deg.active,
                "configuredDegraded": self.profile.degraded,
                "runtimeOverride": self._runtime_degraded_override,
                "scheduleState": deg.schedule_state,
                "activeExperimentId": lease.experiment_id if lease is not None else None,
                "previousDegradedActive": (
                    lease.previous_degraded_active if lease is not None else deg.active
                ),
            }

    def activate_experiment_degradation(
        self, experiment_id: str | UUID
    ) -> Dict[str, object]:
        """Acquire or idempotently re-confirm an experiment degradation lease."""
        exp_id = self._normalize_lease_experiment_id(experiment_id)
        with self._lock:
            now_mono = self._monotonic()
            current_lease = self._degradation_lease
            if current_lease is not None:
                if current_lease.experiment_id == exp_id:
                    deg = self._evaluate_degradation_locked(now_mono)
                    return {
                        "ok": True,
                        "action": "activate",
                        "serviceKey": self.profile.key,
                        "experimentId": exp_id,
                        "alreadyActive": True,
                        "degradationActive": deg.active,
                        "previousDegradedActive": current_lease.previous_degraded_active,
                    }
                return {
                    "ok": False,
                    "action": "activate",
                    "code": "LEASE_CONFLICT",
                    "error": "Another experiment already holds the degradation lease.",
                    "serviceKey": self.profile.key,
                    "experimentId": exp_id,
                    "activeExperimentId": current_lease.experiment_id,
                }

            deg = self._evaluate_degradation_locked(now_mono)
            self._degradation_lease = ExperimentDegradationLease(
                experiment_id=exp_id,
                previous_runtime_override=self._runtime_degraded_override,
                previous_degraded_active=deg.active,
                schedule_state_at_acquire=deg.schedule_state,
                acquired_at_monotonic=now_mono,
            )
            self._runtime_degraded_override = True
            return {
                "ok": True,
                "action": "activate",
                "serviceKey": self.profile.key,
                "experimentId": exp_id,
                "alreadyActive": False,
                "degradationActive": True,
                "previousDegradedActive": deg.active,
            }

    def restore_experiment_degradation(
        self, experiment_id: str | UUID
    ) -> Dict[str, object]:
        """Restore exact pre-experiment degradation state if held by `experiment_id`."""
        exp_id = self._normalize_lease_experiment_id(experiment_id)
        with self._lock:
            now_mono = self._monotonic()
            current_lease = self._degradation_lease
            if current_lease is None:
                deg = self._evaluate_degradation_locked(now_mono)
                return {
                    "ok": True,
                    "action": "restore",
                    "serviceKey": self.profile.key,
                    "experimentId": exp_id,
                    "alreadyRestored": True,
                    "degradationActive": deg.active,
                }

            if current_lease.experiment_id != exp_id:
                return {
                    "ok": False,
                    "action": "restore",
                    "code": "LEASE_CONFLICT",
                    "error": "Experiment does not own the active degradation lease.",
                    "serviceKey": self.profile.key,
                    "experimentId": exp_id,
                    "activeExperimentId": current_lease.experiment_id,
                }

            self._degradation_lease = None
            self._runtime_degraded_override = current_lease.previous_runtime_override
            deg = self._evaluate_degradation_locked(now_mono)
            return {
                "ok": True,
                "action": "restore",
                "serviceKey": self.profile.key,
                "experimentId": exp_id,
                "alreadyRestored": False,
                "degradationActive": deg.active,
                "restoredPreviousDegradedActive": current_lease.previous_degraded_active,
            }

    def _evaluate_degradation_locked(self, now_mono: float) -> DegradationEvaluation:
        after = self.profile.degrade_after_seconds
        duration = self.profile.degrade_duration_seconds

        if after is None or duration is None:
            static_active = (
                self._runtime_degraded_override
                if self._runtime_degraded_override is not None
                else self.profile.degraded
            )
            return DegradationEvaluation(active=static_active, schedule_state="disabled")

        if self._first_workload_at_monotonic is None:
            static_active = (
                self._runtime_degraded_override
                if self._runtime_degraded_override is not None
                else self.profile.degraded
            )
            return DegradationEvaluation(active=static_active, schedule_state="armed")

        elapsed = max(0.0, now_mono - self._first_workload_at_monotonic)
        period = after + duration

        if not self.profile.degrade_repeat:
            if elapsed < after:
                sched_active = False
                state = "waiting"
            elif elapsed < period:
                sched_active = True
                state = "degraded"
            else:
                sched_active = False
                state = "recovered"
            cycle = 0
        else:
            cycle = int(elapsed // period)
            pos = elapsed % period
            if pos < after:
                sched_active = False
                state = "waiting"
            else:
                sched_active = True
                state = "degraded"

        if self._runtime_degraded_override is not None:
            active = self._runtime_degraded_override
        else:
            active = self.profile.degraded or sched_active

        return DegradationEvaluation(active=active, schedule_state=state, cycle_index=cycle)

    def _compute_cpu_locked(self, in_flight: int, degraded_active: bool) -> float:
        """Simulated CPU model (0-100%).

        cpu = idle_cpu_percent
              + in_flight * cpu_per_inflight
              + max(0, in_flight - saturation_concurrency) * (cpu_per_inflight * 0.5)
        When degradation is active, CPU is at least degraded_cpu_floor.
        Clamped to [0.0, 100.0].
        """
        excess = max(0, in_flight - self.profile.saturation_concurrency)
        raw_cpu = (
            self.profile.idle_cpu_percent
            + (in_flight * self.profile.cpu_per_inflight)
            + (excess * (self.profile.cpu_per_inflight * 0.5))
        )
        if degraded_active:
            raw_cpu = max(raw_cpu, self.profile.degraded_cpu_floor)
        return round(min(100.0, max(0.0, raw_cpu)), 2)

    def _prune_window_locked(self, now_mono: float) -> None:
        cutoff = now_mono - WINDOW_SECONDS
        while self._observations and self._observations[0].completed_at_monotonic < cutoff:
            self._observations.popleft()

    def begin_workload_request(self) -> WorkloadPlan:
        """Start a workload request, arming the degradation schedule on first call."""
        with self._lock:
            now_mono = self._monotonic()
            if self._first_workload_at_monotonic is None:
                self._first_workload_at_monotonic = now_mono

            self._in_flight += 1
            current_in_flight = self._in_flight
            deg = self._evaluate_degradation_locked(now_mono)

            excess = max(0, current_in_flight - self.profile.saturation_concurrency)
            saturated = excess > 0

            jitter = (
                self._rng.uniform(
                    -self.profile.latency_jitter_ms, self.profile.latency_jitter_ms
                )
                if self.profile.latency_jitter_ms > 0
                else 0.0
            )
            extra_deg_latency = self.profile.degraded_extra_latency_ms if deg.active else 0.0
            sat_latency = excess * self.profile.saturation_latency_ms_per_req
            latency_ms = max(
                0.0,
                self.profile.base_latency_ms + jitter + sat_latency + extra_deg_latency,
            )

            base_err = (
                max(self.profile.base_error_rate, self.profile.degraded_error_rate)
                if deg.active
                else self.profile.base_error_rate
            )
            error_prob = min(
                1.0,
                max(0.0, base_err + (excess * self.profile.saturation_error_rate_step)),
            )
            will_fail = self._rng.random() < error_prob

            return WorkloadPlan(
                latency_ms=round(latency_ms, 3),
                error_probability=round(error_prob, 6),
                will_fail=will_fail,
                degraded_active=deg.active,
                saturated=saturated,
                in_flight_at_start=current_in_flight,
            )

    def complete_workload_request(
        self,
        *,
        duration_ms: float,
        is_error: bool,
    ) -> None:
        """Finalize a workload request and append its observation to the 10s window."""
        if duration_ms < 0:
            raise ValueError("duration_ms must be non-negative")
        with self._lock:
            now_mono = self._monotonic()
            self._in_flight = max(0, self._in_flight - 1)
            self._total_requests += 1
            if is_error:
                self._total_errors += 1
            self._observations.append(
                RequestObservation(
                    completed_at_monotonic=now_mono,
                    duration_ms=float(duration_ms),
                    is_error=bool(is_error),
                )
            )
            self._prune_window_locked(now_mono)

    def cancel_workload_request(self) -> None:
        """Release the in-flight slot of a cancelled request without recording it."""
        with self._lock:
            self._in_flight = max(0, self._in_flight - 1)

    async def execute_workload(
        self,
        *,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> WorkloadResult:
        """Execute one simulated workload request using an injectable async sleep."""
        if not self.profile.ready:
            return WorkloadResult(
                service_key=self.profile.key,
                status_code=503,
                duration_ms=0.0,
                is_error=True,
                degraded_active=False,
                saturated=False,
            )

        plan = self.begin_workload_request()
        started_mono = self._monotonic()
        try:
            if plan.latency_ms > 0:
                await sleep_fn(plan.latency_ms / 1000.0)
            elapsed_ms = max(0.0, (self._monotonic() - started_mono) * 1000.0)
            # If a mocked sleep_fn didn't advance the monotonic clock, record the planned duration.
            recorded_ms = elapsed_ms if elapsed_ms > 0 else plan.latency_ms
            self.complete_workload_request(duration_ms=recorded_ms, is_error=plan.will_fail)
            return WorkloadResult(
                service_key=self.profile.key,
                status_code=503 if plan.will_fail else 200,
                duration_ms=round(recorded_ms, 3),
                is_error=plan.will_fail,
                degraded_active=plan.degraded_active,
                saturated=plan.saturated,
            )
        except BaseException:
            # Cancelled or interrupted requests release their in-flight slot but are
            # NOT recorded as observations, so they never inflate errorRate.
            self.cancel_workload_request()
            raise

    def get_health_snapshot(self) -> Dict[str, object]:
        """Reachability/readiness payload only (`healthy` or `unavailable`)."""
        now_utc = self._utc()
        status = "healthy" if self.profile.ready else "unavailable"
        return {
            "status": status,
            "serviceKey": self.profile.key,
            "name": self.profile.name,
            "priority": self.profile.priority,
            "timestamp": _format_utc(now_utc),
        }

    def get_status_snapshot(self) -> Dict[str, object]:
        """Operational status and profile summary (distinct from /health)."""
        with self._lock:
            now_mono = self._monotonic()
            now_utc = self._utc()
            deg = self._evaluate_degradation_locked(now_mono)
            in_flight = self._in_flight
            saturated = in_flight > self.profile.saturation_concurrency
            if not self.profile.ready:
                operational_status = "unavailable"
            elif deg.active or saturated:
                operational_status = "degraded"
            else:
                operational_status = "normal"

            return {
                "serviceKey": self.profile.key,
                "name": self.profile.name,
                "priority": self.profile.priority,
                "configuredRpsLimit": self.profile.configured_rps_limit,
                "enabled": self.profile.enabled,
                "ready": self.profile.ready,
                "operationalStatus": operational_status,
                "degradationActive": deg.active,
                "configuredDegraded": self.profile.degraded,
                "scheduleState": deg.schedule_state,
                "saturated": saturated,
                "inFlight": in_flight,
                "totalRequests": self._total_requests,
                "totalErrors": self._total_errors,
                "uptimeSeconds": round(max(0.0, now_mono - self._started_at_monotonic), 3),
                "workloadRoutes": [
                    {"method": method, "path": path}
                    for method, path in self.profile.workload_routes
                ],
                "timestamp": _format_utc(now_utc),
            }

    def get_metrics_snapshot(self) -> Dict[str, object]:
        """Service-level trailing 10-second metrics snapshot.

        `latencyMs` and `errorRate` are `None` when `sampleCount == 0`.
        `rps` is `0.0` when `sampleCount == 0` (observed zero completions in window).
        `queueDepth` is always `None` (Gateway owns the priority queue).
        """
        with self._lock:
            now_mono = self._monotonic()
            now_utc = self._utc()
            self._prune_window_locked(now_mono)
            deg = self._evaluate_degradation_locked(now_mono)

            sample_count = len(self._observations)
            if sample_count == 0:
                latency_ms: Optional[float] = None
                error_rate: Optional[float] = None
                rps = 0.0
            else:
                durations = [obs.duration_ms for obs in self._observations]
                errors = sum(1 for obs in self._observations if obs.is_error)
                latency_ms = round(_percentile(durations, 95.0), 3)
                error_rate = round(errors / sample_count, 4)
                rps = round(sample_count / WINDOW_SECONDS, 4)

            cpu = self._compute_cpu_locked(self._in_flight, deg.active)
            window_end = now_utc
            window_start = now_utc - timedelta(seconds=WINDOW_SECONDS)

            return {
                "serviceKey": self.profile.key,
                "source": "service",
                "observedAt": _format_utc(now_utc),
                "windowStart": _format_utc(window_start),
                "windowEnd": _format_utc(window_end),
                "cpu": cpu,
                "latencyMs": latency_ms,
                "rps": rps,
                "errorRate": error_rate,
                "queueDepth": None,
                "sampleCount": sample_count,
                "isStale": False,
            }
