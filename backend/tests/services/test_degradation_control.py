"""Unit and loopback-socket tests for ServiceSimulator leases and InternalControlServer."""
from __future__ import annotations

import asyncio
import json
import socket
from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.services.control import (
    MAX_CONTROL_MESSAGE_BYTES,
    PROTOCOL_VERSION,
    InternalControlServer,
    build_signed_control_payload,
    validate_control_secret,
)
from app.services.factory import create_service_app
from app.services.profiles import DEFAULT_SERVICE_PROFILES, load_all_service_profiles
from app.services.simulation import ServiceSimulator

_VALID_SECRET = "sflow_ctrl_9f82b71c4a0d55e1a9f0c44b2c71d8a3"


def _sim(key: str = "heavy_compute", **overrides) -> ServiceSimulator:
    values = {"latency_jitter_ms": 0.0, "base_error_rate": 0.0, "random_seed": 7}
    values.update(overrides)
    return ServiceSimulator(replace(DEFAULT_SERVICE_PROFILES[key], **values))


def test_control_secret_validation_and_port_collision_checks():
    for bad in (None, "", "   ", "short", "changeme", "replace-with-random-secret"):
        with pytest.raises(ValueError, match="SENTINELFLOW_INTERNAL_CONTROL_SECRET"):
            validate_control_secret(bad)
    assert validate_control_secret(_VALID_SECRET) == _VALID_SECRET

    # Control port collision detection
    with pytest.raises(ValueError, match="collision"):
        load_all_service_profiles(
            {
                "SENTINELFLOW_IDENTITY_CONTROL_PORT": "8002",
            }
        )
    with pytest.raises(ValueError, match="collision"):
        load_all_service_profiles(
            {
                "SENTINELFLOW_IDENTITY_CONTROL_PORT": "9100",
                "SENTINELFLOW_WORKER_CONTROL_PORT": "9100",
            }
        )


def test_simulator_leases_preserve_healthy_static_degraded_and_runtime_override():
    # 1. Healthy -> degraded -> healthy
    sim_healthy = _sim("heavy_compute", degraded=False)
    exp_a = str(uuid4())
    exp_b = str(uuid4())
    res_act = sim_healthy.activate_experiment_degradation(exp_a)
    assert res_act["ok"] is True and res_act["degradationActive"] is True
    assert sim_healthy.get_status_snapshot()["degradationActive"] is True

    # Duplicate activation is idempotent and does not alter previous state
    res_dup = sim_healthy.activate_experiment_degradation(exp_a)
    assert res_dup["ok"] is True and res_dup["alreadyActive"] is True

    # Conflicting experiment rejected
    res_conflict = sim_healthy.activate_experiment_degradation(exp_b)
    assert res_conflict["ok"] is False and res_conflict["code"] == "LEASE_CONFLICT"

    # Wrong experiment cannot restore
    res_wrong_restore = sim_healthy.restore_experiment_degradation(exp_b)
    assert res_wrong_restore["ok"] is False and res_wrong_restore["code"] == "LEASE_CONFLICT"
    assert sim_healthy.get_status_snapshot()["degradationActive"] is True

    # Owner restores healthy state, and repeat restore is idempotent
    res_restored = sim_healthy.restore_experiment_degradation(exp_a)
    assert res_restored["ok"] is True and res_restored["degradationActive"] is False
    assert sim_healthy.get_status_snapshot()["degradationActive"] is False
    res_restored_again = sim_healthy.restore_experiment_degradation(exp_a)
    assert res_restored_again["ok"] is True and res_restored_again["alreadyRestored"] is True

    # 2. Already statically degraded service preserves degraded=True after restoration
    sim_static = _sim("worker", degraded=True)
    assert sim_static.get_status_snapshot()["degradationActive"] is True
    sim_static.activate_experiment_degradation(exp_a)
    assert sim_static.get_status_snapshot()["degradationActive"] is True
    restored_static = sim_static.restore_experiment_degradation(exp_a)
    assert restored_static["ok"] is True and restored_static["degradationActive"] is True
    assert sim_static.get_status_snapshot()["degradationActive"] is True
    assert sim_static.get_degradation_lease_state()["runtimeOverride"] is None

    # 3. Existing runtime override (False or True) is restored exactly
    sim_override = _sim("query", degraded=True)
    sim_override.set_runtime_degraded(False)
    assert sim_override.get_status_snapshot()["degradationActive"] is False
    sim_override.activate_experiment_degradation(exp_a)
    assert sim_override.get_status_snapshot()["degradationActive"] is True
    sim_override.restore_experiment_degradation(exp_a)
    assert sim_override.get_status_snapshot()["degradationActive"] is False
    assert sim_override.get_degradation_lease_state()["runtimeOverride"] is False


@pytest.mark.asyncio
async def test_internal_control_server_loopback_protocol_auth_and_validation():
    sim = _sim("heavy_compute", degraded=False)
    server = InternalControlServer(
        simulator=sim,
        service_key="heavy_compute",
        control_port=0,
        control_secret=_VALID_SECRET,
        io_timeout_seconds=1.0,
    )
    port = await server.start()
    try:
        assert server.host == "127.0.0.1"
        assert server.is_running is True

        async def send_raw(raw: bytes) -> dict:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            try:
                writer.write(raw)
                await writer.drain()
                line = await reader.readline()
                return json.loads(line.decode("utf-8"))
            finally:
                writer.close()
                await writer.wait_closed()

        exp_id = str(uuid4())
        # Valid get_state -> activate -> restore
        get_msg = build_signed_control_payload(
            _VALID_SECRET,
            action="get_state",
            service_key="heavy_compute",
            experiment_id=None,
            nonce="n1",
        )
        r_state = await send_raw((json.dumps(get_msg) + "\n").encode("utf-8"))
        assert r_state["ok"] is True and r_state["state"]["degradationActive"] is False

        act_msg = build_signed_control_payload(
            _VALID_SECRET,
            action="activate",
            service_key="heavy_compute",
            experiment_id=exp_id,
            nonce="n2",
        )
        r_act = await send_raw((json.dumps(act_msg) + "\n").encode("utf-8"))
        assert r_act["ok"] is True and r_act["degradationActive"] is True

        # Wrong secret rejected (UNAUTHORIZED)
        bad_auth = build_signed_control_payload(
            "wrong_secret_000000000000000000",
            action="restore",
            service_key="heavy_compute",
            experiment_id=exp_id,
            nonce="n3",
        )
        r_unauth = await send_raw((json.dumps(bad_auth) + "\n").encode("utf-8"))
        assert r_unauth["ok"] is False and r_unauth["code"] == "UNAUTHORIZED"
        assert sim.get_status_snapshot()["degradationActive"] is True

        # Malformed JSON
        r_json = await send_raw(b"{broken-json\n")
        assert r_json["ok"] is False and r_json["code"] == "INVALID_JSON"

        # Oversized message
        r_big = await send_raw(b"{" + b"a" * (MAX_CONTROL_MESSAGE_BYTES + 32) + b"}\n")
        assert r_big["ok"] is False and r_big["code"] == "MESSAGE_TOO_LARGE"

        # Invalid protocol version
        bad_ver = dict(act_msg, version=99)
        r_ver = await send_raw((json.dumps(bad_ver) + "\n").encode("utf-8"))
        assert r_ver["ok"] is False and r_ver["code"] == "UNSUPPORTED_VERSION"

        # Unsupported action (e.g. arbitrary code/exec rejected)
        bad_act = build_signed_control_payload(
            _VALID_SECRET,
            action="exec_shell",
            service_key="heavy_compute",
            experiment_id=exp_id,
            nonce="n4",
        )
        r_action = await send_raw((json.dumps(bad_act) + "\n").encode("utf-8"))
        assert r_action["ok"] is False and r_action["code"] == "UNSUPPORTED_ACTION"

        # Service mismatch
        bad_svc = build_signed_control_payload(
            _VALID_SECRET,
            action="restore",
            service_key="identity",
            experiment_id=exp_id,
            nonce="n5",
        )
        r_svc = await send_raw((json.dumps(bad_svc) + "\n").encode("utf-8"))
        assert r_svc["ok"] is False and r_svc["code"] == "SERVICE_MISMATCH"

        # Restore with valid signature
        rest_msg = build_signed_control_payload(
            _VALID_SECRET,
            action="restore",
            service_key="heavy_compute",
            experiment_id=exp_id,
            nonce="n6",
        )
        r_rest = await send_raw((json.dumps(rest_msg) + "\n").encode("utf-8"))
        assert r_rest["ok"] is True and r_rest["degradationActive"] is False
        assert r_rest["version"] == PROTOCOL_VERSION
    finally:
        await server.stop()
    assert server.is_running is False


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_factory_lifespan_fails_closed_when_control_enabled_without_secret(monkeypatch):
    monkeypatch.delenv("SENTINELFLOW_INTERNAL_CONTROL_SECRET", raising=False)
    prof = replace(DEFAULT_SERVICE_PROFILES["heavy_compute"], control_port=_free_port())
    app = create_service_app(prof, enable_control_server=True)
    with pytest.raises(ValueError, match="SENTINELFLOW_INTERNAL_CONTROL_SECRET"):
        with TestClient(app):
            pass


def test_factory_lifespan_starts_and_stops_control_listener_with_no_http_control_route():
    prof = replace(DEFAULT_SERVICE_PROFILES["heavy_compute"], control_port=_free_port())
    app = create_service_app(prof, control_secret=_VALID_SECRET, enable_control_server=True)
    paths = {getattr(r, "path", "") for r in app.routes}
    assert all("degrad" not in p and "control" not in p for p in paths)
    with TestClient(app) as client:
        assert app.state.control_server is not None
        assert app.state.control_server.is_running is True
        assert app.state.control_server.port == prof.control_port
        assert client.get("/health").status_code == 200
    assert app.state.control_server.is_running is False


def test_control_server_rejects_invalid_config_and_missing_port_without_assert():
    sim = _sim("heavy_compute")
    for bad_timeout in (0, -1.0, float("nan"), True):
        with pytest.raises(ValueError, match="io_timeout_seconds"):
            InternalControlServer(
                simulator=sim,
                service_key="heavy_compute",
                control_port=0,
                control_secret=_VALID_SECRET,
                io_timeout_seconds=bad_timeout,  # type: ignore[arg-type]
            )
    for bad_size in (100, 100000, True):
        with pytest.raises(ValueError, match="max_message_bytes"):
            InternalControlServer(
                simulator=sim,
                service_key="heavy_compute",
                control_port=0,
                control_secret=_VALID_SECRET,
                max_message_bytes=bad_size,  # type: ignore[arg-type]
            )
    prof_no_port = replace(DEFAULT_SERVICE_PROFILES["heavy_compute"])
    object.__setattr__(prof_no_port, "control_port", None)
    app = create_service_app(prof_no_port, control_secret=_VALID_SECRET, enable_control_server=True)
    with pytest.raises(ValueError, match="control_port"):
        with TestClient(app):
            pass


@pytest.mark.asyncio
async def test_control_server_replay_protection_ttl_bounds_and_concurrency():
    now = [100.0]
    sim = _sim("heavy_compute")
    server = InternalControlServer(
        simulator=sim,
        service_key="heavy_compute",
        control_port=0,
        control_secret=_VALID_SECRET,
        nonce_ttl_seconds=10.0,
        max_nonce_entries=2,
        monotonic_clock=lambda: now[0],
    )
    port = await server.start()
    try:
        async def send_msg(payload: dict) -> dict:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            try:
                writer.write((json.dumps(payload) + "\n").encode("utf-8"))
                await writer.drain()
                return json.loads((await reader.readline()).decode("utf-8"))
            finally:
                writer.close()
                await writer.wait_closed()

        exp_id = str(uuid4())
        msg1 = build_signed_control_payload(
            _VALID_SECRET,
            action="activate",
            service_key="heavy_compute",
            experiment_id=exp_id,
            nonce="nonce-1",
        )
        # First valid command succeeds; exact replay is rejected.
        r1 = await send_msg(msg1)
        assert r1["ok"] is True
        r_dup = await send_msg(msg1)
        assert r_dup["ok"] is False and r_dup["code"] == "REPLAY_DETECTED"

        # Concurrent replay attempts: at most one succeeds.
        msg_conc = build_signed_control_payload(
            _VALID_SECRET,
            action="get_state",
            service_key="heavy_compute",
            experiment_id=None,
            nonce="nonce-conc",
        )
        res_conc = await asyncio.gather(send_msg(msg_conc), send_msg(msg_conc))
        oks = [r["ok"] for r in res_conc]
        codes = [r.get("code") for r in res_conc]
        assert oks.count(True) == 1
        assert codes.count("REPLAY_DETECTED") == 1

        # Bounded cache (max_nonce_entries=2): inserting a 3rd nonce evicts the oldest ("nonce-1").
        msg_third = build_signed_control_payload(
            _VALID_SECRET,
            action="get_state",
            service_key="heavy_compute",
            experiment_id=None,
            nonce="nonce-third",
        )
        assert (await send_msg(msg_third))["ok"] is True
        assert len(server._seen_nonces) <= 2

        # Unknown JSON fields + bool/float version + invalid UUID + invalid nonce.
        msg_extra = dict(msg_conc, extra="nope")
        assert (await send_msg(msg_extra))["code"] == "INVALID_MESSAGE"
        assert (await send_msg(dict(msg1, version=True)))["code"] == "UNSUPPORTED_VERSION"
        assert (await send_msg(dict(msg1, version=1.0)))["code"] == "UNSUPPORTED_VERSION"
        assert (await send_msg(dict(msg1, experimentId="not-a-uuid")))["code"] == "INVALID_EXPERIMENT_ID"
        assert (await send_msg(dict(msg1, nonce="bad\nnonce")))["code"] == "UNAUTHORIZED"

        # After TTL expires, old nonce is pruned cleanly.
        now[0] = 115.0
        r_after_ttl = await send_msg(msg1)
        assert r_after_ttl["ok"] is True
    finally:
        await server.stop()


def test_scheduled_degradation_continues_advancing_during_experiment_lease():
    now = [0.0]
    prof = replace(
        DEFAULT_SERVICE_PROFILES["heavy_compute"],
        degraded=False,
        degrade_after_seconds=10.0,
        degrade_duration_seconds=15.0,
        degrade_repeat=False,
        latency_jitter_ms=0.0,
        base_error_rate=0.0,
    )
    sim = ServiceSimulator(prof, monotonic_clock=lambda: now[0])

    # Arm scheduled degradation with first workload at t=0.0 -> waiting until t=10.0.
    plan0 = sim.begin_workload_request()
    sim.complete_workload_request(duration_ms=10.0, is_error=False)
    assert plan0.degraded_active is False

    now[0] = 5.0
    exp_id = str(uuid4())
    sim.activate_experiment_degradation(exp_id)
    assert sim.get_status_snapshot()["degradationActive"] is True

    # Schedule crosses t=10.0 while lease is held -> enters "degraded" in real time.
    now[0] = 12.0
    res_restore = sim.restore_experiment_degradation(exp_id)
    assert res_restore["ok"] is True
    # Effective state reflects actual current schedule ("degraded"), not forced healthy!
    assert sim.get_status_snapshot()["degradationActive"] is True
    assert sim.get_degradation_lease_state()["scheduleState"] == "degraded"

    # Repeated restore does not reset or alter the advancing schedule.
    sim.restore_experiment_degradation(exp_id)
    assert sim.get_status_snapshot()["degradationActive"] is True

    # At t=26.0 (> 10 + 15), schedule transitions to "recovered" automatically.
    now[0] = 26.0
    assert sim.get_status_snapshot()["degradationActive"] is False
    assert sim.get_degradation_lease_state()["scheduleState"] == "recovered"
