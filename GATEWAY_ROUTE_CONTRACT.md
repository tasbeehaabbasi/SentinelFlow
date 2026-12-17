# SentinelFlow — Gateway Route Contract

**Document type:** Canonical Gateway data-plane contract.
**Ownership:** Authoritative for Gateway routing, path/method validation, forwarding, request-ID handling, error responses, Token Bucket and priority-queue admission, timeout, and downstream outcome behavior.
**Status:** Canonical Gateway technical contract. The decision record records approval of the fixed `/gateway/` prefix, five service workload paths, canonical `X-Request-ID` correlation rules, and the Gateway error catalogue. This does not grant blanket approval of other Gateway or service details. This document remains the technical reference for Gateway behavior, with `BACKEND_SCHEMA.md` authoritative for API/error-envelope shapes.

---

## 1. Purpose and Scope

The consolidated documents establish:

- The management REST API lives under `/api/v1`, including `/api/v1/services` and `/api/v1/services/{serviceId}`, and the WebSocket endpoint lives at `/api/v1/events` (`BACKEND_SCHEMA.md`).
- Services have exact, case-sensitive registry keys: `identity`, `core_api`, `query`, `worker`, `heavy_compute` (`PRD.md`, `BACKEND_SCHEMA.md`).
- The Gateway separates the **data plane** (proxied traffic) from the **control plane** (dashboard/management API) by namespace.

| Plane | Prefix | Defined in | Used by |
|---|---|---|---|
| Control plane | `/api/v1/*` (REST) and `/api/v1/events` (WebSocket) | `BACKEND_SCHEMA.md` (unchanged) | Dashboard, operators |
| **Data plane** | **`/gateway/{serviceKey}/{downstreamPath}`** | **This document** | Locust, test clients, demo traffic |

---

## 2. Canonical Route and Service Resolution

**Canonical form:**

```text
{METHOD} http://127.0.0.1:8000/gateway/{serviceKey}/{downstreamPath}[?query]
```

- **Gateway base URL:** `http://127.0.0.1:8000`
- **Data-plane prefix:** `/gateway/` (fixed constant; not configurable in v1)
- **Exact, case-sensitive `serviceKey` values:**
  - `identity`
  - `core_api`
  - `query`
  - `worker`
  - `heavy_compute`
- **Registry-only destination resolution:** The Gateway resolves the destination exclusively from the in-memory Service Registry snapshot (`baseUrl`). It must never accept a client-controlled destination host, port, or alternative URL. All five internal service destinations use `http://127.0.0.1:8001` through `http://127.0.0.1:8005`, matching their bind addresses, and service ports remain internal.
- **Unknown service keys:** Return HTTP `404` with `INVALID_ROUTE` (outcome `rejected`).
- **Disabled or unavailable services:** Return HTTP `503` with `SERVICE_UNAVAILABLE` (outcome `rejected`). Never forward to a disabled service.

---

## 3. Route Examples (All Five Services)

| Client request | Resolved service | Forwarded to | Notes |
|---|---|---|---|
| `POST /gateway/identity/verify` | `identity` | `POST <identity baseUrl>/verify` | Approved workload operation |
| `POST /gateway/core_api/process` | `core_api` | `POST <core_api baseUrl>/process` | Approved workload operation |
| `GET /gateway/core_api/items` | `core_api` | `GET <core_api baseUrl>/items` | Approved workload operation |
| `GET /gateway/query/search?q=test` | `query` | `GET <query baseUrl>/search?q=test` | Query string preserved unchanged |
| `POST /gateway/worker/jobs` | `worker` | `POST <worker baseUrl>/jobs` | Approved workload operation |
| `POST /gateway/heavy_compute/compute` | `heavy_compute` | `POST <heavy_compute baseUrl>/compute` | Approved workload operation |
| `GET /gateway/identity` | `identity` | `GET <identity baseUrl>/` | Missing path resolves to `/` |
| `GET /gateway/identity/` | `identity` | `GET <identity baseUrl>/` | Trailing slash resolves to `/` |
| `GET /gateway/core_api/items/./details` | `core_api` | `GET <core_api baseUrl>/items/./details` | Preserved verbatim in v1 |
| `GET /gateway/core_api/items//details` | `core_api` | `GET <core_api baseUrl>/items//details` | Preserved verbatim in v1 |
| `GET /gateway/core_api/items/%252e%252e/private` | `core_api` | `GET <core_api baseUrl>/items/%252e%252e/private` | Preserved verbatim in v1 (known limitation; likewise `/%252e%252e/private`) |
| `HEAD /gateway/identity/verify` | `identity` | not forwarded | **405** `METHOD_NOT_ALLOWED` |
| `GET /gateway/unknown/verify` | none | not forwarded | **404** `INVALID_ROUTE` |
| `GET /identity/verify` | none (not a `/gateway/` route) | not forwarded | **404** `INVALID_ROUTE` |
| `GET /api/v1/services` | not proxied (control plane) | handled by management API | Control plane unaffected |

See `docs/SERVICES_WORKLOAD_CONTRACT.md` for the five service profiles, approved workload operations, and diagnostic endpoints.

---

## 4. Supported HTTP Methods

- **Supported methods:** `GET`, `POST`, `PUT`, `PATCH`, `DELETE`.
- **Unsupported methods:** `HEAD`, `OPTIONS`, `TRACE`, `CONNECT`, and any other HTTP method outside the supported set.
- Unsupported methods return HTTP `405` (`METHOD_NOT_ALLOWED`) using the standard Gateway error envelope (outcome `rejected`) and must **not** be forwarded. *(Supersedes the earlier draft proposal that mapped unsupported methods to `404 INVALID_ROUTE`.)*

---

## 5. Missing Path and Path Validation Rules

### 5.1 Missing path behavior
- `/gateway/identity` resolves downstream path `/`.
- `/gateway/identity/` resolves downstream path `/`.
- `/gateway/identity/verify` resolves downstream path `/verify`.
- Do not substitute a default workload endpoint; forward `/` when no downstream path is supplied.

### 5.2 Path validation
Validation must occur **before** forwarding. Invalid paths return HTTP `404` (`INVALID_ROUTE`, outcome `rejected`).

- **Maximum downstream path length:** `2048` characters, measured on the downstream path only (excluding the `/gateway/` prefix, `serviceKey`, and query string).
- **Reject:**
  - Traversal segments (`..`, inspected via single-pass segment unquoting).
  - Encoded slash (`%2f`, case-insensitive).
  - Encoded backslash (`%5c`, case-insensitive).
  - Null bytes (`%00`, case-insensitive, or literal `\x00`).
  - Literal backslashes (`\`).
  - Malformed percent encoding (any `%` not followed by two hexadecimal digits).
- **Query preservation:** Preserve query parameters unchanged.
- **Verbatim path preservation (v1 edge cases):** As verified in `backend/app/gateway/routing.py` and `backend/app/gateway/forwarding.py` (`_preserve_raw_path` for `httpx>=0.27,<1.0`, verified on `0.29.0`), the Gateway inspects the raw ASGI path once for invalid characters/escapes and `..` segments and forwards `downstream_path` verbatim without rewriting, decoding, or normalizing segments. In v1, the following paths are preserved verbatim without normalization or additional rejection:
  - `/items/./details`
  - `/items//details`
  - `/%252e%252e/private` and `/items/%252e%252e/private`
- **Known limitation (double-encoded traversal):** Double-encoded traversal sequences (such as `%252e%252e`) are not decoded a second time or rejected by the Gateway in v1 and are forwarded verbatim to the downstream service.

---

## 6. Normative Resolution Order

Applied in order as the route-resolution and validation step:

1. **Namespace check:** Path must begin with `/gateway/`. Non-control-plane, non-built-in paths outside `/gateway/` return `404 INVALID_ROUTE`.
2. **Extract `serviceKey`:** First path segment after `/gateway/`. Exact, case-sensitive lookup against the in-memory Service Registry snapshot (no synchronous database query on the request path). Missing downstream path or trailing slash maps to `/`.
3. **Unknown key:** Return `404 INVALID_ROUTE` (outcome `rejected`).
4. **Disabled or unavailable service:** Return `503 SERVICE_UNAVAILABLE` (outcome `rejected`). Never forward.
5. **Method check:** Allow only `GET`, `POST`, `PUT`, `PATCH`, `DELETE`. Reject all other methods with `405 METHOD_NOT_ALLOWED` (outcome `rejected`).
6. **Downstream path validation:** Enforce Section 5.2 rules; invalid paths return `404 INVALID_ROUTE` (outcome `rejected`).
7. **Target URL construction:** Registry `baseUrl` + validated `downstream_path` + original query string. Never use client-supplied `Host` or target URLs.
8. **Admission and forwarding:** Read active in-memory policy snapshot → attempt Token Bucket admission → enqueue in bounded priority queue if needed → single-attempt `httpx` forwarding (3-second timeout, no retries, no redirect following) → record lifecycle outcomes.

The Gateway does not maintain an allow-list of downstream business paths in v1; an unknown path on an enabled service is forwarded and handled by the downstream service.

---

## 7. Approved Request ID (`X-Request-ID`) and Forwarding Rules

### 7.1 Request ID (`X-Request-ID`)
- **HTTP header:** `X-Request-ID`.
- Accept an incoming value only if it is a valid UUID and normalize it to the canonical representation.
- If missing or invalid, the Gateway generates a UUID v4.
- The Gateway manages the canonical ID; do not blindly trust invalid client input.
- Use the same ID throughout the request lifecycle.
- Forward the same `X-Request-ID` to the downstream service.
- Include the same `X-Request-ID` in the Gateway response header.
- Include the same ID in Gateway-generated error envelopes as `error.requestId`.
- Request IDs are correlation metadata only and must never be used as authentication or authorization credentials.
- Downstream services echo the Gateway-provided ID (in response header and workload JSON `requestId` when supplied).

### 7.2 Forwarding and headers
- Preserve the original supported HTTP method.
- Preserve the query string unchanged.
- Preserve the request body byte-for-byte.
- Forward normal end-to-end headers (including `Authorization` if present, without logging or persisting it).
- Filter hop-by-hop headers (`Connection`, `Keep-Alive`, `Transfer-Encoding`, `TE`, `Trailer`, `Upgrade`, `Proxy-Authorization`, `Proxy-Authenticate`) and any headers nominated by `Connection`.
- Filter/ignore the client's `Host` header for destination selection; `httpx` sets `Host` for the registry target.
- Set or replace `X-Request-ID` with the Gateway-managed UUID on both outbound request and Gateway response headers.
- Do not follow downstream redirects (`follow_redirects=False`).
- Do not log or persist request bodies, query strings, authorization headers, or secrets.

---

## 8. Gateway Error Envelope and Downstream Response Handling

### 8.1 Standard Gateway error envelope
All Gateway-generated errors use the exact `BACKEND_SCHEMA.md` §5.5 envelope structure:

```json
{
  "error": {
    "code": "ERROR_CODE",
    "message": "Human-readable explanation.",
    "requestId": "uuid",
    "details": {}
  }
}
```

### 8.2 Approved Gateway error mappings

The approved mappings below use the exact envelope in `BACKEND_SCHEMA.md` §5.5. `BACKEND_SCHEMA.md` remains authoritative for the envelope shape.

| Situation | HTTP | Error code | Outcome |
|---|---:|---|---|
| Invalid request | 400 | `INVALID_REQUEST` | `rejected` |
| Unknown service or invalid path | 404 | `INVALID_ROUTE` | `rejected` |
| Unsupported method | 405 | `METHOD_NOT_ALLOWED` | `rejected` |
| Explicit rate-limit rejection | 429 | `RATE_LIMITED` | `throttled` |
| Disabled/unavailable service | 503 | `SERVICE_UNAVAILABLE` | `rejected` |
| Queue full | 503 | `QUEUE_FULL` | `rejected` |
| Queue wait expired | 429 | `QUEUE_TIMEOUT` | `throttled` |
| Upstream connection failure | 502 | `UPSTREAM_CONNECTION_FAILED` | `failed` |
| Upstream timeout | 504 | `UPSTREAM_TIMEOUT` | `failed` |
| Unexpected internal gateway error | 500 | `INTERNAL_ERROR` | `failed` |

Responses must never expose stack traces, internal URLs, or raw exception text or sensitive internal details.

### 8.3 Downstream response handling
- **Do not wrap downstream HTTP responses in the Gateway error envelope.** Forward downstream HTTP status and response body unchanged (filtering hop-by-hop headers and setting `X-Request-ID`).
- **Downstream 4xx responses:** Count as completed forwarding events (`forwarded`) and do **not** count toward `errorRate`.
- **Downstream 5xx responses:** Count as completed forwarding events (`forwarded`) and **do** count toward `errorRate`.
- **Connection/timeout failures before receiving a downstream response:** Record outcome as `failed` (`502 UPSTREAM_CONNECTION_FAILED` or `504 UPSTREAM_TIMEOUT`).
- **Automatic retries:** Disabled in v1.

---

## 9. Token Bucket, Priority Queue, and Downstream Timeout

### 9.1 Token Bucket
- One Token Bucket per service.
- Refill rate equals that service's active rate limit in tokens per second.
- Capacity equals one second of the active limit (`capacity = refill_rate = active_rate_limit`).
- Consume one token when admitted for forwarding, including after dequeue (never when first queued).
- Use monotonic time for refill calculations.
- Apply rate/capacity updates atomically and clamp existing tokens to the new capacity.
- Tokens must never be negative or exceed capacity.

### 9.2 Bounded global priority queue
- One bounded global priority queue across all services.
- **Global capacity:** `200` waiting requests.
- **Per-service maximum:** `50` queued requests per service.
- **Maximum waiting time:** `2` seconds (`2.0` s).
- **Priority order:** `critical`, then `normal`, then `background`; FIFO within each priority.
- Priority is obtained exclusively from trusted service configuration (Service Registry), never from client input or route-level overrides.
- **No priority aging in v1.**
- **No dynamic queue-capacity changes in v1.**
- **No queue enable/disable configuration toggle in v1.**
- Queued requests are recorded as `queued` only after retention and are **not** counted as `forwarded` until actually forwarded.
- Dequeued requests consume their Token Bucket token when dequeued for forwarding.
- Remove cancelled or client-disconnected requests where supported.
- Queue timeout returns HTTP `429` (`QUEUE_TIMEOUT`, outcome `throttled`). An explicit rate-limit rejection returns `429 RATE_LIMITED`.
- Queue full returns HTTP `503` (`QUEUE_FULL`, outcome `rejected`).

### 9.3 Downstream timeout and retries
- **Default downstream timeout:** `3` seconds (`3.0` s).
- **Connection failure:** `502 UPSTREAM_CONNECTION_FAILED` (`failed`).
- **Timeout:** `504 UPSTREAM_TIMEOUT` (`failed`).
- **Automatic retries:** Disabled.
- **Redirect following:** Disabled.

---

## 10. Boundaries and Non-Goals

- **Diagnostic endpoints are not workload traffic:** Monitoring probes call each service's `healthEndpoint`, `metricsEndpoint`, and `/status` directly at its registered `baseUrl` so probes never consume tokens or enter the queue.
- **Experiment traffic must use the Gateway data plane:** Locust targets `http://127.0.0.1:8000/gateway/{serviceKey}/...` using the six approved workload operations in `docs/SERVICES_WORKLOAD_CONTRACT.md` (not generic `/work` routes and never direct service ports `8001`–`8005`).
- **The dashboard uses only `/api/v1`:** It never calls `/gateway/...`.
- **Gateway-routed `/health`, `/metrics`, or `/status`** (e.g., `/gateway/identity/health`) are not special-cased; they are ordinary requests subject to normal admission. Locust scenarios must not target them.
- **No new database fields or persisted bodies/queries:** `serviceKey` maps to `services.key`. Do not log or persist request bodies, query strings, authorization headers, or secrets.
- **Packet Tracer is unaffected:** It remains a separate networking demonstration.

---

## 11. Required Tests

Both unit/mocked-transport tests and **real HTTP Gateway-to-service integration tests** are required before Gateway integration is considered complete.

| # | Test | Expected |
|---|---|---|
| R1 | Valid key for each of the five services using approved workload operations | Forwarded to the correct `baseUrl`; downstream response returned unchanged |
| R2 | Query string and body (`POST` / `PUT` / `PATCH`) | Forwarded byte-for-byte unchanged to the downstream service |
| R3 | `/gateway/{key}` and `/gateway/{key}/` | Both resolve to downstream path `/` without substituting a workload path |
| R4 | Unknown service key | `404 INVALID_ROUTE`, standard envelope, outcome `rejected` |
| R5 | Request outside `/gateway/` (e.g. `/identity/verify`) | `404 INVALID_ROUTE`, standard envelope |
| R6 | Disabled service | `503 SERVICE_UNAVAILABLE`, outcome `rejected`, nothing forwarded |
| R7 | Unsupported method (`HEAD`, `OPTIONS`, `TRACE`, `CONNECT`, etc.) | `405 METHOD_NOT_ALLOWED`, standard envelope, outcome `rejected`, nothing forwarded |
| R8 | Path > 2048 chars or containing `..`, `%2f`, `%5c`, `%00`, `\`, or malformed `%` | `404 INVALID_ROUTE`, standard envelope, nothing forwarded |
| R9 | Client-supplied `Host` or target URL in path/headers | Ignored; target host always comes from Service Registry |
| R10 | `/api/v1/*` and `/api/v1/events` | Unaffected; never proxied |
| R11 | `X-Request-ID` valid UUID / invalid UUID / missing | Valid UUID preserved; invalid/missing replaced with UUID v4; propagated downstream, in response header, and in error `requestId` |
| R12 | Throttled (`429`), queue-full (`503`), `502`, `504`, downstream 4xx (`forwarded`, not `errorRate`), downstream 5xx (`forwarded`, in `errorRate`), no redirects, no retries | Approved Gateway error codes/statuses and downstream outcome/metric semantics as specified in this contract |
| R13 | Real HTTP Gateway-to-service integration tests across all five running services | Real HTTP forwarding, Token Bucket, queue, timeout, and diagnostic isolation verified end-to-end |

Actual test results must be reported only from observed runs.

---

## 12. Resolved Decisions and Implementation Alignment Notes

The decision record `docs/decisions/2026-12-17-gateway-workload-contract.md` records approval of the fixed `/gateway/` prefix, five service workload paths, canonical `X-Request-ID` correlation rules, and the Gateway error catalogue. These approvals do not constitute approval of every original Gateway decision or follow-up alignment detail. Their technical definitions and any separately recorded status remain in this contract; do not infer blanket approval beyond the listed decisions.

1. **Known limitation — double-encoded traversal:** Because v1 preserves `/%252e%252e/private` and `/items/%252e%252e/private` verbatim without secondary decoding, double-encoded traversal is passed through to downstream unchanged; any future strict rejection/normalization requires an explicit contract update.
2. **Codebase alignment completed (Module 1–3):** `backend/app/gateway/config.py` and `.env.example` enable `data_plane_enabled` and `request_id_header_enabled` by default with `127.0.0.1:8001`–`8005` service URLs; `backend/app/gateway/routing.py` and `errors.py` map unsupported methods to `405 METHOD_NOT_ALLOWED`; `backend/app/main.py` mounts `/gateway/{downstream_path:path}` via a method-agnostic ASGI wrapper (`methods=None`); `backend/app/gateway/forwarding.py` preserves unnormalized raw paths via `_preserve_raw_path()` for `httpx>=0.27,<1.0` (verified on `0.29.0`); and real TCP/HTTP integration tests in `backend/tests/gateway/test_real_http_path_preservation.py` and `backend/tests/gateway/test_real_http_services_integration.py` verify the contract across all five running services.
