# SentinelFlow — Gateway Route Contract (Addendum)

**Document type:** Standalone addendum. It does not modify `AGENTS.md`, `PRD.md`, `TRD.md`, `APP_FLOW.md`, `BACKEND_SCHEMA.md`, or `IMPLEMENTATION_PLAN.md`.
**Resolves:** The undefined client-request-to-service route format (e.g. `/identity/...` vs `/api/identity/...` vs `/services/identity/...`).
**Status:** **PROPOSED — requires team approval before implementation.** Until approved, coding agents must not implement it (per `AGENTS.md`: do not invent endpoints or silently resolve documentation gaps). Once approved, the Member 1 gateway work, Member 3 Locust/monitoring work, and tests should treat this file as the route baseline.

---

## 1. The Gap

The existing documents define:

- The gateway runs at `http://localhost:8000` (`TRD.md`).
- Services have stable keys: `identity`, `core_api`, `query`, `worker`, `heavy_compute` (`PRD.md`, `BACKEND_SCHEMA.md`).
- The gateway must "validate method/path and resolve the target from the registry" and return 404 for unknown routes (`TRD.md` §6.1, `APP_FLOW.md` §4, `AGENTS.md` §8).
- The management REST API lives under `/api/v1`, including `/api/v1/services` and `/api/v1/services/{serviceId}` (`BACKEND_SCHEMA.md`).

They do **not** define what URL a client (Locust, a test, a demo user) sends to reach a service through the gateway. This matters because two of the obvious candidates collide with existing contracts:

| Candidate | Problem |
|---|---|
| `/services/identity/...` | Reads as a sibling of the `/api/v1/services` management endpoints; `services` already means "registry records," not "proxied traffic." |
| `/api/identity/...` | Lives inside the `/api` namespace that `BACKEND_SCHEMA.md` reserves for the dashboard control plane; a service key could shadow or be confused with a management resource. |
| `/identity/...` | Top-level catch-all conflicts with FastAPI built-ins (`/docs`, `/openapi.json`) and any future top-level route; every new gateway route would have to avoid all five service keys. |

## 2. Decision

Separate the **data plane** (proxied traffic) from the **control plane** (dashboard/management API) by namespace.

| Plane | Prefix | Defined in | Used by |
|---|---|---|---|
| Control plane | `/api/v1/*` (REST) and `/api/v1/events` (WebSocket) | `BACKEND_SCHEMA.md` (unchanged) | Dashboard, operators |
| **Data plane** | **`/gateway/{serviceKey}/{downstreamPath}`** | **This document** | Locust, test clients, demo traffic |

**Canonical form**

```
{METHOD} http://localhost:8000/gateway/{serviceKey}/{downstreamPath}[?query]
```

`serviceKey` is the registry `key` (`identity`, `core_api`, `query`, `worker`, `heavy_compute`). It is the only routing input. The remainder is forwarded to the service unchanged.

**Why `/gateway/`:** it is unambiguous, does not overlap `/api/v1`, leaves FastAPI defaults untouched, and makes experiment traffic easy to identify in logs and Locust files. The path segment is a fixed constant (`gateway`), not configurable in v1.

## 3. Examples

| Client request | Resolved service | Forwarded to |
|---|---|---|
| `GET /gateway/identity/` | `identity` | `GET http://localhost:8001/` |
| `GET /gateway/identity/<path>?a=1` | `identity` | `GET http://localhost:8001/<path>?a=1` |
| `POST /gateway/core_api/<path>` | `core_api` | `POST http://localhost:8002/<path>` |
| `GET /gateway/query/<path>` | `query` | `GET http://localhost:8003/<path>` |
| `GET /gateway/heavy_compute/<path>` | `heavy_compute` | `GET http://localhost:8005/<path>` |
| `GET /gateway/unknown/<path>` | none | **404** `ROUTE_NOT_FOUND` |
| `GET /identity/<path>` | none (not a gateway route) | **404** `ROUTE_NOT_FOUND` |
| `GET /api/v1/services` | not proxied (control plane) | handled by management API |

`<path>` is intentionally a placeholder. The existing documents define only `/health` and `/metrics` for simulated services; the business paths each simulated service exposes are **not defined** and are an open item (Section 9).

## 4. Resolution Rules (Normative)

Applied in this order as the "validate method/path and resolve target" step of the request lifecycle:

1. **Namespace check.** The path must begin with `/gateway/`. Anything else that is not a control-plane route or a FastAPI built-in is an unknown route → 404.
2. **Extract `serviceKey`.** It is the first path segment after `/gateway/`. Matching is exact and case-sensitive against the in-memory registry snapshot (no database query on the request path). `/gateway/identity` and `/gateway/identity/` are both valid and map to downstream path `/`.
3. **Unknown key → 404.** Standard error envelope, HTTP 404, outcome `rejected`.
4. **Disabled or unavailable service → 503.** Standard error envelope, HTTP 503, outcome `rejected`. A disabled service is never forwarded to.
5. **Method check.** Supported methods are `GET`, `POST`, `PUT`, `PATCH`, `DELETE`. Any other method is treated as an unsupported route → 404 (this avoids introducing a new documented status code).
6. **Downstream path validation.** Reject (404, `rejected`) paths containing `..` segments, encoded slashes (`%2f`, `%5c`), backslashes, null bytes, or a total length above a configured limit. The path is otherwise forwarded verbatim; the gateway does not rewrite, strip, or add segments.
7. **Build the target URL** as the registry `baseUrl` + the downstream path + the original query string. The destination host is **always** taken from the registry, never from the client request (no client-controlled destinations).
8. Continue with the existing lifecycle: active-policy snapshot → Token Bucket → queue (if needed) → single forward with the 3-second timeout → 502/504 mapping. **No lifecycle step, status code, bound, or outcome enum is changed by this document.**

The gateway does not maintain an allow-list of downstream business paths in v1; an unknown path inside a valid service is the service's decision. The resulting downstream response is returned as `forwarded` per the existing outcome rules.

## 5. Forwarding Details

- **Method, query string, and body** are forwarded unchanged (bodies are never stored or logged).
- **Hop-by-hop headers** (`Connection`, `Keep-Alive`, `Transfer-Encoding`, `TE`, `Trailer`, `Upgrade`, `Proxy-Authorization`, `Proxy-Authenticate`) and `Host` are not forwarded; the HTTP client sets `Host` for the target.
- **Request/correlation ID:** `APP_FLOW.md` requires the gateway to "generate/propagate" an ID but does not name the header. **Proposed:** `X-Request-ID`. If the client supplies a valid UUID it is propagated, otherwise the gateway generates one. The same value is forwarded downstream, returned in the response header, and used as `requestId` in error envelopes. Requires approval (Section 9).
- **Priority** is determined only from the service's configured priority (registry), exactly as `AGENTS.md` §9 requires. The route format introduces **no** route-level priority, client priority header, or per-request override.
- **Authorization/credentials** are forwarded as end-to-end headers if present but are never logged or persisted.

## 6. Error Responses

Errors use the existing envelope from `BACKEND_SCHEMA.md` §5.5. Status codes are only those already documented.

| Condition | HTTP | Outcome | Proposed `error.code` |
|---|---|---|---|
| Unknown service key, wrong namespace, unsupported method, or invalid path | 404 | `rejected` | `ROUTE_NOT_FOUND` |
| Service disabled or unavailable | 503 | `rejected` | `SERVICE_UNAVAILABLE` |
| No token and wait deadline expired | 429 | `throttled` | `RATE_LIMITED` |
| Queue full (global 200 / per-service 50) | 503 | `rejected` | `QUEUE_FULL` |
| Downstream connection failure | 502 | `failed` | `DOWNSTREAM_UNREACHABLE` |
| Downstream timeout (3 s) | 504 | `failed` | `DOWNSTREAM_TIMEOUT` |

`BACKEND_SCHEMA.md` shows one example code only (`EXPERIMENT_ALREADY_RUNNING`) and does not define a code list, so the `error.code` values above are **proposed names**, subject to approval. Responses must never expose stack traces, internal URLs, or raw exception text.

## 7. Boundaries and Non-Goals

- **Monitoring and health checks do not use the gateway route.** The monitoring component polls each service's `healthEndpoint` / `metricsEndpoint` directly at its `baseUrl`, so probes never consume tokens or enter the queue.
- **Experiment traffic must use the gateway route.** Locust targets `http://localhost:8000/gateway/{serviceKey}/...` through a single configurable gateway base URL. Direct service ports (8001–8005) are for monitoring and local debugging only; traffic sent directly to them bypasses rate limiting and invalidates experiment results.
- **The dashboard uses only `/api/v1`.** It never calls `/gateway/...`.
- **Gateway-routed `/health` and `/metrics`** (e.g. `/gateway/identity/health`) are not special-cased: they are ordinary requests subject to normal admission. Locust scenarios should not target them.
- **No new endpoints, database fields, enums, thresholds, or algorithms** are introduced. The service key is not a new field; it is the existing `services.key`. No path or query string is added to persisted data. If a request record ever includes a path, it must exclude query strings (which may carry secrets) and must follow the "no request bodies or secrets" rule.
- **Packet Tracer is unaffected.** It remains a separate demonstration and does not execute these routes.

## 8. Required Tests (Once Approved)

| # | Test | Expected |
|---|---|---|
| R1 | Valid key for each of the five services, GET | Forwarded to the correct `baseUrl`; downstream response returned |
| R2 | Query string and body (POST) | Forwarded unchanged to the downstream service |
| R3 | `/gateway/{key}` and `/gateway/{key}/` | Both resolve; downstream path `/` |
| R4 | Unknown service key | 404, error envelope, outcome `rejected` |
| R5 | Request outside `/gateway/` (e.g. `/identity/x`) | 404, error envelope |
| R6 | Disabled service | 503, outcome `rejected`, nothing forwarded |
| R7 | Unsupported method (e.g. `TRACE`) | 404, error envelope |
| R8 | Path with `..`, `%2f`, backslash, null byte | 404, nothing forwarded |
| R9 | Client-supplied host/URL in path or headers | Ignored; target host always from registry |
| R10 | `/api/v1/*` and `/api/v1/events` | Unaffected; never proxied |
| R11 | Request ID supplied / not supplied | Propagated or generated; present in response and error `requestId` |
| R12 | Throttled, queue-full, 502, 504 via gateway route | Existing status codes and outcomes unchanged |
| R13 | Locust smoke run through `/gateway/...` | Traffic counted in gateway metrics; direct-port traffic is not |

Actual test results must be reported as observed; none are claimed here.

## 9. Open Items for Team Decision

1. **Approve the prefix** `/gateway/{serviceKey}/...` (or choose another before any code is written; the structure of this document stays the same).
2. **Downstream business paths:** the existing documents do not define what operations each simulated service exposes beyond `/health` and `/metrics`. Member 3 must define them (and the Locust task list must match) before gateway integration tests can use real paths.
3. **Request ID header name** (`X-Request-ID` proposed) and **error code names** (Section 6) are not defined in the existing documents.
4. **Downstream 4xx handling:** the documents state that downstream 5xx counts toward the error rate but do not state how downstream 4xx is counted. Left unchanged and flagged here.
5. **Maximum path length** value for rule 6 (suggest a modest fixed configuration value).

## 10. Follow-Up Document Updates (Not Done Here)

If the team approves this contract, these existing documents should be updated together, in one reviewed change, so that no document contradicts another. This addendum does not make those edits.

| Document | Section | Suggested update |
|---|---|---|
| `BACKEND_SCHEMA.md` | REST / endpoint sections | Add a short "Data-plane route" note referencing `/gateway/{serviceKey}/{path}` and the proposed error codes and request ID header |
| `TRD.md` | §6.1 step 1 | State the route format and resolution rules |
| `APP_FLOW.md` | §4 step 2 | State the route format |
| `AGENTS.md` | §8 lifecycle | Reference this contract; add "do not change the route prefix without approval" |
| `IMPLEMENTATION_PLAN.md` | Gateway and Locust milestones | Add route resolution and Locust base-URL tasks plus tests R1–R13 |
