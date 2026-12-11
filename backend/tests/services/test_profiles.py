"""Unit tests for canonical service profiles and env-driven configuration."""
from __future__ import annotations

import pytest

from app.services.profiles import (
    CANONICAL_SERVICE_KEYS,
    DEFAULT_SERVICE_PROFILES,
    VALID_PRIORITIES,
    ServiceProfile,
    ServiceProfileRegistryLoader,
    export_registry_records,
    load_all_service_profiles,
    load_service_profile,
)


def test_canonical_five_profiles_defaults():
    profiles = load_all_service_profiles(env={})
    assert tuple(profiles.keys()) == CANONICAL_SERVICE_KEYS

    expected = {
        "identity": ("Identity Service", "critical", 80.0, 8001, (("POST", "/verify"),)),
        "core_api": ("Core API Service", "critical", 60.0, 8002, (("POST", "/process"), ("GET", "/items"))),
        "query": ("Query Service", "normal", 100.0, 8003, (("GET", "/search"),)),
        "worker": ("Worker Service", "background", 30.0, 8004, (("POST", "/jobs"),)),
        "heavy_compute": ("Heavy Compute Service", "background", 20.0, 8005, (("POST", "/compute"),)),
    }

    for key, (name, priority, rps, port, routes) in expected.items():
        prof = profiles[key]
        assert prof.key == key
        assert prof.name == name
        assert prof.priority == priority
        assert prof.priority in VALID_PRIORITIES
        assert prof.configured_rps_limit == rps
        assert prof.port == port
        assert prof.base_url == f"http://127.0.0.1:{port}"
        assert prof.health_endpoint == "/health"
        assert prof.metrics_endpoint == "/metrics"
        assert prof.workload_routes == routes
        assert prof.enabled is True
        assert prof.ready is True
        assert prof.degraded is False


def test_minimal_package_import_does_not_build_apps():
    import os
    import subprocess
    import sys
    from pathlib import Path

    backend_dir = str(Path(__file__).resolve().parents[2])
    env = os.environ.copy()
    env["PYTHONPATH"] = backend_dir
    script = (
        "import sys, app.services as pkg; "
        "assert hasattr(pkg, 'ServiceProfile'); "
        "forbidden = [m for m in ('app.services.instances', 'app.services.runner', 'app.services.factory') if m in sys.modules]; "
        "assert not forbidden, f'unexpectedly imported: {forbidden}'"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=backend_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr!r}, stdout={proc.stdout!r}"


def test_env_overrides_for_profile_and_degradation():
    env = {
        "SENTINELFLOW_SEED": "123",
        "SENTINELFLOW_HEAVY_COMPUTE_PORT": "9005",
        "SENTINELFLOW_HEAVY_COMPUTE_RPS_LIMIT": "45",
        "SENTINELFLOW_HEAVY_COMPUTE_PRIORITY": "normal",
        "SENTINELFLOW_HEAVY_COMPUTE_READY": "false",
        "SENTINELFLOW_HEAVY_COMPUTE_DEGRADED": "true",
        "SENTINELFLOW_HEAVY_COMPUTE_DEGRADED_EXTRA_LATENCY_MS": "1200",
        "SENTINELFLOW_HEAVY_COMPUTE_DEGRADED_ERROR_RATE": "0.35",
        "SENTINELFLOW_HEAVY_COMPUTE_DEGRADE_AFTER_SECONDS": "10",
        "SENTINELFLOW_HEAVY_COMPUTE_DEGRADE_DURATION_SECONDS": "15",
        "SENTINELFLOW_HEAVY_COMPUTE_DEGRADE_REPEAT": "true",
    }
    prof = load_service_profile("heavy_compute", env=env)
    assert prof.port == 9005
    assert prof.base_url == "http://127.0.0.1:9005"
    assert prof.configured_rps_limit == 45.0
    assert prof.priority == "normal"
    assert prof.ready is False
    assert prof.degraded is True
    assert prof.degraded_extra_latency_ms == 1200.0
    assert prof.degraded_error_rate == 0.35
    assert prof.degrade_after_seconds == 10.0
    assert prof.degrade_duration_seconds == 15.0
    assert prof.degrade_repeat is True
    assert prof.random_seed == 123


def test_url_override_derives_port_when_port_not_explicitly_set():
    env = {"SENTINELFLOW_QUERY_URL": "http://127.0.0.1:8103/"}
    prof = load_service_profile("query", env=env)
    assert prof.base_url == "http://127.0.0.1:8103"
    assert prof.port == 8103


def test_matching_url_and_port_overrides_succeed():
    env = {
        "SENTINELFLOW_IDENTITY_URL": "http://127.0.0.1:9001",
        "SENTINELFLOW_IDENTITY_PORT": "9001",
    }
    prof = load_service_profile("identity", env=env)
    assert prof.base_url == "http://127.0.0.1:9001"
    assert prof.port == 9001


@pytest.mark.parametrize(
    "env",
    [
        {
            "SENTINELFLOW_IDENTITY_URL": "http://localhost:9001",
            "SENTINELFLOW_IDENTITY_PORT": "8001",
        },
        {
            "SENTINELFLOW_IDENTITY_URL": "http://localhost",
            "SENTINELFLOW_IDENTITY_PORT": "8001",
        },
    ],
)
def test_conflicting_url_and_port_raises_value_error(env):
    with pytest.raises(ValueError, match="Conflicting configuration"):
        load_service_profile("identity", env=env)


def test_service_specific_seed_overrides_global_seed():
    env = {"SENTINELFLOW_SEED": "10", "SENTINELFLOW_WORKER_SEED": "99"}
    assert load_service_profile("identity", env=env).random_seed == 10
    assert load_service_profile("worker", env=env).random_seed == 99


def test_registry_record_export_compatibility():
    loader = ServiceProfileRegistryLoader(env={})
    records = loader.load()
    assert len(records) == 5
    exported = export_registry_records(env={})
    assert exported == records

    first = records[0]
    assert first.key == "identity"
    assert first.name == "Identity Service"
    assert first.base_url == "http://127.0.0.1:8001"
    assert first.priority == "critical"
    assert first.configured_rps_limit == 80.0
    assert first.enabled is True
    assert first.health_endpoint == "/health"
    assert first.metrics_endpoint == "/metrics"
    assert [r.base_url for r in records] == [
        "http://127.0.0.1:8001",
        "http://127.0.0.1:8002",
        "http://127.0.0.1:8003",
        "http://127.0.0.1:8004",
        "http://127.0.0.1:8005",
    ]


@pytest.mark.parametrize(
    "overrides",
    [
        {"priority": "high"},
        {"configured_rps_limit": 0},
        {"configured_rps_limit": -5},
        {"configured_rps_limit": float("nan")},
        {"port": 0},
        {"port": 70000},
        {"base_url": "ftp://localhost:8001"},
        {"base_latency_ms": -1.0},
        {"base_error_rate": 1.5},
        {"idle_cpu_percent": 101.0},
        {"saturation_concurrency": 0},
        {"degrade_after_seconds": 5.0},
        {"degrade_duration_seconds": 5.0},
        {"degrade_after_seconds": 5.0, "degrade_duration_seconds": 0.0},
    ],
)
def test_profile_validation_rejects_invalid_values(overrides):
    base = DEFAULT_SERVICE_PROFILES["identity"]
    kwargs = {
        "key": base.key,
        "name": base.name,
        "priority": base.priority,
        "configured_rps_limit": base.configured_rps_limit,
        "port": base.port,
    }
    kwargs.update(overrides)
    with pytest.raises(ValueError):
        ServiceProfile(**kwargs)


def test_unknown_service_key_raises_key_error():
    with pytest.raises(KeyError):
        load_service_profile("unknown_service", env={})


def test_invalid_env_values_raise_value_error():
    with pytest.raises(ValueError):
        load_service_profile("identity", env={"SENTINELFLOW_IDENTITY_DEGRADED": "maybe"})
    with pytest.raises(ValueError):
        load_service_profile("identity", env={"SENTINELFLOW_IDENTITY_PORT": "not-an-int"})
    with pytest.raises(ValueError):
        load_service_profile("identity", env={"SENTINELFLOW_IDENTITY_RPS_LIMIT": "nan"})
