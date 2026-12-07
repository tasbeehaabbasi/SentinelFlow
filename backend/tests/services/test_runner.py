"""Runner helpers and named instances (no servers started)."""
from __future__ import annotations

import socket

from app.services.profiles import CANONICAL_SERVICE_KEYS, load_service_profile
from app.services.runner import build_service_command, port_in_use


def test_port_in_use_detects_listening_socket():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = sock.getsockname()[1]
    try:
        assert port_in_use("127.0.0.1", port) is True
    finally:
        sock.close()
    assert port_in_use("127.0.0.1", port) is False


def test_build_service_command_targets_instance_module():
    cmd = build_service_command(load_service_profile("worker", env={}))
    assert "app.services.instances:worker_app" in cmd
    assert "8004" in cmd
    assert cmd[1:3] == ["-m", "uvicorn"]


def test_instances_expose_all_five_apps():
    from app.services import instances

    assert tuple(instances.APPS) == CANONICAL_SERVICE_KEYS
    for key, app in instances.APPS.items():
        assert app.state.profile.key == key