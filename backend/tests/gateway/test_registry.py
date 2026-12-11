import pytest

from app.gateway.registry import ServiceRecord, ServiceRegistry


def test_seeded_profiles():
    reg = ServiceRegistry.from_defaults()
    got = {s.key: (s.priority, s.configured_rps_limit) for s in reg.list()}
    assert got == {
        "identity": ("critical", 80.0),
        "core_api": ("critical", 60.0),
        "query": ("normal", 100.0),
        "worker": ("background", 30.0),
        "heavy_compute": ("background", 20.0),
    }
    assert all(s.enabled and s.health_endpoint == "/health" and s.metrics_endpoint == "/metrics"
               for s in reg.list())
    assert {s.key: s.base_url for s in reg.list()} == {
        "identity": "http://127.0.0.1:8001",
        "core_api": "http://127.0.0.1:8002",
        "query": "http://127.0.0.1:8003",
        "worker": "http://127.0.0.1:8004",
        "heavy_compute": "http://127.0.0.1:8005",
    }


def test_env_override_url():
    reg = ServiceRegistry.from_defaults({"SENTINELFLOW_QUERY_URL": "http://10.0.0.5:9000/"})
    assert reg.get("query").base_url == "http://10.0.0.5:9000"
    assert reg.get("identity").base_url == "http://127.0.0.1:8001"


def test_lookup_exact_case_sensitive():
    reg = ServiceRegistry.from_defaults()
    assert reg.get("Identity") is None and reg.get("nope") is None


@pytest.mark.parametrize("kw", [
    dict(priority="high"), dict(configured_rps_limit=0), dict(configured_rps_limit=-1),
    dict(configured_rps_limit=float("nan")), dict(configured_rps_limit=float("inf")),
    dict(base_url="ftp://x"), dict(key=""),
])
def test_record_validation(kw):
    base = dict(key="k", name="K", base_url="http://x", priority="normal", configured_rps_limit=10)
    base.update(kw)
    with pytest.raises(ValueError):
        ServiceRecord(**base)


def test_duplicate_and_set_enabled():
    rec = ServiceRecord("a", "A", "http://x", "normal", 5)
    with pytest.raises(ValueError):
        ServiceRegistry([rec, rec])
    reg = ServiceRegistry([rec])
    assert reg.set_enabled("a", False).enabled is False
    assert reg.get("a").enabled is False
    with pytest.raises(KeyError):
        reg.set_enabled("zz", True)
