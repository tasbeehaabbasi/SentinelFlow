# SentinelFlow — Technical Requirements Document (TRD)

**Version:** Revised review draft 1.1
**Status:** Ready for team review; validate prototype defaults through tests  
**Related documents:** `PRD.md`, `APP_FLOW.md`, `BACKEND_SCHEMA.md`, `IMPLEMENTATION_PLAN.md`

## 1. Purpose and Scope

This document specifies the technical architecture, process boundaries, gateway algorithms, metrics pipeline, ML baseline, controller safety rules, persistence boundary, frontend integration, network demonstration, and test strategy for SentinelFlow. The project is a local academic prototype, not a production gateway.

## 2. Architecture Principles

1. Monitoring measures; ML estimates; the controller decides; the gateway enforces.
2. Service profiles and priorities are configuration-driven.
3. The request path uses in-memory policy/limiter/queue state; it does not wait for a database write per request.
4. Every experiment, metric, prediction, policy change, and comparison must be traceable.
5. Invalid or stale inputs must never be silently replaced with zero or treated as low risk.
6. Model quality and performance claims must come from held-out, repeatable experiments.
7. Shared contracts in `BACKEND_SCHEMA.md` and the canonical decisions in `PRD.md` take precedence over examples in older notes.

## 3. Technology Stack

| Layer | Required direction | Notes |
|---|---|---|
| Backend and gateway | Python, FastAPI, Uvicorn | Async handlers where useful; avoid blocking I/O in async routes |
| Downstream HTTP client | `httpx` | Use one client library consistently; configure explicit timeouts |
| Concurrency | `asyncio` and async-safe state management | Protect shared token buckets/policy state from races |
| DSA | Token Bucket, priority queue, bounded queue, dictionaries/hash maps, rolling-window tracking | Implement and test as identifiable modules |
| Data processing | pandas, NumPy | Dataset preparation and evaluation |
| ML | scikit-learn: Logistic Regression, Decision Tree, Random Forest, SVM, and Gradient Boosting | Logistic Regression is the baseline; compare the four additional approved candidates using run-aware evaluation and select by documented evidence |
| Persistence | Supabase PostgreSQL | SQL schema/migrations; database not in per-request critical path |
| Frontend | React + TypeScript | Typed API client and event payloads |
| Charts | Recharts | Use the same library across the dashboard unless team explicitly changes the contract |
| Styling | Tailwind CSS | Visual direction documented separately |
| Live updates | WebSocket | REST is source for initial load and resynchronization |
| Traffic | Locust | Controlled scenario generation |
| Tests | pytest for backend; Vitest + React Testing Library for frontend | Run relevant checks in CI/local workflow |
| Network simulation | Cisco Packet Tracer | Separate topology/demo; it does not execute the Python application |
| Configuration | environment variables, `.env` locally, `.env.example` committed | Never commit real credentials |
| Optional 3D | Three.js / React Three Fiber | Optional and non-blocking; not part of acceptance-critical behavior |

## 4. Logical Components and Responsibilities

1. **Locust clients:** generate controlled HTTP traffic and retain test settings/results.
2. **API gateway:** receives requests, resolves target, checks service state, applies token/queue policy, forwards requests, maps errors, and records lifecycle events.
3. **Registry:** stores service key/name/base URL/health path/metrics path/priority/enabled/baseline rate limit.
4. **Traffic manager:** per-service Token Buckets and one bounded global priority queue with per-service caps.
5. **Five services:** independently addressable simulated services with `/health` and `/metrics` endpoints and controllable profiles.
6. **Metrics collector:** one-second sampling during active experiments; validates, timestamps, aggregates, and persists observations.
7. **Experiment runner:** launches/stops Locust as a managed subprocess; only one experiment active at a time in the initial version.
8. **ML predictor:** offline training plus versioned inference artifact; returns a probability/status and metadata.
9. **Adaptive controller:** consumes valid predictions/metrics and proposes bounded rate-limit changes.
10. **Persistence:** stores configuration and history; failure must not silently corrupt in-memory policy.
11. **Frontend:** renders API/event data and sends supported operator commands.
12. **Packet Tracer:** separate logical networking illustration and explanation.

### 4.1 Process layout
Use the following local defaults unless a documented port conflict requires an explicit configuration change:

| Component | Default address |
|---|---|
| Gateway/API | `http://localhost:8000` |
| Identity Service | `http://localhost:8001` |
| Core API Service | `http://localhost:8002` |
| Query Service | `http://localhost:8003` |
| Worker Service | `http://localhost:8004` |
| Heavy Compute Service | `http://localhost:8005` |
| Frontend development server | `http://localhost:5173` |

All addresses must be configurable through environment variables. Do not hard-code them in frontend components or service logic.

## 5. Service Contracts

### 5.1 Registry fields
Canonical service record fields: `id` (UUID), `key`, `name`, `baseUrl`, `healthEndpoint`, `metricsEndpoint`, `priority`, `enabled`, `configuredRpsLimit`, `createdAt`, `updatedAt`. Internal priority values are `critical`, `normal`, `background`; UI labels may be High, Normal, Low. Health path defaults to `/health`, metrics path to `/metrics`.


### 5.2 Metrics
Emit a sample each second during an experiment. `cpu` is percent 0–100; `latencyMs` is p95 latency over trailing 10 seconds; `rps` and `errorRate` use the trailing 10 seconds; `errorRate` is a ratio 0–1; `queueDepth` is an instantaneous non-negative integer. Mark values unavailable as `null`. Data older than 3 seconds is stale and must not drive adaptive changes. Memory is optional, not required by the shared metrics contract.

Service `/health` reports reachability/readiness, not performance quality. `/metrics` returns the common metric shape and timestamp/quality metadata. Simulated services may expose controlled degradation only through an experiment-controlled mechanism, not an undocumented production route.



### 5.3 Client-to-service data-plane route

The previous TRD defined route resolution through the service registry but did not define the URL a client or Locust sends to select a service. This is an integration-critical contract gap.

The current proposal is `/gateway/{serviceKey}/{downstreamPath}` on the gateway host (for local development, `http://localhost:8000`). The key must match the registry key exactly. The registry `baseUrl`, never a client-supplied host, determines the downstream destination. The proposed route is pending team approval and must not be implemented as canonical until that approval is recorded.

If approved, use one FastAPI catch-all data-plane route and explicitly support the no-downstream-path form as well as a trailing slash. Preserve method, query, and body semantics. Do not persist request bodies, credentials, authorization headers, or query strings. Do not add route-level priority or client-controlled priority; use the configured service priority.

The route proposal's security rules must be finalized before coding: inspect the raw path safely, reject traversal (including encoded dot-segment forms), encoded slash/backslash, backslashes, null bytes, and over-limit paths; define a numeric maximum path length; and avoid accidental double-decoding or path normalization when forwarding. The exact behavior for unsupported methods, downstream 4xx responses, request IDs, and error codes must match the approved shared contract.

The only downstream paths currently established for each simulated service are `/health` and `/metrics`. These are service probes, not Locust workload endpoints. Member 3 must define and document the simulated workload paths and experiment-controlled degradation behavior before Locust integration tests are finalized. Do not invent those paths.

## 6. Gateway and DSA Algorithms

### 6.1 Request lifecycle
1. Validate HTTP method/path and resolve the target from the registry.
2. Return 404 for an unknown route/target and 503 for a disabled/unavailable target.
3. Read a consistent snapshot of the service’s active policy.
4. Attempt to admit the request using the service’s Token Bucket.
5. If no token is available, attempt admission to the bounded global priority queue when its global and per-service capacity limits permit it. If the queue is full, return 503; if the request's maximum queue wait expires, return 429. The current shared contract does not define a queue-enabled configuration flag, so do not add a queue toggle without an approved contract change.
6. On admission (including dequeue), consume one token and forward once using `httpx` with a 3-second default downstream timeout.
7. Return the downstream response. Map connection errors to 502 and timeout to 504. Do not automatically retry in the first version.
8. Record admission/final outcome, status, timing, target, experiment, and correlation/request ID without storing request bodies or secrets.

A request enters `queued` only after it is actually retained. It may later transition to `forwarded`, `throttled`, `rejected`, or `failed`. A downstream 5xx is a forwarded response but contributes to error metrics; a connection failure/timeout is `failed`.

### 6.2 Token Bucket
Use one bucket per service. `refill_rate = active_rate_limit` tokens per second; `capacity = active_rate_limit` tokens, permitting at most approximately one second of burst capacity. Use monotonic time for refill calculations. Synchronize concurrent updates and token consumption. When the controller changes the active rate, atomically update refill rate and capacity; clamp the current balance to the new capacity. A request consumes a token when admitted to forwarding, not when first queued.

Required tests: within-limit traffic, over-limit traffic, refill over time, capacity clamp after policy update, concurrency/race behavior, and no-token queue/timeout outcomes.

### 6.3 Priority queue
Use a bounded global priority queue: total capacity 200 and no more than 50 waiting requests for any one service. Order by `critical`, `normal`, `background`, then FIFO sequence within priority. Maximum wait is 2 seconds. Queue timeout returns 429; queue-full returns 503. Remove disconnected/cancelled requests where supported. Track queue depth by service. Since maximum wait is shorter than the 5-second aging interval, aging is not part of the default implementation; if max wait is later increased, starvation mitigation must be specified and tested before enabling it.

### 6.4 Active policy
The gateway’s in-memory active policy is authoritative for request decisions. Each update has a monotonically increasing version per service and is validated before atomic application. Persist a policy snapshot and control event asynchronously. If persistence fails, continue enforcing the last valid in-memory policy, expose a persistence warning, and retry/repair the durable record; never report a database-persisted policy as applied unless application succeeded.

## 7. Monitoring and Persistence Pipeline

During an experiment, sample once per second. Compute rolling p95 latency, completed RPS, and error ratio over the trailing 10 seconds; current CPU and queue depth are point-in-time values. Store UTC timestamps and observation window start/end. A missing value remains null. After three seconds without a new sample, mark the metric stale. Batch database writes; the in-memory request path must not wait on them.

A database outage must be visible. Keep a bounded in-memory buffer for metric/event writes; if it fills, increment a dropped-write counter, emit a warning, and mark the experiment’s evidence incomplete. Do not silently claim the run is complete with full evidence. Retention defaults to keeping project experiment data until the team manually removes it; do not automatically delete experiment evidence in the prototype.

## 8. ML Pipeline

### 8.1 Task and label
Binary classification: estimate whether a service will satisfy the project’s degraded condition within the next 5 seconds. At each one-second sample, positive label means that in the next 5 seconds either `errorRate >= 0.05` for 3 consecutive samples or `latencyMs >= 1000` for 3 consecutive samples. These are explicit initial operational thresholds, not universal service-health standards. Exclude samples without enough future observations and version the label definition.

### 8.2 Features and training

Initial features: `cpu`, `latencyMs`, `rps`, `errorRate`, `queueDepth`. Validate units, missingness, and ranges. Do not impute unavailable live inputs to zero.

Train Logistic Regression as the baseline and compare four additional approved candidates: Decision Tree, Random Forest, SVM, and Gradient Boosting. Use experiment/run-aware cross-validation for candidate comparison and hyperparameter tuning. All samples belonging to one experiment run must remain in the same fold; do not randomly split adjacent time samples across training and validation folds. Fit preprocessing, feature transformations, and probability calibration only within the training portion of each fold. Do not use the final held-out experiment runs during tuning or selection.

**Candidate implementation and fair comparison rules:**
- Use scikit-learn `LogisticRegression`, `DecisionTreeClassifier`, `RandomForestClassifier`, `SVC`, and `GradientBoostingClassifier`. These are the five approved candidates; Logistic Regression is the baseline, not the predetermined winner.
- Compare candidates using the same dataset version, five-feature input definition, group-aware folds, evaluation labels, and held-out run set. Group on the experiment/run identifier; where one experiment contains multiple services, keep all samples from that experiment together to avoid cross-service/run leakage.
- Prefer `StratifiedGroupKFold` when enough independent runs and class representation permit it. If it is not viable, use `GroupKFold` or another explicitly justified group-preserving strategy and document the class-distribution limitation. Never use random row-wise splitting.
- Build a separate scikit-learn `Pipeline` for each candidate. Scale numeric features inside the pipeline for Logistic Regression and SVM. Scaling is not required for Decision Tree, Random Forest, or Gradient Boosting. Fit all preprocessing only on each training fold.
- SVM must provide a calibrated probability for the controller. Use a group-aware calibration design; calibration data must not leak across experiment runs or come from the final held-out set. Record the calibration method and fitted calibration artifact.
- Inspect positive/negative class counts overall and per run. If class weighting or resampling is tested, apply it only to training data inside each fold and record it. Never resample the complete dataset before splitting.
- Record random seeds, package/library versions, candidate hyperparameters, search space, scoring rule, fold assignments, feature order, preprocessing, and calibration settings. Use comparable tuning budgets for all candidates.
- Define degradation as the positive class. For every candidate report accuracy, precision, recall, F1, confusion matrix (TP/FP/TN/FN), false negatives, class distribution, probability-calibration results (Brier score and a reliability/calibration view where feasible), and inference latency. Report fold mean and standard deviation and pooled out-of-fold metrics where practical.
- Record the classification threshold used to convert probability into a positive/negative prediction. Choose it using cross-validation/validation data only, before the final held-out evaluation. This threshold is not the same as the controller's risk bands at 0.30, 0.45, and 0.70.
- Select the model using documented evidence: prioritize recall and false-negative risk, then consider precision, F1, accuracy, calibration quality, and inference latency together. Do not automatically select the highest-accuracy candidate. If evidence is weak or candidates are statistically/practically indistinguishable, state that limitation instead of claiming a definitive winner.

### 8.3 Evaluation and inference

For every candidate, report **accuracy, precision, recall, and F1**, confusion matrix, class distribution, false negatives, probability-calibration results, and inference latency. Report fold-level mean and standard deviation plus pooled out-of-fold results where practical. Report the same measures for the final held-out evaluation. Accuracy is mandatory but is not sufficient alone. If the dataset is too small or results are poor, disclose that and collect more data; do not fabricate a quality claim.

The final held-out experiment runs must remain untouched until the candidate, hyperparameters, preprocessing, calibration, and classification threshold have been selected. Evaluate the selected pipeline once on that set. Do not revise the model or threshold based on held-out results; any later revision requires a new untouched evaluation set.

Inference returns `riskScore` from 0 to 1, selected model version, observation window, status, and reason when unavailable/failed. Use a calibrated probability output suitable for the controller's risk thresholds. Missing/stale features yield an unavailable result, not a fabricated score. Persist the selected model version, training-data and label versions, ordered feature list, preprocessing/calibration artifacts, classification threshold, candidate comparison report, held-out metrics, and known limitations.

## 9. Adaptive Controller

Evaluate at most once per second per service. Only the rate limit changes dynamically in the first version; queue capacity and priority remain fixed across fixed/adaptive runs. Initial controller defaults:

- Risk `>= 0.70`: multiply current limit by 0.80.
- Risk `>= 0.45` and `< 0.70`: multiply current limit by 0.90.
- Risk `< 0.30` for 10 consecutive valid samples: recovery; increase by 10% of the configured baseline every 10 seconds.
- Risk `0.30–<0.45`: hold.
- Clamp the active limit to 25%–100% of configured baseline.
- Apply a 5-second per-service cooldown between changes.
- Missing/stale metrics or unavailable/invalid prediction: hold the last valid policy, emit an event, and never increase the limit.

Record old/new policy, risk score/status, input window, reason, controller version, and whether gateway application succeeded. These settings are configurable prototype defaults and must be calibrated through experiments.

## 10. Experiment Execution

The API creates and validates an experiment record, then the runner launches Locust as a subprocess. Only one experiment can run at once. State transitions: `queued → starting → running → stopping → completed`; failures may end in `failed`, user stop may end in `cancelled`, and incomplete evidence may end in `incomplete`. State changes must be validated and timestamped. A start request is idempotent or rejected clearly if already active; stop is idempotent. On API/runner shutdown, terminate the child process, finalize status, and preserve partial evidence.

Fixed and adaptive runs are separate experiment records. Comparison records explicitly link one fixed run and one adaptive run. The backend checks scenario, traffic settings, duration, service profile/configuration, and available evidence before declaring them compatible.

## 11. Frontend and Real-Time Boundary

React + TypeScript consumes the versioned REST API and WebSocket events. Initial page load and reconnect recovery use REST. WebSocket messages use a versioned envelope with event ID, type, UTC timestamp, optional experiment/service IDs, and payload. Client reconnect uses bounded exponential backoff and refetches overview after reconnect. The UI must show stale connection/data states and never interpolate fake live values.

Core pages: Overview, Services, Experiments/Traffic, Predictions & Control Events, Experiment Results/Comparisons, and System Status. 3D is optional and cannot hide or replace accessible metric/status information.

## 12. Computer Networks Demonstration

Packet Tracer is a separate demonstration showing a client, network path/router or switch as appropriate to the selected topology, gateway concept, and service endpoints. The topology, addressing, routing, and screenshots/diagram must be documented by the team. Do not claim the Packet Tracer simulation executes or controls the Python services.

## 13. Security and Configuration

Keep secrets in local environment variables and commit only `.env.example`. Default services bind to localhost. Never log credentials, authorization headers, or full request bodies. If the demo is exposed to a LAN or public network, authentication/authorization for operator endpoints and safe CORS settings become mandatory before exposure. Do not use real personal or production data.

## 14. Testing Strategy

- **Unit:** Token Bucket refill/concurrency, priority/FIFO queue and caps, controller thresholds/bounds/cooldown/recovery, metric validation/staleness, label generation, experiment transitions.
- **Integration:** gateway-to-service routing, 404/429/502/503/504 behavior, queued request lifecycle, policy update application, metric persistence, predictor/controller boundary, WebSocket event format.
- **End-to-end:** run Locust scenarios in fixed/adaptive modes; stop and cleanup; compare only compatible runs; verify dashboard uses live API/events.
- **Failure paths:** unavailable service, stale metrics, predictor unavailable, database outage, runner crash, user cancellation, queue overflow, and frontend reconnect.

## 15. Technical Risks and Change Control

Main risks are small/biased ML data, inconsistent contracts, controller oscillation, queueing complexity, persistence outages, and late integration. Mitigate with versioned contracts, conservative bounds, honest evaluation, bounded buffers, and early integration. Any change to metric semantics, enums, API payloads, controller behavior, or database schema must be updated across this TRD, PRD, APP_FLOW, BACKEND_SCHEMA, frontend types, and tests in the same change set.
