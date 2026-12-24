# SentinelFlow — Complete Project Status & Technical Audit Report

**Audit Date:** 2026-12-20  
**Checked-Out Branch:** `ML-Module` (`7c981c6`)  
**Comparison Branches Inspected (Read-Only):** `origin/develop` (`f990cc7`), `origin/Monitoring` (`45ee280`), `origin/Api-Gateway` (`fdb71b4`), `origin/Micro-Services` (`4b2bbd7`), `origin/main` (`a171955`)  

> **Audit Integrity Note:** This report distinguishes strictly between **(a) code/files verified on the active `ML-Module` checkout**, **(b) code/files verified read-only on `origin/develop` / `origin/Monitoring` that are not yet merged into `ML-Module`**, and **(c) unverified or missing artifacts**. No existing files were modified, and no live database or network calls were made.

---

## 1. Executive Architectural Overview

SentinelFlow is an academic prototype implementing the control loop:

`Observe → Predict → Decide → Enforce → Evaluate`

Across the entire repository (combining `ML-Module` and `origin/develop`), the backend core for traffic management, simulated microservices, monitoring, raw collection, and offline ML pipelines has been substantially built, while the **actual M6 datasets/cleaning artifacts**, **Adaptive Controller (M7)**, **Frontend dashboard (M8)**, **Packet Tracer demonstration (M9)**, and **branch unification** remain incomplete or absent.

### Critical Branch Divergence Finding

The repository currently has **two diverged active development lines** from commit `1d5436a` (`Merge pull request #3 Monitoring`):

| Branch | Head Commit | What It Contains | What It Lacks |
|---|---|---|---|
| **`ML-Module` (Active Checkout)** | `7c981c6` | `ml/training/*`, `ml/evaluation/*`, `backend/app/predictor/*`, `backend/tests/predictor/*`, `docs/PROPOSED_PREDICTIONS_SCHEMA.md`, earlier M3/M4 Gateway + Services + Monitoring | Missing 16 commits from `origin/develop`: updated Gateway error codes, `main.py` lifespan wiring, `monitoring/{router,lifecycle,degradation,runner}.py`, `services/control.py`, `load_testing/scenarios.py`, `collection/{orchestrator,exporter}.py`, `SentinelFlow_M6_Experiment_Design.xlsx` |
| **`origin/develop` / `origin/Monitoring`** | `f990cc7` / `45ee280` | Full M4/M5 monitoring + experiment lifecycle + degradation orchestration + Locust 6 scenarios + M6 raw collection orchestrator/exporter + updated Gateway error catalogue | Missing `ml/*`, `backend/app/predictor/*`, `backend/tests/predictor/*`, `docs/PROPOSED_PREDICTIONS_SCHEMA.md` |

---

## 2. Milestone-by-Milestone Status (M0–M10)

### M0 — Contract Freeze
- **Purpose:** Lock canonical architecture, API/DB contracts (`BACKEND_SCHEMA.md`), Gateway routing (`GATEWAY_ROUTE_CONTRACT.md`), and five-service profiles (`docs/SERVICES_WORKLOAD_CONTRACT.md`).
- **Implemented Features:** Canonical documentation suite exists at root and in `docs/` (`PRD.md`, `TRD.md`, `APP_FLOW.md`, `BACKEND_SCHEMA.md`, `IMPLEMENTATION_PLAN.md`, `AGENTS.md`, `GATEWAY_ROUTE_CONTRACT.md`, `docs/SERVICES_WORKLOAD_CONTRACT.md`, `docs/MONITORING_INTERFACE_CONTRACT.md`, `docs/TRAFFIC_MANAGEMENT_CONTRACT.md`). On `origin/develop`, `docs/decisions/M0_DECISION_REGISTER.md` and `docs/decisions/2026-12-17-gateway-workload-contract.md` track 11 M0 decisions (`M0-DEC-01` to `M0-DEC-11`).
- **Relevant Files:** Root `.md` contracts, `docs/decisions/*` (on `origin/develop`).
- **Verified Functionality:** Contracts are internally coherent and cross-referenced in unit tests.
- **Pending / Missing Functionality:**
  - `M0_DECISION_REGISTER.md` explicitly states: **"M0 TECHNICALLY FINALIZED — FORMAL AUTHORIZATION STILL PENDING"** (`EXTERNAL AUTHORIZATION REQUIRED` for team quorum sign-off).
  - `SentinelFlow SRS-3.docx` and `UI_UX_BRIEF.md` are absent from the repository (documented as superseded / deferred to M8).
  - `ML-Module` still uses the older Gateway error codes (`ROUTE_NOT_FOUND`, `DOWNSTREAM_TIMEOUT`, `DOWNSTREAM_UNREACHABLE`, `RATE_LIMITED`), whereas `origin/develop` updated them to `INVALID_ROUTE`, `UPSTREAM_TIMEOUT`, `UPSTREAM_CONNECTION_FAILED`, `QUEUE_TIMEOUT`.
- **Dependencies & Blockers:** Needs formal team sign-off and branch reconciliation between `ML-Module` and `origin/develop`.
- **Completion Status:** **Technically Drafted / Governance Open (Not Formally Closed)**.

### M1 — Repository and Development Foundation
- **Purpose:** Directory structure, dependency manifests, `.env.example`, startup guides, FastAPI health endpoint, and React + TypeScript shell.
- **Implemented Features:** Repository layout matches `SentinelFlow context summary.md` §14 (`backend/`, `frontend/`, `ml/`, `supabase/`, `packet-tracer/`, `docs/`, `scripts/`). `backend/pyproject.toml`, `.env.example`, `.gitignore`, `README.md`, and `GET /api/v1/health` are present. Local `.venv` exists at root.
- **Relevant Files:** `backend/pyproject.toml`, `.env.example`, `.gitignore`, `README.md`, `backend/app/main.py`.
- **Verified Functionality:** Editable backend package (`sentinelflow-backend 0.1.0`) is installed in `.venv` (`Python 3.13.15`, `pytest 9.2.0`).
- **Pending / Missing Functionality:**
  - **Frontend foundation is missing:** `frontend/public/` and `frontend/src/{components,hooks,pages,services,types}/` contain only `.gitkeep` files. No `package.json`, `tsconfig.json`, Vite config, or typed API client exists.
  - `backend/pyproject.toml` lists `[project.optional-dependencies].ml` on `ML-Module` (no `[load]`/`locust` entry; `locust` is not installed in `.venv`).
  - `README.md` specifies Python 3.12.4, while `.venv` runs Python 3.13.15 (`origin/develop` docs also cite 3.14.6).
- **Dependencies & Blockers:** None for backend; M8 frontend shell has not been initialized.
- **Completion Status:** **Partially Implemented (Backend Foundation Complete; Frontend Shell Missing)**.

### M2 — Services and Registry
- **Purpose:** Five configurable simulated microservices with `/health`, `/metrics`, `/status`, six approved workload operations, and configuration-driven registry.
- **Implemented Features:** All five profiles (`identity` :8001, `core_api` :8002, `query` :8003, `worker` :8004, `heavy_compute` :8005), FastAPI app factory, simulator (CPU model, trailing 10s window, concurrency saturation, scheduled degradation), multi-process runner, and Gateway `ServiceRegistry` (`backend/app/gateway/registry.py`). On `origin/develop`, `backend/app/services/control.py` adds authenticated internal degradation control (`InternalControlServer`).
- **Relevant Files:** `backend/app/services/{profiles,simulation,factory,instances,runner}.py`, `backend/app/services/control.py` (on `origin/develop`), `backend/app/gateway/registry.py`, `backend/tests/services/*`.
- **Verified Functionality:** `tests/services/test_profiles.py` + `test_runner.py` ran 27/28 passing in sandbox (1 socket test `test_port_in_use_detects_listening_socket` failed solely due to sandbox loopback block). 90 tests collected across `tests/services/`.
- **Pending / Missing Functionality:** Async/HTTP tests (`test_endpoints.py`, `test_simulation.py`, `test_gateway_compatibility.py`) could not execute in the sandbox due to Windows event-loop socket restrictions; `services/control.py` is absent from `ML-Module`.
- **Dependencies & Blockers:** Sandbox environment blocks socket-based test verification in this audit session.
- **Completion Status:** **Implemented (Offline Verification Incomplete in Sandbox; `control.py` Unmerged into `ML-Module`)**.

### M3 — API Gateway and DSA
- **Purpose:** `/gateway/{serviceKey}/{downstreamPath}` routing, Token Bucket, bounded global priority queue, single-attempt `httpx` forwarding, error mapping, and lifecycle recording.
- **Implemented Features:** Complete pipeline in `backend/app/gateway/` (`config.py`, `errors.py`, `routing.py`, `forwarding.py`, `pipeline.py`, `policy.py`, `recorder.py`, `request_id.py`, `traffic_port.py`) and `backend/app/gateway/traffic/` (`rate_limiter.py`, `priority_queue.py`, `manager.py`, `models.py`, `errors.py`).
- **Relevant Files:** `backend/app/gateway/*`, `backend/app/main.py`, `backend/tests/gateway/*` (209 collected tests).
- **Verified Functionality:** Synchronous DSA & routing unit tests (`test_rate_limiter.py`, `test_config.py`, `test_registry.py`, `test_routing.py`, `test_policy.py`, `test_recorder.py`) executed and passed in this session (combined with synchronous monitoring tests: 183 passed in 0.65s).
- **Pending / Missing Functionality:**
  - Async & real-HTTP tests (`test_app.py`, `test_forwarding.py`, `test_integration.py`, `test_priority_queue.py`, `test_traffic_manager.py`, `test_concurrency.py`, `test_real_http_*`) could not execute in the sandbox.
  - Error catalogue mismatch between `ML-Module` (`ROUTE_NOT_FOUND`, `DOWNSTREAM_*`) and `origin/develop` (`INVALID_ROUTE`, `UPSTREAM_*`, `QUEUE_TIMEOUT`).
  - On `ML-Module`, `main.py` does not pass `experiment_id` to `execute_gateway_request()` (fixed on `origin/develop`).
- **Dependencies & Blockers:** Branch merge required to align error catalogue and `main.py` wiring.
- **Completion Status:** **Implemented (Synchronous Unit Tests Verified; Async/Real-HTTP Tests Unverified in Sandbox; Branch Drift Present)**.

### M4 — Monitoring and Persistence
- **Purpose:** 1-second sampling, trailing 10s gateway rolling window, range/staleness validation, Supabase schema/migrations, bounded/batched persistence, and experiment records.
- **Implemented Features:**
  - On `ML-Module`: `models.py`, `rolling_window.py`, `validator.py`, `sources.py`, `collector.py`, `repositories.py` (`MetricSampleRepository` only), `persistence.py` (`BufferedMetricPersistenceSink`), `common/db.py` (`DatabasePool`), `supabase/migrations/0001_monitoring_core_tables.sql`, `supabase/verify_0001.sql`.
  - On `origin/develop` (not in `ML-Module`): `ServiceRepository`, `ExperimentRepository`, `UnavailablePersistenceSink`, `monitoring/router.py` (metrics & experiments REST routes), `main.py` lifespan wiring (`db -> repo -> sink -> collector`).
- **Relevant Files:** `backend/app/monitoring/*`, `backend/app/common/db.py`, `supabase/*`, `backend/tests/monitoring/*` (142 tests collected on `ML-Module`).
- **Verified Functionality:** Synchronous tests (`test_models.py`, `test_rolling_window.py`, `test_validator.py`) passed in this session. `asyncpg 0.32.0` is installed in `.venv`.
- **Pending / Missing Functionality:**
  - Live Supabase DB execution (`test_live_supabase_insert_and_query_round_trip`) is **unverified** (no `.env` / `DATABASE_URL` in repo).
  - Control-plane endpoints still missing even on `origin/develop`: `GET /api/v1/overview`, `GET/PATCH /api/v1/services*`, `/api/v1/policies/*`, `/api/v1/control-events`, `/api/v1/comparisons*`, WebSocket `/api/v1/events`.
  - `ML-Module` lacks `router.py`, `ServiceRepository`, `ExperimentRepository`, and `main.py` lifespan wiring.
- **Dependencies & Blockers:** Needs live Supabase verification and merge of `origin/develop` monitoring/router modules.
- **Completion Status:** **Partially Implemented on `ML-Module` / Substantially Implemented Offline on `origin/develop` (Live DB Unverified)**.

### M5 — Traffic Generation and Fixed Baseline
- **Purpose:** Controlled Locust scenarios (`normal`, `ramp_up`, `burst`, `sustained_load`, `degraded_service`, `recovery`), managed Locust subprocess runner, single-active-experiment enforcement, and repeatable fixed-policy runs.
- **Implemented Features:**
  - On `ML-Module`: **Only** the older buggy `backend/load_testing/locustfile.py` (`SentinelFlowSmokeUser` with unreachable lines 21–60 after `return` on line 19, and `503` marked as failure). No runner, no lifecycle manager, no scenarios.
  - On `origin/develop`: `backend/load_testing/scenarios.py` (all 6 scenarios), fixed `locustfile.py` with `SENTINELFLOW_EPOCH` synchronization, `monitoring/runner.py` (`SubprocessLocustRunner`), `monitoring/lifecycle.py`, `monitoring/degradation.py`, and `monitoring/router.py` (`/start`, `/stop`, `/results`), plus `backend/collection/{orchestrator,exporter}.py`.
- **Relevant Files:** `backend/load_testing/*`, `backend/app/monitoring/{runner,lifecycle,degradation}.py` (on `origin/develop`).
- **Verified Functionality:** Cannot run Locust in this environment (`locust` is not installed in `.venv`, and `ML-Module` lacks `runner.py`/`scenarios.py`).
- **Pending / Missing Functionality:**
  - On `ML-Module`: M5 is **missing** (unmerged from `origin/develop`), and `locust` is not installed in `.venv`.
  - Fixed-baseline experiment evidence is **not present** in the repository.
- **Dependencies & Blockers:** Depends on M4 and merging `origin/develop` into `ML-Module`; installing `locust` if running traffic locally.
- **Completion Status:** **Missing on `ML-Module` / Implemented Offline on `origin/develop` (Fixed Baseline Evidence Not Present in Repo)**.

### M6 — Dataset Preparation and Machine Learning
- **Purpose:** Versioned 5s-horizon dataset/labels, run-aware CV comparison of 5 scikit-learn models, untouched held-out test evaluation, model artifact export, and `PredictorService` inference.
- **Implemented Features:**
  - On `ML-Module`: Full Python package `ml/` (`training/{features,labels,dataset,splits,models,train}.py`, `evaluation/{metrics,report}.py`) and `backend/app/predictor/{contracts,service}.py`, with 42 unit tests (`backend/tests/predictor/`).
  - On `origin/develop`: M6 experiment matrix (`SentinelFlow_M6_Experiment_Design.xlsx`), collection protocol (`docs/M6_1_BASELINE_COLLECTION_PROTOCOL.md`), `backend/collection/{orchestrator,exporter}.py`.
- **Relevant Files:** `ml/*`, `backend/app/predictor/*`, `backend/tests/predictor/*`, `docs/PROPOSED_PREDICTIONS_SCHEMA.md`.
- **Verified Functionality:** All **42/42** tests in `backend/tests/predictor/` executed and passed in 18.30s using synthetic multi-run fixtures.
- **Pending / Missing Functionality:**
  - **No real datasets (`core_paired.csv`, `core_run_table.csv`, Qualification datasets), no `clean_m6.py`, no `cleaning_report.md`, and no `validation_results.json` exist in the repo.**
  - **No trained model artifacts** exist in `ml/artifacts/` (`.gitkeep` only).
  - **ROC-AUC** is missing from `ml/evaluation/metrics.py`.
  - No CSV ingestion CLI/script connects `core_paired.csv` or `exporter.py` outputs to `ml/training/train.py`.
  - `PredictorService` is not wired into `main.py`, has no `/api/v1/predictions/*` endpoints, and has no executable `0002` DB migration (only design note `docs/PROPOSED_PREDICTIONS_SCHEMA.md`).
- **Dependencies & Blockers:** Blocked on locating/collecting the real M6 datasets, resolving `ML-Module` vs `origin/develop` split, and team sign-off on unresolved labeling/gap/feature decisions.
- **Completion Status:** **Code Framework Implemented & Unit-Tested on Synthetic Data; Real Data Cleaning, Training, Artifacts, and Integration Missing**.

### M7 — Adaptive Controller
- **Purpose:** Separate bounded controller consuming valid predictions/metrics, applying risk bands (`>=0.70` -20%, `0.45–<0.70` -10%, `0.30–<0.45` hold, `<0.30` x 10 recovery +10% baseline/10s), 25%–100% clamp, 5s cooldown, and persisting policy/control events.
- **Implemented Features:** Only the Gateway-side policy validation/application boundary (`backend/app/gateway/policy.py` — `apply_policy_proposal`, `PolicyVersionTracker`) exists.
- **Relevant Files:** `backend/app/controller/.gitkeep`, `backend/tests/controller/.gitkeep`, `backend/app/gateway/policy.py`.
- **Verified Functionality:** Gateway `test_policy.py` validates `apply_policy_proposal` bounds and monotonic version checks.
- **Pending / Missing Functionality:** Entire controller module (`backend/app/controller/`), controller loop, recovery state machine, cooldown enforcement, stale/unavailable hold logic, DB persistence for `policy_states` & `control_events`, `/api/v1/policies/*`, `/api/v1/control-events`, and all controller unit/integration tests.
- **Dependencies & Blockers:** Blocked on M6 trained predictor artifact and M4/M5 branch integration.
- **Completion Status:** **Not Started (Only Gateway Policy Boundary Exists)**.

### M8 — Frontend Integration
- **Purpose:** React + TypeScript dashboard (Tailwind CSS, Recharts, WebSocket `/api/v1/events` + REST resync) with 8 documented views.
- **Implemented Features:** None. Empty directory skeleton only.
- **Relevant Files:** `frontend/public/.gitkeep`, `frontend/src/{components,hooks,pages,services,types}/.gitkeep`.
- **Verified Functionality:** None.
- **Pending / Missing Functionality:** Everything (`package.json`, `tsconfig.json`, Vite setup, typed REST/WS client, all 8 views, Vitest + React Testing Library tests).
- **Dependencies & Blockers:** Missing backend endpoints (`/api/v1/overview`, `/api/v1/services`, `/api/v1/predictions/*`, `/api/v1/control-events`, `/api/v1/comparisons`, WebSocket `/api/v1/events`).
- **Completion Status:** **Not Started**.

### M9 — End-to-End Integration and Network Demonstration
- **Purpose:** Full dashboard-to-gateway-to-controller-to-DB loop and separate Cisco Packet Tracer topology/documentation.
- **Implemented Features:** None. `packet-tracer/screenshots/` contains only `.gitkeep`.
- **Relevant Files:** `packet-tracer/screenshots/.gitkeep`.
- **Verified Functionality:** None.
- **Pending / Missing Functionality:** End-to-end adaptive vs fixed integration, comparison endpoint/compatibility logic, Packet Tracer `.pkt` topology, addressing docs, and screenshots.
- **Dependencies & Blockers:** Blocked on M1–M8.
- **Completion Status:** **Not Started**.

### M10 — Evaluation and Handoff
- **Purpose:** Full regression suite, repeated fixed vs adaptive experiments, variability reporting, security/config audit, final evidence package.
- **Implemented Features:** None (only planning/audit templates exist).
- **Relevant Files:** `IMPLEMENTATION_PLAN.md`, `PRD.md`.
- **Verified Functionality:** None.
- **Pending / Missing Functionality:** Repeatable fixed vs adaptive comparison runs, full E2E and failure-path verification, final evidence report.
- **Dependencies & Blockers:** Blocked on M6–M9.
- **Completion Status:** **Not Started**.

---

## 3. Component-by-Component Technical Audit

| Component | Stack | Main Files (`ML-Module`) | Additional Files (`origin/develop`) | Implemented Features | Testing Status | Integration Status | Known Errors / Warnings |
|---|---|---|---|---|---|---|---|
| **API Gateway & DSA** | Python 3.13, FastAPI, Starlette, `httpx 0.29.0`, `asyncio` | `backend/app/main.py`, `backend/app/gateway/*`, `backend/app/gateway/traffic/*` | Updated `errors.py`, `config.py`, `pipeline.py`, `main.py` lifespan | `/gateway/{key}/{path}`, raw-path preservation, `X-Request-ID`, Token Bucket, BoundedPriorityQueue (200/50/2s), single-attempt `httpx` forwarding (3s), `apply_policy_proposal` | Sync unit tests passed; async & real-HTTP tests blocked by sandbox sockets (209 total collected) | Self-contained in `main.py`; `experiment_id` not passed in `ML-Module`'s `main.py` | Error catalogue mismatch vs `origin/develop`; FastAPI `opentelemetry._logs` & Starlette `BlockingPortal` deprecation warnings |
| **Simulated Services** | FastAPI, `asyncio`, `uvicorn` | `backend/app/services/{profiles,simulation,factory,instances,runner}.py` | `backend/app/services/control.py` | 5 profiles (`8001`–`8005`), `/health`, `/metrics`, `/status`, 6 workload routes + legacy `/work`, CPU/saturation/schedule simulator | 27/28 sync tests passed (1 socket bind test failed in sandbox); 90 total collected | Tested via `test_real_http_*` (unverified in sandbox) | Legacy `/work` still mounted (excluded from Locust per contract) |
| **Monitoring & Persistence** | Pydantic v2, `asyncpg 0.32.0`, PostgreSQL SQL | `backend/app/monitoring/{models,rolling_window,validator,sources,collector,repositories,persistence}.py`, `common/db.py`, `supabase/migrations/0001_*.sql` | `monitoring/{router,lifecycle,degradation,runner,__init__}.py`, `ServiceRepository`, `ExperimentRepository` | `MetricSampleRecord`, 10s rolling window, validator, HTTP/GW sources, 1s `MonitoringCollector`, `BufferedMetricPersistenceSink`, `0001` migration (3 tables, RLS, UUID v5 seeds) | Sync tests (`models`, `rolling_window`, `validator`) passed; async/DB tests blocked in sandbox (142 collected; live Supabase skipped without `DATABASE_URL`) | Not wired into `main.py` on `ML-Module` (wired on `origin/develop`) | Live Supabase pooler execution completely unverified; missing `predictions`, `policy_states`, `control_events`, `experiment_comparisons` tables |
| **ML Pipeline & Predictor** | `pandas 3.1.2`, `numpy 2.5.5`, `scikit-learn 1.10.0`, `joblib 1.6.0` | `ml/training/*`, `ml/evaluation/*`, `backend/app/predictor/*`, `docs/PROPOSED_PREDICTIONS_SCHEMA.md` | None (absent on `origin/develop`) | 2-row sample joiner, 5s labeler, dataset quality auditor, run-aware splits/CV, 5 candidate pipelines, `PredictorService` | **42/42 tests passed in 18.30s** (synthetic fixtures only) | **Isolated** — not wired into `main.py`, collector, or DB | No real dataset/artifact in repo; no ROC-AUC; no CSV CLI; `isStale` CSV string parsing risk |
| **Load Testing & Collection** | Locust (not installed in `.venv`), `httpx` | `backend/load_testing/{locustfile.py,README.md}` | `load_testing/scenarios.py`, `collection/{orchestrator,exporter}.py`, `SentinelFlow_M6_Experiment_Design.xlsx` | On `ML-Module`, only buggy `locustfile.py` (unreachable validation L21–60, 503 failure bug) | `test_locustfile.py` & `tests/collection/*` exist only on `origin/develop` | Not runnable on `ML-Module` | `locust` not installed in `.venv`; `locustfile.py` broken on `ML-Module` |
| **Database (Supabase)** | PostgreSQL + `asyncpg` | `supabase/migrations/0001_monitoring_core_tables.sql`, `verify_0001.sql`, `.env.example` | Same | `services`, `experiments`, `metric_samples` DDL + seed rows + RLS | Static SQL migration parity test exists (`test_repositories.py`) | **Unverified live connection** (no `.env` present) | Tables `predictions`, `policy_states`, `control_events`, `experiment_comparisons` have no migration SQL |
| **Adaptive Controller** | Python (planned) | `.gitkeep` only | `.gitkeep` only | None (except Gateway `policy.py` validation) | None | Not implemented | Entire module missing |
| **Frontend Dashboard** | React, TypeScript, Tailwind, Recharts (planned) | `.gitkeep` only | `.gitkeep` only | None | None | Not implemented | Entire module missing |
| **Packet Tracer** | Cisco Packet Tracer (planned) | `.gitkeep` only | `.gitkeep` only | None | None | Separate demonstration | Not started |

---

## 4. Git & Development Environment Audit

### Git State
- **Current Branch:** `ML-Module` (up to date with `origin/ML-Module` at `7c981c6`).
- **Other Local Branches:** `Micro-Services` (`4b2bbd7`), `Monitoring` (`155455a`, behind `origin/Monitoring` by 16 commits), `develop` (`9441d52`, behind `origin/develop` by 26 commits), `developer` (`a171955`), `main` (`a171955`).
- **Latest 7 Commits on `ML-Module`:**
  1. `7c981c6` — `docs(ml): document proposed prediction database schema`
  2. `9c3e4ff` — `feat(predictor): implement ML prediction service and contracts`
  3. `49e83c6` — `feat(ml): implement model training and evaluation`
  4. `30cdbc9` — `feat(ml): add experiment-aware splits and model pipelines`
  5. `658b6ea` — `feat(ml): implement degradation labeling and dataset building`
  6. `6e2989d` — `feat(ml): implement monitoring feature extraction and data joins`
  7. `1a52003` — `chore(ml): set up ML package and dependencies`
- **Untracked Files:** `backend/sentinelflow_backend.egg-info/`, `docs/Monitoring module planning.md` (plus the newly created `reports/project_status_audit/` files).
- **Modified Tracked Files:** None (clean tracked working tree).

### Python, Virtual Environment & Packages
- **System Python:** `Python 3.13.15` (`C:\Program Files\Python313\python.exe`).
- **Virtual Environment:** `SentinelFlow/.venv` exists (`Python 3.13.15`).
- **Configuration Files:** `.env.example` exists at repo root. Neither `.env` nor `backend/.env` exists in the workspace (no database credentials configured locally).
- **Installed Relevant Packages in `.venv`:**
  - Web/Async: `fastapi 0.163.2`, `uvicorn 0.56.0`, `starlette 0.52.1`, `httpx 0.29.0`, `anyio 4.16.0`, `pydantic 2.14.4`
  - DB: `asyncpg 0.32.0`
  - ML/Data: `numpy 2.5.5`, `pandas 3.1.2`, `scikit-learn 1.10.0`, `scipy 1.18.1`, `joblib 1.6.0`, `pyarrow 26.0.1`
  - Testing: `pytest 9.2.0`, `pytest-asyncio 1.5.0`
  - Missing from `.venv`: `locust` (load testing), Node.js/npm/pnpm (`node`/`npm`/`pnpm` not found in sandbox PATH check).

### Test Collection & Execution Summary (Current Session)

| Test Suite | Collected | Executed Result in Sandbox | Notes / Evidence |
|---|---:|---|---|
| `tests/predictor/` | 42 | **42 passed in 18.30s** | Synchronous ML pipeline, labeling, splitting, calibration, and `PredictorService` tests (synthetic fixtures) |
| Sync subset (`tests/monitoring/{test_models,test_rolling_window,test_validator}.py` + `tests/gateway/{traffic/test_rate_limiter,test_config,test_registry,test_routing,test_policy,test_recorder}.py`) | 183 | **183 passed in 0.65s** | Verified directly in this session |
| `tests/services/{test_profiles,test_runner}.py` | 28 | **27 passed, 1 failed in 0.87s** | `test_port_in_use_detects_listening_socket` failed because sandbox blocks loopback TCP connect |
| Async & Socket Tests (`tests/monitoring/*` async tests, `tests/services/test_endpoints.py` etc., `tests/gateway/*` async & `test_real_http_*`) | 230 remaining | **Not completable in sandbox** | Hangs at first `@pytest.mark.asyncio` / `socketpair()` call due to Windows sandbox socket restrictions |
| `tests/collection/*` & `tests/load_testing/*` | N/A on `ML-Module` | **Not present on `ML-Module`** | Present only on `origin/develop` |
| Live Supabase Round-Trip (`test_live_supabase_insert_and_query_round_trip`) | 1 (inside monitoring) | **Not executed** | No `.env` / `DATABASE_URL` and no network access in sandbox |
| **Total Collected on `ML-Module`** | **483** | **252 passed, 1 sandbox-socket fail, 230 blocked by sandbox asyncio/socket** | Full suite must be re-run in an unsandboxed local PowerShell terminal |
