"""Deterministic unit tests for BoundedPriorityQueue."""

from __future__ import annotations

import asyncio
import math
import pytest

from app.gateway.traffic import (
    BoundedPriorityQueue,
    QueueFullError,
    QueueTimeoutError,
    ServicePriority,
    TrafficManagerClosedError,
)


class FakeClock:
    def __init__(self, initial: float = 0.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += seconds
        return self.now


def test_global_and_per_service_caps_and_on_queued_not_called_on_full() -> None:
    async def scenario() -> None:
        clock = FakeClock(0.0)
        queue = BoundedPriorityQueue(
            max_size=200,
            max_per_service=50,
            default_timeout=2.0,
            try_admit=lambda _: False,
            next_ready_delay=lambda _: 10.0,
            clock=clock,
        )

        # Fill per-service cap of 50 for identity.
        tasks = [
            asyncio.create_task(queue.enqueue_and_wait("identity", ServicePriority.CRITICAL))
            for _ in range(50)
        ]
        await asyncio.sleep(0)
        assert queue.queue_depth("identity") == 50
        assert queue.stats().global_depth == 50

        on_queued_called = False

        def mark_queued() -> None:
            nonlocal on_queued_called
            on_queued_called = True

        with pytest.raises(QueueFullError) as exc_service:
            await queue.enqueue_and_wait("identity", "critical", on_queued=mark_queued)
        assert exc_service.value.scope == "service"
        assert on_queued_called is False
        assert queue.queue_depth("identity") == 50

        # Fill remaining 150 global slots across 3 other services (50 each).
        for svc, prio in [
            ("core_api", "critical"),
            ("query", "normal"),
            ("worker", "background"),
        ]:
            for _ in range(50):
                tasks.append(asyncio.create_task(queue.enqueue_and_wait(svc, prio)))
        await asyncio.sleep(0)
        assert queue.stats().global_depth == 200

        with pytest.raises(QueueFullError) as exc_global:
            await queue.enqueue_and_wait("heavy_compute", "background", on_queued=mark_queued)
        assert exc_global.value.scope == "global"
        assert on_queued_called is False
        assert queue.queue_depth("heavy_compute") == 0

        await queue.close()
        for t in tasks:
            with pytest.raises(TrafficManagerClosedError):
                await t

    asyncio.run(scenario())


def test_priority_and_fifo_ordering_within_and_across_services() -> None:
    async def scenario() -> None:
        clock = FakeClock(0.0)
        tokens_available = 0
        admitted_order: list[str] = []

        def try_admit(_: str) -> bool:
            nonlocal tokens_available
            if tokens_available > 0:
                tokens_available -= 1
                return True
            return False

        queue = BoundedPriorityQueue(
            max_size=200,
            max_per_service=50,
            default_timeout=2.0,
            try_admit=try_admit,
            next_ready_delay=lambda _: 10.0,
            clock=clock,
        )

        async def waiter(label: str, svc: str, prio: ServicePriority | str) -> None:
            await queue.enqueue_and_wait(svc, prio)
            admitted_order.append(label)

        # Enqueue out of priority order, plus same-priority FIFO pairs.
        tasks = [
            asyncio.create_task(waiter("bg-1", "worker", "background")),
            asyncio.create_task(waiter("norm-1", "query", "normal")),
            asyncio.create_task(waiter("crit-1", "identity", ServicePriority.CRITICAL)),
            asyncio.create_task(waiter("norm-2", "query", ServicePriority.NORMAL)),
            asyncio.create_task(waiter("crit-2", "core_api", "critical")),
            asyncio.create_task(waiter("bg-2", "worker", "background")),
        ]
        await asyncio.sleep(0)

        tokens_available = 6
        queue._run_cycle()
        await asyncio.gather(*tasks)

        assert admitted_order == ["crit-1", "crit-2", "norm-1", "norm-2", "bg-1", "bg-2"]
        await queue.close()

    asyncio.run(scenario())


def test_no_head_of_line_blocking_and_same_service_no_bypass() -> None:
    async def scenario() -> None:
        clock = FakeClock(0.0)
        tokens = {"identity": 0, "query": 1, "worker": 1}
        admitted: list[str] = []

        def try_admit(svc: str) -> bool:
            if tokens.get(svc, 0) > 0:
                tokens[svc] -= 1
                return True
            return False

        queue = BoundedPriorityQueue(
            max_size=200,
            max_per_service=50,
            default_timeout=2.0,
            try_admit=try_admit,
            next_ready_delay=lambda svc: 0.0 if tokens.get(svc, 0) > 0 else 10.0,
            clock=clock,
        )

        async def waiter(label: str, svc: str, prio: str) -> None:
            await queue.enqueue_and_wait(svc, prio)
            admitted.append(label)

        # Critical identity has 0 tokens; normal query & background worker have 1 each.
        t_crit1 = asyncio.create_task(waiter("id-1", "identity", "critical"))
        t_crit2 = asyncio.create_task(waiter("id-2", "identity", "critical"))
        t_norm = asyncio.create_task(waiter("query-1", "query", "normal"))
        t_bg = asyncio.create_task(waiter("worker-1", "worker", "background"))
        await asyncio.sleep(0)

        await t_norm
        await t_bg
        assert admitted == ["query-1", "worker-1"]
        assert not t_crit1.done()
        assert not t_crit2.done()

        # Grant 1 token to identity -> oldest FIFO waiter id-1 must be served before id-2.
        tokens["identity"] = 1
        queue.notify_capacity_change("identity")
        await t_crit1
        assert admitted == ["query-1", "worker-1", "id-1"]
        assert not t_crit2.done()

        tokens["identity"] = 1
        queue.notify_capacity_change("identity")
        await t_crit2
        assert admitted == ["query-1", "worker-1", "id-1", "id-2"]

        await queue.close()

    asyncio.run(scenario())


def test_admission_processed_before_expiry_at_deadline_and_timeout_frees_capacity() -> None:
    async def scenario() -> None:
        clock = FakeClock(0.0)
        allow = False

        queue = BoundedPriorityQueue(
            max_size=2,
            max_per_service=2,
            default_timeout=2.0,
            try_admit=lambda _: allow,
            next_ready_delay=lambda _: 10.0,
            clock=clock,
        )

        t_admitted_at_deadline = asyncio.create_task(
            queue.enqueue_and_wait("identity", "critical", timeout=2.0)
        )
        t_timed_out = asyncio.create_task(
            queue.enqueue_and_wait("identity", "critical", timeout=2.0)
        )
        await asyncio.sleep(0)
        assert queue.queue_depth("identity") == 2

        # At exact deadline t=2.0, allow only 1 admission: first waiter must be admitted,
        # second must expire with QueueTimeoutError and free capacity.
        def admit_once(_: str) -> bool:
            nonlocal allow
            if allow:
                allow = False
                return True
            return False

        queue._try_admit = admit_once
        allow = True
        clock.advance(2.0)
        queue._run_cycle()

        wait = await t_admitted_at_deadline
        assert wait == pytest.approx(2.0)

        with pytest.raises(QueueTimeoutError):
            await t_timed_out

        assert queue.queue_depth("identity") == 0
        assert queue.stats().global_depth == 0
        assert queue.all_queue_depths() == {}

        # Freed capacity allows new waiter.
        t_new = asyncio.create_task(queue.enqueue_and_wait("identity", "critical"))
        await asyncio.sleep(0)
        assert queue.queue_depth("identity") == 1
        await queue.close()
        with pytest.raises(TrafficManagerClosedError):
            await t_new

    asyncio.run(scenario())


def test_cancellation_cleanup_and_refund_after_token_consumption() -> None:
    async def scenario() -> None:
        clock = FakeClock(0.0)
        admitted_count = 0
        refunded: list[str] = []

        def try_admit(_: str) -> bool:
            nonlocal admitted_count
            admitted_count += 1
            return True

        # Case 1: Cancelled while waiting -> no try_admit, depth drops to 0.
        queue_wait = BoundedPriorityQueue(
            max_size=10,
            max_per_service=5,
            default_timeout=2.0,
            try_admit=lambda _: False,
            next_ready_delay=lambda _: 10.0,
            clock=clock,
            refund_token=refunded.append,
        )
        t_wait = asyncio.create_task(queue_wait.enqueue_and_wait("query", "normal"))
        await asyncio.sleep(0)
        assert queue_wait.queue_depth("query") == 1
        t_wait.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t_wait
        assert queue_wait.queue_depth("query") == 0
        assert refunded == []
        await queue_wait.close()

        # Case 2: Cancelled AFTER dispatcher already consumed a token and resolved future.
        queue_refund = BoundedPriorityQueue(
            max_size=10,
            max_per_service=5,
            default_timeout=2.0,
            try_admit=try_admit,
            next_ready_delay=lambda _: 10.0,
            clock=clock,
            refund_token=refunded.append,
        )
        t_race = asyncio.create_task(queue_refund.enqueue_and_wait("identity", "critical"))
        # Let enqueue_and_wait enqueue and suspend at entry.future while dispatcher hasn't run yet,
        # OR let dispatcher resolve entry.future during _run_cycle and cancel t_race before it resumes.
        await asyncio.sleep(0)
        if not t_race.done():
            queue_refund._run_cycle()
        # Cancel t_race before its resumption runs (if still scheduled on ready queue).
        # To deterministically test cancellation after admission, verify both:
        # 1) cancelling task right after _run_cycle before yielding to it refunds the token.
        await t_race  # ensure loop ran if already completed
        assert admitted_count == 1

        # Deterministic post-admission cancellation test:
        queue_det = BoundedPriorityQueue(
            max_size=10,
            max_per_service=5,
            default_timeout=2.0,
            try_admit=lambda _: False,
            next_ready_delay=lambda _: 10.0,
            clock=clock,
            refund_token=refunded.append,
        )
        t_det = asyncio.create_task(queue_det.enqueue_and_wait("core_api", "critical"))
        await asyncio.sleep(0)
        queue_det._try_admit = try_admit
        queue_det._run_cycle()  # sets result on future, t_det not resumed yet
        t_det.cancel()          # cancel BEFORE t_det resumes from await entry.future
        with pytest.raises(asyncio.CancelledError):
            await t_det
        assert refunded == ["core_api"]
        assert queue_det.queue_depth("core_api") == 0

        await queue_refund.close()
        await queue_det.close()

    asyncio.run(scenario())


def test_close_is_idempotent_and_validation() -> None:
    async def scenario() -> None:
        clock = FakeClock(0.0)
        queue = BoundedPriorityQueue(
            max_size=10,
            max_per_service=5,
            default_timeout=2.0,
            try_admit=lambda _: False,
            next_ready_delay=lambda _: 10.0,
            clock=clock,
        )
        # Standalone queue_depth returns 0 for keys without active waiters.
        assert queue.queue_depth("unseen") == 0

        with pytest.raises(ValueError):
            await queue.enqueue_and_wait("identity", "critical", timeout=0.0)
        with pytest.raises(ValueError):
            await queue.enqueue_and_wait("identity", "critical", timeout=math.nan)
        with pytest.raises(ValueError):
            await queue.enqueue_and_wait("identity", "high")

        await queue.close()
        await queue.close()  # idempotent

        with pytest.raises(TrafficManagerClosedError):
            await queue.enqueue_and_wait("identity", "critical")

    asyncio.run(scenario())
