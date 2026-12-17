# SentinelFlow — Master Project Context

## 1. Project Identity

**Project Name:** SentinelFlow  
**Project Title:** Microservice API Rate Limiter & Failure Predictor  
**Project Type:** Academic software engineering prototype  
**Team Size:** 4 members  
**Primary Objective:** Develop an intelligent API gateway that manages incoming traffic, protects simulated microservices from overload, monitors system behavior, predicts near-term service degradation, and adaptively adjusts rate limits.

SentinelFlow is an academic prototype, not a production-grade API gateway or security product.

It demonstrates an explainable feedback loop:

**Observe → Predict → Decide → Enforce → Evaluate**

The project combines concepts from:
- Software Engineering (SE)
- Data Structures and Algorithms (DSA)
- Computer Networks (CN)
- Information/Data Science (IDS)

## 2. Problem Statement and Motivation

Microservices receive requests from multiple clients. Under sudden traffic bursts or sustained overload, services can experience:
- Increased response latency.
- Higher error rates.
- CPU/resource pressure.
- Request queue buildup.
- Service degradation and cascading effects.

A conventional fixed-rate API gateway uses predetermined limits and does not adapt its policy according to changing service conditions.

SentinelFlow demonstrates an adaptive approach:

1. Receive and route incoming requests.
2. Enforce per-service rate limits.
3. Prioritize important requests during congestion.
4. Monitor traffic and service metrics.
5. Use machine learning to estimate near-term degradation risk.
6. Let a separate adaptive controller decide whether rate limits should change.
7. Apply approved policy changes through the gateway.
8. Gradually recover limits when conditions improve.

The project must demonstrate this behavior through controlled, repeatable experiments rather than unsupported claims.

## 3. Technology Stack

The approved implementation stack is:

| Component | Technology |
|---|---|
| Backend/API Gateway | Python, FastAPI, Uvicorn |
| HTTP communication | httpx |
| Concurrency | asyncio |
| DSA | Token Bucket, Priority Queue, Hash Maps, Rolling Windows |
| Data processing | pandas, NumPy |
| Machine Learning | scikit-learn |
| ML algorithms | Logistic Regression, Decision Tree, Random Forest, SVM, Gradient Boosting |
| Database | Supabase PostgreSQL |
| Frontend | React + TypeScript |
| Styling | Tailwind CSS |
| Charts | Recharts |
| Real-time communication | WebSockets |
| Traffic generation | Locust |
| Backend testing | pytest |
| Frontend testing | Vitest + React Testing Library |
| Networking demonstration | Cisco Packet Tracer |

Do not independently replace these technologies or introduce additional frameworks without discussing the requirement and obtaining team approval.

### Important boundaries

- Cisco Packet Tracer is a separate networking demonstration. It does not execute or control the Python application.
- Supabase stores historical data and experiment evidence. It is not queried synchronously for every incoming request.
- The dashboard must display actual backend/API/event data, not fabricated live values.
- 3D visualization is optional and must not delay core functionality.

## 4. System Architecture

The system contains the following major components:

### A. API Gateway
The central entry point for client requests.

Responsibilities:
- Receive incoming HTTP requests.
- Resolve the destination service through the service registry.
- Check service availability.
- Read the current active rate-limit policy.
- Apply Token Bucket rate limiting.
- Coordinate priority queue admission.
- Forward admitted requests to downstream services.
- Map errors to appropriate HTTP responses.
- Record request lifecycle outcomes.

The gateway owns request forwarding and policy enforcement.

### B. Service Registry

Maintains information about the five simulated services:
- Service key and name.
- Base URL.
- Health and metrics endpoints.
- Priority.
- Enabled/disabled state.
- Configured baseline RPS limit.

Service priorities must be configuration-driven, not inferred from service names.

### C. Five Simulated Microservices

| Service | Internal Priority | UI Priority | Baseline Limit |
|---|---|---|---:|
| Identity Service | critical | High | 80 RPS |
| Core API Service | critical | High | 60 RPS |
| Query Service | normal | Normal | 100 RPS |
| Worker Service | background | Low | 30 RPS |
| Heavy Compute Service | background | Low | 20 RPS |

These are configurable prototype defaults, not measured service capacities.

Each service exposes:
- `/health`
- `/metrics`

Controlled degradation should be introduced through documented experiment-controlled behavior, not undocumented public failure endpoints.

### D. Traffic Manager / DSA

Contains:
- Per-service Token Bucket algorithms.
- One bounded global priority queue.
- Queue coordination and admission logic.
- Request lifecycle tracking.

### E. Monitoring and Metrics Collector

Collects and validates service/gateway metrics.

It measures system behavior but does not make policy decisions.

### F. Machine Learning Predictor

Uses collected metrics to estimate the probability of service degradation within the next five seconds.

It produces a risk estimate and model metadata. It does not directly modify gateway policy.

### G. Adaptive Controller

Consumes valid metrics and prediction outputs.

It decides whether to reduce, maintain, or gradually recover rate limits within approved bounds.

It does not forward requests.

### H. Persistence Layer

Supabase PostgreSQL stores:
- Services and configurations.
- Experiments.
- Metric samples.
- Predictions.
- Policy states.
- Control events.
- Fixed/adaptive comparison records.

### I. Frontend Dashboard

React + TypeScript dashboard displays actual system state, experiment controls, metrics, predictions, policy changes, and results.

REST provides initial state and resynchronization. WebSockets provide live events.

## 5. End-to-End System Workflow

The complete flow is:

1. A client or Locust sends an HTTP request to the API Gateway.
2. The gateway resolves the target service through the registry.
3. The gateway reads the service's active policy.
4. The Token Bucket checks whether the request can be admitted.
5. If no token is available, the request may enter the bounded priority queue.
6. Admitted requests are forwarded to the appropriate simulated microservice.
7. The gateway records request outcomes.
8. Monitoring collects five standard metrics every second during an experiment.
9. The ML predictor estimates near-term degradation risk.
10. The Adaptive Controller evaluates the prediction and metric validity.
11. If required, it proposes a bounded rate-limit adjustment.
12. The gateway validates and atomically applies the proposed policy.
13. Events and policy history are persisted.
14. Monitoring continues to observe the effects.
15. Once conditions recover, rate limits gradually return toward their configured baselines.

## 6. DSA Concepts and Algorithms

### Token Bucket Algorithm

Each service has its own Token Bucket.

Rules:
- Refill rate equals the active rate limit in tokens per second.
- Bucket capacity equals one second of the active rate limit.
- Each bucket starts full.
- Use monotonic time for refill calculations.
- Synchronize concurrent token consumption and policy updates.
- Consume a token when a request is admitted for forwarding, including after dequeue.
- Clamp the current token balance when capacity decreases.

Purpose:
Control request admission and prevent a service from receiving unlimited traffic.

### Priority Queue

There is one bounded global priority queue.

Configuration:
- Global capacity: 200 requests.
- Maximum waiting requests per service: 50.
- Maximum waiting time: 2 seconds.
- Priority ordering: critical → normal → background.
- FIFO ordering within the same priority.

The dispatcher must not allow a temporarily ineligible service to block eligible requests for other services.

A request enters the `queued` state only after it has actually been retained in the queue.

Queue outcomes:
- Queue full: HTTP 503.
- Queue timeout: HTTP 429.
- Cancellation/disconnection: remove the request where supported.

The default implementation does not require priority aging because the maximum wait is shorter than the documented aging interval.

### Hash Maps / Dictionaries

Useful for:
- Service registry lookup.
- Per-service Token Bucket storage.
- Active policy lookup.
- Metric tracking.
- Request correlation and state management.

### Rolling Windows

Used to calculate trailing-window metrics such as p95 latency, RPS, and error rate.

All algorithms should be implemented as identifiable, testable modules.

## 7. Request Outcomes and HTTP Status Codes

Canonical request outcomes:

- `queued`: Intermediate state. Request is waiting in the queue.
- `forwarded`: Downstream response received.
- `throttled`: Request could not obtain a token before its allowed wait expired.
- `rejected`: Request refused due to route, service, queue, or admission policy.
- `failed`: Gateway or downstream transport failure.

HTTP mappings (authoritative Gateway error catalogue per `BACKEND_SCHEMA.md` §5.5 and `GATEWAY_ROUTE_CONTRACT.md` §8.2):

| Situation | HTTP Status | Error Code | Outcome |
|---|---:|---|---|
| Invalid request | 400 | `INVALID_REQUEST` | `rejected` |
| Unknown route/service or invalid path | 404 | `INVALID_ROUTE` | `rejected` |
| Unsupported HTTP method | 405 | `METHOD_NOT_ALLOWED` | `rejected` |
| Explicit rate-limit rejection (reserved in queue mode) | 429 | `RATE_LIMITED` | `throttled` |
| Queue wait expired | 429 | `QUEUE_TIMEOUT` | `throttled` |
| Queue full | 503 | `QUEUE_FULL` | `rejected` |
| Disabled/unavailable service | 503 | `SERVICE_UNAVAILABLE` | `rejected` |
| Downstream connection failure | 502 | `UPSTREAM_CONNECTION_FAILED` | `failed` |
| Downstream timeout | 504 | `UPSTREAM_TIMEOUT` | `failed` |
| Unexpected internal gateway error | 500 | `INTERNAL_ERROR` | `failed` |

Default downstream timeout: 3 seconds.

Automatic retries are not included in v1.

A downstream 5xx response still counts as a forwarded request, but contributes to the error metric.

## 8. Monitoring and Metrics

Five standard metrics:

| Metric | Meaning | Unit |
|---|---|---|
| cpu | Service CPU utilization | Percentage, 0–100 |
| latencyMs | p95 response latency | Milliseconds |
| rps | Completed requests per second | Requests/s |
| errorRate | Failed downstream/gateway request ratio | 0–1 |
| queueDepth | Current waiting requests for a service | Integer |

Sampling:
- One sample per second during active experiments.
- Latency, RPS, and error rate use trailing 10-second windows.
- CPU and queue depth are current observations.
- Missing values must be `null`, not zero.
- Data older than 3 seconds is stale.
- Memory is optional, not required.

Error rate uses downstream 5xx responses, connection/timeouts, and gateway forwarding failures. Intentional admission outcomes such as 429 and 503 are reported separately.

Monitoring measures and reports. It does not change gateway policy.

## 9. Machine Learning Predictor

### Objective

Binary classification:

Estimate whether a service will satisfy the project's degraded condition within the next five seconds.

### Degradation Label

A positive label is generated if, within the next five seconds, either:
- `errorRate >= 0.05` for three consecutive samples, OR
- `latencyMs >= 1000` for three consecutive samples.

These are project-specific initial thresholds, not universal service-health standards.

Rows without sufficient future observations are excluded.

### Features

The five input features are:
- cpu
- latencyMs
- rps
- errorRate
- queueDepth

### Candidate Algorithms

Compare five candidates:

1. Logistic Regression (baseline).
2. Decision Tree.
3. Random Forest.
4. Support Vector Machine (SVM).
5. Gradient Boosting.

Do not assume Logistic Regression will be the final selected model.

### Training and Evaluation

- Split data by experiment/run to prevent temporal leakage.
- Keep all samples from one experiment in the same fold.
- Use run-aware cross-validation.
- Fit preprocessing only on training folds.
- Apply scaling to Logistic Regression and SVM as appropriate.
- Use probability calibration for SVM without leaking held-out data.
- Handle class imbalance only within training folds.
- Reserve independent experiment runs for final held-out evaluation.

Report:
- Accuracy.
- Precision.
- Recall.
- F1-score.
- Confusion matrix (TP, FP, TN, FN).
- False negatives.
- Class distribution.
- Calibration/Brier score.
- Inference latency.
- Fold variability.

Prioritize recall and false-negative review while considering precision, F1, accuracy, calibration, and inference performance.

Never fabricate model results or claim that one model is best without actual evaluation.

### Predictor Output

The predictor returns:
- Risk score from 0 to 1 when available.
- Model version.
- Observation window.
- Status: `available`, `unavailable`, or `failed`.
- Reason when unavailable or failed.

Only a valid available prediction should contain a risk score.

The live predictor loads the selected, registered model artifact.

## 10. Adaptive Controller

The controller consumes valid metric and prediction information.

Initial policy:

| Risk Score | Action |
|---|---|
| >= 0.70 | Reduce current rate limit by 20% |
| >= 0.45 and < 0.70 | Reduce current rate limit by 10% |
| >= 0.30 and < 0.45 | Hold current limit |
| < 0.30 for 10 consecutive valid samples | Begin gradual recovery |

Recovery:
- Increase by 10% of baseline every 10 seconds.
- Never exceed 100% of baseline.
- Never fall below 25% of baseline.
- Maintain a 5-second cooldown between policy changes.
- Only rate limits change in v1.

Invalid/missing/stale metrics or unavailable predictions:
- Hold the last valid policy.
- Log the unavailable input.
- Never increase the rate limit based on invalid inputs.

Responsibility separation is essential:

- Monitoring measures.
- Predictor estimates.
- Controller decides.
- Gateway enforces.

## 11. Experiments and Traffic Generation

Locust is used to generate controlled traffic.

Scenarios:
- normal
- ramp_up
- burst
- sustained_load
- degraded_service
- recovery

Each experiment has:
- Scenario.
- Policy mode (`fixed` or `adaptive`).
- Number of users.
- Spawn rate.
- Duration.
- Experiment ID.
- Lifecycle status.
- Metrics and request outcomes.
- Predictions and controller events.
- Summary and evidence completeness.

Only one experiment may be active at a time.

Experiment statuses:
`queued`, `starting`, `running`, `stopping`, `completed`, `failed`, `cancelled`, `incomplete`.

A run is not considered completed with full evidence if required evidence is missing or dropped.

### Fixed vs Adaptive Comparison

Fixed mode uses baseline configured limits.

Adaptive mode uses the same rules but allows bounded rate-limit changes.

Comparisons require two separate runs with matching:
- Scenario.
- Users.
- Spawn rate.
- Duration.
- Service profiles.
- Relevant environment settings.

Explicitly link comparison records. Report differences and repeat experiments where feasible.

## 12. Database and Backend Contract

Supabase PostgreSQL is the persistence layer.

`BACKEND_SCHEMA.md` is the authoritative reference for:
- Database tables and fields.
- Enums.
- API endpoints.
- Request/response formats.
- Error envelopes.
- WebSocket event contracts.
- Validation rules.

Use migrations and explicit constraints.

API JSON uses camelCase; database columns use snake_case.

Timestamps use ISO 8601 UTC.

Do not store request bodies, credentials, authorization headers, or secrets.

Database failure must not stop the gateway from enforcing its last valid in-memory policy. Use bounded/batched persistence, warnings, and incomplete-evidence handling.

## 13. Frontend Dashboard

React + TypeScript.

Main views:
1. Overview.
2. Services.
3. Experiments / Traffic.
4. Predictions & Control Events.
5. Model Evaluation.
6. Experiment Results.
7. Comparisons.
8. System Status.

Frontend requirements:
- Use typed REST API responses.
- Use versioned WebSocket events.
- REST is the source of truth for initial loading and reconnect recovery.
- Refetch overview after reconnect.
- Show stale/disconnected states.
- Display metric units and timestamps.
- Distinguish predictions from actual measurements.
- Show unavailable values as unavailable, not zero.
- Never fabricate successful actions or live metrics.

## 14. Repository Structure

The repository is named `SentinelFlow`.

Expected top-level structure:

SentinelFlow/
- backend/
  - app/
    - gateway/
    - services/
    - monitoring/
    - predictor/
    - controller/
    - common/
  - tests/
- frontend/
  - public/
  - src/
    - components/
    - pages/
    - services/
    - hooks/
    - types/
- ml/
  - data/
  - experiments/
  - training/
  - evaluation/
  - artifacts/
- supabase/
  - migrations/
- packet-tracer/
  - screenshots/
- docs/
- scripts/
- AGENTS.md
- README.md
- PRD.md
- TRD.md
- APP_FLOW.md
- BACKEND_SCHEMA.md
- IMPLEMENTATION_PLAN.md
- .gitignore

The six Markdown project documents and `AGENTS.md` are placed directly in the repository root.

## 15. Implementation Milestones

Follow the approved milestone sequence:

- M0: Contract freeze.
- M1: Repository and development foundation.
- M2: Services and registry.
- M3: Gateway and DSA.
- M4: Monitoring and persistence.
- M5: Locust traffic and fixed baseline.
- M6: Dataset and ML predictor.
- M7: Adaptive controller.
- M8: Frontend integration.
- M9: Full integration and networking demonstration.
- M10: Evaluation and handoff.

Do not implement the whole system in one step. Work milestone by milestone and integrate continuously.

Frontend foundation begins in M1 and develops alongside backend work; it should not be postponed until M7.

## 16. Four-Person Team Work Allocation

Suggested primary workstreams:

**Member 1 — API Gateway**
- Request reception.
- Route resolution.
- Service registry use.
- Downstream forwarding.
- Response/error mapping.
- Request lifecycle.

**Member 2 — API Gateway / DSA**
- Token Bucket.
- Bounded priority queue.
- Admission and queue coordination.
- Concurrency behavior.
- DSA-focused tests.

**Member 3 — Microservices and Monitoring**
- Five service profiles.
- Health/metrics endpoints.
- Metric sampling and validation.
- Rolling windows.
- Persistence handoff.

**Member 4 — ML Predictor and Adaptive Controller**
- Dataset and label preparation.
- Candidate-model training/evaluation.
- Selected-model inference.
- Controller decisions.
- Bounded policy proposals.

Frontend, Packet Tracer, testing, documentation, integration, and presentation remain coordinated team responsibilities.

These are suggested workstreams, not a reason for contributors to work in isolation. All members must understand the complete architecture.

## 17. Git and Collaboration Workflow

- `main` is the stable branch.
- `develop` is the integration branch.
- Use shared branches for major modules, such as `api-gateway`, `microservices`, `monitoring`, `ml-model`, `adaptive-controller`, and `frontend`.
- Multiple members assigned to one module collaborate on its shared branch.
- Pull the latest shared branch before dependent work.
- Commit small, meaningful changes.
- Review and merge module work into `develop`.
- Promote to `main` when the integrated project is stable.
- Integrate after every milestone, not only at the end.

## 18. Mandatory AI Coding-Agent Instructions

Any AI assisting with SentinelFlow must follow these rules:

1. Read `AGENTS.md` before coding.
2. Read the relevant project documents before modifying a component.
3. Treat `PRD.md`, `TRD.md`, `APP_FLOW.md`, `BACKEND_SCHEMA.md`, and `IMPLEMENTATION_PLAN.md` as the shared implementation baseline.
4. Do not redesign the architecture independently.
5. Do not silently change technologies, enums, metrics, endpoints, thresholds, fields, algorithms, or database contracts.
6. If documents conflict, identify the exact conflict and propose the smallest consistent solution. Ask for approval when no clear decision exists.
7. Inspect existing repository code before editing. Preserve existing work.
8. Implement one bounded task or milestone at a time.
9. Follow the established module boundaries.
10. Add tests for expected behavior and failure paths.
11. Run relevant tests and report actual results.
12. Never fabricate test results, model scores, experiment outcomes, or performance improvements.
13. Keep secrets out of source control.
14. Update related documentation, types, migrations, and tests together when an approved contract changes.
15. Report changed files, tests run, results, and known limitations.
16. Do not claim that code is complete simply because code has been generated.

## 19. Core Engineering Philosophy

SentinelFlow prioritizes:

- Correctness over unnecessary complexity.
- Explainability over black-box behavior.
- Integration over isolated modules.
- Real data over mock metrics.
- Repeatable experiments over unsupported performance claims.
- Testable algorithms over decorative implementation.
- Clear responsibility boundaries over tightly coupled components.
- Incremental development over generating the entire application at once.

The goal is a working, explainable, integrated academic prototype that can be demonstrated and defended technically.

## 20. Source of Truth

The supplied project documents are essential:

- `AGENTS.md`: Instructions for AI coding agents.
- `PRD.md`: Product requirements, scope, goals, behavior, and acceptance criteria.
- `TRD.md`: Technical architecture, algorithms, responsibilities, and implementation constraints.
- `APP_FLOW.md`: End-to-end system and operator workflows.
- `BACKEND_SCHEMA.md`: Exact database, API, enum, payload, and WebSocket contracts.
- `IMPLEMENTATION_PLAN.md`: Milestones, dependencies, definitions of done, and team workflow.

Always consult the relevant document before implementing a feature.

If this summary differs from the supplied project documents, follow the canonical documents and flag the discrepancy rather than silently choosing a different design.