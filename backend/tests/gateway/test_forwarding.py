import asyncio

import httpx
import pytest

from app.gateway.errors import (
    GatewayError,
    UPSTREAM_CONNECTION_FAILED,
    UPSTREAM_TIMEOUT,
)
from app.gateway.forwarding import create_async_client, forward_request


def test_forward_preserves_method_query_body_and_strips_hop_by_hop():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["count"] = captured.get("count", 0) + 1
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["raw_path"] = request.url.raw_path
        captured["body"] = request.content
        captured["headers"] = dict(request.headers)
        return httpx.Response(
            201,
            content=b'{"ok":true}',
            headers=[
                ("Content-Type", "application/json"),
                ("Connection", "keep-alive, X-Custom-Hop"),
                ("Keep-Alive", "timeout=5"),
                ("X-Custom-Hop", "drop-me"),
                ("X-Downstream", "keep-me"),
            ],
        )

    async def run():
        async with create_async_client(
            timeout_seconds=3.0, transport=httpx.MockTransport(handler)
        ) as client:
            return await forward_request(
                client,
                method="POST",
                target_url="http://localhost:8002/stub?a=1&b=%2F",
                headers=[
                    ("Host", "evil.example"),
                    ("Connection", "X-Client-Hop"),
                    ("X-Client-Hop", "drop"),
                    ("Proxy-Authorization", "secret"),
                    ("Authorization", "Bearer tok"),
                    ("Content-Type", "application/json"),
                ],
                body=b'{"x":42}',
                request_id="11111111-1111-4111-8111-111111111111",
                include_request_id=True,
            )

    resp = asyncio.run(run())
    assert captured["count"] == 1
    assert captured["method"] == "POST"
    assert captured["url"] == "http://localhost:8002/stub?a=1&b=%2F"
    assert captured["raw_path"] == b"/stub?a=1&b=%2F"
    assert captured["body"] == b'{"x":42}'
    assert captured["headers"]["host"] == "localhost:8002"
    assert captured["headers"]["authorization"] == "Bearer tok"
    assert captured["headers"]["x-request-id"] == "11111111-1111-4111-8111-111111111111"
    for dropped in ("connection", "x-client-hop", "proxy-authorization"):
        assert dropped not in captured["headers"]

    resp_header_names = {k.lower() for k, _v in resp.headers}
    assert "x-downstream" in resp_header_names
    assert "x-request-id" in resp_header_names
    assert "connection" not in resp_header_names
    assert "keep-alive" not in resp_header_names
    assert "x-custom-hop" not in resp_header_names
    assert resp.status_code == 201
    assert resp.body == b'{"ok":true}'


def test_forward_returns_downstream_5xx_without_retry():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, content=b"downstream overloaded")

    async def run():
        async with create_async_client(transport=httpx.MockTransport(handler)) as client:
            return await forward_request(
                client,
                method="GET",
                target_url="http://localhost:8001/stub",
                headers={},
                body=b"",
                request_id="req-1",
                include_request_id=False,
            )

    resp = asyncio.run(run())
    assert calls == 1
    assert resp.status_code == 503
    assert resp.body == b"downstream overloaded"
    assert all(k.lower() != "x-request-id" for k, _v in resp.headers)


def test_forward_maps_connect_error_to_502_single_attempt():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ConnectError("connection refused", request=request)

    async def run():
        async with create_async_client(transport=httpx.MockTransport(handler)) as client:
            await forward_request(
                client,
                method="GET",
                target_url="http://localhost:8001/stub",
                headers={},
                body=b"",
                request_id="req-1",
            )

    with pytest.raises(GatewayError) as ei:
        asyncio.run(run())
    assert calls == 1
    assert (ei.value.status_code, ei.value.code, ei.value.outcome) == (
        502,
        UPSTREAM_CONNECTION_FAILED,
        "failed",
    )


def test_forward_maps_timeout_to_504_single_attempt():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("timed out", request=request)

    async def run():
        async with create_async_client(transport=httpx.MockTransport(handler)) as client:
            await forward_request(
                client,
                method="GET",
                target_url="http://localhost:8001/stub",
                headers={},
                body=b"",
                request_id="req-1",
            )

    with pytest.raises(GatewayError) as ei:
        asyncio.run(run())
    assert calls == 1
    assert (ei.value.status_code, ei.value.code, ei.value.outcome) == (
        504,
        UPSTREAM_TIMEOUT,
        "failed",
    )


@pytest.mark.parametrize(
    "downstream_path,query,expected_raw_path,expected_query",
    [
        ("/items/./details", "", b"/items/./details", b""),
        (
            "/items/./details",
            "a=1&b=%2F&next=/x/./y",
            b"/items/./details?a=1&b=%2F&next=/x/./y",
            b"a=1&b=%2F&next=/x/./y",
        ),
        ("/items//details", "", b"/items//details", b""),
        ("/items//details", "q=1", b"/items//details?q=1", b"q=1"),
        ("/%252e%252e/private", "", b"/%252e%252e/private", b""),
        (
            "/%252e%252e/private",
            "k=%252f",
            b"/%252e%252e/private?k=%252f",
            b"k=%252f",
        ),
    ],
)
def test_forward_preserves_approved_raw_paths_and_separates_query(
    downstream_path: str,
    query: str,
    expected_raw_path: bytes,
    expected_query: bytes,
):
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["raw_path"] = request.url.raw_path
        captured["query"] = request.url.query
        captured["body"] = request.content
        captured["headers"] = dict(request.headers)
        return httpx.Response(200, content=b"ok")

    target_url = f"http://127.0.0.1:8001{downstream_path}"
    if query:
        target_url += f"?{query}"

    async def run():
        async with create_async_client(
            timeout_seconds=3.0, transport=httpx.MockTransport(handler)
        ) as client:
            return await forward_request(
                client,
                method="POST",
                target_url=target_url,
                headers={"X-Custom": "val"},
                body=b'{"check":true}',
                request_id="22222222-2222-4222-8222-222222222222",
                include_request_id=True,
            )

    resp = asyncio.run(run())
    assert resp.status_code == 200
    assert captured["method"] == "POST"
    assert captured["raw_path"] == expected_raw_path
    assert captured["query"] == expected_query
    assert captured["body"] == b'{"check":true}'
    assert captured["headers"]["x-custom"] == "val"
    assert captured["headers"]["x-request-id"] == "22222222-2222-4222-8222-222222222222"
