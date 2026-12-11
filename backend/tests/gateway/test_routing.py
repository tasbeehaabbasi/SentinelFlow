import pytest

from app.gateway.errors import GatewayError
from app.gateway.registry import ServiceRegistry
from app.gateway.routing import build_target_url, resolve_route

KEYS = {
    "identity": 8001, "core_api": 8002, "query": 8003,
    "worker": 8004, "heavy_compute": 8005,
}


@pytest.fixture
def reg():
    return ServiceRegistry.from_defaults()


def fail(reg, path, method="GET", **kw):
    with pytest.raises(GatewayError) as ei:
        resolve_route(path, method, reg, **kw)
    return ei.value


@pytest.mark.parametrize("key,port", KEYS.items())
def test_r1_each_service_resolves(reg, key, port):
    r = resolve_route("/gateway/%s/items" % key, "GET", reg)
    assert r.service.key == key
    assert build_target_url(r) == "http://127.0.0.1:%d/items" % port


def test_r2_query_string_preserved(reg):
    r = resolve_route("/gateway/core_api/x", "POST", reg)
    assert build_target_url(r, "a=1&b=%2F") == "http://127.0.0.1:8002/x?a=1&b=%2F"


@pytest.mark.parametrize("p", ["/gateway/identity", "/gateway/identity/"])
def test_r3_no_path_and_trailing_slash(reg, p):
    assert resolve_route(p, "GET", reg).downstream_path == "/"


@pytest.mark.parametrize("p", ["/gateway/unknown/x", "/gateway/Identity/x", "/gateway//x", "/gateway/"])
def test_r4_unknown_key_404(reg, p):
    e = fail(reg, p)
    assert (e.status_code, e.code, e.outcome) == (404, "ROUTE_NOT_FOUND", "rejected")


@pytest.mark.parametrize("p", ["/identity/x", "/api/v1/services", "/gateway", "/gatewayx/identity"])
def test_r5_outside_namespace_404(reg, p):
    assert fail(reg, p).status_code == 404


def test_r6_disabled_service_503(reg):
    reg.set_enabled("worker", False)
    e = fail(reg, "/gateway/worker/x")
    assert (e.status_code, e.code, e.outcome) == (503, "SERVICE_UNAVAILABLE", "rejected")


@pytest.mark.parametrize(
    "m",
    ["TRACE", "HEAD", "OPTIONS", "CONNECT", "PURGE", "CUSTOM", "get", "post"],
)
def test_r7_unsupported_method_405(reg, m):
    e = fail(reg, "/gateway/identity/x", m)
    assert (e.status_code, e.code, e.outcome, e.service_key) == (
        405,
        "METHOD_NOT_ALLOWED",
        "rejected",
        "identity",
    )


@pytest.mark.parametrize("m", ["GET", "POST", "PUT", "PATCH", "DELETE"])
def test_supported_methods(reg, m):
    assert resolve_route("/gateway/identity/x", m, reg).service.key == "identity"


@pytest.mark.parametrize("p", [
    "/gateway/identity/../admin",
    "/gateway/identity/a/..",
    "/gateway/identity/%2e%2e/x",
    "/gateway/identity/%2E%2E/x",
    "/gateway/identity/a%2fb",
    "/gateway/identity/a%2Fb",
    "/gateway/identity/a%5cb",
    "/gateway/identity/a\\b",
    "/gateway/identity/a\x00b",
    "/gateway/identity/a%00b",
    "/gateway/identity/bad%zz",
    "/gateway/identity/trailing%",
])
def test_r8_unsafe_paths_404(reg, p):
    e = fail(reg, p)
    assert (e.status_code, e.outcome) == (404, "rejected")


def test_double_encoded_not_decoded_twice_but_forwarded_verbatim(reg):
    r = resolve_route("/gateway/identity/%252e%252e/x", "GET", reg)
    assert r.downstream_path == "/%252e%252e/x"


def test_dots_in_names_ok(reg):
    assert resolve_route("/gateway/identity/a..b/.hidden", "GET", reg).downstream_path == "/a..b/.hidden"


def test_max_length(reg):
    ok = "/" + "a" * 2047
    assert resolve_route("/gateway/identity" + ok, "GET", reg).downstream_path == ok
    assert fail(reg, "/gateway/identity/" + "a" * 2048).status_code == 404
    assert fail(reg, "/gateway/identity/abcd", max_path_length=4).status_code == 404


def test_r9_host_always_from_registry(reg):
    r = resolve_route("/gateway/identity/http://evil.example/x", "GET", reg)
    assert build_target_url(r).startswith("http://127.0.0.1:8001/")
    r = resolve_route("/gateway/identity//evil.example/x", "GET", reg)
    assert build_target_url(r).startswith("http://127.0.0.1:8001/")


def test_disabled_checked_before_method_and_path(reg):
    reg.set_enabled("query", False)
    e = fail(reg, "/gateway/query/../x", "TRACE")
    assert (e.status_code, e.code, e.outcome, e.service_key) == (
        503,
        "SERVICE_UNAVAILABLE",
        "rejected",
        "query",
    )


@pytest.mark.parametrize("m", ["TRACE", "CONNECT", "CUSTOM"])
def test_unknown_service_precedes_unsupported_method(reg, m):
    e = fail(reg, "/gateway/unknown/verify", m)
    assert (e.status_code, e.code, e.outcome, e.service_key) == (
        404,
        "ROUTE_NOT_FOUND",
        "rejected",
        None,
    )


def test_unsupported_method_precedes_invalid_path(reg):
    e = fail(reg, "/gateway/identity/../secret", "CONNECT")
    assert (e.status_code, e.code, e.outcome, e.service_key) == (
        405,
        "METHOD_NOT_ALLOWED",
        "rejected",
        "identity",
    )
