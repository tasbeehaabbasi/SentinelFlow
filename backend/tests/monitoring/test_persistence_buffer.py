"""Unit tests for BufferedMetricPersistenceSink (Member 2)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any, List, Optional, Sequence
from uuid import UUID, uuid4

import asyncpg
import pytest

from app.monitoring.models import MetricPersistenceSink, MetricSampleRecord, service_id_for_key
from app.monitoring.persistence import (
    DEFAULT_BATCH_SIZE,
    DEFAULT_BUFFER_CAPACITY,
    DEFAULT_FLUSH_INTERVAL_SECONDS,
    DEFAULT_INITIAL_BACKOFF_SECONDS,
    DEFAULT_MAX_BACKOFF_SECONDS,
    DEFAULT_STOP_TIMEOUT_SECONDS,
    BufferedMetricPersistenceSink,
    UnavailablePersistenceSink,
)


class FakeMonotonicClock:
    def __init__(self, initial: float = 0.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += seconds
        return self.now


class FakeWallClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> datetime:
        self.now = self.now + timedelta(seconds=seconds)
        return self.now


def _sample(
    seq: int = 0,
    *,
    experiment_id: Optional[UUID] = UUID("11111111-1111-4111-8111-111111111111"),
    service_key: str = "identity",
) -> MetricSampleRecord:
    t = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc) + timedelta(seconds=seq)
    return MetricSampleRecord(
        experiment_id=experiment_id,
        service_id=service_id_for_key(service_key),
        source="service",
        observed_at=t,
        window_start=t - timedelta(seconds=10),
        window_end=t,
        cpu=25.0,
        latency_ms=None,
        rps=10.0,
        error_rate=0.0,
        queue_depth=None,
        sample_count=100,
        is_stale=False,
        metadata={"seq": seq},
    )


class FakeWriter:
    def __init__(self) -> None:
        self.batches: List[List[MetricSampleRecord]] = []
        self.written: List[MetricSampleRecord] = []
        self.error_to_raise: Optional[Exception] = None
        self.row_errors: dict[int, Exception] = {}
        self.on_write: Optional[asyncio.Event] = None
        self.block_gate: Optional[asyncio.Event] = None

    async def insert_batch(self, records: Sequence[MetricSampleRecord]) -> int:
        if self.block_gate is not None:
            await self.block_gate.wait()
        if self.error_to_raise is not None:
            err = self.error_to_raise
            raise err
        if len(records) == 1:
            seq = records[0].metadata.get("seq")
            if seq in self.row_errors:
                raise self.row_errors[seq]
        else:
            for rec in records:
                seq = rec.metadata.get("seq")
                if seq in self.row_errors:
                    raise self.row_errors[seq]

        copied = list(records)
        self.batches.append(copied)
        self.written.extend(copied)
        if self.on_write is not None:
            self.on_write.set()
        return len(copied)


def test_defaults_and_protocol_conformance():
    assert DEFAULT_BATCH_SIZE == 50
    assert DEFAULT_FLUSH_INTERVAL_SECONDS == 1.0
    assert DEFAULT_BUFFER_CAPACITY == 2000
    assert DEFAULT_INITIAL_BACKOFF_SECONDS == 0.5
    assert DEFAULT_MAX_BACKOFF_SECONDS == 30.0
    assert DEFAULT_STOP_TIMEOUT_SECONDS == 5.0

    sink = BufferedMetricPersistenceSink(FakeWriter())
    assert isinstance(sink, MetricPersistenceSink)
    st = sink.status()
    assert st.db_connected is False
    assert st.buffer_size == 0
    assert st.buffer_capacity == 2000
    assert st.dropped_count == 0
    assert st.rejected_count == 0
    assert st.evidence_incomplete is False
    assert st.last_error is None
    assert st.last_flush_at is None


@pytest.mark.asyncio
async def test_size_trigger_flushes_batch_and_updates_status():
    writer = FakeWriter()
    writer.on_write = asyncio.Event()
    mono = FakeMonotonicClock()
    wall = FakeWallClock()
    sink = BufferedMetricPersistenceSink(
        writer,
        batch_size=3,
        flush_interval_seconds=60.0,
        clock=mono,
        wall_clock=wall,
    )

    await sink.start()
    await sink.start()  # idempotent start
    try:
        sink.submit([_sample(1), _sample(2), _sample(3)])
        await asyncio.wait_for(writer.on_write.wait(), timeout=2.0)

        assert [r.metadata["seq"] for r in writer.written] == [1, 2, 3]
        st = sink.status()
        assert st.db_connected is True
        assert st.buffer_size == 0
        assert st.last_flush_at == wall.now
        assert st.last_error is None
    finally:
        await sink.stop()
        await sink.stop()  # idempotent stop


@pytest.mark.asyncio
async def test_interval_trigger_flushes_with_fake_clock():
    writer = FakeWriter()
    writer.on_write = asyncio.Event()
    mono = FakeMonotonicClock(10.0)
    wall = FakeWallClock()
    sink = BufferedMetricPersistenceSink(
        writer,
        batch_size=50,
        flush_interval_seconds=1.0,
        clock=mono,
        wall_clock=wall,
    )

    await sink.start()
    try:
        sink.submit([_sample(1), _sample(2)])
        await asyncio.sleep(0)
        assert writer.written == []

        mono.advance(0.5)
        sink.notify()
        await asyncio.sleep(0)
        assert writer.written == []

        mono.advance(0.5)
        sink.notify()
        await asyncio.wait_for(writer.on_write.wait(), timeout=2.0)
        assert [r.metadata["seq"] for r in writer.written] == [1, 2]
    finally:
        await sink.stop()


@pytest.mark.asyncio
async def test_outage_buffers_with_exponential_backoff_and_recovers_in_order():
    writer = FakeWriter()
    writer.error_to_raise = OSError("connect failed postgresql://user:supersecret@db:5432/postgres")
    mono = FakeMonotonicClock(0.0)
    wall = FakeWallClock()
    sink = BufferedMetricPersistenceSink(
        writer,
        batch_size=2,
        flush_interval_seconds=1.0,
        initial_backoff_seconds=0.5,
        max_backoff_seconds=30.0,
        clock=mono,
        wall_clock=wall,
    )

    await sink.start()
    try:
        sink.submit([_sample(1), _sample(2)])
        for _ in range(5):
            await asyncio.sleep(0)

        # First failure -> backoff 0.5s; items kept in buffer.
        st = sink.status()
        assert st.db_connected is False
        assert st.buffer_size == 2
        assert st.last_error is not None
        assert "supersecret" not in st.last_error
        assert "OSError" in st.last_error

        # Add more samples during outage; check backoff sequence 0.5 -> 1.0 -> ... -> 30.0.
        sink.submit([_sample(3), _sample(4)])
        expected_backoffs = [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0]
        prev_advance = 0.5
        for next_backoff in expected_backoffs:
            mono.advance(prev_advance)
            sink.notify()
            for _ in range(5):
                await asyncio.sleep(0)
            assert sink._current_backoff == next_backoff
            assert sink.status().buffer_size == 4
            prev_advance = next_backoff

        # Recover DB and advance past final 30s backoff.
        writer.error_to_raise = None
        writer.on_write = asyncio.Event()
        mono.advance(30.0)
        sink.notify()
        await asyncio.wait_for(writer.on_write.wait(), timeout=2.0)
        # Drain second batch (samples 3, 4).
        for _ in range(10):
            if sink.status().buffer_size == 0:
                break
            await asyncio.sleep(0)

        assert [r.metadata["seq"] for r in writer.written] == [1, 2, 3, 4]
        assert sink._current_backoff == 0.0
        st_ok = sink.status()
        assert st_ok.db_connected is True
        assert st_ok.buffer_size == 0
        assert st_ok.last_error is None
        assert st_ok.dropped_count == 0
        assert st_ok.rejected_count == 0
        assert st_ok.evidence_incomplete is False
    finally:
        await sink.stop()


@pytest.mark.asyncio
async def test_poison_row_isolation_persists_good_rows_and_never_retries_bad_rows():
    writer = FakeWriter()
    writer.row_errors = {
        2: asyncpg.ForeignKeyViolationError("insert violates fk"),
        4: asyncpg.CheckViolationError("check violation"),
    }
    mono = FakeMonotonicClock()
    sink = BufferedMetricPersistenceSink(writer, batch_size=4, clock=mono)

    sink.submit([_sample(1), _sample(2), _sample(3), _sample(4)])
    ok = await sink.flush_once()
    assert ok is True
    assert [r.metadata["seq"] for r in writer.written] == [1, 3]

    st = sink.status()
    assert st.buffer_size == 0
    assert st.rejected_count == 2
    assert st.evidence_incomplete is True
    assert st.db_connected is True
    assert st.last_error is not None

    # Subsequent batch is unblocked and succeeds normally.
    sink.submit([_sample(5)])
    assert await sink.flush_once() is True
    assert [r.metadata["seq"] for r in writer.written] == [1, 3, 5]


@pytest.mark.asyncio
async def test_poison_row_value_error_isolates_good_rows_without_retry():
    class CountingValueErrorWriter(FakeWriter):
        def __init__(self) -> None:
            super().__init__()
            self.attempts: list[list[int]] = []

        async def insert_batch(self, records: Sequence[MetricSampleRecord]) -> int:
            seqs = [r.metadata["seq"] for r in records]
            self.attempts.append(seqs)
            if 2 in seqs:
                raise ValueError("unserializable value")
            return await super().insert_batch(records)

    writer = CountingValueErrorWriter()
    sink = BufferedMetricPersistenceSink(writer, batch_size=3)
    sink.submit([_sample(1), _sample(2), _sample(3)])

    ok = await sink.flush_once()
    assert ok is True
    assert [r.metadata["seq"] for r in writer.written] == [1, 3]
    # Batch [1,2,3], then row [1], row [2] (rejected once), row [3] -> no infinite retry.
    assert writer.attempts == [[1, 2, 3], [1], [2], [3]]

    st = sink.status()
    assert st.rejected_count == 1
    assert st.evidence_incomplete is True
    assert st.buffer_size == 0
    assert st.db_connected is True
    assert st.last_error is not None and "ValueError" in st.last_error


@pytest.mark.asyncio
async def test_poison_batch_partial_connection_failure_keeps_unwritten_rows():
    class FlakyPoisonWriter(FakeWriter):
        def __init__(self) -> None:
            super().__init__()
            self.calls = 0

        async def insert_batch(self, records: Sequence[MetricSampleRecord]) -> int:
            self.calls += 1
            if self.calls == 1:
                raise asyncpg.DataError("bad batch")
            if self.calls == 2:
                return await super().insert_batch(records)
            raise asyncpg.ConnectionDoesNotExistError("lost link")

    writer = FlakyPoisonWriter()
    sink = BufferedMetricPersistenceSink(writer, batch_size=3)
    sink.submit([_sample(1), _sample(2), _sample(3)])
    ok = await sink.flush_once()
    assert ok is False
    assert [r.metadata["seq"] for r in writer.written] == [1]
    # Samples 2 and 3 remain buffered for retry after recovery.
    assert [r.metadata["seq"] for r in sink._buffer] == [2, 3]
    assert sink.status().db_connected is False


def test_submit_skips_none_experiment_rejects_invalid_and_drops_newest_on_full():
    writer = FakeWriter()
    sink = BufferedMetricPersistenceSink(writer, buffer_capacity=2)

    # experiment_id=None skipped silently with no counter/incomplete side effects.
    sink.submit([_sample(1, experiment_id=None)])
    st0 = sink.status()
    assert st0.buffer_size == 0
    assert st0.rejected_count == 0
    assert st0.dropped_count == 0
    assert st0.evidence_incomplete is False

    # Invalid record (e.g. out-of-range via model_construct) rejected without raising.
    bad = MetricSampleRecord.model_construct(
        experiment_id=UUID("11111111-1111-4111-8111-111111111111"),
        service_id=service_id_for_key("identity"),
        source="service",
        observed_at=datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc),
        cpu=150.0,
    )
    sink.submit([bad, "not-a-record"])  # type: ignore[list-item]
    st1 = sink.status()
    assert st1.rejected_count == 2
    assert st1.evidence_incomplete is True
    assert st1.buffer_size == 0

    # Fill buffer to capacity=2, then overflow with seq=30, 40 -> newest dropped.
    sink.submit([_sample(10), _sample(20), _sample(30), _sample(40)])
    st2 = sink.status()
    assert st2.buffer_size == 2
    assert st2.dropped_count == 2
    assert st2.evidence_incomplete is True
    assert [r.metadata["seq"] for r in sink._buffer] == [10, 20]


@pytest.mark.asyncio
async def test_submit_is_non_blocking_even_when_writer_is_gated_and_stop_flushes():
    writer = FakeWriter()
    writer.block_gate = asyncio.Event()
    mono = FakeMonotonicClock()
    sink = BufferedMetricPersistenceSink(
        writer,
        batch_size=2,
        flush_interval_seconds=1.0,
        stop_timeout_seconds=2.0,
        clock=mono,
    )

    await sink.start()
    try:
        # First batch starts flushing and blocks on gate.
        sink.submit([_sample(1), _sample(2)])
        await asyncio.sleep(0)

        # submit() returns immediately while writer is blocked.
        sink.submit([_sample(3)])
        assert sink.status().buffer_size == 3

        # Release gate; stop() must drain all 3 remaining samples cleanly.
        writer.block_gate.set()
        await sink.stop()
        assert [r.metadata["seq"] for r in writer.written] == [1, 2, 3]
        assert sink.status().buffer_size == 0
    finally:
        writer.block_gate.set()
        await sink.stop()


@pytest.mark.asyncio
async def test_stop_respects_bounded_timeout_if_writer_hangs():
    writer = FakeWriter()
    writer.block_gate = asyncio.Event()
    sink = BufferedMetricPersistenceSink(
        writer,
        batch_size=1,
        stop_timeout_seconds=0.05,
    )

    await sink.start()
    sink.submit([_sample(1)])
    await asyncio.sleep(0)

    # stop() must return cleanly within bounded timeout rather than hanging forever.
    await sink.stop()
    assert sink.status().buffer_size == 1


@pytest.mark.asyncio
async def test_mark_evidence_incomplete_persists_across_successful_flushes_without_inflating_counts():
    writer = FakeWriter()
    sink = BufferedMetricPersistenceSink(writer, batch_size=2, flush_interval_seconds=60.0)
    experiment_id = uuid4()

    sink.mark_evidence_incomplete(
        experiment_id=experiment_id,
        reason="gateway_read_failed: RuntimeError",
    )
    st_before = sink.status()
    assert st_before.evidence_incomplete is True
    assert st_before.dropped_count == 0
    assert st_before.rejected_count == 0
    assert st_before.last_error == "gateway_read_failed: RuntimeError"
    assert sink.is_experiment_incomplete(experiment_id) is True
    assert sink.status_for_experiment(experiment_id).evidence_incomplete is True
    assert sink.status_for_experiment(uuid4()).evidence_incomplete is False

    # Subsequent successful flush must preserve evidence_incomplete=True.
    sink.submit([_sample(1), _sample(2)])
    assert await sink.flush_once() is True
    st_after = sink.status()
    assert st_after.db_connected is True
    assert st_after.buffer_size == 0
    assert st_after.dropped_count == 0
    assert st_after.rejected_count == 0
    assert st_after.evidence_incomplete is True


def test_unavailable_sink_scopes_loss_to_the_affected_experiment():
    sink = UnavailablePersistenceSink()
    exp_a = uuid4()
    exp_b = uuid4()

    sink.mark_evidence_incomplete(
        experiment_id=exp_a,
        reason="gateway_read_failed: RuntimeError",
    )
    sink.submit([_sample(1, experiment_id=exp_a)])

    assert sink.status().evidence_incomplete is True
    assert sink.status_for_experiment(exp_a).evidence_incomplete is True
    assert sink.status_for_experiment(exp_a).dropped_count == 1
    assert sink.status_for_experiment(exp_b).evidence_incomplete is False
    assert sink.status_for_experiment(exp_b).dropped_count == 0



@pytest.mark.asyncio
async def test_idle_worker_flushes_partial_batches_without_manual_notification():
    writer = FakeWriter()
    writer.on_write = asyncio.Event()
    sink = BufferedMetricPersistenceSink(
        writer, batch_size=50, flush_interval_seconds=0.02
    )
    exp_id = uuid4()
    await sink.start()
    try:
        # Let the worker first enter its indefinite empty-buffer wait.
        await asyncio.sleep(0)
        for seq in (1, 2):
            writer.on_write.clear()
            sink.submit([_sample(seq, experiment_id=exp_id)])
            await asyncio.wait_for(writer.on_write.wait(), timeout=2.0)
            assert [r.metadata["seq"] for r in writer.written] == list(range(1, seq + 1))
            assert sink.status_for_experiment(exp_id).buffer_size == 0
            assert not sink.status_for_experiment(exp_id).evidence_incomplete
            # The worker must wake again after returning to the idle state.
            await asyncio.sleep(0)
    finally:
        await sink.stop()
