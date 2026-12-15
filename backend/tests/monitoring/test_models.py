"""Unit tests for the shared monitoring interface contract (models.py)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_DNS, UUID, uuid4, uuid5

import pytest
from pydantic import ValidationError

from app.monitoring.models import (
    CANONICAL_SERVICE_KEYS,
    MetricPersistenceSink,
    MetricSampleRecord,
    PersistenceStatus,
    service_id_for_key,
)


def _utc(offset_seconds: float = 0.0) -> datetime:
    return datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc) + timedelta(
        seconds=offset_seconds
    )


def test_valid_service_and_gateway_records():
    exp_id = uuid4()
    svc_id = service_id_for_key("identity")
    win_start = _utc(-10)
    win_end = _utc(0)

    service_rec = MetricSampleRecord(
        experiment_id=exp_id,
        service_id=svc_id,
        source="service",
        observed_at=win_end,
        window_start=win_start,
        window_end=win_end,
        cpu=42.5,
        latency_ms=110.2,
        rps=25.0,
        error_rate=0.02,
        queue_depth=None,
        sample_count=250,
        is_stale=False,
        metadata={"note": "ok"},
    )
    assert service_rec.source == "service"
    assert service_rec.service_id == svc_id
    assert service_rec.queue_depth is None
    assert service_rec.cpu == 42.5

    gateway_rec = MetricSampleRecord(
        experiment_id=exp_id,
        service_id=svc_id,
        source="gateway",
        observed_at=win_end,
        window_start=win_start,
        window_end=win_end,
        cpu=None,
        latency_ms=115.0,
        rps=24.8,
        error_rate=0.03,
        queue_depth=4,
        sample_count=248,
    )
    assert gateway_rec.source == "gateway"
    assert gateway_rec.cpu is None
    assert gateway_rec.queue_depth == 4
    assert gateway_rec.is_stale is False
    assert gateway_rec.metadata == {}


def test_none_is_preserved_and_never_zero_filled():
    rec = MetricSampleRecord(
        service_id=service_id_for_key("query"),
        source="service",
        observed_at=_utc(),
        cpu=None,
        latency_ms=None,
        rps=None,
        error_rate=None,
        queue_depth=None,
        sample_count=None,
    )
    assert rec.experiment_id is None
    assert rec.window_start is None
    assert rec.window_end is None
    assert rec.cpu is None
    assert rec.latency_ms is None
    assert rec.rps is None
    assert rec.error_rate is None
    assert rec.queue_depth is None
    assert rec.sample_count is None

    # Real zero values must remain distinct from None.
    zero_rec = MetricSampleRecord(
        service_id=service_id_for_key("query"),
        source="service",
        observed_at=_utc(),
        cpu=0.0,
        latency_ms=0.0,
        rps=0.0,
        error_rate=0.0,
        queue_depth=0,
        sample_count=0,
    )
    assert zero_rec.cpu == 0.0
    assert zero_rec.latency_ms == 0.0
    assert zero_rec.rps == 0.0
    assert zero_rec.error_rate == 0.0
    assert zero_rec.queue_depth == 0
    assert zero_rec.sample_count == 0


@pytest.mark.parametrize(
    "bad_fields",
    [
        {"cpu": -0.1},
        {"cpu": 100.1},
        {"cpu": float("nan")},
        {"cpu": float("inf")},
        {"cpu": True},
        {"latency_ms": -1.0},
        {"latency_ms": float("nan")},
        {"latency_ms": False},
        {"rps": -0.01},
        {"rps": float("inf")},
        {"error_rate": -0.01},
        {"error_rate": 1.01},
        {"error_rate": float("nan")},
        {"queue_depth": -1},
        {"queue_depth": 1.5},
        {"queue_depth": True},
        {"sample_count": -1},
        {"sample_count": 2.5},
        {"sample_count": False},
        {"source": "other"},
    ],
)
def test_range_and_type_rejections(bad_fields):
    kwargs = {
        "service_id": service_id_for_key("core_api"),
        "source": "service",
        "observed_at": _utc(),
    }
    kwargs.update(bad_fields)
    with pytest.raises(ValidationError):
        MetricSampleRecord(**kwargs)


def test_naive_datetimes_rejected_and_aware_converted_to_utc():
    naive = datetime(2026, 12, 12, 12, 0, 0)
    svc_id = service_id_for_key("worker")

    with pytest.raises(ValidationError, match="timezone-aware"):
        MetricSampleRecord(service_id=svc_id, source="service", observed_at=naive)

    with pytest.raises(ValidationError, match="timezone-aware"):
        MetricSampleRecord(
            service_id=svc_id,
            source="service",
            observed_at=_utc(),
            window_start=naive,
            window_end=_utc(),
        )

    with pytest.raises(ValidationError, match="timezone-aware"):
        MetricSampleRecord(
            service_id=svc_id,
            source="service",
            observed_at=_utc(),
            window_start=_utc(-10),
            window_end=naive,
        )

    plus_two = timezone(timedelta(hours=2))
    aware_non_utc = datetime(2026, 12, 12, 14, 0, 0, tzinfo=plus_two)
    rec = MetricSampleRecord(
        service_id=svc_id,
        source="service",
        observed_at=aware_non_utc,
    )
    assert rec.observed_at == datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)


def test_window_ordering_validation():
    svc_id = service_id_for_key("heavy_compute")

    # Equal window bounds are allowed.
    equal = MetricSampleRecord(
        service_id=svc_id,
        source="service",
        observed_at=_utc(),
        window_start=_utc(),
        window_end=_utc(),
    )
    assert equal.window_start == equal.window_end

    # window_start > window_end must be rejected.
    with pytest.raises(ValidationError, match="window_start must be <= window_end"):
        MetricSampleRecord(
            service_id=svc_id,
            source="service",
            observed_at=_utc(),
            window_start=_utc(5),
            window_end=_utc(0),
        )


def test_service_source_without_service_id_rejected_and_gateway_allowed():
    with pytest.raises(ValidationError, match="service_id is required"):
        MetricSampleRecord(
            source="service",
            observed_at=_utc(),
            service_id=None,
        )

    gw = MetricSampleRecord(
        source="gateway",
        observed_at=_utc(),
        service_id=None,
    )
    assert gw.service_id is None


def test_service_id_for_key_deterministic_and_distinct():
    assert CANONICAL_SERVICE_KEYS == (
        "identity",
        "core_api",
        "query",
        "worker",
        "heavy_compute",
    )

    ids = [service_id_for_key(key) for key in CANONICAL_SERVICE_KEYS]
    assert len(set(ids)) == 5
    for key, sid in zip(CANONICAL_SERVICE_KEYS, ids):
        assert isinstance(sid, UUID)
        assert sid == service_id_for_key(key)
        assert sid == uuid5(NAMESPACE_DNS, f"sentinelflow.service.{key}")

    with pytest.raises(ValueError):
        service_id_for_key("")
    with pytest.raises(ValueError):
        service_id_for_key("   ")


def test_persistence_status_construction_and_protocol():
    flush_time = _utc()
    status = PersistenceStatus(
        db_connected=True,
        buffer_size=10,
        buffer_capacity=1000,
        dropped_count=0,
        rejected_count=1,
        evidence_incomplete=False,
        last_error=None,
        last_flush_at=flush_time,
    )
    assert status.db_connected is True
    assert status.buffer_size == 10
    assert status.buffer_capacity == 1000
    assert status.dropped_count == 0
    assert status.rejected_count == 1
    assert status.evidence_incomplete is False
    assert status.last_error is None
    assert status.last_flush_at == flush_time

    with pytest.raises(ValidationError, match="timezone-aware"):
        PersistenceStatus(
            db_connected=False,
            buffer_size=0,
            buffer_capacity=100,
            dropped_count=0,
            rejected_count=0,
            evidence_incomplete=False,
            last_flush_at=datetime(2026, 12, 12, 12, 0, 0),
        )

    class _DummySink:
        async def start(self) -> None:
            return None

        async def stop(self) -> None:
            return None

        def submit(self, samples) -> None:
            return None

        def status(self) -> PersistenceStatus:
            return status

    assert isinstance(_DummySink(), MetricPersistenceSink)
