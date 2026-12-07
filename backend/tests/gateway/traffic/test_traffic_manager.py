"""Integration tests for the TrafficManager facade."""

from __future__ import annotations

import asyncio
import pytest

from app.gateway.traffic import (
    AdmissionResult,
    QueueFullError,
    QueueTimeoutError,
    ServicePriority,
    TrafficManager,
    TrafficManagerClosedError,
    UnknownServiceError,
)


class FakeClock:
    def __init__(self, initial: float = 0.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += seconds
        return self.now


def test_immediate_path_does_not_queue_and_consumes_token() -> None:
    async def scenario() -> None:
        clock = FakeClock(0.0)
        manager = TrafficManager.from_config({"identity": 80.0}, clock=clock)

        queued_called = False

        def on_queued() -> None:
            nonlocal queued_called
            queued_called = True

        res = await manager.acquire("identity", "critical", on_queued=on_queued)
        assert res == AdmissionResult(
            service_key="identity",
            was_queued=False,
            wait_seconds=0.0,
            remaining_tokens=pytest.approx(79.0),
        )
        assert queued_called is False
        assert manager.queue_depth("identity") == 0
        await manager.close()

    asyncio.run(scenario())


def test_no_queue_jumping_and_on_queued_fires_only_when_retained() -> None:
    async def scenario() -> None:
        clock = FakeClock(0.0)
        manager = TrafficManager.from_config(
            {"heavy_compute": 1.0},
            max_queue_size=200,
            max_per_service_queue=2,
            max_queue_wait_seconds=2.0,
            clock=clock,
        )

        # Drain the 1 initial token immediately.
        first = await manager.acquire("heavy_compute", ServicePriority.BACKGROUND)
        assert first.was_queued is False
        assert first.remaining_tokens == pytest.approx(0.0)

        events: list[str] = []

        async def record_queued(name: str) -> None:
            events.append(f"queued:{name}")

        # Next 2 requests enter the queue (token is NOT consumed on enqueue).
        t1 = asyncio.create_task(
            manager.acquire(
                "heavy_compute",
                "background",
                on_queued=lambda: record_queued("r1"),
            )
        )
        t2 = asyncio.create_task(
            manager.acquire(
                "heavy_compute",
                "background",
                on_queued=lambda: record_queued("r2"),
            )
        )
        await asyncio.sleep(0)
        assert events == ["queued:r1", "queued:r2"]
        assert manager.queue_depth("heavy_compute") == 2

        # Queue is now full for heavy_compute -> 3rd request fails without calling on_queued.
        with pytest.raises(QueueFullError) as exc:
            await manager.acquire(
                "heavy_compute",
                "background",
                on_queued=lambda: record_queued("r3"),
            )
        assert exc.value.scope == "service"
        assert events == ["queued:r1", "queued:r2"]

        # Advance clock by 1.0s (1 token refills). Before dispatcher runs, a brand new
        # request arrives -> must NOT jump ahead of t1 and t2! Wait: per-service cap is 2,
        # so if cap were 3 it would queue behind; let's first verify t1 is served on refill.
        clock.advance(1.0)
        manager._queue._run_cycle()
        r1_res = await t1
        assert r1_res.was_queued is True
        assert r1_res.wait_seconds == pytest.approx(1.0)

        # Now t2 is still waiting (depth=1, tokens=0). Advance 1.0s so 1 token becomes ready,
        # then a new arrival arrives BEFORE dispatcher runs -> must queue behind t2, not steal!
        clock.advance(1.0)
        t3 = asyncio.create_task(
            manager.acquire(
                "heavy_compute",
                "background",
                on_queued=lambda: record_queued("r3"),
            )
        )
        await asyncio.sleep(0)
        assert "queued:r3" in events
        assert not t3.done()

        manager._queue._run_cycle()
        r2_res = await t2
        assert r2_res.was_queued is True
        assert not t3.done()

        clock.advance(1.0)
        manager._queue._run_cycle()
        r3_res = await t3
        assert r3_res.was_queued is True

        await manager.close()

    asyncio.run(scenario())


def test_policy_update_wakes_waiters_and_timeout_leaks_no_tokens() -> None:
    async def scenario() -> None:
        clock = FakeClock(0.0)
        manager = TrafficManager.from_config(
            {"worker": 1.0},
            max_queue_size=10,
            max_per_service_queue=10,
            max_queue_wait_seconds=1.5,
            clock=clock,
        )

        # Drain initial token.
        await manager.acquire("worker", "background")
        assert manager.snapshot("worker").tokens == pytest.approx(0.0)

        # Waiter queues and expires without consuming tokens.
        t_timeout = asyncio.create_task(manager.acquire("worker", "background", timeout=0.5))
        await asyncio.sleep(0)
        clock.advance(0.5)
        manager._queue._run_cycle()
        with pytest.raises(QueueTimeoutError):
            await t_timeout

        # Token refilled during the 0.5s wait (0.5 tokens) was NOT leaked by the timed-out waiter.
        assert manager.snapshot("worker").tokens == pytest.approx(0.5)

        # Drain again after 0.5s refill, then queue a waiter and raise policy limit.
        clock.advance(0.5)
        await manager.acquire("worker", "background")
        assert manager.snapshot("worker").tokens == pytest.approx(0.0)

        t_waiter = asyncio.create_task(manager.acquire("worker", "background"))
        await asyncio.sleep(0)
        assert manager.queue_depth("worker") == 1

        # Advance 0.5s -> 0.5 tokens at 1 RPS; updating to 10 RPS keeps 0.5 tokens,
        # advance 0.05s -> 1.0 token, policy update wakes dispatcher!
        clock.advance(0.5)
        snap = manager.update_service_policy("worker", 10.0)
        assert snap.capacity == pytest.approx(10.0)
        clock.advance(0.05)
        manager.update_service_policy("worker", 10.0)
        res = await t_waiter
        assert res.was_queued is True

        await manager.close()

    asyncio.run(scenario())


def test_unknown_service_invalid_priority_and_closed_errors() -> None:
    async def scenario() -> None:
        clock = FakeClock(0.0)
        manager = TrafficManager.from_config({"identity": 80.0}, clock=clock)

        with pytest.raises(UnknownServiceError):
            manager.queue_depth("unknown")
        with pytest.raises(UnknownServiceError):
            await manager.acquire("unknown", "critical")
        with pytest.raises(ValueError):
            await manager.acquire("identity", "high")
        with pytest.raises(ValueError):
            TrafficManager.from_config({"identity": 0.5}, clock=clock)

        assert manager.queue_depth("identity") == 0
        await manager.close()

        with pytest.raises(TrafficManagerClosedError):
            await manager.acquire("identity", "critical")

    asyncio.run(scenario())
