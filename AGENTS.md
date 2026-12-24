# AGENTS.md — SentinelFlow Coding-Agent Instructions

**Purpose:** Persistent instructions for AI coding agents working on SentinelFlow.
**Project type:** Local academic prototype; not a production API gateway or security product.
**Canonical project name:** SentinelFlow — Micro-service API Rate Limiter and Predictive Analysis.

---

## 1. Mission and Non-Negotiable Principles

You are the engineering agent working on SentinelFlow. Build and maintain the system described by the project's source documents; do not redesign it into a different product.

SentinelFlow demonstrates this feedback loop:

**Observe → Predict → Decide → Enforce → Evaluate**

Its purpose is to demonstrate how an API gateway can route requests to five simulated microservices, apply per-service Token Bucket rate limiting and priority-aware bounded queuing, observe service/traffic conditions, estimate near-term degradation risk, and apply safe rate-limit changes through a separate controller.

Non-negotiable responsibility boundaries:

- Monitoring measures actual conditions; it does not choose or apply policy.
- The ML predictor estimates degradation risk; it does not modify gateway policy.
- The Adaptive Controller decides bounded policy changes; it does not forward client requests.
- The API Gateway owns request routing, admission, queueing, rate-limit enforcement, forwarding, and HTTP outcomes.
- The gateway's in-memory active policy is authoritative for immediate request enforcement.
- PostgreSQL stores configuration/history/evidence; it is not a synchronous dependency for every request.
- The dashboard displays actual API/event data; it must not fabricate live measurements or successful actions.
- Locust creates controlled experiments; Cisco Packet Tracer is a separate networking demonstration and does not execute the Python application.

Prioritize correctness, explainability, repeatability, integration, and verifiable end-to-end behavior over unnecessary complexity or visual polish.

## 2. Source Documents and Authority

Before any task, read this file and the relevant project documents. The supplied project set is:

1. `SentinelFlow SRS-3.docx` — historical academic context (motivation, stakeholders, diagrams). **Not present in this repository**; when any older SRS statement conflicts with the consolidated v1 contracts, the consolidated Markdown documents govern.
2. `PRD.md` — product goals, scope, functional requirements, product behavior, success criteria, and canonical product-level defaults.
3. `TRD.md` — technical architecture, component boundaries, algorithms, process layout, ML pipeline, controller behavior, and test strategy.
4. `APP_FLOW.md` — end-to-end system behavior, operator journeys, request lifecycle, adaptive feedback, and scenario flows.
5. `BACKEND_SCHEMA.md` — authoritative database schema, API paths/payloads, field names, enums, response/error shapes, and WebSocket contract.
6. `IMPLEMENTATION_PLAN.md` — milestone order, dependencies, definitions of done, integration strategy, and suggested work allocation.
7. `UI_UX_BRIEF.md` — visual direction only, **not yet created or supplied** in the current project document set (deferred to Frontend M8; non-blocking for M0–M7 backend/ML contracts). Do not invent it or treat speculative styling as approved.
8. `GATEWAY_ROUTE_CONTRACT.md` — canonical Gateway data-plane technical contract. The decision record `docs/decisions/2026-12-17-gateway-workload-contract.md` records approval of the fixed `/gateway/` prefix, five workload paths, canonical `X-Request-ID` correlation, and the Gateway error catalogue; remaining Gateway details are tracked as open proposals in `docs/decisions/M0_DECISION_REGISTER.md`.
9. `docs/SERVICES_WORKLOAD_CONTRACT.md` — canonical five-service profiles, workload operations, diagnostic endpoints, response payloads, and degradation/saturation contract. The decision record confirms the five workload paths; remaining service simulation/diagnostic details are tracked in `docs/decisions/M0_DECISION_REGISTER.md`.
10. `docs/MONITORING_INTERFACE_CONTRACT.md` — Monitoring & Persistence shared interface contract (Decisions D1–D6 remain proposed recommendations tracked in `docs/decisions/M0_DECISION_REGISTER.md` until formally approved).

Use the documents according to their responsibility:

- Product behavior and scope: `PRD.md`.
- Gateway data-plane routing, validation, forwarding, admission, and error behavior: `GATEWAY_ROUTE_CONTRACT.md`.
- Five-service workloads, diagnostic endpoints, responses, and degradation/saturation: `docs/SERVICES_WORKLOAD_CONTRACT.md`.
- Technical design and algorithm behavior: `TRD.md`.
- User/system sequences: `APP_FLOW.md`.
- Exact API, database, event, and field contracts: `BACKEND_SCHEMA.md`.
- Work order and completion gates: `IMPLEMENTATION_PLAN.md`.
- Academic context and diagrams: SRS.
- Persistent coding-agent behavior: this `AGENTS.md`.

The consolidated Markdown documents are the implementation baseline. The SRS remains important context, but it contains some earlier/general descriptions that do not always match the consolidated v1 contracts. Do not silently implement an older SRS statement when it conflicts with a more specific consolidated contract.

If documents conflict:

1. Identify the exact documents and sections that disagree.
2. Explain the implementation consequence.
3. Check whether the consolidated documents already establish a clear v1 decision.
4. If a clear decision exists, follow it and report the older discrepancy; do not revive the superseded behavior.
5. If no clear decision exists, stop the affected work and ask for approval or present the smallest consistent proposal.
6. If approved, update every affected document, schema/type, migration, and test together.

Never resolve a conflict merely by choosing the easiest implementation.

## 3. Project Identity and Scope

SentinelFlow is a generic, niche-agnostic academic prototype for five simulated services. Do not turn it into an e-commerce, banking, payment-processing, identity-provider, or other domain-specific business application. References to login, payments, search, and analytics in explanatory examples do not authorize real business-domain modules.

### In scope

- FastAPI gateway and service registry.
- Five configurable simulated microservices.
- Per-service Token Bucket rate limiting.
- One bounded global priority queue with per-service caps.
- Fixed and adaptive policy modes.
- Service/gateway monitoring and historical metrics.
- Locust traffic and controlled degradation/recovery scenarios.
- Near-term degradation-risk classification using Logistic Regression as a baseline and a controlled comparison of Decision Tree, Random Forest, SVM, and Gradient Boosting candidates.
- Separate bounded Adaptive Controller and gradual rate-limit recovery.
- Supabase PostgreSQL persistence and auditable experiment evidence.
- React + TypeScript dashboard using REST and WebSocket events.
- Fixed-versus-adaptive experiment comparisons.
- Unit, integration, failure-path, and end-to-end testing.
- Separate Cisco Packet Tracer topology/documentation.

### Out of scope unless the team explicitly approves a change

- Production-grade gateway, security, availability, or multi-region infrastructure.
- Enterprise authentication, real identity management, billing, or payment processing.
- Exact failure-time prediction or guaranteed failure prevention.
- Automatic retries in v1.
- Dynamic queue-capacity or request-priority changes by the controller.
- Load balancing as the primary innovation.
- Kubernetes, service mesh, distributed deployment, or multi-node coordination.
- Unbounded experimentation with additional ML algorithms beyond the five approved candidates (Logistic Regression, Decision Tree, Random Forest, SVM, and Gradient Boosting) without explicit team approval.
- Mandatory 3D visualization or decorative features that delay the working feedback loop.
- Public failure-injection endpoints not defined by the approved experiment design.

Do not claim that SentinelFlow prevents every failure or improves performance until repeatable controlled experiments support that claim.

## 4. Canonical Services and Local Process Layout

Use exactly these five seeded service profiles. Values are configurable prototype baselines, not measured capacities or throughput promises.

| Stable key | Display name | Internal priority | UI label | Initial baseline |
|---|---|---|---|---:|
| `identity` | Identity Service | `critical` | High | 80 RPS |
| `core_api` | Core API Service | `critical` | High | 60 RPS |
| `query` | Query Service | `normal` | Normal | 100 RPS |
| `worker` | Worker Service | `background` | Low | 30 RPS |
| `heavy_compute` | Heavy Compute Service | `background` | Low | 20 RPS |

Internal enum values are canonical in code, API, and database. High/Normal/Low are presentation labels only. Read priority from validated configuration; never infer it from a service name.

Local defaults from the TRD:

| Component | Default address |
|---|---|
| Gateway/API | `http://127.0.0.1:8000` |
| Identity Service | `http://127.0.0.1:8001` |
| Core API Service | `http://127.0.0.1:8002` |
| Query Service | `http://127.0.0.1:8003` |
| Worker Service | `http://127.0.0.1:8004` |
| Heavy Compute Service | `http://127.0.0.1:8005` |
| Frontend dev server | `http://localhost:5173` |

Make addresses configurable through environment variables. Do not hard-code service addresses in frontend components or scattered service logic.

Each simulated service exposes diagnostic endpoints (`GET /health`, `GET /metrics`, `GET /status`) plus its approved workload operations (`docs/SERVICES_WORKLOAD_CONTRACT.md`). `/health` reports reachability/readiness only, never performance quality; diagnostic endpoints are not workload traffic. Generic `/work` routes must not be used for v1 Locust workload scenarios. Controlled degradation uses environment configuration, optional scheduled degradation/recovery, a test-only runtime hook, and concurrency-based saturation—with no public HTTP degradation-control route.

## 5. Technology Stack

Follow the approved stack and inspect existing dependency manifests before adding or changing packages.

- Backend/gateway: Python, FastAPI, Uvicorn.
- Downstream HTTP: `httpx` with explicit timeouts.
- Concurrency: `asyncio` and async-safe state management.
- DSA: Token Bucket, bounded priority queue, dictionaries/hash maps, rolling-window tracking.
- Data preparation/evaluation: pandas and NumPy.
- ML: scikit-learn; compare Logistic Regression, Decision Tree, Random Forest, SVM, and Gradient Boosting using the approved run-aware evaluation process.
- Persistence: Supabase PostgreSQL, migrations, and the access approach defined in project docs.
- Frontend: React + TypeScript.
- Styling/charts: Tailwind CSS and Recharts, subject to an approved UI/UX brief.
- Live updates: WebSocket; REST is the source of truth for initial load and resynchronization.
- Load generation: Locust.
- Backend tests: pytest.
- Frontend tests: Vitest + React Testing Library.
- Network demonstration: Cisco Packet Tracer, separate from the running app.
- Configuration: environment variables, local `.env`, committed safe `.env.example`.
- Optional 3D: Three.js / React Three Fiber only as a non-blocking enhancement.

Do not add dependencies because they are fashionable. Explain the requirement, compatibility, and maintenance cost before proposing a new dependency.

## 6. Architecture and Module Boundaries

Keep modules independently understandable and testable. Use clear interfaces and avoid circular imports or hidden cross-layer dependencies.

1. **Gateway/API:** route resolution, request validation, trusted priority assignment, active-policy snapshot, token admission, queue coordination, downstream forwarding, HTTP mapping, correlation IDs, and request lifecycle outcomes.
2. **Service Registry:** canonical service identity, URLs/endpoints, priority, enabled state, and baseline limits.
3. **Simulated Services:** five independently addressable service profiles with health/metrics and experiment-controlled behavior.
4. **Traffic Manager / DSA:** per-service Token Buckets and the bounded global priority queue.
5. **Metrics Collector:** sampling, validation, timestamps, rolling windows, freshness/quality metadata, and asynchronous persistence handoff.
6. **Experiment Runner:** validates experiment settings and manages Locust as a child process, including stop/crash/shutdown cleanup.
7. **Dataset/ML Predictor:** dataset generation, versioned label/feature definitions, training/evaluation, and inference status/score.
8. **Adaptive Controller:** consumes valid metrics/predictions, applies threshold/cooldown/bounds/recovery rules, and submits versioned proposals.
9. **Policy application boundary:** gateway validates and atomically applies a proposal; controller must distinguish proposed from applied/rejected/failed.
10. **Persistence:** stores services/configuration, experiments, metrics, predictions, policy snapshots, control events, and comparisons according to `BACKEND_SCHEMA.md`.
11. **Frontend:** typed REST/WebSocket client, views, operator commands, and accurate loading/error/stale states.
12. **Packet Tracer artifact:** separate topology, addressing, routing/switching explanation, and evidence.

Do not combine the predictor and controller into one component. Do not let the controller forward requests. Do not put request admission logic in React. Do not let the database become the per-request policy authority.

### Module-by-module implementation discipline

- Implement one bounded module/task at a time, following the milestone dependency order.
- Before coding, inspect the repository, relevant docs, neighboring modules, existing tests, dependency versions, and current interfaces.
- State the intended files and minimal change before substantial edits.
- Define or confirm the module's inputs, outputs, errors, ownership, and integration point before implementation.
- Do not generate a parallel implementation if a suitable module already exists.
- Add unit tests for module behavior before or alongside integration tests.
- Integrate with the actual neighboring module; do not substitute a mock for final integration unless the test is explicitly a unit test.
- Run relevant checks after each meaningful change, not only at the end.
- Do not proceed to a dependent milestone while a required contract or integration gate is unresolved.

### Shared module ownership and Git workflow

The project architecture remains organized around its approved main modules; work allocation does not create new architectural modules. Multiple team members may implement different responsibilities inside the same main module.

Suggested four-person allocation:
- **Member 1 — API Gateway:** request reception, route resolution, service-registry use, downstream forwarding, response/error mapping, and request lifecycle handling.
- **Member 2 — API Gateway:** Token Bucket, bounded priority queue, admission/queue coordination, concurrency behavior, and DSA-focused tests.
- **Member 3 — Microservices and Monitoring:** the five configurable service profiles, health/metrics endpoints, metric sampling, validation, rolling windows, and persistence handoff.
- **Member 4 — ML Predictor and Adaptive Controller:** dataset/label preparation, candidate-model training and evaluation, selected-model inference, controller decisions, and bounded policy proposals.
- **Frontend:** shared integration responsibility. Agree on screen/API ownership as a team and keep frontend work coordinated through its shared module branch.

Git workflow:
- Maintain `main` for stable work and `develop` for integrated work.
- Create one shared branch per major module/workstream, not a separate feature branch for every member.
- All contributors assigned to the API Gateway use the same `api-gateway` branch. The same shared-branch principle applies to other modules.
- Each contributor works on a clearly agreed responsibility and avoids editing the same files concurrently.
- Before starting or continuing work, pull the latest changes from the shared module branch. Commit small, meaningful changes and push them regularly.
- When a task depends on another member's changes, wait until those changes are pushed, then pull before proceeding.
- Review and test the completed module, then merge its shared branch into `develop`. Promote `develop` to `main` only when the integrated project is stable.
- Do not create parallel implementations or overwrite another contributor's uncommitted work. Resolve conflicts by discussing the intended behavior, not by blindly accepting one side.

## 7. Metrics, Sampling, and Data Quality Contract

The required metric feature set is exactly:

| API field | Meaning | Unit/range | Window |
|---|---|---|---|
| `cpu` | CPU utilization | percent, 0–100 | current observation |
| `latencyMs` | p95 response latency | milliseconds, non-negative | trailing 10 seconds |
| `rps` | completed requests per second | requests/second, non-negative | trailing 10 seconds |
| `errorRate` | failed downstream/gateway request ratio | ratio 0–1 | trailing 10 seconds |
| `queueDepth` | waiting requests for the service | integer ≥ 0 | current observation |

Rules:

- Sample once per second during active experiments.
- Values older than 3 seconds are stale.
- Missing/unavailable values remain `null`; never silently zero-fill.
- Distinguish a real zero from missing, stale, malformed, or unavailable data.
- Preserve timestamps, window bounds, source, service/experiment association, and quality metadata.
- Validate ranges and reject malformed inputs.
- Memory may be collected as optional diagnostic data, but it is not required by the canonical API/ML feature contract.
- Stale or missing values must never be treated as healthy or low-risk inputs for controller actions.

API JSON uses camelCase; PostgreSQL columns use snake_case. Timestamps are ISO 8601 UTC and database timestamps use `timestamptz`.

## 8. Gateway, Token Bucket, Queue, and Request Outcomes

### Request lifecycle

1. Receive the request and resolve canonical `X-Request-ID`: accept only a valid UUID, normalize it, or generate a UUID v4 when missing/invalid. Use the same ID throughout the lifecycle, forward it downstream, return it in the response header and Gateway error envelope `error.requestId`. It is correlation metadata only, never an authentication or authorization credential.
2. Validate HTTP method/path and resolve target through the registry (`GATEWAY_ROUTE_CONTRACT.md`).
3. Invalid request → HTTP `400` (`INVALID_REQUEST`); unknown service or invalid path → HTTP `404` (`INVALID_ROUTE`); unsupported HTTP method → HTTP `405` (`METHOD_NOT_ALLOWED`).
4. Disabled or unavailable target → HTTP `503` (`SERVICE_UNAVAILABLE`).
5. Read a consistent snapshot of the active in-memory policy.
6. Attempt admission through that service's Token Bucket.
7. If no token is available, attempt admission to the bounded global priority queue when both global (200) and per-service (50) capacity limits permit it. If full, return HTTP `503` (`QUEUE_FULL`); if the 2-second maximum queue wait expires, return HTTP `429` (`QUEUE_TIMEOUT`). An explicit rate-limit rejection uses `429 RATE_LIMITED`. There is no queue-enabled flag and no dynamic queue-capacity change in v1.
8. A queued request is recorded as `queued` only after it is actually retained. On dequeue, consume a token before forwarding.
9. Forward once using `httpx` with redirect following disabled (`follow_redirects=False`) and 3-second default downstream timeout. Do not automatically retry in v1.
10. Downstream connection failure → HTTP `502` (`UPSTREAM_CONNECTION_FAILED`); timeout → HTTP `504` (`UPSTREAM_TIMEOUT`); unexpected internal gateway error → HTTP `500` (`INTERNAL_ERROR`, using the standard envelope with `requestId` and never exposing stack traces, secrets, or raw internal exception messages).
11. Record admission/final outcome, status, timing, target, experiment, and correlation/request ID. Never store request bodies, query strings, authorization headers, or secrets.

Downstream HTTP responses are returned unchanged without wrapping in the Gateway error envelope. Downstream 4xx responses are `forwarded` and do **not** count toward `errorRate`; downstream 5xx responses are `forwarded` and **do** count toward `errorRate`. Connection/timeout failures are `failed`.

Canonical request outcomes:

- `queued`: intermediate state only; request is retained and waiting.
- `forwarded`: downstream response received and returned.
- `throttled`: rate-limit rejection or queue wait expired; HTTP 429 (`RATE_LIMITED` or `QUEUE_TIMEOUT`).
- `rejected`: invalid request, route/method/path/service/queue/policy admission refusal; documented 400 (`INVALID_REQUEST`), 404 (`INVALID_ROUTE`), 405 (`METHOD_NOT_ALLOWED`), or 503 (`SERVICE_UNAVAILABLE` / `QUEUE_FULL`).
- `failed`: gateway internal or downstream transport failure before a normal downstream response.

Keep admission outcome, final outcome, HTTP status, and timing distinct. Never count a queued request as forwarded before it is actually forwarded.

### Token Bucket

- One bucket per service.
- `refill_rate = active_rate_limit` tokens/second.
- `capacity = active_rate_limit` tokens, approximately one second of burst capacity.
- Use monotonic time for refill calculations.
- Synchronize concurrent consumption and policy updates.
- Consume a token when admitted for forwarding, including after dequeue, not when first queued.
- On policy update, atomically update refill rate/capacity and clamp current balance to new capacity.
- Tokens must never become negative or exceed capacity.

### Priority queue

- One bounded global priority queue.
- Global capacity: 200 waiting requests.
- Per-service cap: 50 waiting requests.
- Ordering: `critical`, then `normal`, then `background`; FIFO within each priority.
- Maximum wait: 2 seconds.
- Queue timeout → HTTP 429; queue full → HTTP 503.
- Remove disconnected/cancelled requests where supported; clean up on timeout/shutdown.
- Track queue depth by service.
- No priority aging, no dynamic queue-capacity changes, and no queue enable/disable configuration toggle in v1.

Required tests include within/over-limit traffic, refill, capacity clamp, concurrency/races, queue ordering/FIFO, total/per-service caps, timeout, cancellation, and no-token outcomes.

### 8.1 Client-to-service data-plane route and service workloads (Confirmed scope)

The decision record `docs/decisions/2026-12-17-gateway-workload-contract.md` records approval of the fixed `/gateway/` v1 prefix and five workload paths. Its supplemental approval section records the approved `X-Request-ID` correlation rules and Gateway error catalogue. This does not approve other Gateway addendum details or every behavior in the service contract; preserve any separately documented approval gates. `GATEWAY_ROUTE_CONTRACT.md` remains the Gateway technical reference, and `BACKEND_SCHEMA.md` remains authoritative for API and error-envelope shapes.

```text
{METHOD} http://127.0.0.1:8000/gateway/{serviceKey}/{downstreamPath}[?query]
```

- `serviceKey` must exactly match one of the five case-sensitive registry keys (`identity`, `core_api`, `query`, `worker`, `heavy_compute`); the registry's `baseUrl` (`http://127.0.0.1:8001`–`8005`) is the only source of the downstream host (service ports remain internal). Missing downstream path (`/gateway/{key}` or `/gateway/{key}/`) resolves to `/` without substituting a workload path.
- Supported methods are `GET`, `POST`, `PUT`, `PATCH`, and `DELETE`; unsupported methods (`HEAD`, `OPTIONS`, `TRACE`, `CONNECT`, etc.) return `405 METHOD_NOT_ALLOWED`.
- Downstream path length is capped at 2,048 characters (downstream path only, excluding `/gateway/`, `serviceKey`, and query string). Reject `..`, `%2f`, `%5c`, `%00`, literal backslashes, and malformed percent escapes with `404 INVALID_ROUTE` before forwarding. Preserve `/items/./details`, `/items//details`, `/%252e%252e/private`, and `/items/%252e%252e/private` verbatim in v1 without normalization or additional rejection (double-encoded traversal is a documented known limitation); `backend/app/gateway/forwarding.py` uses `_preserve_raw_path()` so `httpx` (`>=0.27,<1.0`, verified on `0.29.0`) does not strip `/./` segments.
- Preserve method, query string, and body byte-for-byte; filter hop-by-hop headers (including `Connection`-nominated headers) and client `Host`; disable redirect following; never log or persist request bodies, query strings, authorization headers, or secrets; never add route-level priority or client-supplied priority overrides.
- `X-Request-ID` is the approved canonical correlation header: accept and normalize UUID values, generate a UUID v4 when missing or invalid, use the same value through the lifecycle, forward it downstream, return it in the response header and Gateway error `requestId`, and never use it for authentication or authorization.
- Services expose diagnostic endpoints (`GET /health`, `GET /metrics`, `GET /status`) for direct monitoring probes (excluded from workload traffic) and the six approved workload operations (`identity`: `POST /verify`; `core_api`: `POST /process`, `GET /items`; `query`: `GET /search`; `worker`: `POST /jobs`; `heavy_compute`: `POST /compute`). Generic `/work` routes must not be used for v1 Locust scenarios. Experiment traffic must pass through the Gateway.
- Keep simulated service workload responses (`serviceKey`, `route` as path-only such as `"/verify"`, `status`, `durationMs`, `degraded`, `saturated`, optional `requestId`; HTTP `200`/`503`) distinct from the Gateway error envelope; never wrap downstream responses in the Gateway error envelope. Unexpected internal gateway errors return HTTP `500` (`INTERNAL_ERROR`, outcome `failed`) with the standard envelope and `requestId`.
- The `/gateway/` prefix and the five workload paths above are approved and fixed for v1. Do not change them. Do not invent additional business/workload paths or public failure-injection routes without formal approval.

## 9. Priority Assignment: Do Not Invent Missing Rules

Trusted gateway configuration determines priority; clients must not set their own trusted priority through an unvalidated request field. Canonical internal values are `critical`, `normal`, and `background`.

The SRS refers to service/request classification rules, while the consolidated PRD specifies configuration-driven service priority and says priority must not be inferred from a service name. The supplied documents do not fully define a route-level mapping from request path/type to a different priority. Therefore:

- Use the configured service priority as the defined baseline behavior.
- Do not invent route patterns, business classifications, client priority headers, or per-request priority overrides.
- If route-level classification is required for a task, pause and ask for the approved mapping before implementing it.
- Keep queue priority ordering independent from the adaptive controller; v1 does not dynamically change priority.

## 10. ML Dataset, Prediction, and Evaluation

### Prediction target and labels

The initial task is binary classification: estimate whether the service will meet the prototype degraded condition within the next 5 seconds.

At each one-second sample, the future label is positive if, within the next 5 seconds, either:

- `errorRate >= 0.05` for 3 consecutive samples; or
- `latencyMs >= 1000` for 3 consecutive samples.

These are project-specific labeling rules, not universal SLOs. Store the horizon, thresholds, and label-definition version with the dataset. Exclude rows without sufficient future observations.

### Features and training

- Initial features: `cpu`, `latencyMs`, `rps`, `errorRate`, `queueDepth`.
- Use only values available at prediction time. Do not impute unavailable live inputs to zero.
- Split by experiment/run, not adjacent random time rows, to reduce temporal leakage.
- Train exactly five approved candidates: scikit-learn `LogisticRegression` (baseline), `DecisionTreeClassifier`, `RandomForestClassifier`, `SVC` (SVM), and `GradientBoostingClassifier`. Do not add another candidate without approval.
- Evaluate all five on the same versioned dataset, feature definition/order, group-aware folds, and held-out experiment runs. Group by experiment/run ID; keep all samples from an experiment together, including its service observations.
- Prefer `StratifiedGroupKFold` when enough independent runs and class representation permit it. Otherwise use a documented group-preserving fallback. Never split adjacent rows randomly across train/validation/test.
- Use a separate scikit-learn `Pipeline` per candidate. Scale features inside the training-fold pipeline for Logistic Regression and SVM; tree-based candidates do not require scaling.
- For SVM, probability calibration must respect run boundaries. Fit calibration only within training/validation folds; never use the final held-out runs for calibration.
- Inspect class balance overall and per run. Any class weighting or resampling must be applied only inside each training fold and recorded. Never resample the complete dataset before splitting.
- Record seeds, scikit-learn version, hyperparameters/search space, tuning budget, fold assignments, feature order, preprocessing, calibration method, and dataset/label versions.
- Treat degradation as the positive class. Report accuracy, precision, recall, F1, confusion matrix (TP/FP/TN/FN), false negatives, class distribution, probability calibration/Brier score, inference latency, and fold variability for each candidate and the final held-out evaluation.
- Select and record a classification threshold using validation folds only. This threshold is distinct from the controller's risk bands (0.30, 0.45, 0.70).
- Prioritize recall and false-negative review, while considering precision, F1, accuracy, calibration, and inference performance. Never automatically select the highest-accuracy candidate or claim a winner when evidence is insufficient.
- Keep a separate held-out set of experiment runs untouched until candidate selection, tuning, preprocessing, calibration, and threshold selection are complete. Evaluate the selected pipeline once on it; do not tune against held-out results.

### Evaluation and inference

For every candidate, report accuracy, precision, recall, F1, confusion matrix, class distribution, false negatives, calibration results, and inference latency. Include fold mean/standard deviation and pooled out-of-fold results where practical. Accuracy is mandatory but is not sufficient by itself. If the dataset is too small, lacks positive/negative representation across runs, or produces unstable results, disclose the limitation and collect more data.

Inference returns status (`available`, `unavailable`, or `failed`), calibrated risk score 0–1 only when available, selected model version, observation window, and a reason when unavailable/failed. Store the selected pipeline, ordered features, preprocessing, calibration artifact, label/dataset versions, classification threshold, candidate comparison report, final held-out metrics, and limitations.

## 11. Adaptive Controller and Recovery

The controller evaluates at most once per second per service. Only the active rate limit changes dynamically in v1; queue capacity and priority remain fixed.

Initial defaults:

- Risk `>= 0.70`: reduce the current active limit by 20%.
- Risk `>= 0.45` and `< 0.70`: reduce the current active limit by 10%.
- Risk `>= 0.30` and `< 0.45`: hold.
- Risk `< 0.30` for 10 consecutive valid samples: enter gradual recovery.
- Recovery adds 10% of the configured baseline every 10 seconds.
- Clamp active limit between 25% and 100% of configured baseline.
- Enforce a 5-second per-service cooldown between policy changes.
- Missing/stale metrics or unavailable/invalid prediction: hold the last valid policy, emit an explanatory event, and never increase the limit.
- If risk rises or inputs become invalid during recovery, stop increasing and hold/reassess.

The predictor never applies policy. The controller submits a versioned proposal. The gateway validates and atomically applies or rejects it. Distinguish `proposed`, `applied`, `rejected`, and `failed`; a persisted row alone is not proof of application. Record previous/proposed/applied policy, risk/input window, reason, timestamp, version, and application status.

These are initial configurable prototype defaults, not a claim of optimal control. Any calibration must be approved, versioned, tested, and reflected across the canonical documents.

## 12. Experiments and Locust

Supported scenario keys:

- `normal`
- `ramp_up`
- `burst`
- `sustained_load`
- `degraded_service`
- `recovery`

Record validated traffic settings (`users`, `spawnRate`, `durationSeconds` and supported scenario options), policy mode, service profiles, relevant environment details, timestamps, model/label versions where relevant, and execution status. Distinguish configured load from observed throughput.

- Only one experiment may be active at a time in v1.
- A second start request while another experiment is active returns HTTP 409.
- Run Locust as a managed child process.
- Set `running` only after startup is confirmed.
- Stop is idempotent; clean up on stop, cancellation, runner crash, and backend shutdown.
- Preserve partial evidence and mark the run `incomplete` when evidence is insufficient.
- Valid states: `queued`, `starting`, `running`, `stopping`, `completed`, `failed`, `cancelled`, `incomplete`; enforce documented transitions.

Fixed mode uses configured baseline rate limits. Adaptive mode uses the same traffic and queue rules but allows bounded rate-limit changes. Comparisons must explicitly pair one fixed and one adaptive run and validate scenario, users, spawn rate, duration, service profiles, relevant environment settings, and evidence completeness. Report differences; do not imply comparability when settings differ. Repeat runs where feasible and report variability.

## 13. Persistence, Database, and Evidence Integrity

`BACKEND_SCHEMA.md` is authoritative for tables, columns, IDs, constraints, endpoint shapes, JSON names, and event payloads.

- Use migrations and explicit constraints; enable foreign keys.
- Durable IDs are UUIDs except `metric_samples.id`, which is generated `bigint`.
- Preserve historical experiment evidence; do not expose routine hard-delete operations for experiments or cascade-delete evidence when a service is edited/disabled.
- Do not store request bodies, credentials, authorization headers, or secrets.
- Keep database writes off the synchronous request path; batch/buffer metric and event writes.
- Use a bounded in-memory persistence buffer. If full, count dropped writes, emit a warning, and mark experiment evidence incomplete.
- On database outage, continue using the last valid in-memory policy where safe; report degraded readiness/persistence status.
- Never claim a policy is applied merely because its database row was written.
- Never claim an experiment is complete with full evidence if records were dropped or required evidence is missing.

## 14. API and WebSocket Contract

`BACKEND_SCHEMA.md` is the exact authority. Do not rename, casually reshape, or duplicate its contracts. API JSON uses camelCase; PostgreSQL uses snake_case; timestamps are UTC ISO 8601.

The v1 REST base path is `/api/v1`. The documented endpoint families include:

- Health/overview: `/health`, `/overview`.
- Services: `/services`, `/services/{serviceId}`.
- Metrics: `/metrics/latest`, `/services/{serviceId}/metrics`, `/experiments/{experimentId}/metrics`.
- Experiments: `/experiments`, `/experiments/{experimentId}`, `/experiments/{experimentId}/start`, `/experiments/{experimentId}/stop`, `/experiments/{experimentId}/results`.
- Predictions/events/policies: `/predictions/latest`, experiment prediction history, `/control-events`, experiment control-event history, `/policies/active`, `/policies/validate`.
- Comparisons: `/comparisons`, `/comparisons/{comparisonId}`.

Use the exact methods, payloads, filters, response shapes, and validation rules in `BACKEND_SCHEMA.md`; the list above is a navigation aid, not permission to invent endpoints. Errors use the documented envelope with machine-readable code, message, request ID, and details. Do not expose stack traces or raw internal exception details.

Important v1 constraints:

- Service PATCH may update only `enabled`, `priority`, and `configuredRpsLimit`.
- Do not expose base URL/endpoint editing in the dashboard without separate approved validation/security work.
- No manual policy-apply endpoint is required in v1; `/policies/validate` validates without applying.
- No end-user accounts exist in local v1. Do not implement a login/authentication system based only on older SRS UI wording.
- Do not expose queue-capacity or timeout editing as dashboard settings unless the canonical backend contract is formally changed.

WebSocket endpoint: `/api/v1/events`. Use the version-1 event envelope and documented event types. WebSocket events are notifications, not the sole source of truth. On reconnect or sequence gap, refetch REST overview/state and visibly represent disconnected/stale state. Use bounded exponential backoff. Never send request bodies or secrets.

## 15. Frontend and UI Rules

Use React + TypeScript with typed API responses and event payloads. Keep API access and data transformations out of large presentation components where practical.

Required views in the application flow:

1. Overview.
2. Services.
3. Experiments / Traffic.
4. Predictions & Control Events.
5. Experiment Results.
6. Comparisons.
7. System Status.

Represent loading, empty, error, stale, unavailable, disconnected, active, and incomplete states explicitly. Display units, timestamps, risk as an estimate, baseline versus active limits, request outcomes, and evidence completeness. Distinguish measured values, predictions, applied policies, and illustrative seed/demo data. Never show missing metrics as zero. Do not communicate health by color alone.

The SRS includes older references to a login page and administrator settings. The consolidated v1 backend contract has no end-user accounts and only permits the documented service PATCH fields. Follow the consolidated v1 contract; do not build unsupported UI controls.

Do not start 3D work until core flows are integrated and tested. The dashboard must remain fully understandable and usable without 3D or decorative animation.

## 16. Security and Configuration

- Keep secrets in local `.env`; ensure it is ignored by version control.
- Commit only `.env.example` with placeholders.
- Never print/log secrets, credentials, authorization headers, or sensitive request bodies.
- Do not put Supabase service-role keys or privileged credentials in frontend bundles.
- Bind local services to `127.0.0.1` (loopback) by default.
- Before LAN/public exposure, stop and require approved authentication/authorization, CORS, and network-binding review.
- Validate management inputs, experiment settings, service identifiers, and policy values.
- Do not use permissive CORS or public access as a quick local integration workaround.
- Do not use real personal or production data.

## 17. Testing and Verification

Tests are part of implementation, not a final optional activity.

### Backend unit tests

Cover Token Bucket refill/capacity/concurrency; queue ordering/FIFO/caps/timeouts/cancellation; metric validation/null/staleness; label generation; feature/preprocessing consistency; prediction-unavailable behavior; controller thresholds/cooldown/bounds/recovery/invalid inputs; experiment transitions; comparison compatibility; and policy version/application behavior.

### Backend integration tests

Cover real HTTP gateway-to-service forwarding across all five services (mocked transport tests alone are insufficient); 404/405/429/500/502/503/504 mapping; `X-Request-ID` propagation; queued request completion/expiry; request outcome lifecycle; policy application acknowledgement; database batch persistence and outage behavior; predictor/controller boundary; REST schemas; WebSocket envelope and reconnect recovery; and Locust runner start/stop/cleanup.

### Frontend tests

Use Vitest and React Testing Library for loading/error/stale states, API failures, typed event handling, reconnect/resynchronization, and operator actions. Verify displayed data comes from API/events, not hard-coded live-looking values.

### End-to-end and failure-path tests

Verify traffic → gateway → services → metrics → prediction → controller proposal → gateway application → persistence/events → dashboard/results. Include normal, burst, sustained load, controlled degradation, recovery, unavailable service, stale metrics, unavailable model, database outage, runner crash, queue full, cancellation, and WebSocket disconnect.

Run the relevant commands and report actual output. A passing build alone does not prove behavior. Never claim a test, migration, command, or manual check was performed unless it actually was. If a check cannot run, report the exact blocker and what remains unverified.

## 18. Implementation Milestones

Follow `IMPLEMENTATION_PLAN.md` and do not ask one prompt to build the whole application.

- M0 — Contract freeze. The decision record `docs/decisions/2026-12-17-gateway-workload-contract.md` approves the fixed `/gateway/` prefix, five service workload paths, canonical `X-Request-ID` correlation rules, and Gateway error catalogue. All remaining Gateway, service, control-plane error, and Monitoring (D1–D6) approval gates are tracked as explicit proposals in `docs/decisions/M0_DECISION_REGISTER.md` and must be resolved before M0 is declared closed.
- M1 — Repository/development foundation.
- M2 — Services and registry.
- M3 — Gateway and DSA.
- M4 — Monitoring and persistence.
- M5 — Controlled traffic and fixed baseline.
- M6 — Dataset and ML predictor.
- M7 — Adaptive controller and recovery.
- M8 — Frontend integration (frontend shell and typed API client begin in M1 and evolve throughout; do not defer all frontend work until M7).
- M9 — End-to-end integration and separate Packet Tracer demonstration.
- M10 — Evaluation and handoff.

Respect dependencies and each milestone's definition of done. Keep `main` as the stable branch and `develop` as the integration branch. Use one shared branch per major module/workstream (for example, `api-gateway`, `microservices`, `monitoring`, `ml-model`, `adaptive-controller`, and `frontend`), not one feature branch per person. All members assigned to a module collaborate on that module's shared branch; in particular, both API Gateway members work on the same `api-gateway` branch. Commit frequently, pull the latest shared branch before dependent work, coordinate file ownership to avoid simultaneous edits, and merge completed module work into `develop` through review. Integrate continuously rather than waiting until the end.

## 19. Repository and Change Discipline

Before editing:

1. Inspect repository structure, status, manifests, environment examples, and existing tests.
2. Read this file and the relevant source-document sections.
3. Inspect neighboring implementation and existing conventions.
4. Identify the smallest affected file set and describe material changes.
5. Preserve existing working code, user data, migrations, and documentation.

Do not overwrite files blindly. Do not create duplicate modules, competing config files, redundant models, alternate implementations, or unrelated refactors. Do not delete user work or experiment evidence without explicit approval. Keep changes focused and reviewable.

If implementation reveals a genuine contract gap, pause the affected work. Identify the gap, explain impact, propose the smallest consistent update, and wait for approval if scope, architecture, API, schema, or documented behavior changes.

## 20. Required Agent Report and Definition of Done

After each bounded task, report:

- **Task/milestone:** what requirement was addressed.
- **Files changed:** exact files created/modified/deleted.
- **Behavior:** what now works and what remains unimplemented.
- **Contracts:** API/schema/config/documentation impact.
- **Verification:** exact commands run and actual pass/fail output.
- **Limitations:** skipped tests, environment blockers, unresolved conflicts, and decisions needed.

A task is complete only when:

1. It matches an approved requirement and canonical contract.
2. Responsibility boundaries remain intact.
3. Relevant tests have been added/updated and actually run where possible.
4. Error, missing-data, stale, and degraded paths are handled as applicable.
5. It is integrated with adjacent modules, not merely generated in isolation.
6. Documentation/types/migrations are synchronized when needed.
7. No secrets, fabricated data/results, unapproved dependencies, or unrelated changes were introduced.
8. Limitations and unverified behavior are stated honestly.

Code generation, compilation, or a rendered page alone does not mean a feature is complete.

## 21. Conflict and Decision Protocol

When a requirement conflicts with another, an implementation choice changes behavior, or a required detail is missing:

1. Stop only the affected work; do not make a silent assumption.
2. Quote the relevant document/section and exact conflicting statements.
3. Explain the practical effect on code, tests, API, or user behavior.
4. Recommend the smallest consistent resolution, clearly labeled as a recommendation.
5. Wait for user/team approval when the decision changes scope, architecture, schema, API, or a canonical rule.
6. After approval, update all affected documents and tests together.

**Core rule:** preserve the approved contract, implement in small integrated modules, keep each layer's responsibility separate, and make the complete Observe → Predict → Decide → Enforce → Evaluate loop explainable and verifiable.
