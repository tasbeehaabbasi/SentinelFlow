"""Thread-safety and asyncio concurrency stress tests."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

from app.gateway.traffic import (
    QueueFullError,
    QueueTimeoutError,
    TokenBucketRateLimiter,
    TrafficManager,
)


class FakeClock:
    def __init__(self, initial: float = 0.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += seconds
        return self.now


def test_threaded_token_bucket_safety_and_policy_updates() -> None:
    clock = FakeClock(0.0)
    limiter = TokenBucketRateLimiter({"identity": 80.0}, clock=clock)

    allowed_count = 0
    import threading

    count_lock = threading.Lock()

    def worker(idx: int) -> None:
        nonlocal allowed_count
        local_allowed = 0
        for step in range(40):
            res = limiter.check("identity")
            assert res.remaining >= 0.0
            if res.allowed:
                local_allowed += 1
            if idx == 0 and step % 10 == 0:
                limiter.update_rate_limit("identity", 40.0 if step % 20 == 0 else 80.0)
        with count_lock:
            allowed_count += local_allowed

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(worker, i) for i in range(8)]
        for fut in futures:
            fut.result()

    # Clock never advanced -> at least the 40-RPS clamped floor and at most the
    # initial 80-token capacity could ever be admitted.
    assert 40 <= allowed_count <= 80
    snap = limiter.get_snapshot("identity")
    assert 0.0 <= snap.tokens <= snap.capacity


def test_asyncio_burst_with_mixed_timeouts_and_cancellations() -> None:
    async def scenario() -> None:
        clock = FakeClock(0.0)
        manager = TrafficManager.from_config(
            {"identity": 5.0, "query": 5.0},
            max_queue_size=40,
            max_per_service_queue=20,
            max_queue_wait_seconds=1.0,
            clock=clock,
        )

        # Drain initial bursts immediately.
        for _ in range(5):
            assert (await manager.acquire("identity", "critical")).was_queued is False
            assert (await manager.acquire("query", "normal")).was_queued is False

        outcomes = {"admitted": 0, "full": 0, "timeout": 0, "cancelled": 0}

        async def submit(svc: str, prio: str, idx: int) -> None:
            try:
                res = await manager.acquire(svc, prio, timeout=0.4 if idx % 3 == 0 else 1.2)
                assert res.remaining_tokens >= 0.0
                outcomes["admitted"] += 1
            except QueueFullError:
                outcomes["full"] += 1
            except QueueTimeoutError:
                outcomes["timeout"] += 1
            except asyncio.CancelledError:
                outcomes["cancelled"] += 1

        tasks = []
        for i in range(60):
            svc = "identity" if i % 2 == 0 else "query"
            prio = "critical" if svc == "identity" else "normal"
            tasks.append(asyncio.create_task(submit(svc, prio, i)))

        await asyncio.sleep(0)

        # Cancel a slice of queued tasks.
        for i in range(0, len(tasks), 5):
            if not tasks[i].done():
                tasks[i].cancel()

        # Advance fake clock in steps and drive deterministic dispatch cycles.
        for _ in range(8):
            clock.advance(0.25)
            manager._queue._run_cycle()
            await asyncio.sleep(0)

        await asyncio.gather(*tasks)

        assert sum(outcomes.values()) == 60
        assert outcomes["admitted"] > 0
        assert outcomes["full"] > 0
        assert outcomes["timeout"] > 0
        assert outcomes["cancelled"] > 0

        stats = manager.queue_stats()
        assert stats.global_depth == 0
        assert stats.per_service_depth == {}
        assert manager.queue_depth("identity") == 0
        assert manager.queue_depth("query") == 0

        for svc in ("identity", "query"):
            snap = manager.snapshot(svc)
            assert 0.0 <= snap.tokens <= snap.capacity

        await manager.close()

    asyncio.run(scenario())
