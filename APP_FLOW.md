# SentinelFlow — Application Flow

**Version:** 1.1 (Gateway prefix and workload paths confirmed)
**Status:** Fixed `/gateway/` prefix and five service workload paths are confirmed in `docs/decisions/2026-12-17-gateway-workload-contract.md`; other Gateway detail approval remains separate. Implementation and end-to-end verification are pending per `IMPLEMENTATION_PLAN.md`.
**Purpose:** Describe operator journeys and the system’s end-to-end behavior.  
**Related documents:** `PRD.md`, `TRD.md`, `BACKEND_SCHEMA.md`, `IMPLEMENTATION_PLAN.md`, `GATEWAY_ROUTE_CONTRACT.md`, `docs/SERVICES_WORKLOAD_CONTRACT.md`

## 1. Scope and Core Flow

SentinelFlow is an academic prototype. The Python/FastAPI gateway and five simulated services form the running application. Locust generates traffic; metrics are collected; the selected, versioned ML classifier estimates near-term degradation risk; a separate controller proposes bounded rate-limit changes; the gateway enforces them. React + TypeScript displays real state. Supabase PostgreSQL stores historical evidence. Cisco Packet Tracer is a separate networking demonstration.

**Core loop:**

1. Client/Locust sends a request to the gateway.
2. Gateway resolves the service from the registry and reads its active policy.
3. Token Bucket and bounded priority queue decide whether the request can proceed immediately or wait.
4. The gateway forwards admitted requests and records lifecycle outcomes.
5. The collector samples the five standard metrics every second during an experiment.
6. The predictor estimates the probability of degradation within the next five seconds, or reports unavailable/failed.
7. The controller checks valid risk/metric inputs, thresholds, bounds, and cooldown.
8. If a valid change is needed, the controller submits a versioned policy update to the gateway.
9. Gateway validates and atomically applies the new rate limit; an event records whether application succeeded.
10. Monitoring continues, and recovery increases the limit gradually after sustained low risk.

### Responsibility boundaries
- Monitoring reports measurements; it does not change policy.
- ML estimates risk; it does not directly change policy.
- Controller decides a bounded policy; it does not forward requests.
- Gateway/DSA enforces routing, rate limits, queueing, and responses.
- Database stores history; in-memory gateway state governs immediate enforcement.
- Dashboard displays API/event data and never invents measurements.

## 2. Shared Terms and Defaults

### Services
| Key | Display name | Internal priority | UI label | Baseline limit |
|---|---|---|---|---:|
| `identity` | Identity Service | `critical` | High | 80 RPS |
| `core_api` | Core API Service | `critical` | High | 60 RPS |
| `query` | Query Service | `normal` | Normal | 100 RPS |
| `worker` | Worker Service | `background` | Low | 30 RPS |
| `heavy_compute` | Heavy Compute Service | `background` | Low | 20 RPS |

These are configurable prototype defaults, not measured capacities.

### Metrics
`cpu` = percent 0–100; `latencyMs` = p95 over trailing 10 seconds; `rps` = completed requests/s over trailing 10 seconds; `errorRate` = error ratio 0–1 over trailing 10 seconds; `queueDepth` = current non-negative waiting count. Sample each second during experiments. Missing values are null. More than 3 seconds old is stale. Memory is optional, not required.

### Traffic policy
Token Bucket is per service; refill rate and capacity equal the active requests/second limit, using monotonic time and atomic policy clamping. Global queue capacity is 200 with a 50-request cap per service; order is `critical`, `normal`, `background`, FIFO within priority (from trusted service configuration); maximum wait is 2 seconds. No priority aging, dynamic queue-capacity changes, or queue enable/disable toggle are implemented in v1. Queue timeout returns 429 (`QUEUE_TIMEOUT`), explicit rate-limit rejection returns 429 (`RATE_LIMITED`), full queue returns 503 (`QUEUE_FULL`), invalid request returns 400 (`INVALID_REQUEST`), unknown service or invalid path returns 404 (`INVALID_ROUTE`), unsupported HTTP method returns 405 (`METHOD_NOT_ALLOWED`), disabled/unavailable target returns 503 (`SERVICE_UNAVAILABLE`), downstream connection failure returns 502 (`UPSTREAM_CONNECTION_FAILED`), downstream timeout returns 504 (`UPSTREAM_TIMEOUT`), and unexpected internal gateway error returns 500 (`INTERNAL_ERROR`). No automatic retries and no redirect following in v1. Default downstream timeout is 3 seconds. Downstream 4xx and 5xx responses are both `forwarded`; 4xx does not count toward `errorRate`, whereas 5xx does.

### Adaptive policy
Risk `>=0.70`: reduce current limit by 20%; risk `0.45–<0.70`: reduce by 10%; risk `0.30–<0.45`: hold; risk `<0.30` for 10 consecutive valid samples: recover by adding 10% of baseline every 10 seconds. Clamp between 25% and 100% of baseline. Apply a 5-second cooldown between changes. Only rate limit changes in v1. Missing/stale metrics or invalid/unavailable prediction means hold and log; never increase from invalid inputs.

## 3. Operator Journey

### Flow A — Start and inspect the system
1. Operator starts the backend, five services, frontend, database configuration, and required local processes using documented commands.
2. Dashboard calls `GET /api/v1/health` and `GET /api/v1/overview`.
3. Backend reports process/dependency state and each service’s last known status.
4. Dashboard displays service priority, baseline/active limit, latest metrics, timestamp, stale flag, and current experiment state.
5. If a component is unavailable, display the affected component and useful next action. Do not show missing metrics as zero.

### Flow B — Configure and run an experiment
1. Operator chooses a scenario (`normal`, `ramp_up`, `burst`, `sustained_load`, `degraded_service`, or `recovery`) and mode (`fixed` or `adaptive`).
2. Operator supplies validated traffic settings: users, spawn rate, and duration. The backend validates scenario-specific bounds and rejects unsupported values.
3. Operator creates an experiment. Backend persists it in `queued` state and returns its ID.
4. On start, the runner transitions it to `starting`, launches Locust, and sets `running` only after startup is confirmed.
5. The dashboard displays the current state and subscribes to events. Metrics, request outcomes, predictions, and controller events are associated with the experiment ID.
6. The operator may request a stop. Stop is idempotent; the runner terminates Locust and finalizes the run.
7. The final state is `completed` when the run ended normally with sufficient evidence, `cancelled` when deliberately stopped, `failed` for a run failure, or `incomplete` when evidence is insufficient. Partial evidence is retained.

Only one experiment may be active at a time in v1. A second start request while one is active must be rejected clearly or remain queued according to the API contract; it must never run concurrently by accident. The implementation baseline chooses rejection with a conflict response.

### Flow C — Inspect results
1. Operator opens the experiment results page.
2. Frontend fetches the experiment, metric series, predictions, control events, and summary.
3. Results show traffic settings, mode, start/end time, completion state, request outcomes, latency, RPS, error rate, queue depth, policy changes, and model evaluation information where available.
4. Incomplete data is visibly marked. Missing results are unavailable, not guessed.
5. A fixed/adaptive comparison is shown only after an explicit comparison record links compatible runs.


## 4. Request Lifecycle

The Gateway (`http://127.0.0.1:8000`) is the single entry point for experiment/client traffic using the approved fixed `/gateway/` prefix. Remaining route behavior is specified in `GATEWAY_ROUTE_CONTRACT.md`; this does not imply approval of details outside the decision record's scope.

```text
{METHOD} http://127.0.0.1:8000/gateway/{serviceKey}/{downstreamPath}[?query]
```

`serviceKey` is the exact, case-sensitive registry key (`identity`, `core_api`, `query`, `worker`, or `heavy_compute`); the registry's `baseUrl` (`http://127.0.0.1:8001`–`8005`, matching bind addresses) supplies the downstream host exclusively (service ports remain internal). Missing downstream path (`/gateway/{serviceKey}` or `/gateway/{serviceKey}/`) resolves to `/`. Locust and test clients must send experiment traffic through the Gateway data plane, not directly to service ports.

The `/api/v1/*` control-plane REST API and `/api/v1/events` WebSocket endpoint (`BACKEND_SCHEMA.md`) remain separate from `/gateway/...` data-plane traffic. All five simulated services expose diagnostic endpoints (`GET /health`, `GET /metrics`, `GET /status`) for direct monitoring probes (excluded from workload traffic) and the six approved workload operations (`POST /verify`, `POST /process`, `GET /items`, `GET /search`, `POST /jobs`, `POST /compute`; returning path-only `route` values such as `"/verify"`; see `docs/SERVICES_WORKLOAD_CONTRACT.md`). Generic `/work` routes must not be used for v1 Locust scenarios.

1. Gateway receives the request and handles the approved canonical `X-Request-ID`: accepts only a valid UUID and normalizes it, otherwise generates a UUID v4. It uses the same ID throughout the request lifecycle, forwards it downstream, includes it in the Gateway response header and every Gateway error envelope as `error.requestId`. The value is correlation metadata and never an authentication or authorization credential.
2. It validates the route and resolves the configured service: invalid request → `400 INVALID_REQUEST`; unknown key → `404 INVALID_ROUTE`; disabled/unavailable service → `503 SERVICE_UNAVAILABLE`; unsupported HTTP method (`HEAD`, `OPTIONS`, `TRACE`, `CONNECT`, etc.; only `GET`, `POST`, `PUT`, `PATCH`, `DELETE` are supported) → `405 METHOD_NOT_ALLOWED`; invalid downstream path (> 2,048 chars or containing `..`, `%2f`, `%5c`, `%00`, `\`, or malformed percent encoding) → `404 INVALID_ROUTE`. Paths `/items/./details`, `/items//details`, `/%252e%252e/private`, and `/items/%252e%252e/private` are preserved verbatim in v1 without normalization or additional rejection (double-encoded traversal is a documented known limitation).
3. It reads a consistent active-policy snapshot and checks the service Token Bucket (monotonic refill, atomic clamping).
4. Token available → consume token and forward immediately.
5. No token → attempt admission to the bounded global priority queue (200 global, 50 per-service; no queue toggle or dynamic capacity change in v1). If full, return `503 QUEUE_FULL` (`rejected`).
6. A queued request is recorded as `queued` only once it is retained. If dequeued before its 2-second deadline, consume a token and forward. If the deadline expires, return `429 QUEUE_TIMEOUT` (`throttled`). An explicit rate-limit rejection returns `429 RATE_LIMITED`. If the client disconnects, remove it where supported.
7. Forward once with `httpx` (preserving method, query string, and body byte-for-byte; filtering hop-by-hop headers and client `Host`; redirect following disabled; 3-second default timeout; no automatic retries). Return downstream HTTP status and body unchanged without wrapping in the Gateway error envelope. Connection failure → `502 UPSTREAM_CONNECTION_FAILED` (`failed`); timeout → `504 UPSTREAM_TIMEOUT` (`failed`); unexpected internal gateway error → `500 INTERNAL_ERROR` (`failed`, without exposing stack traces, secrets, or raw internal exception messages).
8. Record final disposition, HTTP status, latency, target service, experiment ID, and timestamps. Do not log or persist request bodies, query strings, authorization headers, or secrets.

Outcome interpretation: `queued` is an intermediate lifecycle state (never counted as `forwarded` until actually forwarded). `forwarded` means a downstream response was received and returned unchanged; downstream 4xx does **not** count toward `errorRate`, whereas downstream 5xx **does** count toward `errorRate`. `throttled` means rate limiting or queue wait expiry (`429 RATE_LIMITED` or `QUEUE_TIMEOUT`). `rejected` means invalid request or admission was refused by route/method/path/service/queue policy (`400`, `404`, `405`, or `503`). `failed` means the gateway or downstream transport failed before a normal downstream response (`500`, `502`, or `504`).

## 5. Model Training, Comparison, and Selection Flow

Model comparison is an offline experiment workflow; it is separate from the live per-second prediction/controller loop.

1. Collect completed experiment runs with valid metric samples and run identifiers.
2. Build the versioned binary-label dataset using the documented five-second future-degradation rule. Exclude samples without sufficient future observations.
3. Inspect data quality, missingness, class balance, and the number of independent experiment runs. Keep experiment/run groups intact.
4. Train five candidates: Logistic Regression (baseline), Decision Tree, Random Forest, SVM, and Gradient Boosting.
5. Compare candidates using the same run-aware cross-validation folds and training-only preprocessing/calibration. Keep a separate set of experiment runs untouched for final evaluation.
6. Record accuracy, precision, recall, F1, confusion matrix, TP/FP/TN/FN, false negatives, class distribution, calibration, inference latency, fold variability, and candidate configuration.
7. Select the final model from documented validation evidence. Prioritize recall and false-negative review while considering precision, F1, accuracy, calibration, and inference speed. Do not automatically choose the model with the highest accuracy.
8. Evaluate the selected model once on untouched held-out experiment runs. Preserve the result and limitations; do not tune again against this held-out set.
9. Register/version the selected model, preprocessing, calibration, ordered features, label definition, classification threshold, training data, and evaluation report.
10. The live predictor loads only the registered selected artifact. It returns a calibrated risk probability and model/version metadata, or an explicit unavailable/failed status.

The classification threshold used for metric calculation is selected using validation data only. It is distinct from the controller's risk bands (0.30, 0.45, 0.70), which determine policy actions after a calibrated probability is produced.

## 6. Adaptive Feedback and Recovery

1. Collector emits one sample per second and marks data older than 3 seconds stale.
2. Predictor uses the five standard metrics and the versioned model to return a risk score from 0 to 1, model version, input window, and status.
3. Label target for training: degradation within next 5 seconds, defined initially as `errorRate >= 0.05` for 3 consecutive samples or `latencyMs >= 1000` for 3 consecutive samples. This is a project-specific label, not a universal SLO.
4. Controller runs at most once per second per service and applies the agreed threshold rule. It cannot act on stale/missing metrics or invalid predictions.
5. Proposed policy is validated against 25%–100% of baseline, versioned, and sent to the gateway.
6. Gateway atomically applies it and acknowledges success/failure. The UI distinguishes proposed from applied policy.
7. A 5-second cooldown limits oscillation. Recovery requires risk below 0.30 for 10 consecutive valid samples, then increases by 10% of baseline every 10 seconds until baseline is restored or risk rises again.
8. Each decision records old/new policy, risk, observation window, reason, timestamp, and application status.

If the predictor is unavailable, metrics are stale, or the controller fails, hold the last valid policy and report the problem. Never raise a rate limit because an input is missing.

## 7. Scenario Flows

### Scenario 1 — Normal traffic
Traffic remains within baseline limits. Most requests are forwarded, queue depth remains low, and metrics are collected. In adaptive mode, low risk alone does not increase the limit above baseline.

### Scenario 2 — Burst or sustained overload
Locust increases load. Tokens may be exhausted and requests wait in the bounded queue. Queue-full requests receive 503; expired waits receive 429. Metrics may show rising latency/error rate/queue depth. In adaptive mode, valid high-risk estimates may reduce the active limit within bounds. Show all outcomes; do not hide rejected/throttled traffic from the results.

### Scenario 3 — Service degradation
A named Locust scenario or controlled service-profile setting causes a reproducible slowdown/error condition. The trigger must be recorded as part of experiment configuration. Do not introduce undocumented public failure endpoints. Metrics are sampled, risk is estimated, and any policy change is traceable to the observation window.

### Scenario 4 — Recovery
After the controlled degradation is removed, the system observes recovery. Only 10 consecutive valid samples below the low-risk threshold begin recovery. The rate limit increases gradually under cooldown and never exceeds baseline. If risk rises or inputs become invalid, stop increasing and hold/reassess.

### Scenario 5 — Fixed versus adaptive comparison
Run two separate experiments with matching scenario, users, spawn rate, duration, service profiles, and relevant environment settings. Fixed mode holds configured limits. Adaptive mode permits only bounded rate-limit changes. Explicitly link the two runs; show configuration differences and missing evidence. Repeat runs if feasible and report variability rather than relying on a single favorable run.

## 8. Frontend Screens and Navigation

1. **Overview:** health, active experiment, service cards, latest metrics, active limits, recent events.
2. **Services:** profile, priority, diagnostic endpoints (`/health`, `/metrics`, `/status`), baseline/active limit, current metrics, enablement state.
3. **Experiments / Traffic:** create, start, stop, inspect lifecycle and Locust settings.
4. **Predictions & Control Events:** risk score/status, selected model version, observation window, decisions, and applied/rejected outcomes.
5. **Model Evaluation:** candidate comparison table for the five approved models, with accuracy, precision, recall, F1, confusion matrix, false negatives, calibration, inference latency, fold variability, selected model, and final held-out results. Show dataset/label version and clearly label unavailable or insufficient evidence.
6. **Experiment Results:** time series, request outcomes, policy history, completeness warnings.
7. **Comparisons:** paired fixed/adaptive runs and comparable settings.
8. **System Status:** backend, database, model, runner, WebSocket connectivity.

UI/UX styling and optional 3D details belong in `UI_UX_BRIEF.md`. Core metrics and controls must remain readable without 3D and without color-only signals.

## 9. Failure Paths

- Invalid request: return `400 INVALID_REQUEST`; unknown service or invalid path: return `404 INVALID_ROUTE` with the standard error envelope.
- Unsupported HTTP method: return `405 METHOD_NOT_ALLOWED` with the standard error envelope without forwarding.
- Disabled/unavailable service: return `503 SERVICE_UNAVAILABLE` and registry/health explanation.
- Token unavailable: enter the bounded global priority queue if global/per-service capacity allows; if full, return `503 QUEUE_FULL` without marking `queued`.
- Queue deadline expires: return `429 QUEUE_TIMEOUT` (`throttled`); explicit rate-limit rejection: `429 RATE_LIMITED`.
- Downstream connection failure: `502 UPSTREAM_CONNECTION_FAILED`; timeout: `504 UPSTREAM_TIMEOUT`; unexpected internal gateway error: `500 INTERNAL_ERROR` (with `requestId`, no stack traces, secrets, or raw internal exception messages).
- Predictor/model unavailable: record unavailable status, hold policy.
- Stale/missing metrics: flag them, do not zero-fill for control.
- Controller proposes out-of-bounds policy: reject, retain current policy, record reason.
- Database unavailable: keep request path running on last valid in-memory policy, buffer writes up to configured bound, surface warnings, mark evidence incomplete if writes are dropped.
- Runner crashes: stop child processes, finalize timestamps/status, retain partial evidence.
- WebSocket disconnect: show disconnected/stale state, reconnect with backoff, refetch REST overview on reconnect.

## 10. Live Event and Traceability Rules

Every event has a type, UTC timestamp, event ID, optional experiment/service IDs, and payload. The event envelope is defined in `BACKEND_SCHEMA.md`. Events are notifications, not the only source of truth; after reconnect, the client fetches current state from REST. Use correlation IDs to connect request/metric/prediction/control activity. Never expose secrets or full request payloads.

## 11. Document Governance

`PRD.md` defines requirements; `GATEWAY_ROUTE_CONTRACT.md` defines canonical Gateway technical behavior; `docs/SERVICES_WORKLOAD_CONTRACT.md` defines canonical five-service workloads, diagnostics, responses, and degradation/saturation; `TRD.md` defines algorithms/architecture; `BACKEND_SCHEMA.md` remains authoritative for exact REST/database/WebSocket contracts; this file defines user/system flow; `IMPLEMENTATION_PLAN.md` defines delivery order. The decision record identifies the approval scope. Update related documents and tests together when a contract changes.
