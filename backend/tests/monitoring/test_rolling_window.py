"""Unit tests for GatewayRollingWindow (Member 1)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.gateway.recorder import InMemoryLifecycleRecorder, LifecycleRecord
from app.monitoring.rolling_window import (
    WINDOW_SECONDS,
    GatewayRollingWindow,
    GatewayWindowSnapshot,
)


def _utc(offset_seconds: float = 0.0) -> datetime:
    return datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc) + timedelta(
        seconds=offset_seconds
    )


def _make_record(
    *,
    service_key: str = "identity",
    final_outcome: str = "forwarded",
    status_code: int = 200,
    duration_ms: float = 10.0,
    completed_at: datetime | None = None,
    admission_outcome: str = "immediate",
    experiment_id=None,
) -> LifecycleRecord:
    end = completed_at or _utc(0.0)
    start = end - timedelta(milliseconds=duration_ms)
    return LifecycleRecord(
        request_id="11111111-1111-4111-8111-111111111111",
        service_key=service_key,
        experiment_id=experiment_id,
        admission_outcome=admission_outcome,
        final_outcome=final_outcome,
        status_code=status_code,
        started_at=start,
        completed_at=end,
        duration_ms=duration_ms,
    )


def test_empty_window_and_unknown_service_return_null_latency_and_error_rate():
    now = _utc(0.0)
    window = GatewayRollingWindow(clock=lambda: now)

    snap = window.snapshot("unknown_service")
    assert isinstance(snap, GatewayWindowSnapshot)
    assert snap.window_end == now
    assert snap.window_start == now - timedelta(seconds=WINDOW_SECONDS)
    assert snap.sample_count == 0
    assert snap.latency_ms is None
    assert snap.error_rate is None
    assert snap.rps == 0.0


def test_experiment_snapshot_excludes_prior_and_other_experiment_traffic():
    current = [_utc(0)]
    window = GatewayRollingWindow(clock=lambda: current[0])
    first_experiment = uuid4()
    second_experiment = uuid4()
    window.begin_experiment(first_experiment, _utc(0))

    window.on_record(
        _make_record(
            completed_at=_utc(0),
            duration_ms=20,
            experiment_id=None,
        )
    )
    window.on_record(
        _make_record(
            completed_at=_utc(0),
            duration_ms=30,
            experiment_id=second_experiment,
        )
    )
    window.on_record(
        _make_record(
            completed_at=_utc(0),
            duration_ms=40,
            experiment_id=first_experiment,
        )
    )

    snapshot = window.snapshot(
        "identity", now=_utc(0), experiment_id=first_experiment
    )
    assert snapshot.sample_count == 1
    assert snapshot.latency_ms == 40
    assert not snapshot.experiment_window_complete

    current[0] = _utc(10.001)
    window.on_record(
        _make_record(
            completed_at=_utc(10.001),
            duration_ms=50,
            experiment_id=first_experiment,
        )
    )
    complete_snapshot = window.snapshot(
        "identity", now=_utc(10.001), experiment_id=first_experiment
    )
    assert complete_snapshot.experiment_window_complete
    assert complete_snapshot.sample_count == 1
    assert complete_snapshot.latency_ms == 50


def test_p95_nearest_rank_on_known_data():
    now = _utc(0.0)
    window = GatewayRollingWindow(clock=lambda: now)

    # Single sample: ceil(0.95 * 1) - 1 = 0
    window.on_record(_make_record(service_key="identity", duration_ms=42.5, completed_at=now))
    assert window.snapshot("identity", now=now).latency_ms == 42.5

    # 20 samples: 1..20 unsorted -> ceil(0.95 * 20) - 1 = 18 -> value 19.0
    window_20 = GatewayRollingWindow(clock=lambda: now)
    for d in reversed(range(1, 21)):
        window_20.on_record(
            _make_record(service_key="core_api", duration_ms=float(d), completed_at=now)
        )
    snap_20 = window_20.snapshot("core_api", now=now)
    assert snap_20.sample_count == 20
    assert snap_20.latency_ms == 19.0
    assert snap_20.rps == pytest.approx(2.0)
    assert snap_20.error_rate == 0.0

    # 21 samples: 1..21 -> ceil(0.95 * 21) - 1 = 19 -> value 20.0
    window_20.on_record(
        _make_record(service_key="core_api", duration_ms=21.0, completed_at=now)
    )
    snap_21 = window_20.snapshot("core_api", now=now)
    assert snap_21.sample_count == 21
    assert snap_21.latency_ms == 20.0

    # 60 samples: 1..60 -> ceil(0.95 * 60) - 1 = 56 -> value 57.0 (no float drift)
    window_60 = GatewayRollingWindow(clock=lambda: now)
    for d in range(1, 61):
        window_60.on_record(
            _make_record(service_key="query", duration_ms=float(d), completed_at=now)
        )
    assert window_60.snapshot("query", now=now).latency_ms == 57.0


def test_expiry_at_10s_boundary_on_snapshot_and_on_add():
    current = [_utc(10.0)]
    window = GatewayRollingWindow(clock=lambda: current[0])

    # Exactly 10.0s old at current[0] == _utc(10.0) -> on boundary (included)
    window.on_record(
        _make_record(service_key="identity", duration_ms=10.0, completed_at=_utc(0.0))
    )
    # 5.0s old -> included
    window.on_record(
        _make_record(service_key="identity", duration_ms=20.0, completed_at=_utc(5.0))
    )

    snap_at_10 = window.snapshot("identity")
    assert snap_at_10.sample_count == 2
    assert snap_at_10.latency_ms == 20.0

    # Advance just 1ms past 10s boundary -> _utc(0.0) expires, _utc(5.0) remains
    current[0] = _utc(10.001)
    snap_just_over = window.snapshot("identity")
    assert snap_just_over.sample_count == 1
    assert snap_just_over.latency_ms == 20.0
    assert snap_just_over.rps == pytest.approx(0.1)

    # Advance to _utc(20.0): add new record -> _utc(5.0) pruned on add
    current[0] = _utc(20.0)
    window.on_record(
        _make_record(service_key="identity", duration_ms=99.0, completed_at=_utc(20.0))
    )
    snap_after_add = window.snapshot("identity")
    assert snap_after_add.sample_count == 1
    assert snap_after_add.latency_ms == 99.0


def test_throttled_and_rejected_are_excluded_from_all_metrics():
    now = _utc(0.0)
    window = GatewayRollingWindow(clock=lambda: now)

    window.on_record(
        _make_record(
            service_key="worker",
            final_outcome="throttled",
            status_code=429,
            duration_ms=2000.0,
            completed_at=now,
            admission_outcome="queued",
        )
    )
    window.on_record(
        _make_record(
            service_key="worker",
            final_outcome="rejected",
            status_code=503,
            duration_ms=5.0,
            completed_at=now,
            admission_outcome="rejected",
        )
    )

    snap = window.snapshot("worker", now=now)
    assert snap.sample_count == 0
    assert snap.latency_ms is None
    assert snap.error_rate is None
    assert snap.rps == 0.0
    assert window.skipped_invalid == 0

    # Add one valid forwarded request; throttled/rejected must not affect latency/error/rps
    window.on_record(
        _make_record(
            service_key="worker",
            final_outcome="forwarded",
            status_code=200,
            duration_ms=12.0,
            completed_at=now,
        )
    )
    snap_after = window.snapshot("worker", now=now)
    assert snap_after.sample_count == 1
    assert snap_after.latency_ms == 12.0
    assert snap_after.error_rate == 0.0
    assert snap_after.rps == pytest.approx(0.1)


def test_error_rate_semantics_4xx_vs_5xx_vs_failed():
    now = _utc(0.0)
    window = GatewayRollingWindow(clock=lambda: now)

    # Downstream 4xx: forwarded, NOT an error
    window.on_record(
        _make_record(
            service_key="core_api",
            final_outcome="forwarded",
            status_code=404,
            duration_ms=10.0,
            completed_at=now,
        )
    )
    window.on_record(
        _make_record(
            service_key="core_api",
            final_outcome="forwarded",
            status_code=422,
            duration_ms=15.0,
            completed_at=now,
        )
    )

    snap_4xx = window.snapshot("core_api", now=now)
    assert snap_4xx.sample_count == 2
    assert snap_4xx.error_rate == 0.0

    # Downstream 5xx forwarded: counts as error
    window.on_record(
        _make_record(
            service_key="core_api",
            final_outcome="forwarded",
            status_code=503,
            duration_ms=25.0,
            completed_at=now,
        )
    )
    # Gateway transport failure: counts as error AND included in latency/sample_count
    window.on_record(
        _make_record(
            service_key="core_api",
            final_outcome="failed",
            status_code=504,
            duration_ms=3000.0,
            completed_at=now,
        )
    )

    snap_all = window.snapshot("core_api", now=now)
    assert snap_all.sample_count == 4
    assert snap_all.error_rate == pytest.approx(2 / 4)
    assert snap_all.latency_ms == 3000.0
    assert snap_all.rps == pytest.approx(0.4)


def test_per_service_isolation_and_recorder_consumer_hook():
    now = _utc(0.0)
    window = GatewayRollingWindow(clock=lambda: now)
    recorder = InMemoryLifecycleRecorder(clock=lambda: now)
    recorder.add_consumer(window.on_record)

    recorder.record_outcome(
        _make_record(
            service_key="identity",
            final_outcome="forwarded",
            status_code=200,
            duration_ms=11.0,
            completed_at=now,
        )
    )
    recorder.record_outcome(
        _make_record(
            service_key="heavy_compute",
            final_outcome="failed",
            status_code=502,
            duration_ms=250.0,
            completed_at=now,
        )
    )

    id_snap = window.snapshot("identity", now=now)
    hc_snap = window.snapshot("heavy_compute", now=now)
    q_snap = window.snapshot("query", now=now)

    assert id_snap.sample_count == 1
    assert id_snap.latency_ms == 11.0
    assert id_snap.error_rate == 0.0

    assert hc_snap.sample_count == 1
    assert hc_snap.latency_ms == 250.0
    assert hc_snap.error_rate == 1.0

    assert q_snap.sample_count == 0
    assert q_snap.latency_ms is None
    assert q_snap.error_rate is None
    assert q_snap.rps == 0.0


def test_invalid_records_are_skipped_without_crashing():
    now = _utc(0.0)
    window = GatewayRollingWindow(clock=lambda: now)

    bad_records = [
        SimpleNamespace(
            service_key="identity",
            final_outcome="forwarded",
            status_code=200,
            duration_ms=None,
            completed_at=now,
        ),
        SimpleNamespace(
            service_key="identity",
            final_outcome="forwarded",
            status_code=200,
            duration_ms=10.0,
            completed_at=None,
        ),
        SimpleNamespace(
            service_key="identity",
            final_outcome="forwarded",
            status_code=200,
            duration_ms=10.0,
            completed_at=datetime(2026, 12, 15, 12, 0, 0),  # naive
        ),
        SimpleNamespace(
            service_key="identity",
            final_outcome="forwarded",
            status_code=200,
            duration_ms=float("nan"),
            completed_at=now,
        ),
        SimpleNamespace(
            service_key="identity",
            final_outcome="forwarded",
            status_code=200,
            duration_ms=-1.0,
            completed_at=now,
        ),
        SimpleNamespace(
            service_key="identity",
            final_outcome="forwarded",
            status_code=200,
            duration_ms=True,
            completed_at=now,
        ),
        SimpleNamespace(
            service_key=None,
            final_outcome="forwarded",
            status_code=200,
            duration_ms=10.0,
            completed_at=now,
        ),
        SimpleNamespace(
            service_key="identity",
            final_outcome="unknown_state",
            status_code=200,
            duration_ms=10.0,
            completed_at=now,
        ),
        SimpleNamespace(
            service_key="identity",
            final_outcome="forwarded",
            status_code=None,
            duration_ms=10.0,
            completed_at=now,
        ),
    ]

    for bad in bad_records:
        window.on_record(bad)  # type: ignore[arg-type]

    assert window.skipped_invalid == len(bad_records)
    snap = window.snapshot("identity", now=now)
    assert snap.sample_count == 0
    assert snap.latency_ms is None
    assert snap.error_rate is None
    assert snap.rps == 0.0


def test_hard_max_length_bounds_retained_records():
    now = _utc(0.0)
    window = GatewayRollingWindow(max_records_per_service=5, clock=lambda: now)

    for i in range(1, 11):
        window.on_record(
            _make_record(
                service_key="identity",
                duration_ms=float(i * 10),
                completed_at=now + timedelta(milliseconds=i),
            )
        )

    snap = window.snapshot("identity", now=now + timedelta(milliseconds=10))
    assert snap.sample_count == 5
    # Retained the 5 newest: 60, 70, 80, 90, 100 -> p95 index = ceil(0.95*5)-1 = 4 -> 100.0
    assert snap.latency_ms == 100.0


def test_non_utc_timezone_converted_and_out_of_order_records_supported():
    plus_two = timezone(timedelta(hours=2))
    now_utc = _utc(10.0)
    now_plus_two = now_utc.astimezone(plus_two)
    window = GatewayRollingWindow(clock=lambda: now_utc)

    # Insert newer record first, then older record (both within window)
    window.on_record(
        _make_record(
            service_key="identity",
            duration_ms=50.0,
            completed_at=now_plus_two,
        )
    )
    window.on_record(
        _make_record(
            service_key="identity",
            duration_ms=10.0,
            completed_at=_utc(2.0).astimezone(plus_two),
        )
    )

    snap = window.snapshot("identity", now=now_plus_two)
    assert snap.window_end == now_utc
    assert snap.window_end.tzinfo == timezone.utc
    assert snap.window_start == _utc(0.0)
    assert snap.sample_count == 2
    assert snap.latency_ms == 50.0

