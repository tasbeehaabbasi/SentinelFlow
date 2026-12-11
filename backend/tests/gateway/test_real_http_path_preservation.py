"""Real TCP/HTTP integration tests for Gateway raw path preservation (Module 3B.2).

Uses two live Uvicorn servers bound to isolated ephemeral loopback ports:
1. An in-process ASGI spy downstream service recording exact scope["raw_path"],
   scope["query_string"], HTTP method, headers, and body bytes.
2. The actual SentinelFlow Gateway FastAPI app configured to target the spy.

Requests are transmitted over a raw TCP socket with hand-built HTTP/1.1 request
lines so client libraries (such as httpx or TestClient) do not normalize `/./`
before the request reaches the Gateway.
"""
from __future__ import annotations

import http.client
import json
import socket
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import pytest
import uvicorn

from app.gateway.config import GatewayConfig
from app.main import create_app


@dataclass
class RecordedDownstreamRequest:
    method: str
    raw_path: bytes
    path: str
    query_string: bytes
    headers: List[Tuple[str, str]]
    body: bytes

    def header_value(self, name: str) -> Optional[str]:
        target = name.lower()
        for k, v in self.headers:
            if k.lower() == target:
                return v
        return None


@dataclass
class DownstreamSpy:
    """Minimal ASGI downstream app recording wire-level ASGI scope attributes."""

    requests: List[RecordedDownstreamRequest] = field(default_factory=list)

    def clear(self) -> None:
        self.requests.clear()

    async def __call__(self, scope: Dict[str, Any], receive: Any, send: Any) -> None:
        scope_type = scope["type"]
        if scope_type == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope_type != "http":
            return

        chunks: List[bytes] = []
        while True:
            event = await receive()
            if event["type"] == "http.request":
                chunk = event.get("body", b"")
                if chunk:
                    chunks.append(chunk)
                if not event.get("more_body", False):
                    break
            elif event["type"] == "http.disconnect":
                break

        raw_headers = [
            (k.decode("latin-1"), v.decode("latin-1"))
            for k, v in (scope.get("headers") or [])
        ]
        recorded = RecordedDownstreamRequest(
            method=scope["method"],
            raw_path=bytes(scope.get("raw_path") or b""),
            path=scope.get("path", ""),
            query_string=bytes(scope.get("query_string") or b""),
            headers=raw_headers,
            body=b"".join(chunks),
        )
        self.requests.append(recorded)

        req_id = recorded.header_value("x-request-id")
        payload = json.dumps(
            {
                "serviceKey": "identity",
                "route": recorded.raw_path.decode("latin-1"),
                "status": "ok",
                "query": recorded.query_string.decode("latin-1"),
                "requestId": req_id,
            }
        ).encode("utf-8")

        resp_headers: List[Tuple[bytes, bytes]] = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(payload)).encode("ascii")),
        ]
        if req_id is not None:
            resp_headers.append((b"x-request-id", req_id.encode("latin-1")))

        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": resp_headers,
            }
        )
        await send({"type": "http.response.body", "body": payload})


@dataclass
class RawHttpResponse:
    status_code: int
    headers: Dict[str, str]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


def _bind_ephemeral_socket() -> Tuple[socket.socket, int]:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(128)
    port = sock.getsockname()[1]
    return sock, port


class RunningUvicornServer:
    """Manage a real Uvicorn server in a background thread on a pre-bound socket."""

    def __init__(self, app: Any, *, readiness_path: Optional[str] = None) -> None:
        self._app = app
        self._readiness_path = readiness_path
        self._sock, self.port = _bind_ephemeral_socket()
        config = uvicorn.Config(
            app=app,
            host="127.0.0.1",
            port=self.port,
            lifespan="on",
            log_level="warning",
            access_log=False,
        )
        self._server = uvicorn.Server(config)
        self._error: Optional[BaseException] = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        try:
            self._server.run(sockets=[self._sock])
        except BaseException as exc:  # pragma: no cover - surfaced in __enter__
            self._error = exc

    def _wait_ready(self, timeout_seconds: float = 10.0) -> None:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            if self._error is not None:
                raise RuntimeError(f"Uvicorn server failed to start: {self._error}")
            if not self._thread.is_alive():
                raise RuntimeError("Uvicorn server thread exited before becoming ready")
            if self._server.started:
                if self._readiness_path is None:
                    try:
                        with socket.create_connection(("127.0.0.1", self.port), timeout=0.5):
                            return
                    except OSError:
                        pass
                else:
                    try:
                        resp = send_raw_http_request(
                            port=self.port,
                            method="GET",
                            request_target=self._readiness_path,
                        )
                        if resp.status_code == 200:
                            return
                    except OSError:
                        pass
            time.sleep(0.01)
        raise TimeoutError(f"Uvicorn server on 127.0.0.1:{self.port} did not become ready")

    def __enter__(self) -> "RunningUvicornServer":
        self._thread.start()
        self._wait_ready()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5.0)
        try:
            self._sock.close()
        except OSError:
            pass


def send_raw_http_request(
    *,
    port: int,
    method: str,
    request_target: str,
    headers: Optional[Dict[str, str]] = None,
    body: bytes = b"",
    timeout_seconds: float = 5.0,
) -> RawHttpResponse:
    """Transmit an exact raw HTTP/1.1 request-target over TCP without normalization."""
    header_lines = [
        f"{method} {request_target} HTTP/1.1",
        f"Host: 127.0.0.1:{port}",
        "Connection: close",
    ]
    if headers:
        for k, v in headers.items():
            header_lines.append(f"{k}: {v}")
    if body or method in {"POST", "PUT", "PATCH"}:
        header_lines.append(f"Content-Length: {len(body)}")

    raw_request = ("\r\n".join(header_lines) + "\r\n\r\n").encode("latin-1") + body

    with socket.create_connection(("127.0.0.1", port), timeout=timeout_seconds) as sock:
        sock.settimeout(timeout_seconds)
        sock.sendall(raw_request)
        http_resp = http.client.HTTPResponse(sock)
        http_resp.begin()
        resp_body = http_resp.read()
        resp_headers = {k.lower(): v for k, v in http_resp.getheaders()}
        return RawHttpResponse(
            status_code=http_resp.status,
            headers=resp_headers,
            body=resp_body,
        )


@pytest.fixture
def live_gateway_and_spy():
    """Start isolated downstream spy and Gateway Uvicorn servers on loopback ports."""
    spy = DownstreamSpy()
    with RunningUvicornServer(spy) as spy_server:
        cfg = GatewayConfig.from_env(
            {
                "SENTINELFLOW_IDENTITY_URL": f"http://127.0.0.1:{spy_server.port}",
            }
        )
        assert cfg.data_plane_enabled is True
        assert cfg.request_id_header_enabled is True
        gateway_app = create_app(config=cfg)
        with RunningUvicornServer(
            gateway_app, readiness_path="/api/v1/health"
        ) as gw_server:
            yield gw_server.port, spy


@pytest.mark.parametrize(
    ("request_target", "expected_raw_path", "expected_query"),
    [
        (
            "/gateway/identity/items/./details",
            b"/items/./details",
            b"",
        ),
        (
            "/gateway/identity/items//details",
            b"/items//details",
            b"",
        ),
        (
            "/gateway/identity/%252e%252e/private",
            b"/%252e%252e/private",
            b"",
        ),
        (
            "/gateway/identity/items/./details?a=1&b=%2F&next=/x/./y",
            b"/items/./details",
            b"a=1&b=%2F&next=/x/./y",
        ),
        (
            "/gateway/identity/items//details?q=1&b=%2F",
            b"/items//details",
            b"q=1&b=%2F",
        ),
        (
            "/gateway/identity/%252e%252e/private?k=%252f",
            b"/%252e%252e/private",
            b"k=%252f",
        ),
    ],
)
def test_real_http_preserves_approved_raw_paths_and_queries(
    live_gateway_and_spy,
    request_target: str,
    expected_raw_path: bytes,
    expected_query: bytes,
):
    gw_port, spy = live_gateway_and_spy
    spy.clear()

    resp = send_raw_http_request(
        port=gw_port,
        method="GET",
        request_target=request_target,
    )

    assert resp.status_code == 200
    gateway_rid = resp.headers.get("x-request-id")
    assert gateway_rid is not None
    assert uuid.UUID(gateway_rid).version == 4

    assert len(spy.requests) == 1
    downstream = spy.requests[0]
    assert downstream.method == "GET"
    assert downstream.raw_path == expected_raw_path
    assert downstream.query_string == expected_query
    assert downstream.header_value("x-request-id") == gateway_rid

    body = resp.json()
    assert body["status"] == "ok"
    assert body["route"] == expected_raw_path.decode("latin-1")
    assert body["query"] == expected_query.decode("latin-1")


@pytest.mark.parametrize(
    "forbidden_target",
    [
        "/gateway/identity/../admin",
        "/gateway/identity/items/../admin",
        "/gateway/identity/%2e%2e/secret",
        "/gateway/identity/items%2fdetails",
        "/gateway/identity/items%5cdetails",
        "/gateway/identity/items%zz",
        "/gateway/identity/trailing%",
    ],
)
def test_real_http_rejects_forbidden_paths_before_forwarding(
    live_gateway_and_spy,
    forbidden_target: str,
):
    gw_port, spy = live_gateway_and_spy
    spy.clear()

    resp = send_raw_http_request(
        port=gw_port,
        method="GET",
        request_target=forbidden_target,
    )

    assert resp.status_code == 404
    assert len(spy.requests) == 0

    header_rid = resp.headers.get("x-request-id")
    assert header_rid is not None
    assert str(uuid.UUID(header_rid)) == header_rid

    envelope = resp.json()
    assert envelope["error"]["code"] == "ROUTE_NOT_FOUND"
    assert envelope["error"]["requestId"] == header_rid


def test_real_http_forwarding_preserves_request_id_method_body_and_query(
    live_gateway_and_spy,
):
    gw_port, spy = live_gateway_and_spy
    spy.clear()

    client_rid = str(uuid.uuid4())
    payload = b'{"subject":"token-123","nested":"/x/./y"}'
    resp = send_raw_http_request(
        port=gw_port,
        method="POST",
        request_target="/gateway/identity/items/./details?a=1&b=%2F&next=/x/./y",
        headers={
            "X-Request-ID": client_rid,
            "Content-Type": "application/json",
            "X-Trace-Note": "raw-path-check",
        },
        body=payload,
    )

    assert resp.status_code == 200
    assert resp.headers.get("x-request-id") == client_rid
    assert len(spy.requests) == 1

    downstream = spy.requests[0]
    assert downstream.method == "POST"
    assert downstream.raw_path == b"/items/./details"
    assert downstream.query_string == b"a=1&b=%2F&next=/x/./y"
    assert downstream.body == payload
    assert downstream.header_value("x-request-id") == client_rid
    assert downstream.header_value("x-trace-note") == "raw-path-check"

    body = resp.json()
    assert body["requestId"] == client_rid
    assert body["route"] == "/items/./details"
    assert body["query"] == "a=1&b=%2F&next=/x/./y"
