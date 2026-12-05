"""Deterministic unit tests for TokenBucketRateLimiter."""

from __future__ import annotations

import math
import pytest

from app.gateway.traffic import (
    BucketSnapshot,
    RateLimitResult,
    TokenBucketRateLimiter,
    UnknownServiceError,
)


class FakeClock:
    def __init__(self, initial: float = 100.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += seconds
        return self.now


def test_starts_full_and_allows_burst_up_to_capacity() -> None:
    clock = FakeClock(10.0)
    limiter = TokenBucketRateLimiter({"heavy_compute": 20, "identity": 80}, clock=clock)

    snap = limiter.get_snapshot("heavy_compute")
    assert snap == BucketSnapshot(
        service_key="heavy_compute",
        capacity=20.0,
        refill_rate=20.0,
        tokens=20.0,
        last_refill_at=10.0,
    )

    for expected_remaining in range(19, -1, -1):
        res = limiter.check("heavy_compute")
        assert res.allowed is True
        assert res.retry_after == 0.0
        assert res.remaining == pytest.approx(float(expected_remaining))

    rejected = limiter.check("heavy_compute")
    assert rejected.allowed is False
    assert rejected.remaining == pytest.approx(0.0)
    assert rejected.retry_after == pytest.approx(1.0 / 20.0)

    # Independent bucket for identity remains untouched at full capacity.
    assert limiter.get_snapshot("identity").tokens == pytest.approx(80.0)


def test_refill_partial_and_full_clamped_to_capacity() -> None:
    clock = FakeClock(0.0)
    limiter = TokenBucketRateLimiter({"svc": 10.0}, clock=clock)

    for _ in range(10):
        assert limiter.check("svc").allowed is True
    assert limiter.get_snapshot("svc").tokens == pytest.approx(0.0)

    # Partial refill: 0.05s at 10 RPS -> 0.5 tokens (still rejected, retry_after = 0.05s)
    clock.advance(0.05)
    res = limiter.check("svc")
    assert res == RateLimitResult(
        allowed=False,
        remaining=pytest.approx(0.5),
        retry_after=pytest.approx(0.05),
    )

    # Rejected check must not consume tokens; another 0.05s brings it to 1.0 token.
    clock.advance(0.05)
    assert limiter.time_until_available("svc") == pytest.approx(0.0)
    allowed = limiter.check("svc")
    assert allowed.allowed is True
    assert allowed.remaining == pytest.approx(0.0)
    assert allowed.retry_after == 0.0

    # Large elapsed time never exceeds capacity.
    clock.advance(1000.0)
    assert limiter.get_snapshot("svc").tokens == pytest.approx(10.0)


def test_fractional_rates_and_capacities() -> None:
    clock = FakeClock(0.0)
    limiter = TokenBucketRateLimiter({"worker": 16.2}, clock=clock)

    for _ in range(16):
        assert limiter.check("worker").allowed is True

    # 0.2 tokens remain -> 0.8 deficit at 16.2 tokens/sec.
    rejected = limiter.check("worker")
    assert rejected.allowed is False
    assert rejected.remaining == pytest.approx(0.2)
    assert rejected.retry_after == pytest.approx(0.8 / 16.2)

    clock.advance(0.8 / 16.2)
    allowed = limiter.check("worker")
    assert allowed.allowed is True
    assert allowed.remaining == pytest.approx(0.0, abs=1e-9)


def test_negative_clock_delta_is_guarded() -> None:
    clock = FakeClock(50.0)
    limiter = TokenBucketRateLimiter({"svc": 5.0}, clock=clock)
    assert limiter.check("svc").allowed is True
    assert limiter.get_snapshot("svc").tokens == pytest.approx(4.0)

    clock.now = 40.0  # step backwards
    res = limiter.check("svc")
    assert res.allowed is True
    assert res.remaining == pytest.approx(3.0)
    assert limiter.get_snapshot("svc").tokens == pytest.approx(3.0)


def test_update_rate_limit_increase_and_decrease_with_clamp() -> None:
    clock = FakeClock(0.0)
    limiter = TokenBucketRateLimiter({"svc": 10.0}, clock=clock)

    # Full bucket (10 tokens) clamped down to 4.5
    snap_down = limiter.update_rate_limit("svc", 4.5)
    assert snap_down.capacity == pytest.approx(4.5)
    assert snap_down.refill_rate == pytest.approx(4.5)
    assert snap_down.tokens == pytest.approx(4.5)

    # Consume 2 tokens -> 2.5 remain, then increase capacity to 8.0 -> tokens stay 2.5
    assert limiter.check("svc").allowed is True
    assert limiter.check("svc").allowed is True
    snap_up = limiter.update_rate_limit("svc", 8.0)
    assert snap_up.capacity == pytest.approx(8.0)
    assert snap_up.refill_rate == pytest.approx(8.0)
    assert snap_up.tokens == pytest.approx(2.5)


def test_validation_and_error_cases() -> None:
    clock = FakeClock(0.0)
    limiter = TokenBucketRateLimiter({"svc": 5.0}, clock=clock)

    invalid_rates = [0.99, 0.0, -1.0, math.nan, math.inf, -math.inf, True, False]
    for bad in invalid_rates:
        with pytest.raises(ValueError):
            TokenBucketRateLimiter({"svc": bad}, clock=clock)
        with pytest.raises(ValueError):
            limiter.register_service("other", bad)
        with pytest.raises(ValueError):
            limiter.update_rate_limit("svc", bad)

    with pytest.raises(ValueError):
        limiter.register_service("svc", 5.0)  # duplicate register

    with pytest.raises(ValueError):
        limiter.register_service("", 5.0)

    with pytest.raises(UnknownServiceError):
        limiter.check("missing")
    with pytest.raises(UnknownServiceError):
        limiter.update_rate_limit("missing", 5.0)
    with pytest.raises(UnknownServiceError):
        limiter.time_until_available("missing")
    with pytest.raises(UnknownServiceError):
        limiter.get_snapshot("missing")
    with pytest.raises(UnknownServiceError):
        limiter._refund("missing")


def test_refund_adds_token_and_clamps_to_capacity() -> None:
    clock = FakeClock(0.0)
    limiter = TokenBucketRateLimiter({"svc": 2.0}, clock=clock)

    assert limiter.check("svc").allowed is True
    assert limiter.get_snapshot("svc").tokens == pytest.approx(1.0)

    limiter._refund("svc")
    assert limiter.get_snapshot("svc").tokens == pytest.approx(2.0)

    # Refunding a full bucket clamps to capacity.
    limiter._refund("svc")
    assert limiter.get_snapshot("svc").tokens == pytest.approx(2.0)

    snapshots = limiter.list_snapshots()
    assert set(snapshots.keys()) == {"svc"}
    assert snapshots["svc"].tokens == pytest.approx(2.0)
