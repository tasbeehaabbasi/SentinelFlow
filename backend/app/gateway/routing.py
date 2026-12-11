"""Data-plane route resolution (GATEWAY_ROUTE_CONTRACT.md section 4, # PENDING APPROVAL).

Pure functions, no I/O. The caller passes the RAW (still percent-encoded) path,
without the query string. The downstream path is validated, never decoded or
rewritten, and forwarded verbatim. The destination host comes only from the
registry.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import unquote

from .config import PENDING_DATA_PLANE_PREFIX, PENDING_MAX_PATH_LENGTH
from .errors import GatewayError, METHOD_NOT_ALLOWED, ROUTE_NOT_FOUND, SERVICE_UNAVAILABLE
from .registry import ServiceRecord, ServiceRegistry

GATEWAY_PREFIX = PENDING_DATA_PLANE_PREFIX  # PENDING APPROVAL
SUPPORTED_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
DEFAULT_MAX_PATH_LENGTH = PENDING_MAX_PATH_LENGTH  # PENDING APPROVAL

_BAD_ESCAPE = re.compile(r"%(?![0-9A-Fa-f]{2})")
_FORBIDDEN_ESCAPES = ("%2f", "%5c", "%00")


@dataclass(frozen=True)
class ResolvedRoute:
    service: ServiceRecord
    downstream_path: str  # always starts with "/"


def _path_is_valid(path: str, max_length: int) -> bool:
    if len(path) > max_length:
        return False
    if "\x00" in path or "\\" in path:
        return False
    lowered = path.lower()
    if any(esc in lowered for esc in _FORBIDDEN_ESCAPES):
        return False
    if _BAD_ESCAPE.search(path):  # malformed percent escape
        return False
    for segment in path.split("/"):
        # Decode once, for inspection only (no double decoding).
        if unquote(segment) == "..":
            return False
    return True


def resolve_route(
    raw_path: str,
    method: str,
    registry: ServiceRegistry,
    max_path_length: int = DEFAULT_MAX_PATH_LENGTH,
    prefix: str = GATEWAY_PREFIX,
) -> ResolvedRoute:
    """Apply resolution rules 1-6 in contract order; raise GatewayError on failure."""
    # 1. Namespace.
    if not raw_path.startswith(prefix):
        raise GatewayError(ROUTE_NOT_FOUND)
    # 2. Extract serviceKey (exact, case-sensitive).
    key, sep, tail = raw_path[len(prefix) :].partition("/")
    downstream = "/" + tail if sep else "/"
    service: Optional[ServiceRecord] = registry.get(key) if key else None
    # 3. Unknown key.
    if service is None:
        raise GatewayError(ROUTE_NOT_FOUND)
    # 4. Disabled service.
    if not service.enabled:
        raise GatewayError(SERVICE_UNAVAILABLE, service_key=service.key)
    # 5. Method.
    if method not in SUPPORTED_METHODS:
        raise GatewayError(METHOD_NOT_ALLOWED, service_key=service.key)
    # 6. Downstream path.
    if not _path_is_valid(downstream, max_path_length):
        raise GatewayError(ROUTE_NOT_FOUND, service_key=service.key)
    return ResolvedRoute(service=service, downstream_path=downstream)


def build_target_url(route: ResolvedRoute, query_string: str = "") -> str:
    """Rule 7: registry baseUrl + downstream path + original query string."""
    url = route.service.base_url + route.downstream_path
    return url + "?" + query_string if query_string else url
