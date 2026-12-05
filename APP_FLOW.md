# SentinelFlow — Application Flow

**Version:** Revised review draft 1.1
**Purpose:** Describe operator journeys and the system’s end-to-end behavior.  
**Related documents:** `PRD.md`, `TRD.md`, `BACKEND_SCHEMA.md`, `IMPLEMENTATION_PLAN.md`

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
Token Bucket is per service; refill rate and capacity equal the active requests/second limit. Global queue capacity is 200 with a 50-request cap per service; order is critical, normal, background, FIFO within priority; maximum wait 2 seconds. Queue timeout returns 429, full queue returns 503, unknown route returns 404, unavailable target returns 503, downstream connection failure returns 502, and downstream timeout returns 504. No automatic retries in v1. Default downstream timeout is 3 seconds.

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

The gateway is the single entry point for experiment/client traffic. The earlier flow described resolving a service through the registry but did not specify the client URL used to select that service.

The current proposed form is:

```text
{METHOD} http://localhost:8000/gateway/{serviceKey}/{downstreamPath}[?query]
```

This `/gateway/` prefix is **proposed and pending team approval**. It is not an approved route until the team records the decision and the related documents/contracts are synchronized. If approved, `serviceKey` is the exact registry key (`identity`, `core_api`, `query`, `worker`, `heavy_compute`); the registry's `baseUrl` supplies the downstream host. Locust and test clients must send experiment traffic through the gateway, not directly to service ports.

The `/api/v1/*` control-plane API and WebSocket endpoint `/api/v1/events` remain separate from data-plane traffic. The current backend schema uses camelCase API fields and defines `requestId` in the Section 5.5 error envelope. These details are aligned; the proposed `/gateway/` data-plane prefix and `X-Request-ID` header remain separate team-approval items.

The five services currently have only `/health` and `/metrics` paths explicitly defined. Those paths support direct monitoring probes and are not a substitute for agreed workload endpoints. Member 3 must define the downstream workload operations and controlled-degradation mechanism before realistic Locust scenarios are implemented.


1. Gateway receives the request and generates/propagates a request/correlation ID.
2. It validates the route and resolves the configured service.
3. Unknown target → 404; disabled/unavailable service → 503.
4. It reads a consistent active-policy snapshot and checks the service Token Bucket.
5. Token available → consume token and forward. No token → queue only if configured and both queue bounds allow it; otherwise return 429. Queue full → 503.
6. A queued request is recorded as `queued` only once it is retained. If dequeued before its deadline, consume a token and forward. If the deadline expires, return 429. If the client disconnects, remove it where supported.
7. Downstream response is returned without automatic retry. Connection failure → 502; timeout after 3 seconds → 504.
8. Record final disposition, HTTP status, latency, target service, experiment ID, and timestamps. Do not persist request bodies or secrets.

Outcome interpretation: `queued` is an intermediate lifecycle state. `forwarded` means a downstream response was received; downstream 5xx still counts as a request error. `throttled` means rate/wait limit returned 429. `rejected` means admission was refused by route/service/queue policy. `failed` means the gateway or downstream transport failed before a normal downstream response.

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
2. **Services:** profile, priority, health/metrics endpoints, baseline/active limit, current metrics, enablement state.
3. **Experiments / Traffic:** create, start, stop, inspect lifecycle and Locust settings.
4. **Predictions & Control Events:** risk score/status, selected model version, observation window, decisions, and applied/rejected outcomes.
5. **Model Evaluation:** candidate comparison table for the five approved models, with accuracy, precision, recall, F1, confusion matrix, false negatives, calibration, inference latency, fold variability, selected model, and final held-out results. Show dataset/label version and clearly label unavailable or insufficient evidence.
6. **Experiment Results:** time series, request outcomes, policy history, completeness warnings.
7. **Comparisons:** paired fixed/adaptive runs and comparable settings.
8. **System Status:** backend, database, model, runner, WebSocket connectivity.

UI/UX styling and optional 3D details belong in `UI_UX_BRIEF.md`. Core metrics and controls must remain readable without 3D and without color-only signals.

## 9. Failure Paths

- Unknown route: return 404 with the standard error envelope.
- Disabled/unavailable service: 503 and registry/health explanation.
- Token unavailable: queue if allowed; otherwise 429.
- Queue full: 503; do not claim it was queued.
- Queue deadline expires: 429.
- Downstream connection failure: 502; timeout: 504.
- Predictor/model unavailable: record unavailable status, hold policy.
- Stale/missing metrics: flag them, do not zero-fill for control.
- Controller proposes out-of-bounds policy: reject, retain current policy, record reason.
- Database unavailable: keep request path running on last valid in-memory policy, buffer writes up to configured bound, surface warnings, mark evidence incomplete if writes are dropped.
- Runner crashes: stop child processes, finalize timestamps/status, retain partial evidence.
- WebSocket disconnect: show disconnected/stale state, reconnect with backoff, refetch REST overview on reconnect.

## 10. Live Event and Traceability Rules

Every event has a type, UTC timestamp, event ID, optional experiment/service IDs, and payload. The event envelope is defined in `BACKEND_SCHEMA.md`. Events are notifications, not the only source of truth; after reconnect, the client fetches current state from REST. Use correlation IDs to connect request/metric/prediction/control activity. Never expose secrets or full request payloads.

## 11. Document Governance

`PRD.md` defines requirements; `TRD.md` defines algorithms/architecture; `BACKEND_SCHEMA.md` defines exact REST/database/WebSocket contracts; this file defines user/system flow; `IMPLEMENTATION_PLAN.md` defines delivery order. The canonical coding-agent file is `AGENTS.md`. Update related documents and tests together when a contract changes.
