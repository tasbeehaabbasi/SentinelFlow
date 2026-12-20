import pytest

from app.gateway.config import (
    DEFAULT_DOWNSTREAM_TIMEOUT_SECONDS,
    DEFAULT_REQUEST_ID_HEADER,
    DEFAULT_REQUEST_ID_HEADER_ENABLED,
    DEFAULT_QUEUE_GLOBAL_CAPACITY,
    DEFAULT_QUEUE_MAX_WAIT_SECONDS,
    DEFAULT_QUEUE_PER_SERVICE_CAP,
    PENDING_DATA_PLANE_ENABLED,
    PENDING_DATA_PLANE_PREFIX,
    PENDING_MAX_PATH_LENGTH,
    GatewayConfig,
)
from app.gateway.registry import ServiceRecord, ServiceRegistry

def test_config_defaults_and_contract_flags():
    cfg = GatewayConfig.from_env({})
    assert cfg.host == "127.0.0.1"
    assert cfg.port == 8000
    assert cfg.queue_global_capacity == DEFAULT_QUEUE_GLOBAL_CAPACITY == 200
    assert cfg.queue_per_service_cap == DEFAULT_QUEUE_PER_SERVICE_CAP == 50
    assert cfg.queue_max_wait_seconds == DEFAULT_QUEUE_MAX_WAIT_SECONDS == 2.0
    assert cfg.downstream_timeout_seconds == DEFAULT_DOWNSTREAM_TIMEOUT_SECONDS == 3.0
    assert cfg.data_plane_enabled is PENDING_DATA_PLANE_ENABLED is True
    assert cfg.data_plane_prefix == PENDING_DATA_PLANE_PREFIX == "/gateway/"
    assert cfg.request_id_header_enabled is DEFAULT_REQUEST_ID_HEADER_ENABLED is True
    assert cfg.request_id_header == DEFAULT_REQUEST_ID_HEADER == "X-Request-ID"
    assert cfg.max_path_length == PENDING_MAX_PATH_LENGTH == 2048
    assert cfg.service_control_ports == {
        "identity": 18001,
        "core_api": 18002,
        "query": 18003,
        "worker": 18004,
        "heavy_compute": 18005,
    }
    assert cfg.internal_control_secret is None


def test_config_accepts_only_the_canonical_data_plane_prefix():
    cfg = GatewayConfig.from_env({"SENTINELFLOW_DATA_PLANE_PREFIX": "/gateway/"})
    assert cfg.data_plane_prefix == "/gateway/"

    with pytest.raises(ValueError, match="fixed at '/gateway/'"):
        GatewayConfig(data_plane_prefix="/custom/")

    with pytest.raises(ValueError, match="fixed at '/gateway/'"):
        GatewayConfig.from_env({"SENTINELFLOW_DATA_PLANE_PREFIX": "/custom/"})


def test_config_env_overrides():
    cfg = GatewayConfig.from_env(
        {
            "SENTINELFLOW_HOST": "127.0.0.1",
            "SENTINELFLOW_PORT": "8080",
            "SENTINELFLOW_QUEUE_GLOBAL_CAPACITY": "300",
            "SENTINELFLOW_QUEUE_PER_SERVICE_CAP": "75",
            "SENTINELFLOW_QUEUE_MAX_WAIT_SECONDS": "1.5",
            "SENTINELFLOW_DOWNSTREAM_TIMEOUT_SECONDS": "4.0",
            "SENTINELFLOW_IDENTITY_URL": "http://localhost:9001/",
            "SENTINELFLOW_IDENTITY_RPS_LIMIT": "120",
            "SENTINELFLOW_MAX_PATH_LENGTH": "1024",
        }
    )
    assert cfg.port == 8080
    assert cfg.queue_global_capacity == 300
    assert cfg.queue_per_service_cap == 75
    assert cfg.queue_max_wait_seconds == 1.5
    assert cfg.downstream_timeout_seconds == 4.0
    assert cfg.service_urls["identity"] == "http://localhost:9001"
    assert cfg.service_rps_limits["identity"] == 120.0
    assert cfg.max_path_length == 1024

def test_config_boolean_env_overrides():
    cfg = GatewayConfig.from_env(
        {
            "SENTINELFLOW_DATA_PLANE_ENABLED": "false",
        }
    )

    assert cfg.data_plane_enabled is False

    with pytest.raises(ValueError, match="X-Request-ID correlation is required"):
        GatewayConfig.from_env({"SENTINELFLOW_REQUEST_ID_HEADER_ENABLED": "false"})

    with pytest.raises(ValueError, match="fixed at 'X-Request-ID'"):
        GatewayConfig.from_env({"SENTINELFLOW_REQUEST_ID_HEADER": "X-Custom-ID"})

@pytest.mark.parametrize(
    "env",
    [
        {"SENTINELFLOW_PORT": "0"},
        {"SENTINELFLOW_QUEUE_GLOBAL_CAPACITY": "0"},
        {"SENTINELFLOW_QUEUE_PER_SERVICE_CAP": "201"},
        {"SENTINELFLOW_QUEUE_MAX_WAIT_SECONDS": "nan"},
        {"SENTINELFLOW_DOWNSTREAM_TIMEOUT_SECONDS": "-1"},
        {"SENTINELFLOW_MAX_PATH_LENGTH": "0"},
        {"SENTINELFLOW_IDENTITY_URL": "ftp://localhost:8001"},
        {"SENTINELFLOW_IDENTITY_RPS_LIMIT": "0"},
        {"SENTINELFLOW_INTERNAL_CONTROL_SECRET": "changeme"},
        {"SENTINELFLOW_IDENTITY_CONTROL_PORT": "8000"},
        {
            "SENTINELFLOW_IDENTITY_CONTROL_PORT": "19100",
            "SENTINELFLOW_WORKER_CONTROL_PORT": "19100",
        },
    ],
)
def test_config_rejects_invalid_values(env):
    with pytest.raises(ValueError):
        GatewayConfig.from_env(env)


def test_registry_loader_and_reload():
    class StubLoader:
        def __init__(self, records):
            self._records = records

        def load(self):
            return self._records

    first = ServiceRecord("identity", "Identity", "http://localhost:8001", "critical", 80.0)
    second = ServiceRecord("query", "Query", "http://localhost:8003", "normal", 100.0)

    reg = ServiceRegistry.from_loader(StubLoader([first]))
    assert reg.get("identity") == first
    assert reg.get("query") is None

    reg.reload_from_loader(StubLoader([second]))
    assert reg.get("identity") is None
    assert reg.get("query") == second
