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
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx
import pytest
import uvicorn

from app.gateway.config import GatewayConfig
from app.gateway.forwarding import _preserve_raw_path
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
    response_status: int = 200
    response_body: Optional[bytes] = None
    response_headers: List[Tuple[bytes, bytes]] = field(default_factory=list)
    delay_seconds: float = 0.0

    def clear(self) -> None:
        self.requests.clear()
        self.response_status = 200
        self.response_body = None
        self.response_headers = []
        self.delay_seconds = 0.0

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

        if self.delay_seconds > 0:
            import asyncio

            await asyncio.sleep(self.delay_seconds)

        req_id = recorded.header_value("x-request-id")
        if self.response_body is not None:
            payload = self.response_body
        else:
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
        if self.response_headers:
            resp_headers.extend(self.response_headers)
        if req_id is not None:
            resp_headers.append((b"x-request-id", req_id.encode("latin-1")))

        await send(
            {
                "type": "http.response.start",
                "status": self.response_status,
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
        http_resp = http.client.HTTPResponse(sock, method=method)
        http_resp.begin()
        resp_body = http_resp.read()
        resp_headers = {k.lower(): v for k, v in http_resp.getheaders()}
        return RawHttpResponse(
            status_code=http_resp.status,
            headers=resp_headers,
            body=resp_body,
        )


@pytest.fixture(scope="module")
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
            "/gateway/identity/items/%252e%252e/private",
            b"/items/%252e%252e/private",
            b"",
        ),
        (
            "/gateway/identity/items/.",
            b"/items/.",
            b"",
        ),
        (
            "/gateway/identity/items/./",
            b"/items/./",
            b"",
        ),
        (
            "/gateway/identity",
            b"/",
            b"",
        ),
        (
            "/gateway/identity/",
            b"/",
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
        "/gateway/identity/%2E%2E/secret",
        "/gateway/identity/items%2fdetails",
        "/gateway/identity/items%2Fdetails",
        "/gateway/identity/items%5cdetails",
        "/gateway/identity/items%5Cdetails",
        "/gateway/identity/items\\details",
        "/gateway/identity/items%00details",
        "/gateway/identity/items%zz",
        "/gateway/identity/trailing%",
        "/gateway/identity/" + ("a" * 2048),
        "/gateway/unknown/verify",
        "/identity/verify",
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
    assert envelope["error"]["code"] == "INVALID_ROUTE"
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


def test_real_http_accepts_max_downstream_path_length_2048(live_gateway_and_spy):
    gw_port, spy = live_gateway_and_spy
    spy.clear()

    exact_limit_path = "/" + ("a" * 2047)
    resp = send_raw_http_request(
        port=gw_port,
        method="GET",
        request_target="/gateway/identity" + exact_limit_path,
    )

    assert resp.status_code == 200
    assert len(spy.requests) == 1
    assert spy.requests[0].raw_path == exact_limit_path.encode("ascii")


@pytest.mark.parametrize("method", ["GET", "POST", "PUT", "PATCH", "DELETE"])
def test_real_http_supports_all_approved_methods_and_bodies(
    live_gateway_and_spy,
    method: str,
):
    gw_port, spy = live_gateway_and_spy
    spy.clear()

    payload = b'{"action":"update","n":7}' if method in {"POST", "PUT", "PATCH"} else b""
    resp = send_raw_http_request(
        port=gw_port,
        method=method,
        request_target="/gateway/identity/items/42?verbose=1",
        headers={"Content-Type": "application/json"},
        body=payload,
    )

    assert resp.status_code == 200
    assert len(spy.requests) == 1
    downstream = spy.requests[0]
    assert downstream.method == method
    assert downstream.raw_path == b"/items/42"
    assert downstream.query_string == b"verbose=1"
    assert downstream.body == payload


@pytest.mark.parametrize("method", ["HEAD", "OPTIONS", "TRACE", "CONNECT", "PURGE"])
def test_real_http_rejects_unsupported_methods_before_forwarding(
    live_gateway_and_spy,
    method: str,
):
    gw_port, spy = live_gateway_and_spy
    spy.clear()

    resp = send_raw_http_request(
        port=gw_port,
        method=method,
        request_target="/gateway/identity/verify",
    )

    assert resp.status_code == 405
    assert len(spy.requests) == 0
    header_rid = resp.headers.get("x-request-id")
    assert header_rid is not None
    assert str(uuid.UUID(header_rid)) == header_rid
    if method != "HEAD":
        envelope = resp.json()
        assert envelope["error"]["code"] == "METHOD_NOT_ALLOWED"
        assert envelope["error"]["requestId"] == header_rid


def test_real_http_filters_hop_by_hop_and_client_host_headers(live_gateway_and_spy):
    gw_port, spy = live_gateway_and_spy
    spy.clear()

    raw_request = (
        f"GET /gateway/identity/items/./details HTTP/1.1\r\n"
        f"Host: evil.example:9999\r\n"
        f"Connection: close, X-Custom-Hop\r\n"
        f"X-Custom-Hop: secret-hop\r\n"
        f"Proxy-Authorization: secret-proxy\r\n"
        f"Authorization: Bearer client-token\r\n"
        f"\r\n"
    ).encode("latin-1")

    with socket.create_connection(("127.0.0.1", gw_port), timeout=5.0) as sock:
        sock.sendall(raw_request)
        http_resp = http.client.HTTPResponse(sock)
        http_resp.begin()
        http_resp.read()

    assert http_resp.status == 200
    assert len(spy.requests) == 1
    downstream = spy.requests[0]
    assert downstream.header_value("host") != "evil.example:9999"
    assert downstream.header_value("x-custom-hop") is None
    assert downstream.header_value("proxy-authorization") is None
    assert downstream.header_value("authorization") == "Bearer client-token"


@pytest.mark.parametrize(
    ("status_code", "raw_payload"),
    [
        (404, b'{"detail":"downstream missing"}'),
        (422, b'{"detail":"downstream validation error"}'),
        (503, b'{"serviceKey":"identity","route":"/verify","status":"error"}'),
    ],
)
def test_real_http_preserves_downstream_error_status_and_body_unchanged(
    live_gateway_and_spy,
    status_code: int,
    raw_payload: bytes,
):
    gw_port, spy = live_gateway_and_spy
    spy.clear()
    spy.response_status = status_code
    spy.response_body = raw_payload

    resp = send_raw_http_request(
        port=gw_port,
        method="GET",
        request_target="/gateway/identity/items/./details",
    )

    assert resp.status_code == status_code
    assert resp.body == raw_payload
    assert resp.headers.get("x-request-id") is not None


def test_real_http_does_not_follow_downstream_redirects(live_gateway_and_spy):
    gw_port, spy = live_gateway_and_spy
    spy.clear()
    spy.response_status = 302
    spy.response_body = b""
    spy.response_headers = [(b"location", b"http://127.0.0.1:9999/elsewhere")]

    resp = send_raw_http_request(
        port=gw_port,
        method="GET",
        request_target="/gateway/identity/items/./details",
    )

    assert resp.status_code == 302
    assert resp.headers.get("location") == "http://127.0.0.1:9999/elsewhere"
    assert len(spy.requests) == 1


def test_real_http_transport_failures_map_to_502_and_504_single_attempt():
    # 502 UPSTREAM_CONNECTION_FAILED against an unbound loopback port (default 3.0s timeout
    # allows OS loopback connection-refused RST to arrive before connect timeout).
    closed_sock, closed_port = _bind_ephemeral_socket()
    closed_sock.close()

    cfg_502 = GatewayConfig.from_env(
        {
            "SENTINELFLOW_IDENTITY_URL": f"http://127.0.0.1:{closed_port}",
        }
    )
    gw_502_app = create_app(config=cfg_502)
    with RunningUvicornServer(gw_502_app, readiness_path="/api/v1/health") as gw_502:
        unreachable = send_raw_http_request(
            port=gw_502.port,
            method="POST",
            request_target="/gateway/identity/verify",
        )
        assert unreachable.status_code == 502
        rid_502 = unreachable.headers.get("x-request-id")
        assert rid_502 is not None
        assert unreachable.json()["error"]["code"] == "UPSTREAM_CONNECTION_FAILED"
        assert unreachable.json()["error"]["requestId"] == rid_502

    # 504 UPSTREAM_TIMEOUT against a slow real downstream server (single attempt).
    spy = DownstreamSpy()
    with RunningUvicornServer(spy) as spy_server:
        cfg_504 = GatewayConfig.from_env(
            {
                "SENTINELFLOW_CORE_API_URL": f"http://127.0.0.1:{spy_server.port}",
                "SENTINELFLOW_DOWNSTREAM_TIMEOUT_SECONDS": "0.2",
            }
        )
        gw_504_app = create_app(config=cfg_504)
        with RunningUvicornServer(
            gw_504_app, readiness_path="/api/v1/health"
        ) as gw_504:
            spy.delay_seconds = 0.5
            timed_out = send_raw_http_request(
                port=gw_504.port,
                method="GET",
                request_target="/gateway/core_api/items/./details",
            )
            assert timed_out.status_code == 504
            rid_504 = timed_out.headers.get("x-request-id")
            assert rid_504 is not None
            assert timed_out.json()["error"]["code"] == "UPSTREAM_TIMEOUT"
            assert timed_out.json()["error"]["requestId"] == rid_504
            assert len(spy.requests) == 1


def test_httpx_url_normalization_explains_preserve_raw_path_requirement():
    # Verify on the installed httpx version why _preserve_raw_path is necessary:
    # httpx.URL() and URL.copy_with(raw_path=...) normalize '/./' when scheme/authority exist.
    target = "http://127.0.0.1:8001/items/./details?a=1"
    parsed = httpx.URL(target)
    assert parsed.raw_path == b"/items/details?a=1"
    rebuilt = parsed.copy_with(raw_path=b"/items/./details?a=1")
    assert rebuilt.raw_path == b"/items/details?a=1"

    req = httpx.Request("GET", target)
    _preserve_raw_path(req, target)
    assert req.url.raw_path == b"/items/./details?a=1"
    assert req.url.query == b"a=1"
