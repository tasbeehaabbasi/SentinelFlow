# SentinelFlow — Corrected Route and Cross-Document Audit

**Review status:** Corrected static documentation review  
**Review date:** 2026-12-05  
**Current schema used:** the user's supplied `BACKEND_SCHEMA-1.md` (included unchanged in this package and renamed `BACKEND_SCHEMA.md` for the project root)  
**Other review inputs:** `AI prompt summary.md`, `SentinelFlow context summary.md`, `GATEWAY_ROUTE_CONTRACT.md`, and the five prior route-integrated drafts (`PRD-4.md`, `TRD-4.md`, `APP_FLOW-4.md`, `IMPLEMENTATION_PLAN-4.md`, `AGENTS-3.md`).

## Status reconciliation (2026-12-17)

This is an older audit, reviewed on 2026-12-05. Any statements below describing the route or workload paths as proposed or pending record that audit's then-current view and are not current approval requirements. The decision record [`docs/decisions/2026-12-17-gateway-workload-contract.md`](docs/decisions/2026-12-17-gateway-workload-contract.md) records approval of the fixed, non-configurable `/gateway/` v1 prefix, five service workload paths, canonical `X-Request-ID` correlation, and the Gateway error catalogue. It preserves the existing BACKEND_SCHEMA.md Section 5.5 error envelope. Approval of these decisions does not approve every other Gateway or service detail. Historical findings below remain interpreted in their dated context.

## 1. Corrected executive verdict

The route addendum identifies a genuine integration-critical omission: the previous project documents describe registry-based target resolution but do not define the client-facing data-plane URL that Locust, test clients, and demo clients use to select a service.

The proposed `/gateway/{serviceKey}/{downstreamPath}` pattern is a reasonable candidate for separating proxied traffic from the `/api/v1` control plane. It is **PROPOSED — team approval required**, not an approved implementation contract. The five revised documents preserve that status and block implementation until approval is recorded.

This is not evidence that the overall architecture is missing. It is an interface-contract gap that must be closed before end-to-end gateway/Locust integration.

## 2. Important correction to the previous audit

The previous audit used an older/different schema copy and incorrectly reported three conflicts. Those findings are retracted.

The current supplied `BACKEND_SCHEMA-1.md` confirms:

- WebSocket endpoint: `/api/v1/events` (Section 6).
- API JSON naming: camelCase; PostgreSQL columns: snake_case (Section 1 and Section 8).
- Error envelope: Section 5.5, with the JSON field `requestId`.

Therefore:
- `/api/v1/events` is aligned, not conflicting.
- `requestId` is aligned, not conflicting.
- Section 5.5 is the correct error-envelope reference.
- These three points must not be treated as M0 blockers or reasons to alter the backend schema.

The route addendum's proposed `X-Request-ID` **header** is a separate issue: the schema's `requestId` error-body field does not, by itself, define or approve a request-ID HTTP header.

## 3. Findings by supplied source

### 3.1 `AI prompt summary.md`
This is a coding-assistant instruction summary, not a technical API contract. Preserve its governance intent: inspect the repository and source documents, avoid invented endpoints or silent architecture changes, work in bounded tasks, and report actual tests/results. It cannot independently approve the proposed route.

### 3.2 `SentinelFlow context summary.md`
This is a broad project context summary. It describes the five services, technology stack, responsibility boundaries, metric definitions, experiment scenarios, ML candidates, controller behavior, team allocation, and coding-agent rules. It is useful context but does not supersede the canonical PRD/TRD/APP_FLOW/backend schema/implementation plan.

Its `/api/v1/events` WebSocket path, camelCase API convention, and `requestId` naming are consistent with the supplied current backend schema.

### 3.3 `BACKEND_SCHEMA-1.md`
This is the authoritative API/database/event contract included unchanged in the package. It defines camelCase API JSON, snake_case database columns, the `/api/v1/events` WebSocket endpoint, and the Section 5.5 error envelope. It does not define the proposed data-plane route, a request-ID HTTP header, a full error-code catalogue for gateway proxy errors, or a queue-enabled flag.

The route addendum must not silently modify or override this file. If the team later approves new API/header/error contracts, update the schema and all dependent types/tests in one reviewed change.

### 3.4 `GATEWAY_ROUTE_CONTRACT.md`
The addendum correctly identifies the missing client-to-service URL and labels `/gateway/{serviceKey}/{downstreamPath}` as proposed. It also correctly says the service registry—not a client-supplied host—must determine the downstream destination.

Remaining issues in the addendum are open decisions, not approved facts:
- `X-Request-ID` is a proposed header name.
- The gateway error-code names are proposals; the backend schema provides an error-envelope example, not a complete gateway error-code catalogue.
- A maximum path length is mentioned as a configured limit but no numeric limit or counting rule is supplied.
- Raw-path parsing, percent-decoding, normalization, and encoded traversal behavior need a precise implementation contract.
- The exact downstream business/workload paths for the five services are not specified.
- Downstream 4xx treatment in the `errorRate` metric is not settled.
- The supported method list and some forwarding/header details still require a final team decision.

The addendum references `BACKEND_SCHEMA.md` Section 5.5 for the error envelope; that reference is correct.

## 4. Confirmed integration gap and required decisions

| Area | Current evidence | Required action before implementation |
|---|---|---|
| Client-facing data-plane URL | No canonical client-to-service path in the previous baseline; addendum proposes `/gateway/{serviceKey}/{downstreamPath}` | Explicitly approve/reject the prefix and record the decision |
| Locust target | Traffic scenarios exist, but route prefix is not approved | Configure one gateway base URL and use only the approved route; direct service ports bypass gateway enforcement |
| Workload endpoints | The five services expose `/health` and `/metrics`; business paths are not defined | Service owner must define workload methods/paths and expected responses |
| Controlled degradation | Must be experiment-controlled; no workload operation contract is provided | Define safe degradation/recovery behavior for the services and align Locust tasks |
| Path parsing/security | Addendum lists some unsafe path patterns but not a complete raw-path/decoding policy | Specify raw-path handling, decoding exactly once, encoded traversal rejection, malformed escape handling, normalization rules, and max length |
| Maximum path length | No numeric value or byte/character counting rule | Select and document a numeric limit; do not invent one in code |
| HTTP methods | Addendum proposes GET/POST/PUT/PATCH/DELETE; behavior for HEAD/OPTIONS is not fully resolved | Approve exact method policy and unsupported-method response |
| Request ID | Error body field `requestId` is already defined in schema Section 5.5; `X-Request-ID` header is only proposed | Approve or reject the header, UUID validation/propagation behavior, and response/downstream handling |
| Error codes | Schema has an envelope and example code, not a full gateway code catalogue | Approve code names and map each condition without changing the envelope shape |
| Downstream 4xx metric semantics | Existing project text explicitly counts downstream 5xx as errors; 4xx contribution is unspecified | Decide and document whether downstream 4xx affects `errorRate` |
| Queue toggle | Schema defines bounded queue capacity and says queue bounds are fixed in v1; it does not define a queue-enabled field | Do not invent a toggle. Follow the bounded queue contract; add a toggle only through explicit contract change |
| Control/data plane | Backend REST and WebSocket are under `/api/v1`; route addendum proposes `/gateway/` | Keep management REST/WebSocket separate from proxied traffic |

## 5. Cross-document consistency notes

- The proposed route must remain marked pending approval in PRD, TRD, APP_FLOW, IMPLEMENTATION_PLAN, and AGENTS.
- Locust experiment traffic must pass through the gateway once the route is approved. Direct service ports are appropriate for monitoring probes and local service debugging, not for gateway-performance experiment traffic.
- Health and metrics probes should use each service's registry `healthEndpoint` and `metricsEndpoint`; do not route monitoring probes through the data-plane route unless the team deliberately changes that design.
- The route's `serviceKey` must match the registry key exactly. The registry `baseUrl` is the trusted destination; clients must not select a host.
- Do not invent service business paths. The team must define them before final Locust integration tests.
- Keep API `requestId` (body field) distinct from the not-yet-approved HTTP request-ID header name.
- The error envelope is already specified in `BACKEND_SCHEMA.md` §5.5. Proposed error codes may populate its `code` field only after approval.
- The queue wording in older flow text says “if queueing is enabled,” but the canonical backend schema does not define an enable/disable field. Revised TRD/AGENTS wording now treats queue admission as bounded by the shared queue limits and prohibits inventing a toggle. If the team intends a toggle, it must be added as an explicit contract decision.
- Existing priority-aging tension remains: the PRD mentions promotion after 5 seconds while the maximum queue wait is 2 seconds. The current TRD/agent baseline treats aging as non-operative in v1 unless the team explicitly reconciles and approves it. This is not silently changed here.

## 6. What was changed in this corrected package

The five revised project documents are carried forward as:
- `PRD-5.md`
- `TRD-5.md`
- `APP_FLOW-5.md`
- `IMPLEMENTATION_PLAN-5.md`
- `AGENTS-4.md`

Corrections made:
1. Removed the false WebSocket, JSON-casing, and `requestId` conflict claims.
2. Corrected the M0 plan to verify against the current schema rather than modify aligned schema contracts.
3. Corrected queue instructions so they do not invent an undocumented enable/disable flag.
4. Kept the proposed `/gateway/` route explicitly pending approval.
5. Kept unresolved header, error-code, path-validation, workload-path, and 4xx metric decisions visible.

The following source files are included unchanged:
- `BACKEND_SCHEMA.md` (copied byte-for-byte from the supplied `BACKEND_SCHEMA-1.md`)
- `SentinelFlow context summary.md`
- `AI prompt summary.md`
- `GATEWAY_ROUTE_CONTRACT.md`

No schema or route proposal has been silently promoted to approved status.

## 7. M0 approval checklist

Before coding the gateway data-plane route or finalizing Locust integration, record team decisions for:
1. Route prefix and canonical URL form.
2. Service workload paths, methods, response behavior, and controlled degradation/recovery for all five services.
3. Supported HTTP methods, including HEAD/OPTIONS behavior.
4. Raw path, percent-encoding, traversal, normalization, malformed escape, and maximum path-length rules.
5. Request-ID header and validation/propagation behavior.
6. Gateway error-code catalogue mapped into the existing Section 5.5 envelope.
7. Downstream 4xx contribution to `errorRate`.
8. Queue admission semantics and explicit confirmation that no enable/disable toggle is being introduced (unless a contract change is approved).

## 8. Verification boundary

This is a static documentation review and package correction. No repository implementation, runtime gateway route, service workload endpoint, Locust run, database migration, or automated test suite was executed as part of this review. The package does not claim zero defects or runtime correctness. It records the issues visible from the supplied documents and the decisions still required.
