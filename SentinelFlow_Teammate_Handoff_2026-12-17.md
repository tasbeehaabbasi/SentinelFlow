# SentinelFlow — Teammate Handoff & Project Context

**Snapshot date:** 17 December 2026
**Repository:** `D:\Aun\SentinelFlow\SentinelFlow`
**Previously reported local branch:** `monitoring`
**Previously reported remote branch:** `origin/Monitoring`
**Purpose:** Give the next teammate and their AI assistant the current project state, verified work, remaining milestones, and safe continuation instructions.

> This is a handoff snapshot, not proof that every milestone is complete. Inspect the current checkout, branch, `git status`, and canonical documents before making changes.

## 1. Project overview

SentinelFlow — Microservice API Rate Limiter & Failure Predictor — is an academic, non-production Python/FastAPI API Gateway prototype. Its intended loop is **Observe → Predict → Decide → Enforce → Evaluate**.

The Gateway routes requests to five simulated services, applies rate limiting and bounded queueing, and records request outcomes. Monitoring collects service/Gateway metrics. An IDS/ML predictor estimates degradation risk over the next five seconds. A separate adaptive controller can later propose bounded rate-limit changes; the Gateway enforces the policy.

The target is predictable failure handling, observability, safe recovery, and trustworthy experiments—not a claim of production readiness or zero errors.

### Stack

Python, FastAPI, pandas, NumPy, scikit-learn, pytest, Locust, persistent experiment storage (planned Supabase PostgreSQL), dashboard technologies defined by the current repo/contracts, and Cisco Packet Tracer as a separate network demonstration.

### Five service profiles and approved workload paths

| Service key | Priority | Baseline | Workload |
|---|---:|---:|---|
| `identity` | High | 80 req/s | `POST /verify` |
| `core_api` | High | 60 req/s | `POST /process`, `GET /items` |
| `query` | Normal | 100 req/s | `GET /search` |
| `worker` | Low | 30 req/s | `POST /jobs` |
| `heavy_compute` | Low | 20 req/s | `POST /compute` |

The v1 data-plane prefix is fixed and non-configurable: `/gateway/`. The service registry is the only source of downstream destination hosts. Do not add client-controlled destination hosts or undocumented workload routes.

## 2. Current stage

**Short answer:** Gateway contract and implementation work is substantially advanced, but the project is not yet ready for formal training-data collection.

The latest Codex report states:
- `/gateway/` and the five workload paths are recorded as approved.
- `X-Request-ID` and the Gateway-generated error catalogue have been implemented and documented.
- Gateway implementation files changed: `config.py`, `errors.py`, `routing.py`, `main.py`.
- Focused Gateway tests: **120 passed, 3 warnings**; follow-up focused tests: **35 passed, 3 warnings**.
- No Supabase/database connection, Locust run, or experiment was performed in that work.
- M0 was explicitly **not** declared closed.

An earlier application-level M3/M4 integration test verified actual retained queue depth flowing through the Gateway/TrafficManager, monitoring collector, in-memory persistence, and API response. It passed, but does not prove all M4 requirements or live database behavior.

### Conservative milestone assessment

| Milestone | Assessment |
|---|---|
| **M0 — Contract freeze** | **Not formally closed.** Major decisions are recorded, and remaining open gates/discrepancies are tracked as proposals in `docs/decisions/M0_DECISION_REGISTER.md` awaiting team approval. |
| **M1 — Repository foundation** | Foundation exists; do not assume the full DoD has been reverified. |
| **M2 — Services and registry** | Must verify all five services, workload paths, health/metrics, registry, and controlled degradation. |
| **M3 — Gateway and DSA** | Substantial implementation and focused verification; recheck full Token Bucket, queue, concurrency, lifecycle, and integration DoD. |
| **M4 — Monitoring and persistence** | Partial integration evidence only; full sampler, validation, stale/missing handling, experiment lifecycle, batching, persistence, and outage behavior remain to be verified. |
| **M5 — Traffic and fixed baseline** | Not verified/completed. Locust scenarios and repeatable fixed-policy experiments are the immediate data-collection prerequisite. |
| **M6 — Dataset and ML** | Not complete; depends on reliable M5 experiment data. |
| **M7 — Adaptive controller** | Later milestone, after M6 in the plan. |
| **M8 — Frontend integration** | Incremental work; not certified complete. Full UI completion need not block initial fixed-policy data collection if APIs/telemetry are reliable. |
| **M9–M10** | Later full integration, evaluation, demo, and handoff. |

## 3. Approved decisions to preserve

### Request correlation

`X-Request-ID` is the canonical request-correlation header:
1. Accept only a valid UUID; normalize it.
2. Generate UUID v4 if missing or invalid.
3. Use the same ID throughout the request lifecycle.
4. Propagate it downstream and return it in the response header.
5. Include it as `error.requestId` in Gateway-generated error envelopes.
6. It is correlation metadata, never authentication or authorization.

`X-Request-ID` is the HTTP header; `requestId` is the JSON error-envelope field. `BACKEND_SCHEMA.md` remains authoritative for the envelope shape.

### Gateway-generated error catalogue

| Code | HTTP | Meaning |
|---|---:|---|
| `INVALID_REQUEST` | 400 | Malformed/invalid request |
| `INVALID_ROUTE` | 404 | Unknown service or invalid Gateway path |
| `METHOD_NOT_ALLOWED` | 405 | Unsupported method |
| `RATE_LIMITED` | 429 | Explicit rate-limit rejection, distinct from queue timeout |
| `QUEUE_FULL` | 503 | Queue capacity exhausted |
| `QUEUE_TIMEOUT` | 429 | Maximum queue wait exceeded |
| `SERVICE_UNAVAILABLE` | 503 | Target disabled/unavailable |
| `UPSTREAM_CONNECTION_FAILED` | 502 | Downstream connection failure |
| `UPSTREAM_TIMEOUT` | 504 | Downstream timeout |
| `INTERNAL_ERROR` | 500 | Unexpected Gateway-side failure |

Preserve `BACKEND_SCHEMA.md` §5.5. Do not expose stack traces, secrets, or raw internal exception details. Downstream 4xx/5xx responses are forwarded, not relabeled as Gateway-generated errors. Downstream 4xx responses are excluded from service `errorRate`; downstream 5xx responses are included. No automatic retries.

### Queue baseline

- Global capacity: 200
- Per-service capacity: 50
- Maximum wait: 2 seconds
- Priority ordering, FIFO within priority
- No priority aging in v1
- Queue capacity is not dynamically changed in v1
- Do not invent a queue enable/disable setting

## 4. Verification already reported

### Latest Gateway work

Changed implementation:
- `backend/app/gateway/config.py`
- `backend/app/gateway/errors.py`
- `backend/app/gateway/routing.py`
- `backend/app/main.py`

Updated tests under `backend/tests/gateway/` include:
`test_app.py`, `test_config.py`, `test_errors_and_request_id.py`, `test_forwarding.py`, `test_integration.py`, `test_real_http_path_preservation.py`, `test_real_http_services_integration.py`, and `test_routing.py`.

Reported focused test result: **120 passed, 3 warnings**. Follow-up focused run: **35 passed, 3 warnings**. Warnings were dependency deprecations and pytest cache-directory access. `git diff --check` exited 0 with line-ending notices and no whitespace errors.

The report says tests cover UUID handling/propagation, error mappings, downstream status forwarding/accounting, real HTTP path preservation, and queue/rate-limit behavior. Inspect actual tests and rerun focused commands if needed; this file records the report, not an independent execution.

### Earlier monitoring integration checkpoint

`backend/tests/monitoring/test_lifecycle_integration.py`
`test_actual_queued_depth_flows_through_monitoring_persistence_and_api`

Reported result: **1 passed**. It used an in-memory writer/repository and verified actual queue depth 1 across the request/monitoring/persistence/API path. It did not use Supabase and does not establish complete M4 closure.

### Not performed in the latest Gateway work

No Supabase/live database access, Locust run, manual M4 experiment, full test suite, commit, push, or merge.

## 5. Remaining work before data collection

The implementation plan's dependency path is M0 → M1 → M2 → M3 → M4 → M5 → M6. Formal raw training-data collection should start after M5 is repeatable and M4 data quality is trusted.

### Gate A — Close M0 contract freeze

Run a fresh, read-only audit:
- PRD, TRD, APP_FLOW, BACKEND_SCHEMA, IMPLEMENTATION_PLAN and AGENTS agree.
- Prefix, workload paths, request-ID behavior, and error catalogue are consistently recorded.
- REST/WebSocket paths, API camelCase, PostgreSQL snake_case, and §5.5 error envelope agree.
- Route validation is settled: maximum path length, raw/encoded traversal, methods, trailing/no-path behavior, query/body preservation, hop-by-hop headers, downstream 4xx behavior, and control-plane isolation.
- Queue behavior, outcomes, metric units/windows/null/stale rules, enums, ML label/horizon, controller bounds, experiment states, and comparison pairing agree.
- Canonical ownership/source of truth is clear.

Historical dated audit files may retain old statements if clearly marked as historical. Do not rewrite history just to eliminate old search matches. M0 closes only after its entire Definition of Done is verified.

### Gate B — Verify M2/M3

- All five services start and are reachable.
- Health/metrics endpoints and approved workload routes behave correctly.
- Registry and service profiles match the contracts.
- Controlled degradation is deterministic and experiment-controlled.
- Gateway preserves method, path, query, body, and permitted headers.
- Token Bucket refill/capacity/concurrency is tested.
- Queue global/per-service limits, priority/FIFO, timeout, cancellation, full-queue, and no-token behavior are tested.
- Request outcomes/lifecycle are consistent.
- No hidden automatic retries.

### Gate C — Complete M4 monitoring/persistence

Verify the full path:

**service/Gateway activity → metric source → one-second collector → validation/windows → experiment association → buffered/batched persistence → REST/WebSocket read path**

Check:
- Metrics: `cpu`, `latencyMs`, `rps`, `errorRate`, `queueDepth`.
- One-second sampling.
- Data older than three seconds is stale (per APP_FLOW).
- Missing/invalid live values remain unavailable/null according to contract; never silently replace them with zero.
- Timestamps, service IDs, experiment IDs, and outcomes are correct.
- Queue depth represents actual retained queue entries.
- Persistence is buffered/batched and does not block request handling.
- Database outage, partial writes, recovery, shutdown/drain, and experiment lifecycle are tested.
- REST/WebSocket payloads match BACKEND_SCHEMA.
- Use only an explicitly authorized, isolated database test environment for live DB checks.

The in-memory queue-depth test is not a substitute for these checks.

### Gate D — Complete M5 traffic runner and fixed baseline

Implement and verify Locust workloads for the approved service operations:
- Normal traffic
- Ramp-up
- Burst/spike
- Sustained overload
- Controlled slowdown/error injection
- Recovery

Also verify:
- Reliable experiment start/stop/cancel/cleanup and runner-crash handling.
- Experiment IDs attach to all samples/outcomes.
- Fixed-policy mode with adaptive control disabled.
- Run configuration is recorded: service mix, load/users, duration, policy limits, degradation settings, software/config version.
- Repeatable fixed-policy baseline runs and complete comparable records.

Health/metrics probes are not workload traffic. Experiment traffic must pass through the Gateway.

### Formal data-collection entry criteria

Start formal collection only when:
1. M0 is closed.
2. M2/M3 service and Gateway behavior is verified.
3. M4 produces valid, timestamped, experiment-associated samples and passes required persistence checks.
4. M5 runs/stops repeatable fixed-policy experiments without losing or mislabeling records.
5. A small pilot run has been inspected for missing/stale/duplicate samples, wrong service/experiment IDs, class-label feasibility, and completeness.

Start with pilot runs, inspect the records, then scale up. Preserve raw evidence and version the collection configuration.

**M7, full M8 UI completion, and M9 are not prerequisites for the initial fixed-policy dataset** unless the team later explicitly changes scope. Collect fixed-policy data first; adaptive runs can be a separately identified cohort later.

## 6. ML data/label contract

Initial task: binary classification of whether service degradation will occur within the next five seconds.

At each one-second sample, the future label is positive if within the next five seconds either:
- `errorRate >= 0.05` for 3 consecutive samples; OR
- `latencyMs >= 1000` for 3 consecutive samples.

These are project-specific experimental thresholds, not universal SLOs.

Initial features: `cpu`, `latencyMs`, `rps`, `errorRate`, `queueDepth`.

Rules:
- Use only values available at prediction time.
- Never impute unavailable live inputs to zero.
- Exclude rows without enough future observations.
- Version dataset, feature definition, label definition, horizon, thresholds, run ID, and collection configuration.
- Split by experiment/run, not adjacent random time rows; keep all observations from an experiment together.
- Inspect class balance and independent-run count before selecting folds.
- Five approved candidates only: Logistic Regression (baseline), Decision Tree, Random Forest, SVM, Gradient Boosting.
- Use group-aware validation and untouched held-out experiment runs.
- Review recall, false negatives, precision, F1, calibration, inference latency, and fold variability. Do not select only by accuracy.
- Do not train on fabricated or unverified data.

## 7. Git and teammate handoff

### Historical Git context — verify before use

Previously reported:
- Local branch `monitoring` (lowercase)
- Remote branch `origin/Monitoring` (capital M)
- Remote URL `https://github.com/tasbeehaabbasi/SentinelFlow`
- Previously used push mapping: `git push origin monitoring:Monitoring`
- Earlier monitoring integration commit: `68cd97532669e7fe5cef5c403958dc3dc13d5bdc`
- Earlier `develop`/`origin/develop`: `1d5436a`; earlier `main`/`origin/main`: `a171955`

These are historical. Verify current refs and status.

### Worktree caution

Earlier status included pre-existing unrelated/untracked items:
- `SentinelFlow context summary.md` (modified)
- `backend/sentinelflow_backend.egg-info/` (untracked)

Latest Codex report also lists numerous modified docs/code/tests and `docs/decisions/`. Do not stage blindly. Inspect current status and diffs. Exclude generated `*.egg-info/` unless intentionally tracked. Preserve unrelated work.

### Safe commit sequence (PowerShell)

```powershell
cd D:\Aun\SentinelFlow\SentinelFlow
git status --short --branch
git branch --show-current
git remote -v
git fetch origin
git branch -vv
git diff --stat
git diff --check
```

Inspect the full diff and ensure no secrets, `.env` credentials, database dumps, generated artifacts, unrelated edits, or experimental evidence are accidentally staged.

Stage only reviewed intended files. Do not use `git add .` or `git add -A` until every untracked/modified item has been reviewed. Example (adjust to actual status):

```powershell
git add .env.example AGENTS.md PRD.md TRD.md APP_FLOW.md BACKEND_SCHEMA.md IMPLEMENTATION_PLAN.md GATEWAY_ROUTE_CONTRACT.md
git add docs/SERVICES_WORKLOAD_CONTRACT.md docs/TRAFFIC_MANAGEMENT_CONTRACT.md docs/decisions
git add backend/app/gateway/config.py backend/app/gateway/errors.py backend/app/gateway/routing.py backend/app/main.py
git add backend/load_testing/README.md
git add backend/tests/gateway
```

Stage `SentinelFlow context summary.md` only if its edits are intentional and approved. Do not stage `backend/sentinelflow_backend.egg-info/`.

Review staged changes:

```powershell
git diff --cached --check
git diff --cached --stat
git diff --cached
```

Then commit:

```powershell
git commit -m "Finalize gateway request and error contracts"
```

Only if still on local `monitoring` and remote target is confirmed as `Monitoring`:

```powershell
git push origin monitoring:Monitoring
```

Do not merge to `develop` or `main` as part of this handoff unless separately agreed.

### Teammate pull

After the push is confirmed:

```powershell
git fetch origin
git switch monitoring
git pull origin Monitoring
git status --short --branch
```

If local `monitoring` does not exist:

```powershell
git fetch origin
git switch --track -c monitoring origin/Monitoring
```

If the teammate has local changes, inspect and preserve them before pulling. Never reset or overwrite them. Confirm the checked-out commit hash matches the pushed commit.

## 8. Immediate next actions

1. Review current Git status/diffs; identify intended changes and exclude unrelated/generated files.
2. Commit the reviewed Gateway/contract/test changes on the shared workstream branch and push to the verified remote branch.
3. Teammate fetches/pulls and verifies the commit hash.
4. Run a read-only M0 audit and close only verified gaps.
5. Assign a bounded M2/M3/M4 verification task with explicit file ownership.
6. Complete M4 data-quality and persistence checks.
7. Implement and verify M5 Locust runner and fixed-policy baseline.
8. Run a small pilot and inspect the persisted records.
9. Begin formal collection, then M6 dataset construction and model evaluation.

## 9. Instructions for the next AI assistant

- Read `AGENTS.md`, this handoff, `IMPLEMENTATION_PLAN.md`, and relevant PRD/TRD/schema sections first.
- Treat canonical project docs as source of truth; this snapshot can become stale.
- Inspect the repository before editing; work one bounded task at a time.
- Preserve all modified/untracked files. Never reset, clean, stash, overwrite, commit, push, or merge without explicit user authorization.
- Do not run Supabase/live DB tests, destructive migrations, Locust experiments, or manual M4 experiments without explicit authorization and a safe isolated environment.
- Do not run the full suite when only focused tests are authorized.
- Never fabricate data, test results, model scores, or performance claims.
- Do not change approved routes, request-ID behavior, error catalogue, queue limits, ML features/labels/thresholds, or controller bounds without identifying contract impact and obtaining approval.
- Keep request handling independent of synchronous database writes.
- Keep predictor, controller, Gateway enforcement, and frontend responsibilities separate.
- Report exact files, commands, actual results, warnings, skipped checks, and unresolved risks.
- Never declare a milestone complete without verifying its full Definition of Done.

## 10. Canonical files and implementation locations

Read:
- `AGENTS.md`
- `PRD.md`
- `TRD.md`
- `APP_FLOW.md`
- `BACKEND_SCHEMA.md`
- `IMPLEMENTATION_PLAN.md`
- `GATEWAY_ROUTE_CONTRACT.md`
- `docs/SERVICES_WORKLOAD_CONTRACT.md`
- `docs/TRAFFIC_MANAGEMENT_CONTRACT.md`
- `docs/decisions/`

Gateway:
- `backend/app/gateway/config.py`
- `backend/app/gateway/errors.py`
- `backend/app/gateway/routing.py`
- `backend/app/main.py`

Tests:
- `backend/tests/gateway/`
- `backend/tests/monitoring/test_lifecycle_integration.py`

**Bottom line:** The Gateway contracts and focused tests have advanced substantially, but SentinelFlow is not yet at formal training-data collection. The critical remaining path is **M0 audit → verify M2/M3 → complete M4 → implement/repeat M5 fixed-baseline experiments → pilot data-quality review → formal collection → M6 dataset and ML**.
