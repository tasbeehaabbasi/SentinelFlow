"""Internal authenticated loopback control channel for simulated services.

Exposes a non-HTTP, newline-delimited JSON protocol bound strictly to
`127.0.0.1` inside each service process's FastAPI lifespan. Supports only
three typed commands (`get_state`, `activate`, `restore`) authenticated via
HMAC-SHA256 using an explicitly configured shared secret.
"""
from __future__ import annotations

import asyncio
from collections import OrderedDict
import contextlib
import hashlib
import hmac
import json
import logging
import math
import threading
import time
from typing import Any, Callable, Dict, Mapping, Optional, Set, Tuple
from uuid import UUID

logger = logging.getLogger(__name__)

CONTROL_HOST = "127.0.0.1"
PROTOCOL_VERSION = 1
MAX_CONTROL_MESSAGE_BYTES = 4096
MAX_CONFIGURED_MESSAGE_BYTES = 65536
DEFAULT_CONTROL_IO_TIMEOUT_SECONDS = 2.0
MIN_CONTROL_SECRET_LENGTH = 16
DEFAULT_NONCE_TTL_SECONDS = 300.0
DEFAULT_MAX_NONCE_CACHE_SIZE = 4096

SUPPORTED_CONTROL_ACTIONS = frozenset({"get_state", "activate", "restore"})
_ALLOWED_REQUEST_KEYS = frozenset(
    {"version", "action", "serviceKey", "experimentId", "nonce", "signature"}
)
_DISALLOWED_PLACEHOLDER_SECRETS = frozenset(
    {
        "changeme",
        "default",
        "password",
        "secret",
        "sentinelflow",
        "sentinelflow-secret",
        "test-secret",
        "replace-with-random-secret",
    }
)


def validate_control_secret(secret: Optional[str]) -> str:
    """Validate an explicit internal control shared secret (fail closed)."""
    if not isinstance(secret, str) or not secret.strip():
        raise ValueError(
            "SENTINELFLOW_INTERNAL_CONTROL_SECRET must be configured with a non-empty random secret."
        )
    cleaned = secret.strip()
    if len(cleaned) < MIN_CONTROL_SECRET_LENGTH:
        raise ValueError(
            f"SENTINELFLOW_INTERNAL_CONTROL_SECRET must be at least {MIN_CONTROL_SECRET_LENGTH} characters."
        )
    lowered = cleaned.lower()
    if lowered in _DISALLOWED_PLACEHOLDER_SECRETS or lowered.startswith("replace-with-"):
        raise ValueError(
            "SENTINELFLOW_INTERNAL_CONTROL_SECRET must not use a placeholder or predictable value."
        )
    return cleaned


def sign_control_command(
    secret: str,
    *,
    version: int,
    action: str,
    service_key: str,
    experiment_id: Optional[str],
    nonce: str,
) -> str:
    """Compute canonical HMAC-SHA256 hex signature for one control command."""
    canonical = f"{version}:{action}:{service_key}:{experiment_id or ''}:{nonce}".encode(
        "utf-8"
    )
    return hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()


def build_signed_control_payload(
    secret: str,
    *,
    action: str,
    service_key: str,
    experiment_id: Optional[str],
    nonce: str,
    version: int = PROTOCOL_VERSION,
) -> Dict[str, Any]:
    """Build a signed JSON-serializable control request dictionary."""
    checked_secret = validate_control_secret(secret)
    exp_str = str(UUID(str(experiment_id))) if experiment_id is not None else None
    signature = sign_control_command(
        checked_secret,
        version=version,
        action=action,
        service_key=service_key,
        experiment_id=exp_str,
        nonce=nonce,
    )
    return {
        "version": version,
        "action": action,
        "serviceKey": service_key,
        "experimentId": exp_str,
        "nonce": nonce,
        "signature": signature,
    }


def _error_response(code: str, error: str) -> Dict[str, Any]:
    return {
        "version": PROTOCOL_VERSION,
        "ok": False,
        "code": code,
        "error": error,
    }


class InternalControlServer:
    """Asyncio loopback TCP JSON-line server guarding `ServiceSimulator` leases."""

    def __init__(
        self,
        *,
        simulator: Any,
        service_key: str,
        control_port: int,
        control_secret: str,
        io_timeout_seconds: float = DEFAULT_CONTROL_IO_TIMEOUT_SECONDS,
        max_message_bytes: int = MAX_CONTROL_MESSAGE_BYTES,
        nonce_ttl_seconds: float = DEFAULT_NONCE_TTL_SECONDS,
        max_nonce_entries: int = DEFAULT_MAX_NONCE_CACHE_SIZE,
        monotonic_clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not isinstance(service_key, str) or not service_key.strip():
            raise ValueError("service_key must be non-empty")
        if isinstance(control_port, bool) or not isinstance(control_port, int) or not (0 <= control_port <= 65535):
            raise ValueError("control_port must be between 0 and 65535")
        if (
            isinstance(io_timeout_seconds, bool)
            or not isinstance(io_timeout_seconds, (int, float))
            or not math.isfinite(float(io_timeout_seconds))
            or float(io_timeout_seconds) <= 0.0
        ):
            raise ValueError("io_timeout_seconds must be finite and > 0")
        if (
            isinstance(max_message_bytes, bool)
            or not isinstance(max_message_bytes, int)
            or not (256 <= max_message_bytes <= MAX_CONFIGURED_MESSAGE_BYTES)
        ):
            raise ValueError(
                f"max_message_bytes must be between 256 and {MAX_CONFIGURED_MESSAGE_BYTES}"
            )
        if (
            isinstance(nonce_ttl_seconds, bool)
            or not isinstance(nonce_ttl_seconds, (int, float))
            or not math.isfinite(float(nonce_ttl_seconds))
            or float(nonce_ttl_seconds) <= 0.0
        ):
            raise ValueError("nonce_ttl_seconds must be finite and > 0")
        if (
            isinstance(max_nonce_entries, bool)
            or not isinstance(max_nonce_entries, int)
            or max_nonce_entries < 1
        ):
            raise ValueError("max_nonce_entries must be >= 1")
        self._simulator = simulator
        self._service_key = service_key
        self._requested_port = control_port
        self._secret = validate_control_secret(control_secret)
        self._io_timeout = float(io_timeout_seconds)
        self._max_message_bytes = int(max_message_bytes)
        self._nonce_ttl_seconds = float(nonce_ttl_seconds)
        self._max_nonce_entries = int(max_nonce_entries)
        self._monotonic = monotonic_clock
        self._nonce_lock = threading.Lock()
        self._seen_nonces: "OrderedDict[Tuple[str, str, str], float]" = OrderedDict()
        self._server: Optional[asyncio.AbstractServer] = None
        self._bound_port: Optional[int] = None
        self._client_tasks: Set[asyncio.Task[None]] = set()
        self._lock = asyncio.Lock()

    @property
    def host(self) -> str:
        return CONTROL_HOST

    @property
    def port(self) -> Optional[int]:
        return self._bound_port

    @property
    def is_running(self) -> bool:
        return self._server is not None and self._server.is_serving()

    async def start(self) -> int:
        """Start listening exclusively on `127.0.0.1` and return bound port."""
        async with self._lock:
            if self._server is not None:
                assert self._bound_port is not None
                return self._bound_port
            server = await asyncio.start_server(
                self._handle_connection,
                host=CONTROL_HOST,
                port=self._requested_port,
                limit=self._max_message_bytes + 64,
            )
            sock = server.sockets[0]
            self._bound_port = int(sock.getsockname()[1])
            self._server = server
            return self._bound_port

    async def stop(self) -> None:
        """Stop accepting connections, cancel active handlers, and close cleanly."""
        async with self._lock:
            server = self._server
            self._server = None
            self._bound_port = None
            tasks = list(self._client_tasks)
            self._client_tasks.clear()

        if server is not None:
            server.close()
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if server is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(server.wait_closed(), timeout=self._io_timeout)

    async def _handle_connection(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        current = asyncio.current_task()
        if current is not None:
            self._client_tasks.add(current)
        try:
            await self._process_single_request(reader, writer)
        finally:
            if current is not None:
                self._client_tasks.discard(current)
            with contextlib.suppress(Exception):
                writer.close()
                await asyncio.wait_for(writer.wait_closed(), timeout=self._io_timeout)

    async def _process_single_request(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            raw_line = await asyncio.wait_for(
                reader.readuntil(b"\n"), timeout=self._io_timeout
            )
        except asyncio.IncompleteReadError as exc:
            if not exc.partial:
                return
            raw_line = exc.partial
        except asyncio.LimitOverrunError:
            await self._send_json(
                writer, _error_response("MESSAGE_TOO_LARGE", "Control message exceeds limit.")
            )
            return
        except (asyncio.TimeoutError, TimeoutError):
            await self._send_json(
                writer, _error_response("READ_TIMEOUT", "Control read timed out.")
            )
            return
        except (ConnectionError, OSError, asyncio.CancelledError):
            return

        if len(raw_line) > self._max_message_bytes:
            await self._send_json(
                writer, _error_response("MESSAGE_TOO_LARGE", "Control message exceeds limit.")
            )
            return

        response = self.handle_raw_message(raw_line)
        await self._send_json(writer, response)

    async def _send_json(self, writer: asyncio.StreamWriter, payload: Dict[str, Any]) -> None:
        encoded = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            writer.write(encoded)
            await asyncio.wait_for(writer.drain(), timeout=self._io_timeout)
        except (asyncio.TimeoutError, TimeoutError, ConnectionError, OSError):
            pass

    def handle_raw_message(self, raw_bytes: bytes) -> Dict[str, Any]:
        """Parse, authenticate, validate, and dispatch one control command."""
        try:
            decoded = raw_bytes.decode("utf-8").strip()
            msg = json.loads(decoded)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return _error_response("INVALID_JSON", "Malformed JSON control message.")

        if not isinstance(msg, dict):
            return _error_response("INVALID_MESSAGE", "Control message must be a JSON object.")

        unknown_keys = set(msg.keys()) - _ALLOWED_REQUEST_KEYS
        if unknown_keys:
            return _error_response("INVALID_MESSAGE", "Unsupported fields in control message.")

        version = msg.get("version")
        if isinstance(version, bool) or not isinstance(version, int) or version != PROTOCOL_VERSION:
            return _error_response("UNSUPPORTED_VERSION", "Unsupported control protocol version.")

        action = msg.get("action")
        if not isinstance(action, str) or action not in SUPPORTED_CONTROL_ACTIONS:
            return _error_response("UNSUPPORTED_ACTION", "Unsupported control action.")

        service_key = msg.get("serviceKey")
        if not isinstance(service_key, str) or service_key != self._service_key:
            return _error_response("SERVICE_MISMATCH", "Target service identity mismatch.")

        raw_exp_id = msg.get("experimentId")
        normalized_exp_id: Optional[str] = None
        if action in {"activate", "restore"}:
            if not isinstance(raw_exp_id, str) or not raw_exp_id.strip():
                return _error_response("INVALID_EXPERIMENT_ID", "experimentId UUID is required.")
            try:
                normalized_exp_id = str(UUID(raw_exp_id.strip()))
            except ValueError:
                return _error_response("INVALID_EXPERIMENT_ID", "experimentId must be a valid UUID.")
        elif raw_exp_id is not None:
            if not isinstance(raw_exp_id, str) or not raw_exp_id.strip():
                return _error_response("INVALID_EXPERIMENT_ID", "experimentId must be a valid UUID.")
            try:
                normalized_exp_id = str(UUID(raw_exp_id.strip()))
            except ValueError:
                return _error_response("INVALID_EXPERIMENT_ID", "experimentId must be a valid UUID.")

        nonce = msg.get("nonce")
        signature = msg.get("signature")
        if (
            not isinstance(nonce, str)
            or not nonce.strip()
            or len(nonce) > 128
            or any(ord(ch) < 32 for ch in nonce)
            or not isinstance(signature, str)
            or not signature
        ):
            return _error_response("UNAUTHORIZED", "Missing authentication signature.")

        expected_sig = sign_control_command(
            self._secret,
            version=PROTOCOL_VERSION,
            action=action,
            service_key=service_key,
            experiment_id=normalized_exp_id,
            nonce=nonce,
        )
        if not hmac.compare_digest(signature.lower(), expected_sig):
            return _error_response("UNAUTHORIZED", "Unauthorized control command.")

        if not self._record_nonce_if_fresh(service_key=service_key, action=action, nonce=nonce):
            return _error_response("REPLAY_DETECTED", "Control command nonce has already been used.")

        if action == "get_state":
            state = self._simulator.get_degradation_lease_state()
            return {"version": PROTOCOL_VERSION, "ok": True, "action": "get_state", "state": state}

        assert normalized_exp_id is not None
        if action == "activate":
            res = self._simulator.activate_experiment_degradation(normalized_exp_id)
        else:
            res = self._simulator.restore_experiment_degradation(normalized_exp_id)

        payload = dict(res)
        payload["version"] = PROTOCOL_VERSION
        return payload

    def _record_nonce_if_fresh(self, *, service_key: str, action: str, nonce: str) -> bool:
        """Atomically reject duplicate nonces and keep the bounded replay store pruned."""
        now_mono = self._monotonic()
        cache_key = (service_key, action, nonce)
        with self._nonce_lock:
            while self._seen_nonces:
                oldest_key, expires_at = next(iter(self._seen_nonces.items()))
                if expires_at > now_mono:
                    break
                self._seen_nonces.pop(oldest_key)
            if cache_key in self._seen_nonces:
                return False
            while len(self._seen_nonces) >= self._max_nonce_entries:
                self._seen_nonces.popitem(last=False)
            self._seen_nonces[cache_key] = now_mono + self._nonce_ttl_seconds
            return True
