# SentinelFlow v1 Gateway and Five-Service Workload Decision

**Record created:** 2026-12-17
**Decision status:** Fixed prefix and five workload paths approved; request correlation and Gateway error catalogue approved by supplemental confirmation
**Original approval date:** Not recorded in the supplied approval confirmation
**Individual approver names:** Not recorded in the supplied approval confirmation

## Original prefix and workload-path decision

The v1 Gateway data-plane prefix is fixed at `/gateway/` and is not configurable. It is used with the canonical route pattern:

`/gateway/{serviceKey}/{downstreamPath}`

The team-approved five-service workload paths are:

| Service key | Workload paths |
| --- | --- |
| `identity` | `POST /verify` |
| `core_api` | `POST /process`, `GET /items` |
| `query` | `GET /search` |
| `worker` | `POST /jobs` |
| `heavy_compute` | `POST /compute` |

The original approval scope was limited to the fixed `/gateway/` prefix and the five paths in the table. The route notation above identifies how the prefix and service paths are composed; it does not approve all routing semantics or other Gateway addendum details. The supplemental approval below extends the record only for the request-correlation rules and error catalogue it names.

## Canonical references

- [`GATEWAY_ROUTE_CONTRACT.md`](../../GATEWAY_ROUTE_CONTRACT.md) — canonical Gateway technical contract. The document does not declare a separate numbered version.
- [`docs/SERVICES_WORKLOAD_CONTRACT.md`](../SERVICES_WORKLOAD_CONTRACT.md) — canonical five-service workload, diagnostic, response, degradation, and saturation contract, Version 1.0.
- [`BACKEND_SCHEMA.md`](../../BACKEND_SCHEMA.md) — canonical backend API and persistence schema, including the Gateway reference.

## Approval record limits

The project owner confirmed approval of the fixed prefix and five workload paths in the original supplied implementation authorization. A supplemental project-level confirmation recorded on 2026-12-17 approves the request-correlation rules and Gateway error catalogue below. This record does not claim independently verified historical sign-off. The original approval date and individual approver names were not recorded in the supplied approval confirmation; no individual approver names were supplied with the supplemental confirmation.

## Supplemental approval: Request correlation and Gateway errors

The canonical HTTP request-correlation header is `X-Request-ID`. Accept an incoming value only when it is a valid UUID and normalize it; generate a UUID v4 when missing or invalid; use the same ID through the request lifecycle; propagate it downstream; return it in the Gateway response header and in Gateway-generated error envelopes as `error.requestId`. Request IDs are correlation metadata and must never be used as authentication or authorization credentials.

The following Gateway-generated error codes and HTTP statuses are approved:

| Code | HTTP |
| --- | ---: |
| `INVALID_REQUEST` | 400 |
| `INVALID_ROUTE` | 404 |
| `METHOD_NOT_ALLOWED` | 405 |
| `RATE_LIMITED` | 429 |
| `QUEUE_FULL` | 503 |
| `QUEUE_TIMEOUT` | 429 |
| `SERVICE_UNAVAILABLE` | 503 |
| `UPSTREAM_CONNECTION_FAILED` | 502 |
| `UPSTREAM_TIMEOUT` | 504 |
| `INTERNAL_ERROR` | 500 |

The existing `BACKEND_SCHEMA.md` §5.5 error envelope remains authoritative. Downstream 4xx responses are forwarded and are not automatically converted to Gateway errors. Downstream 5xx responses are forwarded and count toward the documented service error rate. Gateway errors must not expose stack traces, secrets, or raw internal exception messages.

This supplemental approval does not approve other Gateway addendum details or every service behavior. In particular, separate service response echo details and any other independently identified decisions retain their existing status; do not infer blanket approval.

## Superseded material

`SentinelFlow-Route-and-Contract-Audit.md` is retained as a historical audit. Its then-pending recommendation is superseded by this current team-confirmed v1 decision; the audit findings remain part of the historical record.
