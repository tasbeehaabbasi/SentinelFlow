"""Single-attempt downstream HTTP forwarding with httpx (Member 1).

Uses one shared httpx.AsyncClient, explicit downstream timeout (default 3.0 s),
and zero retries. Filters hop-by-hop headers and Host, preserves method/query/body,
and never logs or stores bodies, query strings, Authorization headers, or secrets.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Mapping, Optional, Tuple
from urllib.parse import urlsplit

import httpx

from .config import DEFAULT_DOWNSTREAM_TIMEOUT_SECONDS
from .errors import map_exception_to_gateway_error
from .request_id import REQUEST_ID_HEADER

HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "transfer-encoding",
        "te",
        "trailer",
        "upgrade",
        "proxy-authorization",
        "proxy-authenticate",
    }
)


@dataclass(frozen=True)
class ForwardedResponse:
    status_code: int
    headers: List[Tuple[str, str]]
    body: bytes


def create_async_client(
    timeout_seconds: float = DEFAULT_DOWNSTREAM_TIMEOUT_SECONDS,
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> httpx.AsyncClient:
    """Create the shared AsyncClient with explicit timeout and redirects disabled."""
    kwargs: Dict[str, object] = {
        "timeout": httpx.Timeout(timeout_seconds),
        "follow_redirects": False,
    }
    if transport is not None:
        kwargs["transport"] = transport
    client = httpx.AsyncClient(**kwargs)  # type: ignore[arg-type]
    # Remove httpx's default hop-by-hop Connection header so the gateway does not
    # emit client/default hop-by-hop Connection headers downstream.
    client.headers.pop("connection", None)
    return client


def _connection_nominated_headers(headers: Iterable[Tuple[str, str]]) -> frozenset[str]:
    nominated: set[str] = set()
    for name, value in headers:
        if name.lower() == "connection":
            for token in value.split(","):
                stripped = token.strip().lower()
                if stripped:
                    nominated.add(stripped)
    return frozenset(nominated)


def filter_request_headers(
    incoming_headers: Mapping[str, str] | Iterable[Tuple[str, str]],
    request_id: str,
    request_id_header: str = REQUEST_ID_HEADER,
    include_request_id: bool = True,
) -> List[Tuple[str, str]]:
    """Strip hop-by-hop headers and Host; optionally set request ID header."""
    pairs = (
        list(incoming_headers.items())
        if isinstance(incoming_headers, Mapping)
        else list(incoming_headers)
    )
    extra_hop = _connection_nominated_headers(pairs)
    req_id_lower = request_id_header.lower()
    filtered: List[Tuple[str, str]] = []
    for name, value in pairs:
        lower = name.lower()
        if lower in HOP_BY_HOP_HEADERS or lower in extra_hop or lower == "host":
            continue
        if include_request_id and lower == req_id_lower:
            continue
        filtered.append((name, value))
    if include_request_id:
        filtered.append((request_id_header, request_id))
    return filtered


def filter_response_headers(
    downstream_headers: Iterable[Tuple[str, str]],
    request_id: str,
    request_id_header: str = REQUEST_ID_HEADER,
    include_request_id: bool = True,
) -> List[Tuple[str, str]]:
    """Strip hop-by-hop headers (and stale content-length) from downstream response."""
    pairs = list(downstream_headers)
    extra_hop = _connection_nominated_headers(pairs)
    req_id_lower = request_id_header.lower()
    filtered: List[Tuple[str, str]] = []
    for name, value in pairs:
        lower = name.lower()
        if lower in HOP_BY_HOP_HEADERS or lower in extra_hop or lower == "content-length":
            continue
        if include_request_id and lower == req_id_lower:
            continue
        filtered.append((name, value))
    if include_request_id:
        filtered.append((request_id_header, request_id))
    return filtered


def _preserve_raw_path(request: httpx.Request, target_url: str) -> None:
    """Restore unnormalized path segments (e.g. '/./') stripped by httpx.URL.

    In httpx 0.29.0 (pinned in pyproject.toml as `httpx>=0.27,<1.0`), both
    `httpx.URL(target_url)` and `URL.copy_with(raw_path=...)` call
    `httpx._urlparse.urlparse()`, which unconditionally runs RFC 3986
    `normalize_path()` whenever a scheme or authority is present. Updating
    `ParseResult.path` directly on `request.url._uri_reference` preserves the
    validated raw path without decoding, re-encoding, or altering the separated
    query string.
    """
    original_path = urlsplit(target_url).path
    if original_path and request.url._uri_reference.path != original_path:
        request.url._uri_reference = request.url._uri_reference._replace(
            path=original_path
        )


async def forward_request(
    client: httpx.AsyncClient,
    *,
    method: str,
    target_url: str,
    headers: Mapping[str, str] | Iterable[Tuple[str, str]],
    body: bytes,
    request_id: str,
    request_id_header: str = REQUEST_ID_HEADER,
    include_request_id: bool = True,
) -> ForwardedResponse:
    """Forward one request attempt without retries; map transport errors to GatewayError."""
    outbound_headers = filter_request_headers(
        headers,
        request_id=request_id,
        request_id_header=request_id_header,
        include_request_id=include_request_id,
    )
    try:
        request = client.build_request(
            method=method,
            url=target_url,
            headers=outbound_headers,
            content=body,
        )
        _preserve_raw_path(request, target_url)
        response = await client.send(request)
    except httpx.HTTPError as exc:
        raise map_exception_to_gateway_error(exc) from exc

    response_headers = filter_response_headers(
        response.headers.multi_items(),
        request_id=request_id,
        request_id_header=request_id_header,
        include_request_id=include_request_id,
    )
    return ForwardedResponse(
        status_code=response.status_code,
        headers=response_headers,
        body=response.content,
    )
