# SentinelFlow — Implementation Plan

**Version:** 1.1 (M0 approval scope recorded)
**Status:** The fixed `/gateway/` prefix, five workload paths, canonical `X-Request-ID` correlation rules, and Gateway error catalogue are approved in `docs/decisions/2026-12-17-gateway-workload-contract.md`; other separately identified contract decisions retain their own approval status. Implementation milestones M1–M10 remain tracked by their definitions of done.
**Purpose:** Deliver SentinelFlow in small, verifiable milestones. This is a dependency order, not a calendar deadline. No fixed completion date is assumed.

## 1. Working Rules

1. Treat `PRD.md`, `TRD.md`, `APP_FLOW.md`, `BACKEND_SCHEMA.md`, `GATEWAY_ROUTE_CONTRACT.md`, and `docs/SERVICES_WORKLOAD_CONTRACT.md` as the shared implementation baseline.
2. Inspect the repository before changing files. Do not overwrite existing work without understanding it.
3. Implement one milestone at a time and integrate continuously.
4. Do not silently invent a new enum, endpoint, metric, threshold, database field, or architecture decision. If a real conflict is found, propose a specific change and update all affected documents/tests together.
5. Use real API/event data in the dashboard. Any seed/demo data must be clearly labeled.
6. Keep request handling independent of synchronous database writes.
7. Never fabricate model scores, evaluation metrics, performance improvements, or experiment results.
8. The 3D UI is optional; the correct, testable feedback loop has priority.
9. Keep Packet Tracer separate from the Python application and document its relationship accurately.
10. Use `AGENTS.md` as the canonical coding-agent instruction filename. Do not create a competing `AGENT.md` unless a tool specifically requires it and the team documents why.

## 2. Target Outcome

A locally runnable academic prototype with:
- Five configurable services: Identity, Core API, Query, Worker, Heavy Compute.
- FastAPI gateway and registry.
- Per-service Token Bucket, bounded global priority queue, explicit request outcomes.
- One-second metric sampling, Supabase PostgreSQL persistence, and experiment lifecycle tracking.
- Locust scenarios for normal, ramp-up, burst, sustained load, controlled degradation, and recovery.
- Near-term degradation-risk classifier selected after comparing Logistic Regression (baseline), Decision Tree, Random Forest, SVM, and Gradient Boosting on collected experiment data.
- Separate bounded adaptive controller and auditable policy updates.
- React + TypeScript dashboard using REST and WebSocket data.
- Explicit fixed/adaptive comparison records.
- Packet Tracer topology documentation and final evidence package.

## 3. Milestone Overview

| Milestone | Outcome | Depends on |
|---|---|---|
| M0 — Contract freeze | Record approval scope, resolve remaining approval gates, and synchronize canonical docs | None |
| M1 — Repo foundation | Backend/frontend structure, config, startup instructions, test commands | M0 |
| M2 — Services and registry | Five services with `/health`, `/metrics`, `/status`, six approved workload operations, and seeded profiles | M1 and doc sync |
| M3 — Gateway and DSA | `/gateway/` routing per `GATEWAY_ROUTE_CONTRACT.md`, Token Bucket, bounded queue, error mapping, real HTTP integration tests | M2 and doc sync |
| M4 — Metrics and persistence | Sampling, validation, experiments table/state, batched writes | M3 |
| M5 — Traffic and baseline | Locust scenarios, fixed-policy runs, reliable start/stop/cleanup | M4 |
| M6 — Dataset and ML | Versioned labels/dataset, held-out evaluation, inference status | M5 |
| M7 — Adaptive controller | Bounded policy changes, cooldown, recovery, event history | M6 |
| M8 — Frontend integration | Dashboard connected to actual REST/WebSocket contracts | Start shell in M1; extend throughout |
| M9 — Full integration/network demo | End-to-end run and separate Packet Tracer documentation | M1–M8 |
| M10 — Evaluation and handoff | Regression tests, comparable experiments, final evidence and setup guide | M9 |

Do not delay all frontend work until M7. Establish the frontend shell and typed API client in M1, show real health/service data as soon as available, and extend it incrementally.

## 4. Milestone Details and Definition of Done

### M0 — Contract freeze
- The decision record `docs/decisions/2026-12-17-gateway-workload-contract.md` records approval of the fixed `/gateway/` v1 prefix, five service workload paths, canonical `X-Request-ID` correlation rules, and the Gateway error catalogue.
- Do not infer blanket approval of the remaining Gateway addendum, broader service behavior, control-plane error codes, or Monitoring recommendations (D1–D6) from those decisions. Track and resolve every separately identified approval gate explicitly in `docs/decisions/M0_DECISION_REGISTER.md`.
- Clarify external/deferred documents: `SentinelFlow SRS-3.docx` is not in the repository (historical academic context only; consolidated Markdown governs v1 contracts), and `UI_UX_BRIEF.md` is deferred to Frontend M8 (visual direction only; non-blocking for M0–M7 backend/ML contracts).
- **Documentation synchronization across all canonical documents (`GATEWAY_ROUTE_CONTRACT.md`, `docs/SERVICES_WORKLOAD_CONTRACT.md`, `PRD.md`, `TRD.md`, `APP_FLOW.md`, `BACKEND_SCHEMA.md`, `IMPLEMENTATION_PLAN.md`, `AGENTS.md`) is a prerequisite to closing M0.**
- Verify implementation types and tests against `BACKEND_SCHEMA.md` (WebSocket `/api/v1/events`, API camelCase fields, PostgreSQL snake_case columns, Section 5.5 error envelope with `requestId`), `GATEWAY_ROUTE_CONTRACT.md` (fixed `/gateway/{serviceKey}/{downstreamPath}`, approved `X-Request-ID`, approved Gateway code/status map, 2,048-char path validation with verbatim edge-case pass-through, downstream 4xx/5xx semantics), and `docs/SERVICES_WORKLOAD_CONTRACT.md` (diagnostic endpoints `/health`, `/metrics`, `/status`, six approved workload operations with path-only `route` responses, `127.0.0.1:8001`–`8005` internal URLs, and configurable degradation/saturation).
- Follow the bounded global queue defined by the shared contracts (no priority aging, no dynamic queue-capacity changes, and no queue enable/disable toggle in v1). Note that under mandatory queuing, `429 RATE_LIMITED` is reserved in the Gateway error catalogue while token exhaustion routes requests into the queue (`503 QUEUE_FULL` / `429 QUEUE_TIMEOUT`).
- Confirm metric units/windows/null/stale rules, enums, request outcomes, queue behavior, ML label/horizon, controller thresholds/bounds, experiment states, API/event contracts, and comparison pairing.
- Agree team member assignments and availability separately; do not insert a deadline without team confirmation.
- Keep `AGENTS.md` updated with source-of-truth rules and required test/reporting behavior.

**Done when:** every open proposal in `docs/decisions/M0_DECISION_REGISTER.md` has explicit team approval status and provenance recorded, all canonical and active handoff documents are synchronized with no unresolved conflicts, required offline contract-verification tests run cleanly in the documented environment, and approved decisions are discoverable. *(Contract approval and documentation synchronization alone do not mark implementation milestones M1–M10 complete.)*

### M1 — Repository and development foundation
- Inspect current repository and preserve existing work.
- Set up backend and frontend directories, dependency manifests, environment variable loading, `.env.example`, formatting/lint/test commands, and README setup instructions.
- Configure FastAPI app health endpoint and React + TypeScript shell.
- Establish typed API client and shared API type definitions from `BACKEND_SCHEMA.md`.
- Add a documented local startup method; keep secrets out of version control.

**Done when:** a new team member can follow the setup guide, backend health responds, frontend runs, and basic checks pass.

### M2 — Service simulations and registry
- Implement the five service profiles with configurable ports/behavior per `docs/SERVICES_WORKLOAD_CONTRACT.md` (`identity` `127.0.0.1:8001`, `core_api` `127.0.0.1:8002`, `query` `127.0.0.1:8003`, `worker` `127.0.0.1:8004`, `heavy_compute` `127.0.0.1:8005`).
- Provide diagnostic endpoints (`GET /health`, `GET /metrics`, `GET /status`) for each service; keep them excluded from workload counts.
- Implement the six approved simulated workload operations (`POST /verify`, `POST /process`, `GET /items`, `GET /search`, `POST /jobs`, `POST /compute`), common JSON response contract (with path-only `route` such as `"/verify"` and `X-Request-ID` / `requestId` echo), and HTTP `200`/`503` semantics. Do not use generic `/work` routes for v1 Locust scenarios.
- Seed registry profiles and initial limits from the PRD/workload contract; keep priority/configuration data-driven.
- Support environment-driven degradation, optional scheduled degradation/recovery, test-only runtime hook, and concurrency-based saturation—with no public HTTP degradation-control route. Experiment-specific activation/reset/recovery orchestration remains deferred to the Experiment Runner milestone (M5).

**Done when:** all five services can be reached directly, return the standard diagnostic and workload contracts, and the gateway can discover their registry entries.

### M3 — Gateway and DSA core
- Prerequisite: M0 documentation synchronization and M2 service implementation complete. Gateway integration work must follow `GATEWAY_ROUTE_CONTRACT.md` and `docs/SERVICES_WORKLOAD_CONTRACT.md`.
- Implement `/gateway/{serviceKey}/{downstreamPath}` on `http://127.0.0.1:8000` with exact case-sensitive registry-key resolution (`http://127.0.0.1:8001`–`8005` destinations), missing/trailing-slash resolution to `/`, registry-only destination selection, supported methods (`GET`, `POST`, `PUT`, `PATCH`, `DELETE`) with `405 METHOD_NOT_ALLOWED` for unsupported methods, and 2,048-character raw downstream path validation (`404 INVALID_ROUTE`) preserving `/items/./details`, `/items//details`, `/%252e%252e/private`, and `/items/%252e%252e/private` verbatim in v1 (`_preserve_raw_path()` in `backend/app/gateway/forwarding.py` for `httpx>=0.27,<1.0`, verified on `0.29.0`).
- Implement approved `X-Request-ID` handling: accept/normalize valid UUIDs, generate UUID v4 when missing or invalid, preserve the same ID throughout the request, propagate it downstream and in the response header and Gateway error `requestId`; never use it as a credential. Filter hop-by-hop and `Host` headers, preserve query/body bytes, disable redirects, and use the standard `BACKEND_SCHEMA.md` §5.5 envelope without wrapping downstream responses.
- Implement per-service Token Bucket with monotonic refill and atomic policy clamping.
- Implement bounded global priority queue (capacity 200, max 50 per service), priority/FIFO ordering, 2-second max wait, token consumption on dequeue, cancellation cleanup, and queue-full (`503 QUEUE_FULL`)/timeout (`429 QUEUE_TIMEOUT`) behavior—with no priority aging, no dynamic queue-capacity changes, and no queue toggle in v1.
- Implement the approved Gateway errors and statuses: `INVALID_REQUEST` 400, `INVALID_ROUTE` 404, `METHOD_NOT_ALLOWED` 405, `RATE_LIMITED` 429, `QUEUE_FULL` 503, `QUEUE_TIMEOUT` 429, `SERVICE_UNAVAILABLE` 503, `UPSTREAM_CONNECTION_FAILED` 502, `UPSTREAM_TIMEOUT` 504, and `INTERNAL_ERROR` 500. No automatic retries; downstream 4xx `forwarded` excluded from `errorRate`, downstream 5xx `forwarded` included in `errorRate`.
- Record request lifecycle with `X-Request-ID` correlation and distinguish `queued` from final outcomes; keep database writes off the synchronous per-request path.
- Scope boundary: M3 covers Gateway/services integration only and does **not** include Monitoring collector persistence (M4), Locust or Experiment Runner (M5), ML dataset/predictor (M6), Adaptive Controller (M7), Supabase persistence, React frontend (M8), or Packet Tracer (M9).

**Done when:** unit tests (`backend/tests/gateway/`, `backend/tests/gateway/traffic/`) and **real HTTP Gateway-to-service integration tests** (`backend/tests/gateway/test_real_http_path_preservation.py` and `backend/tests/gateway/test_real_http_services_integration.py`; mocked transport tests alone are insufficient) pass across all five running services, covering within/over-limit traffic, refill, concurrency, queue ordering/caps, route/method/path errors, verbatim raw-path preservation and query separation, `X-Request-ID` propagation, `502`/`504` transport errors, downstream status preservation, and all request outcomes.

### M4 — Monitoring and persistence
- Add one-second sampling during experiments and trailing 10-second windows for latency/RPS/error rate.
- Validate metric units/ranges and preserve null/stale values.
- Implement migrations/tables and indexes from `BACKEND_SCHEMA.md`.
- Add bounded/batched persistence and explicit warning/incomplete evidence behavior for database outages.
- Implement experiment records and legal state transitions.

**Done when:** samples and events can be queried by experiment/service, timestamps and units are correct, and stale/missing/database-failure paths are tested.

### M5 — Controlled traffic and fixed baseline
- Implement Locust scenarios: normal, ramp-up, burst, sustained load, controlled degradation, recovery.
- Configure Locust with `http://127.0.0.1:8000` and `/gateway/{serviceKey}/...` using the six approved workload paths (`docs/SERVICES_WORKLOAD_CONTRACT.md`); do not use generic `/work` routes or send experiment traffic directly to service ports. Experiment-specific degradation activation/reset/recovery orchestration belongs to the Experiment Runner contract.
- Validate user count, spawn rate, duration, and scenario-specific settings.
- Run Locust as a managed subprocess; only one experiment may be active. Reject concurrent start with HTTP 409.
- Ensure stop, cancellation, runner crash, and backend shutdown clean up child processes and finalize status.
- Run fixed-policy baseline experiments and store full configuration/evidence.

**Done when:** scenarios are repeatable, lifecycle state reflects runner reality, partial failures are retained, and baseline results are computed from real collected data.

### M6 — Dataset and ML predictor
- Generate labels from the documented 5-second horizon rule: error ratio ≥0.05 for 3 consecutive samples or p95 latency ≥1000 ms for 3 consecutive samples in the future horizon.
- Exclude rows without enough future observations and record the label-definition version.
- Inspect class balance, missing values, and scenario coverage.
- Split by experiment/run to reduce temporal leakage; fit preprocessing only on training data.
- Train Logistic Regression as the baseline and compare Decision Tree, Random Forest, SVM, and Gradient Boosting (`GradientBoostingClassifier`).
- Use candidate-specific scikit-learn pipelines: scale features for Logistic Regression and SVM within each training fold; do not require scaling for tree-based candidates.
- Use the same dataset, feature set, group-aware folds, held-out runs, and comparable tuning budgets for all five candidates. Group by experiment/run; use stratified group folds when feasible and document any fallback.
- Inspect class imbalance. Any class weighting or resampling must happen only inside each training fold; never resample before splitting.
- For SVM, use probability calibration that respects experiment/run boundaries. Do not use held-out runs for calibration.
- Use experiment/run-aware cross-validation for candidate comparison and hyperparameter tuning; keep each experiment run wholly within one fold.
- Fit preprocessing and probability calibration within training folds only. Keep a separate held-out set of experiment runs untouched until model selection and tuning are complete.
- Select the final pipeline using recall, precision, F1, false negatives, probability calibration, and inference performance. Give particular attention to false negatives.
- Report candidate and final held-out **accuracy, precision, recall, and F1**, confusion matrix (TP/FP/TN/FN), class distribution, false negatives, calibration/Brier score, inference latency, and fold variability.
- Define degradation as the positive class. Record the classification threshold and select it using validation folds only; keep it distinct from the controller's 0.30/0.45/0.70 risk bands.
- Select using documented evidence, prioritizing recall/false-negative review while considering precision, F1, accuracy, calibration, and inference performance. Do not automatically choose the highest-accuracy model.
- Version candidate configurations, preprocessing/calibration, selected model artifact, dataset/label/feature definitions, evaluation report, and training data. Expose inference with status, risk score 0–1, selected model version, input window, and reason.

**Done when:** run-aware tuning and model comparison are reproducible; the selected pipeline has been evaluated on untouched held-out experiment runs; candidate/final metrics and limitations are documented; and inference never fabricates a score for invalid/missing inputs.

### M7 — Adaptive controller and recovery
- Implement controller as a separate module/process boundary from predictor and gateway.
- Apply initial thresholds and bounds from PRD/TRD; allow only rate-limit changes in v1.
- Enforce 25%–100% baseline bounds, 5-second cooldown, low-risk recovery after 10 consecutive valid samples, and gradual increases of 10% baseline per 10 seconds.
- Hold last valid policy on missing/stale metrics or unavailable prediction; never increase due to invalid inputs.
- Apply policy atomically at gateway, version it, and persist proposed/applied/rejected events.

**Done when:** tests cover every threshold boundary, cooldown, clamping, unavailable inputs, policy rejection, and recovery interruption.

### M8 — Frontend integration
- Build Overview, Services, Experiments, Predictions/Control Events, Results/Comparisons, and System Status views.
- Use typed REST API responses and versioned WebSocket events.
- On reconnect, refetch overview and show stale/disconnected states.
- Display units, timestamps, risk as an estimate, request outcomes, and data completeness.
- Keep UI/UX styling collaborative; 3D is optional and deferred until core flows work.

**Done when:** all displayed live values come from API/events; errors, missing data, and active experiment state are represented accurately; frontend tests pass.

### M9 — End-to-end and network demonstration
- Run a full scenario from dashboard creation/start through traffic, metrics, prediction, policy updates, stop, and results.
- Verify fixed/adaptive comparison links compatible runs and reports mismatches.
- Create/document Packet Tracer topology, addressing, network path, and what is demonstrated.
- Rehearse the explanation of monitoring vs prediction vs controller vs gateway enforcement.

**Done when:** the integrated path is repeatable and the network simulation is clearly presented as a separate demonstration.

### M10 — Evaluation and handoff
- Run unit, integration, end-to-end, and failure-path tests.
- Run multiple fixed/adaptive repetitions where time permits; report variability and limitations.
- Report latency, throughput, error rate, queue depth, forwarded/throttled/rejected/failed counts, and ML metrics from real evidence.
- Check secrets/configuration, migrations, startup guide, event/API contracts, and known limitations.
- Prepare a short final demonstration and a written evidence summary.

**Done when:** setup is reproducible, required tests and demo paths pass, actual results are preserved, and unsupported performance claims are removed.

## 5. Integration Strategy

- Keep `main` as the stable branch and `develop` as the integration branch.
- Use one shared branch per major module/workstream (for example, `api-gateway`, `microservices`, `monitoring`, `ml-model`, `adaptive-controller`, and `frontend`), not one feature branch per person.
- Multiple contributors assigned to the same module work on that module's shared branch. Both API Gateway contributors use the same `api-gateway` branch while owning separate responsibilities within the gateway.
- Before dependent work, contributors pull the latest shared branch; commit small, meaningful changes; push regularly; and coordinate to avoid simultaneous edits to the same files.
- Merge completed and reviewed module work into `develop`; promote to `main` only when the integrated project is stable.
- Integrate at the end of each milestone, not only at the end of the project.
- Share schemas/types from the backend contract; avoid duplicate hand-written enum strings.
- Use one end-to-end smoke test after every material contract change.
- Track decisions in version control and update related docs/tests in the same change.
- Keep component startup/configuration documented and predictable.

## 6. Testing Strategy

### Unit tests
Token Bucket, priority/FIFO queue, bounds and timeout, metric validation/staleness, label generation, predictor input validation, controller thresholds/cooldown/recovery, experiment state transitions, comparison compatibility.

### Integration tests
Real HTTP gateway-to-service forwarding across all five services (mocked transport tests alone are insufficient), 404/405/429/500/502/503/504 mapping, `X-Request-ID` propagation, queued request completion/expiry, policy application acknowledgement, database batch persistence, prediction/controller interface, WebSocket envelope and reconnect recovery.

### End-to-end tests
Run each supported Locust scenario; verify start/stop/cleanup, data persistence, result summary, and dashboard updates. Test database outage, model unavailable, stale metrics, runner crash, queue full, and user cancellation.

### Quality rule
A passing build alone is not evidence that behavior is correct. Record actual commands, test results, limitations, and any skipped checks. Do not claim tests were run if they were not.

## 7. Suggested Work Allocation for Four People

| Team member | Main module/workstream | Assigned responsibilities |
|---|---|---|
| Member 1 | API Gateway | Request reception, route resolution, service-registry use, downstream forwarding, response/error mapping, and request lifecycle handling |
| Member 2 | API Gateway | Token Bucket, bounded priority queue, admission/queue coordination, concurrency behavior, and DSA-focused tests |
| Member 3 | Microservices + Monitoring | Five configurable service profiles, health/metrics endpoints, metric sampling, validation, rolling windows, and persistence handoff |
| Member 4 | ML Predictor + Adaptive Controller | Dataset/label preparation, candidate-model training/evaluation, selected-model inference, controller decisions, and bounded policy proposals |

The two API Gateway contributors collaborate on the same `api-gateway` branch and divide implementation responsibilities; they do not need separate personal branches. Apply the same shared-branch-per-module principle to other workstreams. Frontend integration is coordinated across the team: agree on API/WebSocket contracts first, then assign dashboard screens or tasks explicitly. Packet Tracer, testing, documentation, integration, and rehearsal remain shared or explicitly assigned responsibilities; they must not be left ownerless.

## 8. Risks and Mitigations

| Risk | Mitigation |
|---|---|
| Contracts drift | Shared canonical docs, types, migrations, and tests; update together |
| ML data too small/biased | Controlled runs, split by experiment, report limitations, collect more data |
| Controller oscillation | Bounds, cooldown, hysteresis/recovery rule, tests |
| Queueing causes latency or starvation | Bounded capacity, maximum wait, explicit outcomes, stress tests |
| Database outage loses evidence | Bounded write buffer, warnings, incomplete-run marker, recovery test |
| UI looks live but is mocked | Real API/event integration and clear demo-data labels |
| Late integration failure | Runnable branch and smoke tests at each milestone |
| Scope expands to 3D or extras | Optional styling only after core loop passes |
| Team member absence blocks work | Setup docs, shared code review, backup owner, rotating explanations |
| Packet Tracer confused with runtime | Separate topology and explicit boundary in report/demo |

## 9. Coding-Agent Workflow

For each task, an AI coding agent must:
1. Read `AGENTS.md` and the relevant canonical documents.
2. Inspect existing files and report the intended minimal change.
3. Follow existing architecture and contract fields exactly.
4. Ask before changing product scope or unresolved shared contracts.
5. Add/update tests for behavior and failure paths.
6. Run relevant test/lint/type-check commands and report the actual output.
7. List changed files, migrations/config changes, commands run, results, and known issues.
8. Update all affected docs/types/tests when a team-approved contract changes.
9. Never invent successful test output, ML metrics, experiment results, or file contents it has not inspected.

Do not ask the agent to build the entire application in one prompt. Give it one milestone or bounded task at a time.

## 10. Definition of Done for Any Feature

A feature is done only when it meets an approved requirement; uses the canonical contract; validates input and expected failures; has relevant tests; is integrated with neighboring components; reports real state; logs enough sanitized evidence; has updated documentation; and lists limitations and test results. “Code generated” is not equivalent to “feature verified.”

## 11. Document Governance

The canonical set is `PRD.md`, `TRD.md`, `APP_FLOW.md`, `BACKEND_SCHEMA.md`, `GATEWAY_ROUTE_CONTRACT.md`, `docs/SERVICES_WORKLOAD_CONTRACT.md`, and this file (alongside `docs/TRAFFIC_MANAGEMENT_CONTRACT.md`, `docs/MONITORING_INTERFACE_CONTRACT.md`, `docs/decisions/2026-12-17-gateway-workload-contract.md`, and `docs/decisions/M0_DECISION_REGISTER.md` for intra-module contracts and M0 decision tracking). `SentinelFlow SRS-3.docx` is an absent external academic reference superseded by the consolidated Markdown baseline where conflicting. `UI_UX_BRIEF.md` is deferred to Frontend M8, may define visual direction only, and cannot redefine backend behavior. `AGENTS.md` is the canonical coding-agent instruction file. No fixed calendar deadline is specified here; the team should maintain a separate agreed schedule based on actual availability and course requirements.
