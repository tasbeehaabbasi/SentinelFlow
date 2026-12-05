from datetime import datetime, timezone

import pytest

from app.gateway.recorder import InMemoryLifecycleRecorder, LifecycleRecord


def test_recorder_records_queued_and_final_outcomes_separately():
    fixed_time = datetime(2026, 12, 5, 12, 0, 0, tzinfo=timezone.utc)
    recorder = InMemoryLifecycleRecorder(clock=lambda: fixed_time)
    consumed_records = []
    consumed_queued = []
    recorder.add_consumer(consumed_records.append)
    recorder.add_queued_consumer(consumed_queued.append)

    recorder.record_queued("req-1", "identity", experiment_id="exp-1")
    assert len(recorder.list_queued_events()) == 1
    assert recorder.list_queued_events()[0].outcome == "queued"
    assert len(recorder.list_records()) == 0
    assert len(consumed_queued) == 1

    rec = LifecycleRecord(
        request_id="req-1",
        service_key="identity",
        experiment_id="exp-1",
        admission_outcome="queued",
        final_outcome="forwarded",
        status_code=503,
        started_at=fixed_time,
        queued_at=fixed_time,
        completed_at=fixed_time,
        duration_ms=12.5,
        queue_wait_ms=8.0,
    )
    recorder.record_outcome(rec)

    assert recorder.list_records() == [rec]
    assert consumed_records == [rec]
    assert rec.final_outcome == "forwarded"
    assert rec.status_code == 503
    assert not hasattr(rec, "body")
    assert not hasattr(rec, "query_string")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"admission_outcome": "unknown"},
        {"final_outcome": "queued"},
        {"duration_ms": -0.1},
        {"queue_wait_ms": -1.0},
    ],
)
def test_lifecycle_record_validation(kwargs):
    t = datetime(2026, 12, 5, 12, 0, 0, tzinfo=timezone.utc)
    base = dict(
        request_id="req-1",
        service_key="identity",
        experiment_id=None,
        admission_outcome="immediate",
        final_outcome="forwarded",
        status_code=200,
        started_at=t,
        completed_at=t,
        duration_ms=1.0,
    )
    base.update(kwargs)
    with pytest.raises(ValueError):
        LifecycleRecord(**base)
