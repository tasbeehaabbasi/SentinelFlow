# SentinelFlow — Product Requirements Document (PRD)

**Version:** 1.2 (Gateway prefix and workload paths confirmed)
**Status:** Fixed `/gateway/` prefix and five service workload paths are approved as recorded in `docs/decisions/2026-12-17-gateway-workload-contract.md`; other Gateway details retain their separately established approval status. Numeric ML, controller, and simulation defaults remain subject to experimental validation
**Purpose:** Define what SentinelFlow must do and how the team will judge whether it works.

## 1. Product Overview

### 1.1 Summary
SentinelFlow is an academic prototype of an adaptive API gateway for five simulated microservices. It routes requests, applies Token Bucket rate limiting and priority-aware bounded queuing, collects service/traffic metrics, estimates near-term service-degradation risk using a selected, versioned classifier chosen after evaluating Logistic Regression, Decision Tree, Random Forest, SVM, and Gradient Boosting, and uses a separate adaptive controller to adjust gateway policy within safe bounds. A React + TypeScript dashboard presents live state and experiment results. Supabase PostgreSQL stores experiment records and historical evidence. Locust generates controlled traffic. Cisco Packet Tracer is a separate networking demonstration, not part of the running Python application.

This is a controlled academic prototype, not a production API gateway or a security product. It must not claim that ML prevents every failure or improves performance until controlled experiments support the claim.

### 1.2 Problem and vision
Bursts or sustained request load can increase latency, errors, and waiting queues. A fixed policy cannot react to changing observed conditions. SentinelFlow demonstrates an explainable loop: observe → estimate risk → decide policy → enforce policy → measure the result.

## 2. Goals and Non-Goals

### 2.1 Goals
1. Route client requests through one FastAPI gateway to registered simulated services.
2. Implement and test a Token Bucket limiter, a bounded priority queue, and explicit request outcomes.
3. Provide five configurable service profiles with diagnostic endpoints (`/health`, `/metrics`, `/status`) and approved simulated workload operations (`docs/SERVICES_WORKLOAD_CONTRACT.md`).
4. Collect consistent time-series metrics and controlled Locust experiments.
5. Build a reproducible dataset, use Logistic Regression as a baseline, compare Decision Tree, Random Forest, SVM, and Gradient Boosting, and select a model for near-term degradation-risk classification using run-aware evaluation.
6. Keep monitoring, prediction, policy decision, and policy enforcement as separate responsibilities.
7. Apply adaptive rate-limit changes only within configured bounds and record every decision.
8. Show actual backend state, metrics, predictions, policy changes, and errors in the dashboard.
9. Compare fixed and adaptive modes using compatible traffic scenarios and disclose differences.
10. Demonstrate relevant network concepts separately in Packet Tracer.

### 2.2 Non-goals
- Production-grade availability, security, or multi-region operation.
- Enterprise authentication, billing, identity management, or a real business domain.
- Predicting an exact failure time or guaranteeing prevention of service failure.
- Making load balancing the primary innovation.
- Requiring 3D visualization for core functionality.
- Treating mock values, seeded examples, or a successful model-training command as evidence of real system performance.

## 3. Users and Their Needs

**Primary user:** project operator/demonstrator. They need to run scenarios, inspect service health and traffic, understand why a policy changed, review request outcomes, and compare fixed/adaptive results. Instructors and reviewers need traceable requirements, tests, and evidence.

The interface must distinguish measured values, predictions, applied policies, stale/unavailable data, and illustrative demo data. Health must not be communicated by color alone.

## 4. Product Scope and Canonical Contracts

### 4.1 Responsibility boundaries
- **Gateway:** route requests, apply active policy, enforce rate limiting/queue behavior, return documented responses, and record request outcomes.
- **Metrics collector:** sample, validate, timestamp, and persist observations; it never changes policy.
- **ML predictor:** estimate risk from valid features; it never mutates gateway policy.
- **Adaptive controller:** choose bounded policy changes and recovery steps; it never forwards HTTP requests.
- **Gateway policy state:** authoritative for enforcement at request time. The database is durable history, not a synchronous per-request decision dependency.
- **Frontend:** display real API/event data and send supported operator actions; never invent live measurements.

### 4.2 Simulated services
These are configurable prototype simulation defaults, not measured capacity, guaranteed throughput, or real-world performance benchmarks.

| Stable key | Display name | Port | Internal priority | UI label | Initial limit (requests/s) | Intended profile |
|---|---|---:|---|---|---:|---|
| `identity` | Identity Service | 8001 | `critical` | High | 80 | Steady, low-latency simulated identity/verification operations (`POST /verify`) |
| `core_api` | Core API Service | 8002 | `critical` | High | 60 | Main simulated operations, bursty writes, occasional errors (`POST /process`, `GET /items`) |
| `query` | Query Service | 8003 | `normal` | Normal | 100 | Read-heavy, high-throughput simulated query workload (`GET /search`) |
| `worker` | Worker Service | 8004 | `background` | Low | 30 | Slower simulated operations and queue buildup (`POST /jobs`) |
| `heavy_compute` | Heavy Compute Service | 8005 | `background` | Low | 20 | Resource-intensive simulated compute work that degrades under load (`POST /compute`) |

Use the internal enum values in APIs, database records, and code. “High / Normal / Low” are display labels only. Priority must be read from configuration, never inferred from a service name. See `docs/SERVICES_WORKLOAD_CONTRACT.md` for diagnostic endpoints (`/health`, `/metrics`, `/status`), workload contracts, and configurable degradation/saturation defaults.

### 4.3 Standard metrics contract
The required metric names in API JSON are camelCase. Database column names use snake_case.

| API field | Definition | Unit / valid range |
|---|---|---|
| `cpu` | Simulated or measured CPU utilization for the service | Percent, 0–100 |
| `latencyMs` | p95 response latency over the trailing 10-second window | Milliseconds, non-negative |
| `rps` | Completed requests per second over the trailing 10-second window | Requests/s, non-negative |
| `errorRate` | Failed downstream/gateway request ratio over the trailing 10-second window | Ratio 0–1; `0.05` = 5% |
| `queueDepth` | Current number of requests waiting in the gateway queue for that service | Integer ≥ 0 |

Emit one metric sample per service per second during an active experiment. `latencyMs`, `rps`, and `errorRate` are windowed over the preceding 10 seconds; `queueDepth` and `cpu` are current observations at sample time. If a value cannot be measured, store `null`, not zero. A value older than 3 seconds is stale and must be flagged as stale/unavailable for control decisions. Memory is optional diagnostic data and is not part of the required contract.

### 4.4 Request lifecycle outcomes
Record a request lifecycle event for each meaningful transition. `queued` is an intermediate state, not a successful completion. A request leaves the queue as `forwarded`, `throttled`, `rejected`, or `failed`.

- `forwarded`: downstream call completed and the gateway returned the downstream HTTP status and response body unchanged. Downstream 4xx responses count as completed forwarding events and do **not** count toward `errorRate`; downstream 5xx responses count as completed forwarding events and **do** count toward `errorRate`.
- `queued`: request was actually retained in a bounded queue and is waiting.
- `throttled`: request was explicitly rate-limited or its queue wait expired; return HTTP 429 (`RATE_LIMITED` or `QUEUE_TIMEOUT`).
- `rejected`: request was invalid or refused because the route, method, target, queue, or policy disallows it; use `INVALID_REQUEST` (400), `INVALID_ROUTE` (404), `METHOD_NOT_ALLOWED` (405), `SERVICE_UNAVAILABLE` (503), or `QUEUE_FULL` (503) as appropriate.
- `failed`: a gateway internal error or upstream timeout/connection failure prevented a normal downstream response; use HTTP 500 (`INTERNAL_ERROR`), 502 (`UPSTREAM_CONNECTION_FAILED`), or 504 (`UPSTREAM_TIMEOUT`) as appropriate (without exposing stack traces, secrets, or raw internal exception messages).

Do not count a queued request as forwarded before it is actually forwarded. Keep admission outcome, final outcome, HTTP status, and timing distinct in records.

### 4.5 Gateway and queue defaults
- Token Bucket is scoped per service. Its refill rate equals that service’s active limit in tokens/second; bucket capacity equals one second of the active limit. Refill calculations use monotonic time, rate/capacity updates are applied atomically with existing tokens clamped to the new capacity, and tokens must never be negative or exceed capacity. Consume a token when a request is admitted for forwarding, including after dequeue.
- When no token is available, a request may wait in the bounded global priority queue. Global queue capacity is 200 requests, with a maximum of 50 queued requests per service; maximum wait is 2 seconds. Queue ordering is `critical` before `normal` before `background`, FIFO within a priority, using trusted service configuration rather than client input or route-level overrides. No priority aging, dynamic queue-capacity changes, or queue enable/disable toggle are implemented in v1. Queue timeout returns 429 (`QUEUE_TIMEOUT`); full queue returns 503 (`QUEUE_FULL`). Cancellation/disconnect removes a queued request where the framework permits it.
- The approved Gateway error catalogue is `INVALID_REQUEST` (400), `INVALID_ROUTE` (404), `METHOD_NOT_ALLOWED` (405), `RATE_LIMITED` (429), `QUEUE_FULL` (503), `QUEUE_TIMEOUT` (429), `SERVICE_UNAVAILABLE` (503), `UPSTREAM_CONNECTION_FAILED` (502), `UPSTREAM_TIMEOUT` (504), and `INTERNAL_ERROR` (500). Do not expose stack traces, secrets, or raw internal exception messages. Do not retry automatically and do not follow downstream redirects in v1.
- Request timeout is 3 seconds by default. This is a prototype default and may be changed only in the shared contracts and tests.

### 4.6 Experiment lifecycle and comparison
Only one traffic experiment may be active at a time in the initial prototype. Each experiment has its own persisted record and canonical status: `queued`, `starting`, `running`, `stopping`, `completed`, `failed`, `cancelled`, or `incomplete`. The backend is the source of truth for status; `running` is set only after the runner confirms startup. Stop requests are idempotent. On stop or crash, stop the Locust process, finalize timestamps, persist the best available summary, and mark the run `incomplete` if evidence is insufficient.

Fixed mode uses the initial configured rate limits and the same queue rules. Adaptive mode uses the same traffic and queue rules but allows the controller to change active rate limits within the bounds below. Comparisons must link an explicit fixed run to an adaptive run and validate matching scenario, user count, spawn rate, duration, service profiles, and relevant environment settings. Report any mismatch; do not imply a controlled comparison when settings differ.

### 4.7 Data-plane prefix and service workload paths (Confirmed scope)

The project-owner confirmation recorded in `docs/decisions/2026-12-17-gateway-workload-contract.md` approves the fixed `/gateway/` v1 prefix and the five service workload paths in `docs/SERVICES_WORKLOAD_CONTRACT.md`. The route notation below describes their use together; it does not imply blanket approval of every Gateway contract detail.

```text
{METHOD} http://127.0.0.1:8000/gateway/{serviceKey}/{downstreamPath}[?query]
```

- **Planes separated:** Control plane lives under `/api/v1/*` (REST) and `/api/v1/events` (WebSocket, `BACKEND_SCHEMA.md`); data plane lives under `/gateway/{serviceKey}/{downstreamPath}` on `http://127.0.0.1:8000`.
- **Service resolution:** `serviceKey` is exact and case-sensitive (`identity`, `core_api`, `query`, `worker`, `heavy_compute`). The destination host/URL comes exclusively from the Service Registry using `http://127.0.0.1:8001` through `http://127.0.0.1:8005` (matching bind addresses); service ports remain internal and client-supplied hosts/ports/URLs are never accepted. Missing downstream path or trailing slash resolves to `/`.
- **Methods and path validation:** Supported methods are `GET`, `POST`, `PUT`, `PATCH`, `DELETE`; unsupported methods (`HEAD`, `OPTIONS`, `TRACE`, `CONNECT`, etc.) return `405 METHOD_NOT_ALLOWED`. Downstream path length is capped at 2,048 characters (excluding `/gateway/`, `serviceKey`, and query string), rejecting `..`, `%2f`, `%5c`, `%00`, literal backslashes, and malformed percent escapes with `404 INVALID_ROUTE` before forwarding. In v1, `/items/./details`, `/items//details`, `/%252e%252e/private`, and `/items/%252e%252e/private` are preserved verbatim without normalization or additional rejection (double-encoded traversal is a documented known limitation).
- **Correlation and forwarding:** `X-Request-ID` is the approved canonical correlation header. Accept only valid UUID values and normalize them; generate a UUID v4 when missing or invalid; use the same ID throughout the request lifecycle, forward it downstream, return it in the Gateway response header and error `requestId`, and never use it as an authentication or authorization credential. Preserve byte-for-byte query/body forwarding, filter hop-by-hop and client `Host` headers, disable redirects, and do not log or persist request bodies, query strings, authorization headers, or secrets.
- **Error envelope vs. service responses:** `BACKEND_SCHEMA.md` §5.5 remains authoritative for the error-envelope shape. The approved Gateway code/status catalogue is specified in `GATEWAY_ROUTE_CONTRACT.md` §8.2. Downstream HTTP responses are returned unchanged, separate from the Gateway error envelope; downstream 4xx responses do not count toward `errorRate`, while downstream 5xx responses do.
- **Diagnostic vs. workload endpoints:** All five services expose diagnostic endpoints (`GET /health`, `GET /metrics`, `GET /status`) for direct monitoring probes (excluded from workload traffic) and the six approved simulated workload operations (`POST /verify`, `POST /process`, `GET /items`, `GET /search`, `POST /jobs`, `POST /compute`). Generic `/work` routes must not be used for v1 Locust workload scenarios. Experiment traffic must pass through the Gateway.
- **Controlled degradation:** Services support environment-driven degradation, optional scheduled degradation/recovery, a test-only runtime hook, and concurrency-based saturation—with **no public HTTP degradation-control endpoint**. Experiment-specific degradation orchestration remains deferred to the Experiment Runner contract.

## 5. Functional Requirements

- **FR-01 Gateway:** route requests using the approved fixed `/gateway/` prefix and canonical behavior in `GATEWAY_ROUTE_CONTRACT.md`, including approved request correlation and Gateway error mappings.
- **FR-02 Registry & Services:** expose each service’s key, name, base URL, health path, metrics path, priority, enabled state, and baseline limit, alongside the five services' diagnostic endpoints (`/health`, `/metrics`, `/status`) and approved simulated workload operations (`docs/SERVICES_WORKLOAD_CONTRACT.md`). Configuration changes are limited to validated operator actions.
- **FR-03 Token Bucket:** enforce per-service rate limits with safe concurrent access and runtime policy updates.
- **FR-04 Queue:** enforce global/per-service bounds, priority ordering, FIFO within priority, a 2-second maximum wait, and explicit overflow/timeout behavior.
- **FR-05 Traffic:** run reproducible normal, ramp-up, burst, sustained-load, degradation, and recovery scenarios using Locust.
- **FR-06 Monitoring:** sample the standard metrics every second during experiments, validate units/ranges, and flag stale/missing values.
- **FR-07 Dataset:** derive labels from logged observations using the documented rule; preserve experiment/run identifiers and timestamps.
- **FR-08 ML:** train Logistic Regression as the baseline and compare it with Decision Tree, Random Forest, SVM, and Gradient Boosting using experiment/run-aware cross-validation and hyperparameter tuning. Select the final model using recall, precision, F1, false negatives, probability calibration, and inference performance; evaluate it on separate held-out experiment runs and return a risk probability plus model metadata or an explicit unavailable/failed status.
- **FR-09 Controller:** use valid risk/metrics to adjust only the active rate limit, within 25%–100% of the configured baseline. Do not dynamically alter queue capacity or priority in the first implementation.
- **FR-10 Recovery:** restore limits gradually only after documented recovery criteria; record each step and reason.
- **FR-11 Persistence:** store services, experiments, metric samples, predictions, policy snapshots, control events, and explicit comparison pairs.
- **FR-12 Dashboard:** display actual service status, metrics with units/timestamps, active policy, predictions, experiment status/results, and request outcomes.
- **FR-13 Live updates:** publish typed WebSocket events and recover from disconnect by refetching the REST overview.
- **FR-14 Auditability:** retain prediction/policy/control event history with timestamps, reasons, and correlation IDs; do not rewrite historical decisions silently.
- **FR-15 Evaluation:** compare fixed and adaptive runs using the same summary metrics and disclose incomplete or mismatched runs.
- **FR-16 Networking:** document a separate Packet Tracer topology and explain the networking concepts it demonstrates.
- **FR-17 Tests:** include unit, integration, lifecycle, failure-path, and repeatable experiment checks.

## 6. ML and Adaptive-Control Defaults

### 6.1 Label definition
The initial target is binary classification: “Will this service meet the prototype degraded condition at any point in the next 5 seconds?” At each one-second sample, the label is positive if, within the next 5 seconds, either (a) `errorRate >= 0.05` for 3 consecutive samples, or (b) `latencyMs >= 1000` for 3 consecutive samples. These are operational labeling defaults, not universal definitions of service degradation. Store the thresholds and horizon with the dataset version. Exclude rows without sufficient future observations from training.

### 6.2 Features and evaluation

Use the five standard metrics as the initial feature set. Only use values available at prediction time; reject or mark inference unavailable when required inputs are missing/stale. Fit preprocessing on training data only. Split by experiment/run rather than randomly splitting adjacent time samples, to reduce temporal leakage.

Train Logistic Regression as the baseline and compare four additional candidates: Decision Tree, Random Forest, SVM, and Gradient Boosting. Use experiment/run-aware cross-validation for model comparison and hyperparameter tuning; keep all samples from one experiment run within the same fold. Fit preprocessing and any probability calibration only within training folds. Do not use the final held-out experiment runs for tuning or model selection.

**Required fair-comparison protocol:**
- The five candidates are `LogisticRegression`, `DecisionTreeClassifier`, `RandomForestClassifier`, `SVC` (SVM), and `GradientBoostingClassifier`, all from the approved scikit-learn stack. Do not add another algorithm without approval.
- Evaluate all candidates on the same versioned dataset, feature definitions, run-aware folds, and held-out experiment runs. Group by experiment/run ID so observations from one run cannot appear in both training and validation/test data.
- Use `StratifiedGroupKFold` when the number and distribution of experiment runs permit it. If it cannot produce valid folds, use a suitable group-only split and explicitly report the limitation; never fall back to random row splitting.
- Use candidate-specific pipelines. Scale numeric features for Logistic Regression and SVM using training-fold-fitted scaling. Tree-based candidates do not require scaling. Fit every transformation only on the training portion of each fold.
- For SVM, obtain calibrated probabilities using a calibration procedure that respects experiment/run grouping. Do not use unexamined default probability calibration if it can mix samples from the same run across folds.
- Inspect class balance by label and by experiment run. Any class weighting, resampling, or other imbalance treatment must be applied only inside each training fold and recorded per candidate. Do not resample before splitting.
- Fix and record random seeds wherever supported. Tune candidate hyperparameters within the training folds only, using the same evaluation budget/fold definitions for all candidates as far as practical.
- Treat degradation as the positive class. Report **accuracy, precision, recall, and F1** for every candidate. Also report confusion-matrix counts (TP, FP, TN, FN), class distribution, false negatives, calibration results (including Brier score where probabilities are available), and inference latency. Report fold-level mean and standard deviation as well as pooled out-of-fold results where practical.
- State the classification decision threshold used to calculate precision/recall/F1. Select/tune that threshold using training/validation folds only, document the rule, and lock it before evaluating held-out runs. This classification threshold is distinct from the controller's risk bands (0.30, 0.45, 0.70).
- Select the final model using documented evidence, prioritizing recall and false-negative review while considering precision, F1, accuracy, calibration, and inference performance. Do not choose solely by accuracy or by one fold's score. If no candidate is sufficiently reliable, report that no defensible winner was established.
- After selection and tuning, evaluate the selected pipeline once on separate held-out experiment runs not used for cross-validation, tuning, calibration, threshold selection, or model selection. Report the same required metrics on this final evaluation.

Accuracy is mandatory to report, but it is not sufficient by itself to select the model. If the dataset is too small, class distribution is unsuitable, or results are unstable, disclose that and collect more experiment runs rather than making an unsupported winner claim.

### 6.3 Controller policy
The controller evaluates at most once per second per service and never changes policy from missing/stale metrics or unavailable/invalid predictions. Initial defaults:
- Risk `>= 0.70`: reduce the current active limit by 20%, bounded below by 25% of the configured baseline.
- Risk `>= 0.45` and `< 0.70`: reduce the current active limit by 10%, bounded below by 25% of baseline.
- Risk `< 0.30` for 10 consecutive valid samples: enter recovery and increase the active limit by 10% of baseline per 10-second recovery step, never above 100% of baseline.
- For `0.30 <= risk < 0.45`, hold the current policy.
- Apply a 5-second cooldown between changes to the same service. Invalid/stale inputs cause the controller to hold the last valid policy and emit an unavailable-input event; they do not cause an increase.

These simple defaults are for the academic prototype and must be versioned/configurable. The team must calibrate them with experiments and document changes. They are not a guarantee of optimal control.

## 7. Non-Functional Requirements

- **Reliability:** the local demonstration must start from documented commands and expose dependency failures clearly.
- **Observability:** every metric includes time, source, service/experiment association, and data-quality state where relevant.
- **Performance:** per-request decisions use in-memory state; database writes are buffered/batched and must not be a required synchronous step for each request.
- **Maintainability:** contracts and enums are shared between backend, frontend, database, and tests.
- **Reproducibility:** record traffic settings, policy mode, model version, labeling version, and relevant environment details.
- **Integrity:** no fabricated values in live views or reported evaluation results.
- **Security hygiene:** never commit secrets; bind the local prototype to localhost by default. If exposed beyond the local machine, protect operator endpoints and credentials before use.
- **Usability:** display labels and units, provide error explanations, and make current vs historical vs predicted information clear.

## 8. Success Criteria and Evidence

The project is considered functionally complete when: all five services register and respond; gateway routing and error paths are tested; Token Bucket and queue limits are verified; experiments can start/stop and clean up; standard metrics persist with correct units and stale handling; predictions include model/version/status; controller actions obey bounds and are auditable; dashboard data comes from APIs/events; fixed/adaptive comparisons link compatible runs; and Packet Tracer documentation is available.

Performance improvement and model quality are evaluation outcomes, not guaranteed acceptance claims. Report measured latency, throughput, error rate, queue depth, throttled/rejected counts, model metrics, and limitations using actual experiment output.

## 9. Constraints, Risks, and Deferred UI Decisions

This is a four-person academic project. Prioritize the correct end-to-end feedback loop over decorative complexity. A 3D visualization is optional and must not block core functionality. Charting/styling choices may be finalized in `UI_UX_BRIEF.md`, but must not change API semantics. Packet Tracer remains a separate simulation.

## 10. Document Governance

`PRD.md` defines product requirements. `GATEWAY_ROUTE_CONTRACT.md` defines canonical Gateway data-plane routing, validation, forwarding, admission, and error behavior. `docs/SERVICES_WORKLOAD_CONTRACT.md` defines canonical five-service profiles, workload operations, diagnostic endpoints, responses, and degradation/saturation behavior. `TRD.md` defines architecture and algorithms. `APP_FLOW.md` defines journeys and sequence behavior. `BACKEND_SCHEMA.md` defines API/database/event contracts. `IMPLEMENTATION_PLAN.md` defines work order and completion criteria. `AGENTS.md` (canonical filename) will provide coding-agent rules; do not use `AGENT.md` as an alternative filename. Material changes must be applied consistently across the relevant documents and tests.
