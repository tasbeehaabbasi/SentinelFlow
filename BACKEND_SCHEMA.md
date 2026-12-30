# SentinelFlow — Backend Schema and API Contract

**Version:** 1.0 — consolidated implementation baseline  
**Purpose:** Define shared data conventions, database tables, REST endpoints, response envelopes, real-time events, validation, and lifecycle contracts.  
**Related documents:** `PRD.md`, `TRD.md`, `APP_FLOW.md`, `GATEWAY_ROUTE_CONTRACT.md`, `docs/SERVICES_WORKLOAD_CONTRACT.md`

## 1. Contract Rules

- REST base path: `/api/v1`.
- API JSON uses camelCase; PostgreSQL columns use snake_case.
- All timestamps are ISO 8601 UTC; database columns use `timestamptz`.
- Durable entity IDs are UUIDs, represented as strings in JSON. `metric_samples.id` is a generated `bigint` because samples are high-volume append-oriented records; all other primary IDs described below are UUIDs.
- Use the canonical enums and units in this file. Do not create near-duplicate display strings in storage.
- Missing metric values are `null`, never silently zero-filled. Include stale/quality metadata.
- Do not store request bodies, credentials, authorization headers, or other secrets.
- The in-memory gateway policy is authoritative for request enforcement. Database rows are history/configuration and must not be synchronously queried for each request.

## 2. Shared Enums and Units

### 2.1 Enums
- `priority`: `critical`, `normal`, `background`. UI may display High, Normal, Low.
- `healthStatus`: `healthy`, `degraded`, `unavailable`, `unknown`. (`degraded` and `unknown` may be used by monitoring/aggregation and API status views; an individual service `GET /health` response reports only its own readiness state: `healthy` or `unavailable`.)
- `policyMode`: `fixed`, `adaptive`.
- `experimentStatus`: `queued`, `starting`, `running`, `stopping`, `completed`, `failed`, `cancelled`, `incomplete`.
- `requestOutcome`: `queued`, `forwarded`, `throttled`, `rejected`, `failed`. `queued` is intermediate; final disposition is one of the other values.
- `predictionStatus`: `available`, `unavailable`, `failed`.
- `policyActionStatus`: `proposed`, `applied`, `rejected`, `failed`.
- `eventSeverity`: `info`, `warning`, `error`, `critical`.
- `metricSource`: `gateway`, `service`.

### 2.2 Metrics
API fields: `cpu` (0–100 percent), `latencyMs` (p95 over trailing 10 seconds, ms), `rps` (completed requests/s over trailing 10 seconds), `errorRate` (ratio 0–1 over trailing 10 seconds), `queueDepth` (current non-negative integer). Sample once per second during active experiments. Values older than 3 seconds are stale. Memory is optional and not part of the required feature contract.

## 3. Database Schema

Use migrations and explicit constraints. Enable foreign keys. Do not cascade-delete experiment evidence when a service is edited or disabled. For the academic prototype, do not expose hard-delete operations for experiments; preserve history.

### 3.1 `services`
One row per configured service.

| Column | Type | Rules |
|---|---|---|
| `id` | uuid PK | Generated UUID |
| `key` | text UNIQUE NOT NULL | One of `identity`, `core_api`, `query`, `worker`, `heavy_compute` for seeded services |
| `name` | text NOT NULL | Display name |
| `base_url` | text NOT NULL | Internal destination URL; configurable |
| `health_endpoint` | text NOT NULL DEFAULT `/health` | Relative path |
| `metrics_endpoint` | text NOT NULL DEFAULT `/metrics` | Relative path |
| `priority` | text NOT NULL | Check constraint for canonical enum |
| `configured_rps_limit` | numeric NOT NULL | > 0; baseline configuration |
| `enabled` | boolean NOT NULL DEFAULT true | Routing enablement |
| `profile_description` | text | Human-readable profile |
| `created_at` | timestamptz NOT NULL | UTC |
| `updated_at` | timestamptz NOT NULL | UTC |

Seed profiles: `identity` critical 80 RPS; `core_api` critical 60; `query` normal 100; `worker` background 30; `heavy_compute` background 20. These are configurable prototype defaults, not measured capacities.

### 3.2 `experiments`
| Column | Type | Rules |
|---|---|---|
| `id` | uuid PK | Generated UUID |
| `name` | text NOT NULL | Operator-provided label |
| `scenario_key` | text NOT NULL | `normal`, `ramp_up`, `burst`, `sustained_load`, `degraded_service`, `recovery` |
| `policy_mode` | text NOT NULL | `fixed` or `adaptive` |
| `status` | text NOT NULL | Canonical experiment status |
| `configuration` | jsonb NOT NULL DEFAULT `{}` | Validated non-secret run configuration |
| `traffic_config` | jsonb NOT NULL | Validated Locust settings: users, spawnRate, durationSeconds and scenario options |
| `runner_id` | text NULL | Local child-process/run identifier, if available |
| `started_at` | timestamptz NULL | Set when start is confirmed |
| `ended_at` | timestamptz NULL | Set on terminal status |
| `created_at` | timestamptz NOT NULL | Creation time |
| `summary` | jsonb NULL | Computed summary and completeness metadata |
| `failure_reason` | text NULL | Sanitized explanation |

Only one experiment may be active at a time. Valid transitions: `queued→starting`, `starting→running|failed|cancelled|incomplete`, `running→stopping|completed|failed|cancelled|incomplete`, `stopping→completed|failed|cancelled|incomplete`. Terminal states cannot transition back to active. Stop is idempotent.

### 3.3 `metric_samples`
| Column | Type | Rules |
|---|---|---|
| `id` | bigint generated PK | Append-oriented sample key |
| `experiment_id` | uuid FK NULL | References experiments; retain evidence |
| `service_id` | uuid FK NULL | References services; nullable for gateway aggregate |
| `source` | text NOT NULL | `gateway` or `service` |
| `observed_at` | timestamptz NOT NULL | Sample timestamp |
| `window_start` | timestamptz NULL | Window start for windowed metrics |
| `window_end` | timestamptz NULL | Window end |
| `cpu` | numeric NULL | 0–100 |
| `latency_ms` | numeric NULL | p95 ms, non-negative |
| `rps` | numeric NULL | Non-negative |
| `error_rate` | numeric NULL | 0–1 |
| `queue_depth` | integer NULL | Non-negative |
| `sample_count` | integer NULL | Contributing request count, if known |
| `is_stale` | boolean NOT NULL DEFAULT false | Data-quality marker |
| `metadata` | jsonb NOT NULL DEFAULT `{}` | Non-sensitive context only |

At least one of `service_id` or a documented gateway-level source must identify the subject. Missing fields remain null. Index `(experiment_id, observed_at)` and `(service_id, observed_at)`. Do not store one row per request by default.

### 3.4 `predictions`
| Column | Type | Rules |
|---|---|---|
| `id` | uuid PK | Generated UUID |
| `experiment_id` | uuid FK NULL | Related run |
| `service_id` | uuid FK NOT NULL | Service assessed |
| `created_at` | timestamptz NOT NULL | Inference time |
| `observation_window_start` | timestamptz NOT NULL | Input window start |
| `observation_window_end` | timestamptz NOT NULL | Input window end |
| `model_version` | text NULL | Artifact/version identifier |
| `status` | text NOT NULL | `available`, `unavailable`, `failed` |
| `risk_score` | numeric NULL | Probability 0–1 only when available |
| `risk_label` | text NULL | Optional UI category; not used instead of numeric score |
| `input_features` | jsonb NOT NULL DEFAULT `{}` | Validated feature snapshot; no secrets |
| `reason` | text NULL | Missing/stale feature or inference failure |

Do not create a score when inference is unavailable or failed. Only `available` rows may contain a risk score; constrain it to 0–1.

### 3.5 `policy_states`
| Column | Type | Rules |
|---|---|---|
| `id` | uuid PK | Snapshot ID |
| `service_id` | uuid FK NOT NULL | Target service |
| `experiment_id` | uuid FK NULL | Associated experiment |
| `policy_type` | text NOT NULL | `baseline` or `runtime` |
| `version` | integer NOT NULL | Monotonic per service/experiment scope |
| `rate_limit_rps` | numeric NOT NULL | > 0 and between 25% and 100% of baseline during adaptive runs |
| `queue_capacity` | integer NOT NULL | Default shared capacity is 200; not dynamically changed in v1 |
| `priority` | text NOT NULL | Canonical priority enum |
| `configuration` | jsonb NOT NULL DEFAULT `{}` | Other validated settings |
| `created_at` | timestamptz NOT NULL | Snapshot time |
| `created_by` | text NOT NULL | `controller`, `system`, or approved operator identity |
| `is_active` | boolean NOT NULL DEFAULT false | Persisted snapshot flag; gateway acknowledgement is separate |

Persisted `is_active` is not proof of in-memory application. The API must distinguish proposed/applied/rejected updates and report reconciliation problems.

### 3.6 `control_events`
| Column | Type | Rules |
|---|---|---|
| `id` | uuid PK | Event ID |
| `experiment_id` | uuid FK NULL | Related run |
| `service_id` | uuid FK NULL | Target service |
| `prediction_id` | uuid FK NULL | Related prediction |
| `created_at` | timestamptz NOT NULL | Event time |
| `event_type` | text NOT NULL | e.g. `risk_evaluated`, `policy_proposed`, `policy_applied`, `policy_rejected`, `recovery_step`, `input_unavailable` |
| `severity` | text NOT NULL | Canonical severity |
| `status` | text NOT NULL | Canonical policy action status where applicable |
| `reason` | text NOT NULL | Evidence-based explanation |
| `previous_policy` | jsonb NULL | Prior snapshot |
| `proposed_policy` | jsonb NULL | Proposed snapshot |
| `applied_policy` | jsonb NULL | Actual applied snapshot |
| `correlation_id` | uuid NULL | Links one control cycle |
| `details` | jsonb NOT NULL DEFAULT `{}` | Non-sensitive structured context |

Append-only in normal operation. Correct mistakes with a new corrective event rather than rewriting history.

### 3.7 `experiment_comparisons`
| Column | Type | Rules |
|---|---|---|
| `id` | uuid PK | Comparison ID |
| `name` | text NOT NULL | Display label |
| `scenario_key` | text NOT NULL | Shared scenario |
| `fixed_experiment_id` | uuid FK NOT NULL UNIQUE | Must reference a fixed-mode run |
| `adaptive_experiment_id` | uuid FK NOT NULL UNIQUE | Must reference an adaptive-mode run |
| `created_at` | timestamptz NOT NULL | Creation time |
| `compatibility_status` | text NOT NULL | `compatible`, `mismatched`, or `incomplete` |
| `differences` | jsonb NOT NULL DEFAULT `[]` | Differences and caveats |
| `summary` | jsonb NULL | Computed comparison |
| `notes` | text NULL | Operator notes |

Validate mode, scenario, traffic settings, service profiles, duration, and evidence completeness. Similar names do not establish a pair.

## 4. REST API

All responses use JSON. Successful resource responses return their documented fields. Errors use the envelope in Section 5. IDs are UUID strings. Query endpoints enforce bounded limits and valid time ranges.

### 4.1 Health, overview, and services
| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/health` | Backend liveness/readiness and dependency status |
| `GET` | `/api/v1/overview` | Current services, latest metrics, active policies, current experiment, recent events |
| `GET` | `/api/v1/services` | List service profiles and current status |
| `GET` | `/api/v1/services/{serviceId}` | One service and latest data |
| `PATCH` | `/api/v1/services/{serviceId}` | Update explicitly editable configuration with validation and audit event |

PATCH may update `enabled`, `priority`, and `configuredRpsLimit` only in v1. `baseUrl`/endpoint edits are not exposed in the dashboard unless a separate validation and security review is completed.

The implemented service GETs return `{count, services}` and a single service
object respectively, using the §5.1 fields. `activeRpsLimit` is null when
there is no live gateway snapshot. `healthStatus` remains `unknown` when
readiness has not been independently checked. Metric timestamps and staleness
come from persisted observations.

The overview GET returns `services`, `latestMetrics`, `activePolicies`,
`currentExperiment`, and `recentEvents`. Live policy data is null when the
gateway has no active policy manager. Service PATCH remains unimplemented.
These routes are not in the read-only gateway's allowlist.

### 4.2 Metrics
| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/metrics/latest` | Latest service/gateway samples |
| `GET` | `/api/v1/services/{serviceId}/metrics` | Time series for a service |
| `GET` | `/api/v1/experiments/{experimentId}/metrics` | Time series for an experiment |

Time-series query parameters: `from`, `to` (UTC ISO 8601), and `limit` (default 500, maximum 5000). Reject invalid ranges and `from > to`. Return timestamps, window bounds, units/metric fields, stale flag, and completeness metadata.

### 4.3 Experiment lifecycle
| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/experiments` | List/filter experiments |
| `POST` | `/api/v1/experiments` | Validate and create an experiment |
| `GET` | `/api/v1/experiments/{experimentId}` | Read configuration and status |
| `POST` | `/api/v1/experiments/{experimentId}/start` | Start runner |
| `POST` | `/api/v1/experiments/{experimentId}/stop` | Request controlled stop |
| `GET` | `/api/v1/experiments/{experimentId}/results` | Summary and completeness metadata |

Creation payload:

```json
{
  "name": "Burst test - adaptive",
  "scenarioKey": "burst",
  "policyMode": "adaptive",
  "trafficConfig": {
    "users": 50,
    "spawnRate": 5,
    "durationSeconds": 120
  },
  "configuration": {
    "notes": "Optional operator note"
  }
}
```

The example values are illustrative; the implementation must validate hard bounds and supported scenario fields. The API rejects a start request with HTTP 409 if another experiment is active. A status becomes `running` only after runner startup is confirmed. Start/stop requests are idempotent or return a documented current-state response.

### 4.4 Predictions, policies, and events
| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/predictions/latest` | Latest predictions/statuses by service |
| `GET` | `/api/v1/experiments/{experimentId}/predictions` | Prediction history |
| `GET` | `/api/v1/control-events` | Recent events, filterable by experiment/service/severity |
| `GET` | `/api/v1/experiments/{experimentId}/control-events` | Event timeline for one run |
| `GET` | `/api/v1/policies/active` | Current gateway-acknowledged policy snapshots |
| `POST` | `/api/v1/policies/validate` | Validate a proposed policy without applying it |

No manual policy-apply endpoint is required in v1. If later added, it requires explicit authorization and an audit trail.

Prediction retrieval supports `limit` and `offset` (bounded by the backend list limits). `GET /predictions/latest` also accepts an optional `experimentId` and returns the latest row per service. Experiment history accepts optional UTC `from`/`to` timestamps and `serviceId`, filtering on the prediction observation-window end. The latest response uses `{experimentId, count, limit, offset, predictions}`; experiment history uses `{experimentId, serviceId, from, to, count, limit, offset, predictions}`. Individual `predictions` use the exact §5.3 shape. The internal `input_features` snapshot is persisted for evidence and is not included in the public response.

Experiment prediction history is ordered ascending by observation-window end,
service ID, creation time and ID. The dashboard follows offset pages and rejects
repeated IDs. Offset pagination does not guarantee a snapshot during concurrent
writes.

### 4.5 Comparisons

The routes and table in this section are deferred and are not mounted or created
by Phase B. The dashboard validates selected runs locally using existing
experiment results. It requires one fixed and one adaptive run, matching
scenario, traffic settings, configured and recorded duration, recorded service
profiles, and complete loaded evidence. Recorded elapsed times may differ by at
most one second. The optional `configuration.serviceProfiles` snapshot must
contain all five service keys with `priority`, `enabled` and
`configuredRpsLimit` for each. These are recorded configuration values, not
independently verified runtime measurements. Standard runs do not currently
capture this snapshot, so their comparisons remain unverified. No comparison
records are persisted.
| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/comparisons` | List comparisons |
| `POST` | `/api/v1/comparisons` | Pair a fixed and adaptive run and compute compatibility |
| `GET` | `/api/v1/comparisons/{comparisonId}` | Read pair, differences, and summary |

Comparison creation payload: `name`, `fixedExperimentId`, `adaptiveExperimentId`, optional `notes`. Backend verifies policy modes and scenario settings. If incompatible, retain the comparison as `mismatched` with differences rather than silently treating it as valid.

### 4.6 Data-plane route and simulated service endpoints (Reference Summary)

Control-plane REST endpoints live under `/api/v1/*` (Sections 4.1–4.5). Proxied data-plane traffic and simulated service endpoints are defined in `GATEWAY_ROUTE_CONTRACT.md` and `docs/SERVICES_WORKLOAD_CONTRACT.md`:

- **Gateway data-plane route:** `{METHOD} http://127.0.0.1:8000/gateway/{serviceKey}/{downstreamPath}[?query]`, supporting `GET`, `POST`, `PUT`, `PATCH`, and `DELETE` (`HEAD`, `OPTIONS`, `TRACE`, `CONNECT`, and other methods return `405 METHOD_NOT_ALLOWED`). Missing downstream path or trailing slash resolves to `/`. Downstream path max length is 2,048 characters; traversal (`..`), `%2f`, `%5c`, `%00`, `\`, and malformed percent escapes return `404 INVALID_ROUTE`. Paths `/items/./details`, `/items//details`, `/%252e%252e/private`, and `/items/%252e%252e/private` are preserved verbatim in v1 without normalization or additional rejection (double-encoded traversal is a known limitation). Internal service destinations use `http://127.0.0.1:8001` through `http://127.0.0.1:8005`.
- **Approved `X-Request-ID` HTTP header:** Accept an incoming value only if it is a valid UUID and normalize it; if missing or invalid, generate a UUID v4. Use the same ID throughout the request lifecycle, forward it downstream, return it in the Gateway response header, and set it in Gateway-generated error envelopes as `error.requestId`. This ID is correlation metadata, never an authentication or authorization credential. Downstream services echo the Gateway-provided ID as specified by their workload contract.
- **Simulated service diagnostic endpoints (all five services):** `GET /health` (readiness), `GET /metrics` (trailing 10s performance observations), and `GET /status` (operational diagnostics). These are probed directly and excluded from workload traffic.
- **Approved simulated workload operations:** `identity` (`POST /verify`), `core_api` (`POST /process`, `GET /items`), `query` (`GET /search`), `worker` (`POST /jobs`), and `heavy_compute` (`POST /compute`). `GET` operations require no body; `POST` operations accept an optional JSON body. Generic `/work` routes must not be used for v1 Locust scenarios.

## 5. JSON Shapes and Error Contract

### 5.1 Service status

```json
{
  "id": "uuid",
  "key": "identity",
  "name": "Identity Service",
  "baseUrl": "http://127.0.0.1:8001",
  "healthEndpoint": "/health",
  "metricsEndpoint": "/metrics",
  "priority": "critical",
  "enabled": true,
  "configuredRpsLimit": 80,
  "activeRpsLimit": 80,
  "healthStatus": "healthy",
  "lastObservedAt": "2026-10-14T04:00:00Z",
  "metricsStale": false
}
```

### 5.2 Metric sample

```json
{
  "experimentId": "uuid",
  "serviceId": "uuid",
  "source": "service",
  "observedAt": "2026-10-14T04:00:00Z",
  "windowStart": "2026-10-14T03:59:50Z",
  "windowEnd": "2026-10-14T04:00:00Z",
  "cpu": 62.5,
  "latencyMs": 180.0,
  "rps": 42.3,
  "errorRate": 0.01,
  "queueDepth": 4,
  "isStale": false
}
```

Values are illustrative shape examples, not observed project results.

### 5.3 Prediction

```json
{
  "id": "uuid",
  "experimentId": "uuid",
  "serviceId": "uuid",
  "createdAt": "2026-10-14T04:00:01Z",
  "observationWindowStart": "2026-10-14T03:59:51Z",
  "observationWindowEnd": "2026-10-14T04:00:01Z",
  "modelVersion": "logreg-v1",
  "status": "available",
  "riskScore": 0.64,
  "riskLabel": "elevated",
  "reason": null
}
```

The numeric value above is an example only. If status is `unavailable` or `failed`, `riskScore` must be null and `reason` must explain why.

### 5.4 Control event

```json
{
  "id": "uuid",
  "eventType": "policy_applied",
  "severity": "info",
  "status": "applied",
  "createdAt": "2026-10-14T04:00:02Z",
  "experimentId": "uuid",
  "serviceId": "uuid",
  "correlationId": "uuid",
  "reason": "Risk crossed the configured protective threshold",
  "previousPolicy": {"rateLimitRps": 80, "version": 1},
  "proposedPolicy": {"rateLimitRps": 64, "version": 2},
  "appliedPolicy": {"rateLimitRps": 64, "version": 2}
}
```

### 5.5 Error envelope

```json
{
  "error": {
    "code": "EXPERIMENT_ALREADY_RUNNING",
    "message": "Another experiment is active.",
    "requestId": "uuid",
    "details": {}
  }
}
```

Do not expose stack traces, secrets, or raw internal exception details to clients. Log sanitized diagnostic context on the server.

Gateway data-plane error mappings specified by `GATEWAY_ROUTE_CONTRACT.md` §8.2 (all use the exact envelope above with `requestId` matching the documented `X-Request-ID` header):

`BACKEND_SCHEMA.md` remains authoritative for the error-envelope shape and API fields. The 2026-12-17 decision record, including its supplemental approval section, records approval of the `X-Request-ID` correlation rules and Gateway error-code catalogue. This approval does not approve other Gateway details. The mappings below use the exact envelope above; downstream HTTP responses are forwarded without that envelope.

| Situation | HTTP | `error.code` | Outcome |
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

The Gateway must **not** wrap downstream HTTP responses in this error envelope; downstream statuses and bodies are forwarded unchanged.

*(Note: In v1 bounded-queue admission per `docs/TRAFFIC_MANAGEMENT_CONTRACT.md` §5, token-exhausted requests wait in the bounded queue rather than failing immediately with `429 RATE_LIMITED`; thus `RATE_LIMITED` remains catalogue-reserved in v1 queue mode while actual over-limit failures emit `503 QUEUE_FULL` or `429 QUEUE_TIMEOUT`.)*

### 5.5.1 Control-plane REST error codes (`PROPOSED` — see `docs/decisions/M0_DECISION_REGISTER.md` `M0-DEC-03`)

All `/api/v1/*` management endpoints also use the Section 5.5 error envelope above. Unlike the approved Gateway `/gateway/*` data-plane catalogue above (which remains strictly separate), the control-plane error-code list below documents currently implemented codes alongside planned M5/M7 codes and **requires formal team/project authorization** before M0 closure:

| Situation | HTTP | `error.code` | Status | Source / Scope |
|---|---:|---|---|---|
| FastAPI/Pydantic query, path, or JSON payload validation failure | 400 | `VALIDATION_ERROR` | Proposed (implemented) | `backend/app/main.py`, `backend/app/monitoring/router.py` |
| Unhandled Starlette HTTP 400 on non-gateway routes | 400 | `INVALID_REQUEST` | Proposed (implemented) | `backend/app/main.py` exception handler |
| Unhandled Starlette HTTP 404 on non-gateway routes | 404 | `INVALID_ROUTE` | Proposed (implemented) | `backend/app/main.py` exception handler |
| Unhandled Starlette HTTP 405 on non-gateway routes | 405 | `METHOD_NOT_ALLOWED` | Proposed (implemented) | `backend/app/main.py` exception handler |
| Experiment UUID does not exist | 404 | `EXPERIMENT_NOT_FOUND` | Proposed (implemented) | `backend/app/monitoring/router.py` |
| Service UUID does not exist | 404 | `SERVICE_NOT_FOUND` | Proposed (implemented) | `backend/app/monitoring/router.py` |
| Attempt to start an experiment while another is active | 409 | `EXPERIMENT_ALREADY_RUNNING` | Proposed (schema §4.3/§5.5; M5 runner) | `BACKEND_SCHEMA.md` §4.3 & §5.5 |
| Illegal experiment lifecycle state transition | 409 | `INVALID_STATE_TRANSITION` | Proposed (for M5 runner) | `backend/app/monitoring/repositories.py` |
| Invalid or out-of-bounds adaptive policy proposal | 400 | `INVALID_POLICY_PROPOSAL` | Proposed (for M7 / `/api/v1/policies/validate`) | `backend/app/gateway/policy.py` |
| Persistence repository or database unavailable | 503 | `PERSISTENCE_UNAVAILABLE` | Proposed (implemented) | `backend/app/monitoring/router.py` |
| Unexpected internal backend error | 500 | `INTERNAL_ERROR` | Proposed (implemented) | `backend/app/main.py` |

### 5.6 Simulated service workload response (separate contract)

Downstream simulated workload responses (`docs/SERVICES_WORKLOAD_CONTRACT.md` §3) use a separate JSON structure from the Section 5.5 Gateway error envelope:

```json
{
  "serviceKey": "identity",
  "route": "/verify",
  "status": "ok",
  "durationMs": 120,
  "degraded": false,
  "saturated": false,
  "requestId": "uuid"
}
```

- Preserved across all five services (`serviceKey`, `route`, `status`, `durationMs`, `degraded`, `saturated`, plus `requestId` when supplied by the Gateway). `route` is path-only (e.g., `"/verify"`, not `"POST /verify"`).
- Simulated workload failures return HTTP `503` with `"status": "error"` and the same response-field structure.
- Gateway forwards these downstream responses unchanged (`forwarded`); downstream 4xx does not count toward `errorRate`, whereas downstream 5xx does.

## 6. WebSocket Contract

This contract is deferred. The dashboard uses REST polling, and the read-only
gateway continues to reject WebSockets.

Endpoint: `/api/v1/events` (WebSocket). REST remains the source of truth; events are notifications. Event envelope:

```json
{
  "schemaVersion": 1,
  "eventId": "uuid",
  "type": "metric.updated",
  "occurredAt": "2026-10-14T04:00:00Z",
  "experimentId": "uuid",
  "serviceId": "uuid",
  "correlationId": "uuid",
  "payload": {}
}
```

Initial event types: `system.status`, `service.updated`, `metric.updated`, `experiment.updated`, `prediction.updated`, `policy.updated`, `control_event.created`, `request.outcome`, `persistence.warning`. Payloads follow the corresponding REST shape. Client reconnect uses bounded exponential backoff, then refetches `/api/v1/overview`; missed events must not leave the UI permanently inconsistent. Do not send secrets or request bodies. Local v1 has no end-user accounts; if the server is exposed beyond localhost, authentication/authorization must be added before exposure.

## 7. Validation, Status, and Data Integrity

- Validate numeric metric ranges and reject malformed values; keep unavailable metrics null.
- Validate experiment traffic settings and maximum supported users/duration in configuration.
- Validate state transitions and prevent multiple active experiments.
- Validate policy updates against the baseline-relative bounds and monotonic version.
- Store model version and observation window with predictions.
- Use UTC timestamps and stable IDs; associate metrics/events with experiment and service when applicable.
- Use bounded query limits and pagination for history endpoints.
- Preserve historical evidence; no routine cascade deletion of experiment-linked rows.
- If persistence is down, report degraded readiness, buffer writes up to a bounded capacity, and mark evidence incomplete if records are dropped. The request path continues with last valid in-memory policy where safe.

## 8. Decisions Locked for v1

- Metrics sample: 1 second; windowed fields use trailing 10 seconds; stale after 3 seconds.
- `errorRate`: ratio 0–1; API camelCase and DB snake_case.
- Metric sample key: bigint; other durable entity keys: UUID.
- One experiment active at a time; second start returns HTTP 409.
- Experiment runner manages Locust as a subprocess and cleans it up on stop/failure.
- WebSocket event envelope version 1; REST resynchronizes after reconnect.
- Only rate limits change adaptively; queue bounds/priority remain fixed in v1.
- Degradation label: next 5 seconds, error ratio ≥0.05 for 3 consecutive samples or p95 latency ≥1000 ms for 3 consecutive samples.
- Controller defaults and bounds are specified in `PRD.md` and `TRD.md`; update all documents together if calibrated.
- Gateway data-plane route `/gateway/{serviceKey}/{downstreamPath}` on `http://127.0.0.1:8000`; the fixed prefix, five workload paths, canonical `X-Request-ID` correlation rules, and Gateway error catalogue are approved as recorded in `docs/decisions/2026-12-17-gateway-workload-contract.md`. Other Gateway technical details in `GATEWAY_ROUTE_CONTRACT.md` retain their separately documented approval status. This schema remains authoritative for API and error-envelope shapes.
- Bounded global priority queue (200 global, 50 per-service, 2s max wait) has no priority aging, no dynamic queue-capacity changes, and no queue enable/disable toggle in v1.
- Five services expose diagnostic endpoints (`GET /health`, `GET /metrics`, `GET /status`) and the six approved workload operations (`POST /verify`, `POST /process`, `GET /items`, `GET /search`, `POST /jobs`, `POST /compute`) with path-only `route` values; generic `/work` is not used for v1 Locust scenarios (`docs/SERVICES_WORKLOAD_CONTRACT.md`).

## 9. Document Governance

The PRD defines product behavior; `GATEWAY_ROUTE_CONTRACT.md` defines Gateway routing, validation, forwarding, admission, and error behavior; `docs/SERVICES_WORKLOAD_CONTRACT.md` defines five-service workloads, diagnostics, responses, and degradation/saturation behavior; TRD defines algorithms; APP_FLOW defines journeys; this document is authoritative for API/database/event field names; IMPLEMENTATION_PLAN defines milestones. Keep backend schemas, frontend TypeScript types, migrations, and tests synchronized. The canonical agent instruction filename is `AGENTS.md`.
