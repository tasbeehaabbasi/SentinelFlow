"""Unit tests for metric payload validator and gateway record builder (Member 1)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.monitoring.models import service_id_for_key
from app.monitoring.rolling_window import GatewayRollingWindow, GatewayWindowSnapshot
from app.monitoring.validator import (
    FUTURE_OBSERVED_TOLERANCE_SECONDS,
    STALE_AFTER_SECONDS,
    ValidationResult,
    build_gateway_record,
    validate_service_metrics,
)
from app.services.profiles import load_service_profile
from app.services.simulation import ServiceSimulator


def _utc(offset_seconds: float = 0.0) -> datetime:
    return datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc) + timedelta(
        seconds=offset_seconds
    )


def _iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _sample_service_payload(
    *,
    observed_at: datetime | None = None,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    **overrides,
) -> dict:
    obs = observed_at or _utc(0.0)
    win_end = window_end or obs
    win_start = window_start or (win_end - timedelta(seconds=10))
    payload = {
        "serviceKey": "identity",
        "source": "service",
        "observedAt": _iso_z(obs),
        "windowStart": _iso_z(win_start),
        "windowEnd": _iso_z(win_end),
        "cpu": 28.5,
        "latencyMs": 18.4,
        "rps": 42.1,
        "errorRate": 0.01,
        "queueDepth": None,
        "sampleCount": 421,
        "isStale": False,
    }
    payload.update(overrides)
    return payload


def test_real_sample_service_payload_accepted():
    svc_id = service_id_for_key("identity")
    exp_id = uuid4()
    obs = _utc(0.0)
    collected = _utc(1.0)
    payload = _sample_service_payload(observed_at=obs)

    result = validate_service_metrics(
        payload,
        service_id=svc_id,
        experiment_id=exp_id,
        collected_at=collected,
    )
    assert isinstance(result, ValidationResult)
    assert result.reasons == []
    assert result.record is not None
    rec = result.record
    assert rec.source == "service"
    assert rec.service_id == svc_id
    assert rec.experiment_id == exp_id
    assert rec.observed_at == obs
    assert rec.observed_at.tzinfo == timezone.utc
    assert rec.window_start == obs - timedelta(seconds=10)
    assert rec.window_end == obs
    assert rec.cpu == 28.5
    assert rec.latency_ms == 18.4
    assert rec.rps == 42.1
    assert rec.error_rate == 0.01
    assert rec.queue_depth is None
    assert rec.sample_count == 421
    assert rec.is_stale is False
    assert rec.metadata == {}


def test_null_values_preserved_and_queue_depth_stays_none_for_service():
    svc_id = service_id_for_key("query")
    obs = _utc(0.0)
    # Idle service window: rps == 0.0, latencyMs == None, errorRate == None
    payload = _sample_service_payload(
        observed_at=obs,
        cpu=5.0,
        latencyMs=None,
        rps=0.0,
        errorRate=None,
        queueDepth=12,  # Even if provided, service record queue_depth must stay None
        sampleCount=0,
    )

    result = validate_service_metrics(
        payload,
        service_id=svc_id,
        experiment_id=None,
        collected_at=obs,
    )
    assert result.reasons == []
    assert result.record is not None
    assert result.record.latency_ms is None
    assert result.record.error_rate is None
    assert result.record.rps == 0.0
    assert result.record.sample_count == 0
    assert result.record.queue_depth is None


def test_stale_boundary_at_exactly_3s_vs_just_over():
    svc_id = service_id_for_key("core_api")
    obs = _utc(0.0)
    payload = _sample_service_payload(observed_at=obs)

    # Exactly 3.0 seconds -> NOT stale
    at_boundary = validate_service_metrics(
        payload,
        service_id=svc_id,
        experiment_id=None,
        collected_at=obs + timedelta(seconds=STALE_AFTER_SECONDS),
    )
    assert at_boundary.reasons == []
    assert at_boundary.record is not None
    assert at_boundary.record.is_stale is False

    # Just over 3.0 seconds -> stale, still returned
    just_over = validate_service_metrics(
        payload,
        service_id=svc_id,
        experiment_id=None,
        collected_at=obs + timedelta(seconds=STALE_AFTER_SECONDS, milliseconds=1),
    )
    assert just_over.reasons == []
    assert just_over.record is not None
    assert just_over.record.is_stale is True


def test_future_observed_at_tolerance_and_rejection():
    svc_id = service_id_for_key("worker")
    collected = _utc(0.0)

    within_tol = validate_service_metrics(
        _sample_service_payload(
            observed_at=collected + timedelta(seconds=FUTURE_OBSERVED_TOLERANCE_SECONDS)
        ),
        service_id=svc_id,
        experiment_id=None,
        collected_at=collected,
    )
    assert within_tol.reasons == []
    assert within_tol.record is not None
    assert within_tol.record.is_stale is False

    beyond_tol = validate_service_metrics(
        _sample_service_payload(
            observed_at=collected
            + timedelta(seconds=FUTURE_OBSERVED_TOLERANCE_SECONDS + 0.5)
        ),
        service_id=svc_id,
        experiment_id=None,
        collected_at=collected,
    )
    assert beyond_tol.record is None
    assert any("future" in r for r in beyond_tol.reasons)


@pytest.mark.parametrize(
    "overrides, expected_substring",
    [
        ({"cpu": -0.1}, "cpu"),
        ({"cpu": 100.1}, "cpu"),
        ({"cpu": True}, "cpu"),
        ({"cpu": "40"}, "cpu"),
        ({"cpu": float("nan")}, "cpu"),
        ({"cpu": float("inf")}, "cpu"),
        ({"latencyMs": -1.0}, "latencyMs"),
        ({"latencyMs": False}, "latencyMs"),
        ({"latencyMs": float("inf")}, "latencyMs"),
        ({"rps": -0.01}, "rps"),
        ({"rps": True}, "rps"),
        ({"rps": float("nan")}, "rps"),
        ({"errorRate": -0.01}, "errorRate"),
        ({"errorRate": 1.01}, "errorRate"),
        ({"errorRate": True}, "errorRate"),
        ({"errorRate": float("nan")}, "errorRate"),
        ({"sampleCount": -1}, "sampleCount"),
        ({"sampleCount": 1.5}, "sampleCount"),
        ({"sampleCount": True}, "sampleCount"),
        ({"sampleCount": "10"}, "sampleCount"),
        ({"queueDepth": -1}, "queueDepth"),
        ({"queueDepth": 1.5}, "queueDepth"),
        ({"queueDepth": False}, "queueDepth"),
        ({"observedAt": None}, "observedAt"),
        ({"observedAt": "not-a-timestamp"}, "observedAt"),
        ({"observedAt": "2026-12-15T12:00:00"}, "observedAt"),
        ({"windowStart": "bad-date"}, "windowStart"),
        ({"windowEnd": "2026-12-15T12:00:00"}, "windowEnd"),
        (
            {
                "windowStart": "2026-12-15T12:00:05Z",
                "windowEnd": "2026-12-15T12:00:00Z",
            },
            "windowStart",
        ),
        ({"source": "gateway"}, "source"),
    ],
)
def test_service_validator_rejection_paths(overrides, expected_substring):
    svc_id = service_id_for_key("identity")
    payload = _sample_service_payload(**overrides)
    result = validate_service_metrics(
        payload,
        service_id=svc_id,
        experiment_id=None,
        collected_at=_utc(0.0),
    )
    assert result.record is None
    assert len(result.reasons) >= 1
    assert any(expected_substring in reason for reason in result.reasons)


def test_validator_rejects_bad_arguments_and_collects_multiple_reasons_without_raising():
    # Non-mapping payload
    non_map = validate_service_metrics(
        "not-a-dict",
        service_id=service_id_for_key("identity"),
        experiment_id=None,
        collected_at=_utc(0.0),
    )
    assert non_map.record is None
    assert non_map.reasons

    # Bad service_id, naive collected_at, multiple invalid fields at once
    multi = validate_service_metrics(
        _sample_service_payload(cpu=150.0, latencyMs=-2.0, errorRate=2.0),
        service_id=None,
        experiment_id="not-a-uuid",
        collected_at=datetime(2026, 12, 15, 12, 0, 0),
    )
    assert multi.record is None
    assert len(multi.reasons) >= 6


def test_build_gateway_record_valid_and_empty_snapshot():
    svc_id = service_id_for_key("heavy_compute")
    exp_id = uuid4()
    win_end = _utc(0.0)
    win_start = win_end - timedelta(seconds=10)

    snapshot = GatewayWindowSnapshot(
        window_start=win_start,
        window_end=win_end,
        sample_count=50,
        latency_ms=85.2,
        rps=5.0,
        error_rate=0.04,
    )
    res = build_gateway_record(
        snapshot,
        service_id=svc_id,
        experiment_id=exp_id,
        observed_at=win_end,
        queue_depth=7,
    )
    assert res.reasons == []
    assert res.record is not None
    rec = res.record
    assert rec.source == "gateway"
    assert rec.service_id == svc_id
    assert rec.experiment_id == exp_id
    assert rec.observed_at == win_end
    assert rec.window_start == win_start
    assert rec.window_end == win_end
    assert rec.cpu is None
    assert rec.latency_ms == 85.2
    assert rec.rps == 5.0
    assert rec.error_rate == 0.04
    assert rec.queue_depth == 7
    assert rec.sample_count == 50
    assert rec.is_stale is False
    assert rec.metadata == {}

    # Empty snapshot preserves None latency/error_rate and 0.0 rps
    empty_snap = GatewayWindowSnapshot(
        window_start=win_start,
        window_end=win_end,
        sample_count=0,
        latency_ms=None,
        rps=0.0,
        error_rate=None,
    )
    empty_res = build_gateway_record(
        empty_snap,
        service_id=svc_id,
        experiment_id=None,
        observed_at=win_end,
        queue_depth=0,
    )
    assert empty_res.reasons == []
    assert empty_res.record is not None
    assert empty_res.record.latency_ms is None
    assert empty_res.record.error_rate is None
    assert empty_res.record.rps == 0.0
    assert empty_res.record.queue_depth == 0
    assert empty_res.record.sample_count == 0


@pytest.mark.parametrize(
    "bad_queue_depth",
    [-1, True, False, 1.5, "3"],
)
def test_build_gateway_record_rejects_invalid_queue_depth_and_inputs(bad_queue_depth):
    svc_id = service_id_for_key("identity")
    win_end = _utc(0.0)
    snapshot = GatewayWindowSnapshot(
        window_start=win_end - timedelta(seconds=10),
        window_end=win_end,
        sample_count=1,
        latency_ms=10.0,
        rps=0.1,
        error_rate=0.0,
    )
    res = build_gateway_record(
        snapshot,
        service_id=svc_id,
        experiment_id=None,
        observed_at=win_end,
        queue_depth=bad_queue_depth,
    )
    assert res.record is None
    assert any("queue_depth" in r for r in res.reasons)

    # Missing service_id or naive observed_at or None snapshot also rejected cleanly
    assert build_gateway_record(
        None,
        service_id=svc_id,
        experiment_id=None,
        observed_at=win_end,
        queue_depth=0,
    ).record is None
    assert build_gateway_record(
        snapshot,
        service_id=None,
        experiment_id=None,
        observed_at=win_end,
        queue_depth=0,
    ).record is None
    assert build_gateway_record(
        snapshot,
        service_id=svc_id,
        experiment_id=None,
        observed_at=datetime(2026, 12, 15, 12, 0, 0),
        queue_depth=0,
    ).record is None


def test_real_service_simulator_metrics_and_gateway_window_roundtrip():
    now = _utc(10.0)
    mono = [100.0]
    sim = ServiceSimulator(
        load_service_profile("identity"),
        monotonic_clock=lambda: mono[0],
        utc_clock=lambda: now,
    )
    sim.complete_workload_request(duration_ms=14.5, is_error=False)
    payload = sim.get_metrics_snapshot()

    svc_id = service_id_for_key("identity")
    svc_res = validate_service_metrics(
        payload,
        service_id=svc_id,
        experiment_id=None,
        collected_at=now + timedelta(seconds=1),
    )
    assert svc_res.reasons == []
    assert svc_res.record is not None
    assert svc_res.record.source == "service"
    assert svc_res.record.sample_count == 1
    assert svc_res.record.latency_ms == 14.5
    assert svc_res.record.queue_depth is None

    win = GatewayRollingWindow(clock=lambda: now)
    snap = win.snapshot("identity", now=now)
    gw_res = build_gateway_record(
        snap,
        service_id=svc_id,
        experiment_id=None,
        observed_at=now,
        queue_depth=2,
    )
    assert gw_res.reasons == []
    assert gw_res.record is not None
    assert gw_res.record.source == "gateway"
    assert gw_res.record.cpu is None
    assert gw_res.record.queue_depth == 2

