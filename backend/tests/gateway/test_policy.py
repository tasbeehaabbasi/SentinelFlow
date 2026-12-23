import pytest

from app.gateway.policy import (
    PolicyProposal,
    PolicyVersionTracker,
    apply_policy_proposal,
    validate_policy_proposal,
)
from app.gateway.registry import ServiceRecord, ServiceRegistry
from app.gateway.traffic import TrafficManager
from tests.gateway.fake_traffic import FakeTrafficManager


def _setup():
    reg = ServiceRegistry.from_defaults()
    tm = FakeTrafficManager.from_config(
        {rec.key: rec.configured_rps_limit for rec in reg.list()}
    )
    return reg, tm, PolicyVersionTracker()


def test_policy_accepts_valid_adaptive_bounds_and_monotonic_versions():
    reg, tm, tracker = _setup()

    # identity baseline is 80 -> 25% is 20.0, 100% is 80.0
    r1 = apply_policy_proposal(
        PolicyProposal("identity", 20.0, version=1, reason="protective step"),
        registry=reg,
        traffic_manager=tm,
        version_tracker=tracker,
    )
    assert r1.status == "applied"
    assert r1.applied_rate_limit_rps == 20.0
    assert tracker.last_version("identity") == 1

    r2 = apply_policy_proposal(
        PolicyProposal("identity", 80.0, version=2, reason="recovered"),
        registry=reg,
        traffic_manager=tm,
        version_tracker=tracker,
    )
    assert r2.status == "applied"
    assert r2.applied_rate_limit_rps == 80.0
    assert tm.policy_updates == [("identity", 20.0), ("identity", 80.0)]


@pytest.mark.parametrize(
    "rate,version,mode",
    [
        (19.99, 1, "adaptive"),  # below 25% of 80 (20.0)
        (80.01, 1, "adaptive"),  # above 100% of 80
        (0.5, 1, "adaptive"),    # below 1.0 traffic contract floor
        (0.0, 1, "adaptive"),
        (-10.0, 1, "adaptive"),
        (float("nan"), 1, "adaptive"),
        (float("inf"), 1, "adaptive"),
        (True, 1, "adaptive"),
        (40.0, 0, "adaptive"),   # non-positive version
        (40.0, -1, "adaptive"),
        (40.0, True, "adaptive"),
        (40.0, 1, "fixed"),      # rate change disallowed in fixed mode
        (40.0, 1, "invalid"),    # unknown mode
    ],
)
def test_policy_rejects_invalid_proposals_without_advancing_version(rate, version, mode):
    reg, tm, tracker = _setup()
    res = apply_policy_proposal(
        PolicyProposal("identity", rate, version=version, policy_mode=mode),
        registry=reg,
        traffic_manager=tm,
        version_tracker=tracker,
    )
    assert res.status == "rejected"
    assert res.applied_rate_limit_rps is None
    assert tracker.last_version("identity") == 0
    assert tm.policy_updates == []


def test_policy_rejects_below_one_even_when_baseline_allows_smaller_25_percent():
    reg = ServiceRegistry(
        [ServiceRecord("tiny", "Tiny", "http://localhost:8009", "background", 2.0)]
    )
    tm = FakeTrafficManager.from_config({"tiny": 2.0})
    tracker = PolicyVersionTracker()

    # 25% of 2.0 is 0.5, but traffic contract requires >= 1.0.
    res = apply_policy_proposal(
        PolicyProposal("tiny", 0.5, version=1),
        registry=reg,
        traffic_manager=tm,
        version_tracker=tracker,
    )
    assert res.status == "rejected"
    assert "1.0" in res.reason


def test_policy_rejects_stale_or_duplicate_version():
    reg, tm, tracker = _setup()
    assert apply_policy_proposal(
        PolicyProposal("query", 50.0, version=3),
        registry=reg,
        traffic_manager=tm,
        version_tracker=tracker,
    ).status == "applied"

    for stale_ver in (3, 2):
        res = apply_policy_proposal(
            PolicyProposal("query", 60.0, version=stale_ver),
            registry=reg,
            traffic_manager=tm,
            version_tracker=tracker,
        )
        assert res.status == "rejected"
        assert tracker.last_version("query") == 3


def test_policy_rejects_unknown_service_and_traffic_manager_errors():
    reg, tm, tracker = _setup()
    assert (
        apply_policy_proposal(
            PolicyProposal("missing", 50.0, version=1),
            registry=reg,
            traffic_manager=tm,
            version_tracker=tracker,
        ).status
        == "rejected"
    )

    tm.closed = True
    res = apply_policy_proposal(
        PolicyProposal("identity", 40.0, version=1),
        registry=reg,
        traffic_manager=tm,
        version_tracker=tracker,
    )
    assert res.status == "rejected"
    assert tracker.last_version("identity") == 0


def test_policy_updates_real_traffic_manager_and_clamps_tokens():
    reg = ServiceRegistry.from_defaults()
    tm = TrafficManager.from_config(
        {rec.key: rec.configured_rps_limit for rec in reg.list()}
    )
    tracker = PolicyVersionTracker()

    # identity starts full at 80 tokens; reducing to 20.0 clamps tokens to 20.0.
    r1 = apply_policy_proposal(
        PolicyProposal("identity", 20.0, version=1, reason="protective step"),
        registry=reg,
        traffic_manager=tm,
        version_tracker=tracker,
    )
    assert r1.status == "applied"
    snap = tm.snapshot("identity")
    assert snap.capacity == pytest.approx(20.0)
    assert snap.refill_rate == pytest.approx(20.0)
    assert snap.tokens == pytest.approx(20.0)

    # Out-of-bounds update (< 25% of 80) is rejected without mutating TrafficManager.
    r2 = apply_policy_proposal(
        PolicyProposal("identity", 10.0, version=2),
        registry=reg,
        traffic_manager=tm,
        version_tracker=tracker,
    )
    assert r2.status == "rejected"
    assert tm.snapshot("identity").capacity == pytest.approx(20.0)
    assert tracker.last_version("identity") == 1


def test_validate_policy_proposal_never_mutates_gateway_state():
    reg = ServiceRegistry.from_defaults()
    tm = TrafficManager.from_config(
        {rec.key: rec.configured_rps_limit for rec in reg.list()}
    )
    tracker = PolicyVersionTracker()

    result = validate_policy_proposal(
        PolicyProposal("identity", 64.0, version=1, policy_mode="adaptive"),
        registry=reg,
        version_tracker=tracker,
    )

    assert result.status == "applied"
    assert result.applied_rate_limit_rps == 64.0
    assert tm.snapshot("identity").capacity == pytest.approx(80.0)
    assert tm.snapshot("identity").refill_rate == pytest.approx(80.0)
    assert tracker.last_version("identity") == 0
