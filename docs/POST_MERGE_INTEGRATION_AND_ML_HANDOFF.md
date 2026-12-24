# SentinelFlow — Post-Merge Repository Audit, Integration Guide & ML Handoff

**Audit Date:** 2026-12-16  
**Repository Root:** `D:\Aun\SentinelFlow\SentinelFlow`  
**Active Branch (at audit time):** `develop` (`1d5436a` — `Merge pull request #3 Monitoring`)
**Scope:** Historical point-in-time post-merge technical audit of Gateway, Microservices, Monitoring, Persistence, Locust readiness, and ML handoff preparation. No existing source files, configuration files, or database state were modified during that audit.

> **Status Reconciliation (2026-12-17 — `Monitoring` branch):** This document records a dated `2026-12-16` snapshot of `develop` (`1d5436a`). Subsequent commits on `Monitoring` (`68cd975` and `4f44490`) superseded several Gateway error codes and Monitoring integration findings below:
> - **Gateway error catalogue (`4f44490`, approved in `docs/decisions/2026-12-17-gateway-workload-contract.md`):** `ROUTE_NOT_FOUND` → `INVALID_ROUTE` (`404`); `DOWNSTREAM_TIMEOUT` → `UPSTREAM_TIMEOUT` (`504`); `DOWNSTREAM_CONNECTION_FAILED` / `DOWNSTREAM_UNREACHABLE` → `UPSTREAM_CONNECTION_FAILED` (`502`); `QueueTimeoutError` maps to `429 QUEUE_TIMEOUT` (not `RATE_LIMITED`); unsupported methods return `405 METHOD_NOT_ALLOWED`. Do **not** implement the superseded `ROUTE_NOT_FOUND` or `DOWNSTREAM_*` strings below.
> - **Monitoring integration (`68cd975`):** `backend/app/main.py` lifespan now wires `DatabasePool`, `MetricSampleRepository`, `ServiceRepository`, `ExperimentRepository`, `BufferedMetricPersistenceSink` / `UnavailablePersistenceSink`, `GatewayRollingWindow`, `MonitoringCollector` (D1 Option A `observed_at` cycle stamping + `metadata["service_observed_at"]`), `active_experiment_id` forwarding, and `monitoring/router.py` REST endpoints. Remaining unapproved D1–D6 / environment / M5 Locust items are tracked in [`docs/decisions/M0_DECISION_REGISTER.md`](./decisions/M0_DECISION_REGISTER.md).

---

## 1. Executive Summary

Following the merge of `Monitoring` (`PR #3`, commit `1d5436a`) into `develop`, SentinelFlow now contains three substantive backend workstreams:

1. **API Gateway & DSA (`backend/app/gateway/`, `backend/app/main.py`):** **Implemented and verified offline.** Canonical `/gateway/{serviceKey}/{downstreamPath}` routing, registry-backed destination resolution, raw-path preservation (`_preserve_raw_path` for `httpx 0.29.0`), `X-Request-ID` propagation, per-service Token Bucket rate limiting, bounded global priority queue (200 global / 50 per-service / 2s wait), `httpx` single-attempt forwarding (3s timeout), and `InMemoryLifecycleRecorder` (`209` Gateway tests passing).
2. **Five Simulated Microservices (`backend/app/services/`):** **Implemented and verified offline.** Profiles (`identity`, `core_api`, `query`, `worker`, `heavy_compute`), diagnostic endpoints (`/health`, `/metrics`, `/status`), six approved workload routes, simulated CPU/saturation/scheduled degradation, and multi-process runner (`90` Services tests passing).
3. **Monitoring & Persistence (`backend/app/monitoring/`, `backend/app/common/db.py`, `supabase/`):** **Implemented as standalone modules, not yet wired into `app/main.py`.**
   - Member 1's collection stack (`models.py`, `rolling_window.py`, `validator.py`, `sources.py`, `collector.py`) passes all `124` unit tests offline.
   - Member 2's database/persistence stack (`db.py`, `repositories.py`, `persistence.py`, `0001_monitoring_core_tables.sql`, `verify_0001.sql`) is present, **but cannot be executed in the active `.venv` yet** because `asyncpg` (added to `backend/pyproject.toml` in `8a307c4`) is not installed in `D:\Aun\SentinelFlow\.venv` (`2` pytest collection errors). Live Supabase execution remains **unverified**.

### Key Integration Findings
- **D1 Option A Timestamp Alignment (Resolved on `monitoring`):** `MonitoringCollector` now stamps the shared UTC cycle timestamp (`now_utc`) as `observed_at` on both `source="service"` and `source="gateway"` rows while preserving the service payload's validated `observedAt` in `metadata["service_observed_at"]` and `now_utc.isoformat()` in `metadata["cycle_at"]`. The canonical pair key is `(experiment_id, service_id, observed_at)`.
- **FastAPI Lifespan Integration (Resolved on `monitoring`):** `app/main.py` now wires `DatabasePool`, `MetricSampleRepository`, `BufferedMetricPersistenceSink` (or `UnavailablePersistenceSink` when `DATABASE_URL` is absent/unreachable), `GatewayRollingWindow`, `recorder.add_consumer`, dedicated `metrics_http_client`, `ServiceMetricsSource`, `GatewayMetricsSource`, and `MonitoringCollector` with reverse-order shutdown.
- **CRITICAL — Missing `ServiceRepository`, `ExperimentRepository`, and `/api/v1/experiments*` control endpoints:** Only `MetricSampleRepository` exists in `backend/app/monitoring/repositories.py`; there is not yet an HTTP/experiment lifecycle mechanism to trigger `collector.start(experiment_id)` automatically.
- **HIGH — `locustfile.py` validation & scenario gaps:** Lines 21–60 of `validate_response()` in `backend/load_testing/locustfile.py` are unreachable dead code indented inside `if response.status_code != 200:` after `return`; simulated `503` responses are marked as failures; only one generic smoke `HttpUser` exists.

---

## 2. Git and Repository State

| Item | Observed Value |
|---|---|
| Repository root | `D:/Aun/SentinelFlow/SentinelFlow` |
| Current branch | `develop` (tracking `origin/develop`) |
| `HEAD` commit | `1d5436a` — `Merge pull request #3 Monitoring` (2026-12-15, Munnazza Ahmed) |
| Tracked working-tree modifications | `M "SentinelFlow context summary.md"` (pre-existing uncommitted edit) |
| Untracked entries | `?? backend/sentinelflow_backend.egg-info/` (editable install metadata) |
| Audit deliverable created | `docs/POST_MERGE_INTEGRATION_AND_ML_HANDOFF.md` (this file) |

### Recent Relevant Commits on `develop`

| Commit | Author | Summary |
|---|---|---|
| `1d5436a` | Munnazza Ahmed | `Merge pull request #3 Monitoring` (`9441d52` + `155455a`, 20 files, `+5875` lines) |
| `155455a` | Munnazza Ahmed | `feat(monitoring): add monitoring collector with 1s sampling loop` |
| `84cae2a` | Munnazza Ahmed | `feat(monitoring): add service and gateway metric sources` |
| `fd29c1c` | Munnazza Ahmed | `feat(monitoring): add gateway rolling window and metric validator` |
| `e4101c7` | Areej Ahmad | `feat(monitoring): add buffered metric persistence sink` |
| `4d36a7b` | Areej Ahmad | `feat(monitoring): add asyncpg db layer and metric repository` |
| `312f0f1` | Areej Ahmad | `feat(monitoring): add core tables migration, verify script, parity test` |
| `8a307c4` | Areej Ahmad | `chore(monitoring): add asyncpg dependency and DATABASE_URL placeholder` |
| `c30a4dc` | Munnazza Ahmed | `docs: add monitoring interface contract` |
| `753bc87` | Munnazza Ahmed | `monitoring: add shared metric sample contract (models.py) and tests` |
| `9441d52` | Aun Ali | `Align project documentation with gateway implementation` |
| `7a34e31` | Aun Ali | `Add gateway load testing configuration and scenarios` |
| `6b56c0f` | Aun Ali | `Add real HTTP integration tests for simulated services` |
| `1b45f36` | Aun Ali | `Harden gateway routing and path preservation` |
| `31589d8` | Aun Ali | `docs: synchronize SentinelFlow architecture and implementation contracts` |

### Monitoring Branch File Ownership (Verified from Git History)

- **Member 1 (Munnazza Ahmed — Collection, Rolling Window, Validation, Shared DTOs):**
  - `docs/MONITORING_INTERFACE_CONTRACT.md`
  - `backend/app/monitoring/models.py`, `rolling_window.py`, `validator.py`, `sources.py`, `collector.py`
  - `backend/tests/monitoring/test_models.py`, `test_rolling_window.py`, `test_validator.py`, `test_sources.py`, `test_collector.py`
- **Member 2 (Areej Ahmad — Database, Migrations, Repositories, Buffered Sink):**
  - `backend/pyproject.toml` (`asyncpg>=0.29,<1.0`), `.env.example` (`DATABASE_URL` placeholder)
  - `supabase/migrations/0001_monitoring_core_tables.sql`, `supabase/verify_0001.sql`
  - `backend/app/common/db.py`, `backend/app/monitoring/repositories.py`, `backend/app/monitoring/persistence.py`
  - `backend/tests/monitoring/test_repositories.py`, `test_persistence_buffer.py`
- **Not yet created (assigned to Integration Lead per `docs/MONITORING_INTERFACE_CONTRACT.md` §3):**
  - `backend/app/monitoring/__init__.py`, `backend/app/monitoring/router.py`
  - Lifespan integration in `backend/app/main.py`

---

## 3. Current System Architecture

```text
  Client / Locust (port 8089 UI)
        │  HTTP -> http://127.0.0.1:8000/gateway/{serviceKey}/{downstreamPath}
        ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│ FastAPI API Gateway (backend/app/main.py, 127.0.0.1:8000)                    │
│                                                                              │
│  1. X-Request-ID resolution (resolve_request_id)                             │
│  2. Route & path validation (resolve_route -> ServiceRegistry)               │
│  3. Admission (TrafficManager: TokenBucketRateLimiter + BoundedPriorityQueue)│
│  4. Forwarding (forward_request + _preserve_raw_path via httpx.AsyncClient)  │
│  5. Lifecycle recording (InMemoryLifecycleRecorder -> consumers)             │
└───────┬──────────────────────────────────────────────┬───────────────────────┘
        │ HTTP 127.0.0.1:8001–8005                     │ (NOT YET WIRED in main.py)
        ▼                                              ▼
┌───────────────────────────────┐        ┌─────────────────────────────────────┐
│ 5 Simulated Services (:8001–5)│        │ Monitoring & Persistence (Merged)   │
│  /health, /metrics, /status   │<──GET──│  ServiceMetricsSource (/metrics)    │
│  + 6 approved workload routes │ /metrics│  GatewayRollingWindow (on_record)   │
└───────────────────────────────┘        │  GatewayMetricsSource (queue_depth) │
                                         │  MonitoringCollector (1s loop)      │
                                         │  BufferedMetricPersistenceSink      │
                                         │  MetricSampleRepository -> asyncpg  │
                                         └─────────────────┬───────────────────┘
                                                           │ (UNVERIFIED live DB)
                                                           ▼
                                         Supabase PostgreSQL (0001 migration)
```

| Component / Subsystem | Status | Implementation Location |
|---|---|---|
| API Gateway data plane & DSA | **Implemented & verified (offline)** | `backend/app/main.py`, `backend/app/gateway/` |
| Five simulated microservices & runner | **Implemented & verified (offline)** | `backend/app/services/` |
| Monitoring collection & rolling window | **Implemented & verified (offline)** | `backend/app/monitoring/{models,rolling_window,validator,sources,collector}.py` |
| Persistence buffer & DB repository | **Implemented; offline tests blocked by missing `asyncpg` in `.venv`** | `backend/app/common/db.py`, `backend/app/monitoring/{repositories,persistence}.py` |
| SQL migration `0001` & verify script | **Implemented; live Supabase execution unverified** | `supabase/migrations/0001_monitoring_core_tables.sql`, `supabase/verify_0001.sql` |
| Lifespan wiring (`main.py` ↔ Collector ↔ Sink) | **Not implemented** | Pending in `backend/app/main.py` |
| Control-plane REST/WS API (`/api/v1/services`, `/metrics`, `/experiments`, `/events`, etc.) | **Not implemented** (only `/api/v1/health` exists) | Planned (`BACKEND_SCHEMA.md`) |
| Experiment Runner (Locust subprocess lifecycle) | **Not implemented** | Planned (M5) |
| ML Predictor (`backend/app/predictor/`, `ml/`) | **Not implemented** (`.gitkeep` only) | Planned (M6) |
| Adaptive Controller (`backend/app/controller/`) | **Not implemented** (`apply_policy_proposal` gateway boundary exists) | Planned (M7) |
| Frontend (`frontend/`) & Packet Tracer (`packet-tracer/`) | **Not implemented** (`.gitkeep` only) | Planned (M8–M9) |

---

## 4. Gateway and Microservices

### 4.1 FastAPI API Gateway (`backend/app/main.py`, `backend/app/gateway/`)

#### Application Structure & Lifespan
- `create_app()` in `backend/app/main.py` initializes `GatewayConfig` (`from_env()`), `ServiceRegistry`, `InMemoryLifecycleRecorder`, and `PolicyVersionTracker`.
- During `lifespan`:
  - Creates one shared `httpx.AsyncClient` via `create_async_client(timeout_seconds=cfg.downstream_timeout_seconds)` (`follow_redirects=False`, default `Connection` header stripped).
  - Initializes `TrafficManager.from_config(...)` with service RPS limits and queue bounds (`200` global, `50` per service, `2.0s` wait).
  - Stores `config`, `registry`, `recorder`, `http_client`, `traffic_manager`, `policy_version_tracker` on `app.state`.
  - On shutdown, closes `traffic_manager` and awaits `client.aclose()`.
- **Existing routes:**
  - `GET /api/v1/health`: returns JSON health/readiness (`status`, `timestamp`, `components`, `serviceCount`, `dataPlaneRouteMounted`).
  - `/gateway` and `/gateway/{downstream_path:path}`: mounted via `_MethodAgnosticRouteEndpoint` (`methods=None`) when `cfg.data_plane_enabled` is `True`.
- **Error handlers:** `GatewayError`, `StarletteHTTPException` (`404` -> `ROUTE_NOT_FOUND`, `405` -> `METHOD_NOT_ALLOWED`), and fallback `Exception` -> `map_exception_to_gateway_error()` (`500 INTERNAL_ERROR`), all returning the `BACKEND_SCHEMA.md` §5.5 envelope with `requestId` and `X-Request-ID` header.

#### Request Execution Pipeline (`execute_gateway_request` in `backend/app/gateway/pipeline.py`)
1. **Request ID (`_extract_request_id` / `resolve_request_id`):** Preserves a valid client-supplied UUID in `X-Request-ID` (normalized lowercase); otherwise generates UUID v4.
2. **Route & Path Validation (`resolve_route` in `routing.py`):** Applied in normative order:
   1. Prefix `/gateway/` check (`404 ROUTE_NOT_FOUND` if outside).
   2. Exact, case-sensitive `serviceKey` lookup in `ServiceRegistry` (`404` if missing/unknown). Missing path or trailing slash resolves to `/`.
   3. Service enabled check (`503 SERVICE_UNAVAILABLE` if `enabled=False`).
   4. HTTP method check: allows `GET`, `POST`, `PUT`, `PATCH`, `DELETE`; rejects all others with `405 METHOD_NOT_ALLOWED`.
   5. Downstream path validation (`_path_is_valid`): max `2048` chars; rejects `\x00`, `\`, `%2f`, `%5c`, `%00`, malformed `%` escapes, and single-pass `unquote(segment) == ".."`. Preserves `/items/./details`, `/items//details`, `/%252e%252e/private`, and `/items/%252e%252e/private` verbatim.
3. **Admission (`TrafficManager.acquire` in `traffic/manager.py`):**
   - `TokenBucketRateLimiter` (`rate_limiter.py`): one bucket per service (`capacity = refill_rate = active_rps_limit`, monotonic refill, atomic `update_rate_limit()` clamping tokens). If `queue_depth == 0` and token available, consumes 1 token immediately (`admission_outcome="immediate"`).
   - `BoundedPriorityQueue` (`priority_queue.py`): global capacity `200`, per-service cap `50`, max wait `2.0s`, ordered by `(ServicePriority, seq)` (`critical=0`, `normal=1`, `background=2`, FIFO within priority), per-service heaps to avoid head-of-line blocking across services. On retention, `_on_queued()` emits `QueuedEvent` (`recorder.record_queued`). Consumes token on dequeue; expires with `QueueTimeoutError` -> `429 RATE_LIMITED` (`throttled`); overflows with `QueueFullError` -> `503 QUEUE_FULL` (`rejected`).
4. **Target URL & Forwarding (`build_target_url` + `forward_request` in `forwarding.py`):**
   - Destination host comes exclusively from `ServiceRecord.base_url`.
   - Strips hop-by-hop headers (plus `Connection`-nominated headers) and client `Host`; sets `X-Request-ID`.
   - Calls `_preserve_raw_path(request, target_url)` to restore `request.url._uri_reference.path` (required on `httpx 0.29.0` because `httpx.URL()` and `copy_with(raw_path=...)` normalize `/./`).
   - Sends one attempt (`follow_redirects=False`, `3.0s` timeout, zero retries).
   - Returns downstream status & body unchanged (`final_outcome="forwarded"`), or maps `TimeoutException` -> `504 DOWNSTREAM_TIMEOUT` (`failed`) and `HTTPError` -> `502 DOWNSTREAM_UNREACHABLE` (`failed`).
5. **Lifecycle Recording (`InMemoryLifecycleRecorder` in `recorder.py`):**
   - Bounded deques (`max_records=10000`) for `QueuedEvent` and `LifecycleRecord` (`request_id`, `service_key`, `experiment_id`, `admission_outcome`, `final_outcome`, `status_code`, `started_at`, `completed_at`, `duration_ms`, `queued_at`, `queue_wait_ms`). Never stores request bodies, query strings, or auth headers.
   - Exposes `add_consumer(callable)` (for `GatewayRollingWindow.on_record`) and `add_queued_consumer(callable)`.
   - Note: `main.py` does not pass `experiment_id` to `execute_gateway_request()`, so `LifecycleRecord.experiment_id` is always `None`.
6. **Queue-Depth & Policy Interfaces:**
   - `traffic_manager.queue_depth(service_key) -> int` and `traffic_manager.queue_stats() -> QueueStats`.
   - `apply_policy_proposal()` (`gateway/policy.py`): validates mode (`adaptive`), monotonically increasing `version`, finite rate `>= 1.0`, and `25%–100%` of baseline before calling `traffic_manager.update_service_policy()`.

#### Actual Metric Sources Available to Monitoring
1. **Gateway Lifecycle Hook:** `recorder.add_consumer(rolling_window.on_record)` -> feeds `GatewayRollingWindow`.
2. **Gateway Queue Depth:** `traffic_manager.queue_depth(service_key)` -> read by `GatewayMetricsSource`.
3. **Service HTTP `/metrics`:** Direct `GET {base_url}{metrics_endpoint}` probes -> read by `ServiceMetricsSource`.

### 4.2 Five Simulated Microservices (`backend/app/services/`)

All five apps are built via `create_service_app()` (`factory.py`), wrapped in `instances.py`, and launched via `python -m app.services.runner` (`runner.py`).

| Service Key | Port & Base URL | Priority | Baseline RPS | Approved Workload Endpoints (Locust / Data Plane) | Legacy Route (Non-Locust) |
|---|---|---|---:|---|---|
| `identity` | `http://127.0.0.1:8001` | `critical` | `80.0` | `POST /verify` | `GET`/`POST /work` |
| `core_api` | `http://127.0.0.1:8002` | `critical` | `60.0` | `POST /process`, `GET /items` | `GET`/`POST /work` |
| `query` | `http://127.0.0.1:8003` | `normal` | `100.0` | `GET /search` | `GET`/`POST /work` |
| `worker` | `http://127.0.0.1:8004` | `background` | `30.0` | `POST /jobs` | `GET`/`POST /work` |
| `heavy_compute` | `http://127.0.0.1:8005` | `background` | `20.0` | `POST /compute` | `GET`/`POST /work` |

- **Diagnostic endpoints (all 5 services — Monitoring/probes only, excluded from workload traffic & schedule arming):**
  - `GET /health`: returns `200` (`status="healthy"`) or `503` (`status="unavailable"` when `READY=false`). Never reports `degraded`.
  - `GET /metrics`: trailing 10s window (`WINDOW_SECONDS = 10.0`) returning `serviceKey`, `source="service"`, `observedAt`, `windowStart`, `windowEnd`, `cpu`, `latencyMs` (linear-interpolated p95 or `null` when `sampleCount==0`), `rps` (`sampleCount / 10.0`, `0.0` when empty), `errorRate` (or `null`), `queueDepth=null`, `sampleCount`, `isStale=false`.
  - `GET /status`: cumulative operational diagnostics (`operationalStatus`, `degradationActive`, `scheduleState`, `saturated`, `inFlight`, `totalRequests`, `totalErrors`, `uptimeSeconds`, `workloadRoutes`).
- **Simulated CPU model (`ServiceSimulator._compute_cpu_locked`):**
  `cpu = idle_cpu_percent + in_flight * cpu_per_inflight + max(0, in_flight - saturation_concurrency) * (cpu_per_inflight * 0.5)`; floored at `degraded_cpu_floor` when degraded; clamped to `[0.0, 100.0]`, rounded to 2 decimals.
- **Degradation & recovery (`ServiceSimulator._evaluate_degradation_locked`):**
  1. Static env (`SENTINELFLOW_<KEY>_DEGRADED=true`).
  2. Scheduled (`DEGRADE_AFTER_SECONDS` + `DEGRADE_DURATION_SECONDS`): armed at startup (`scheduleState="armed"`), timer starts on **first workload request** (not `/health`/`/metrics`/`/status`), activates at `N`s for `M`s, then either stays `"recovered"` (`DEGRADE_REPEAT=false`) or cycles every `N + M` (`DEGRADE_REPEAT=true`).
  3. Test-only runtime hook: `ServiceSimulator.set_runtime_degraded(bool | None)` (not exposed over HTTP).
  4. Concurrency saturation: automatic when `in_flight > saturation_concurrency`.
  - Workload response returns `200` (`"status": "ok"`) or `503` (`"status": "error"`) with path-only `route` and echoed `X-Request-ID` / `requestId`.

---

## 5. Monitoring Module (`backend/app/monitoring/`)

### 5.1 Shared Contract (`models.py`)
1. **`MetricSampleRecord` (Pydantic `BaseModel`):**
   - Fields: `experiment_id: Optional[UUID]`, `service_id: Optional[UUID]`, `source: Literal["gateway", "service"]`, `observed_at: datetime`, `window_start: Optional[datetime]`, `window_end: Optional[datetime]`, `cpu: Optional[float]` (`0–100`), `latency_ms: Optional[float]` (`>= 0`), `rps: Optional[float]` (`>= 0`), `error_rate: Optional[float]` (`0–1`), `queue_depth: Optional[int]` (`>= 0`), `sample_count: Optional[int]` (`>= 0`), `is_stale: bool = False`, `metadata: Dict[str, Any]`.
   - Validation: rejects booleans, `NaN`/`Inf`, non-integer floats for `queue_depth`/`sample_count`, naive datetimes (converts aware datetimes to UTC), `window_start > window_end`, and `source == "service"` when `service_id is None`.
2. **`PersistenceStatus` (Pydantic `BaseModel`):** `db_connected`, `buffer_size`, `buffer_capacity`, `dropped_count`, `rejected_count`, `evidence_incomplete`, `last_error: Optional[str]`, `last_flush_at: Optional[datetime]` (UTC-enforced).
3. **`MetricPersistenceSink` (`@runtime_checkable Protocol`):** `async def start()`, `async def stop()`, `def submit(samples: Sequence[MetricSampleRecord]) -> None`, `def status() -> PersistenceStatus`.
4. **`service_id_for_key(key: str) -> UUID`:** Deterministic UUID v5 via `uuid5(NAMESPACE_DNS, f"sentinelflow.service.{key}")`.

### 5.2 Gateway Rolling Window (`rolling_window.py`)
- **`GatewayRollingWindow`:** Thread-safe per-service deque (`WINDOW_SECONDS = 10.0`, `DEFAULT_MAX_RECORDS_PER_SERVICE = 10_000`).
- **Outcome filtering (`on_record`):**
  - **Included (`COMPLETED_OUTCOMES`):** `"forwarded"`, `"failed"`.
  - **Excluded (`EXCLUDED_OUTCOMES`):** `"throttled"` (`429`), `"rejected"` (`404`/`405`/`503 SERVICE_UNAVAILABLE`/`503 QUEUE_FULL`).
  - Malformed records increment `skipped_invalid` without raising.
- **Error-rate rule:** `is_error = (final_outcome == "failed") or (final_outcome == "forwarded" and status_code >= 500)`. Downstream 4xx is `forwarded` with `is_error = False`.
- **Calculations (`snapshot(service_key, now=None)`):**
  - When `sample_count == 0`: `latency_ms = None`, `error_rate = None`, `rps = 0.0`.
  - **p95 latency:** Nearest-rank `_nearest_rank_p95`: index `(95 * n + 99) // 100 - 1` (equivalent to `ceil(0.95 * n) - 1`). *(Note: services `/metrics` uses linear interpolation `_percentile`, whereas Gateway rolling window uses nearest-rank.)*
  - **RPS:** `sample_count / window_seconds`.
  - **Error rate:** `errors / sample_count`.

### 5.3 Validator (`validator.py`)
- Constants: `STALE_AFTER_SECONDS = 3.0`, `FUTURE_OBSERVED_TOLERANCE_SECONDS = 1.0`.
- **`validate_service_metrics(payload, *, service_id, experiment_id, collected_at) -> ValidationResult`:**
  - Enforces mapping type, `source == "service"` (if present), valid `UUID`s, timezone-aware ISO-8601/datetime timestamps, numeric bounds, `windowStart <= windowEnd`, and `queue_depth=None` on output.
  - **Stale/future logic:** `age_seconds = (collected_utc - observed_at).total_seconds()`. Rejects if `age_seconds < -1.0`; sets `is_stale = age_seconds > 3.0`.
  - **Null preservation:** `None` in `latencyMs`/`errorRate`/`cpu`/`rps` stays `None` (never zero-filled).
- **`build_gateway_record(snapshot, *, service_id, experiment_id, observed_at, queue_depth) -> ValidationResult`:**
  - Builds `source="gateway"` `MetricSampleRecord` with `cpu=None`, `is_stale=False`, `queue_depth=validated_queue_depth`, and snapshot `latency_ms`/`rps`/`error_rate`/`sample_count`.

### 5.4 Sources (`sources.py`)
- **`ServiceMetricsSource`:** Uses a caller-owned `httpx.AsyncClient` (`timeout_seconds=1.0`, `max_response_bytes=65_536`, `follow_redirects=False`). `fetch_all(targets)` filters `enabled is True`, gathers concurrently without raising, and returns `ServiceFetchResult(service_key, ok, payload, reason, duration_ms)` with failure reasons (`timeout`, `connect_error`, `http_error`, `invalid_json`, `payload_too_large`, `not_an_object`, `unexpected_error`).
- **`GatewayMetricsSource`:** Sync `read(service_key, now)` querying `rolling_window.snapshot(service_key, now=now)` and `queue_depth_provider(service_key)`. Validates non-negative `int` (non-bool) queue depth; sets `queue_depth=None` on error without raising.
- **`build_unavailable_service_record(...)`:** Produces `source="service"`, `is_stale=True`, all metric fields `None`, `metadata={"unavailable_reason": reason}`.

### 5.5 Collector (`collector.py`)
- **`MonitoringCollector`:**
  - Default `interval_seconds = 1.0` (deadline-driven loop preventing overlap via `next_deadline` catch-up).
  - `start(experiment_id: UUID)`: **requires a `UUID` instance** (raises `ValueError` otherwise; `RuntimeError` if already running).
  - `stop()`: sets `_stopping`, cancels/awaits background task, clears `_experiment_id = None`, **does not touch `sink`**.
  - `run_cycle(experiment_id=None)`:
    1. Captures `now_utc = _ensure_utc(self._clock(), "clock")` and `cycle_at_iso = now_utc.isoformat()`.
    2. Filters `targets_provider()` to `enabled is True`.
    3. Fetches all enabled service `/metrics` via `service_source.fetch_all()`.
    4. For each enabled service, resolves `service_id = service_id_resolver(key)` and produces:
       - **Row 1 (`source="service"`):** validated payload (`validate_service_metrics`) or unavailable stale all-null row (`build_unavailable_service_record`).
       - **Row 2 (`source="gateway"`):** built from `GatewayMetricsSource.read(key, now_utc)` via `build_gateway_record`.
       - Both rows have `metadata["cycle_at"] = cycle_at_iso` attached via `_with_cycle_at()`.
    5. Calls `self._sink.submit(rows)` synchronously; catches exceptions into sanitized `last_error` (`submit_errors += 1`).

### 5.6 Verification of Two-Row Strategy & Contract Discrepancies

| Item | Contract (`MONITORING_INTERFACE_CONTRACT.md`) | Actual Implementation | Match? |
|---|---|---|---|
| Row 1 (`source="service"`) | `cpu` + service metrics, `queue_depth=NULL` | `cpu`, `latency_ms`, `rps`, `error_rate`, `sample_count`, `queue_depth=None` (`validator.py`) | **Yes** |
| Row 2 (`source="gateway"`) | `service_id` set, gateway `latency_ms`/`rps`/`error_rate`/`queue_depth`, `cpu=NULL` | `service_id` set, `cpu=None`, `latency_ms`, `rps`, `error_rate`, `queue_depth`, `sample_count` (`validator.py`) | **Yes** |
| **Shared `observed_at` for join** | **D1 (Option A approved):** both rows share cycle `now_utc` as `observed_at`; service's original `observedAt` preserved in `metadata["service_observed_at"]` | `MonitoringCollector._collect_service_row()` stamps `observed_at = now_utc`, stores `metadata["service_observed_at"]`, and attaches `metadata["cycle_at"]` on both rows | **Yes (Resolved)** |
| `collector.start()` signature | **D2:** `collector.start(experiment_id: UUID \| None)` | `collector.start(experiment_id: UUID)` rejects `None` (`ValueError`) | **Stricter** |
| Collector unit tests | Mocked HTTP/sink tests | `124 passed` in `1.16s` (`test_models`, `test_rolling_window`, `test_validator`, `test_sources`, `test_collector`) | **Verified** |

---

## 6. Persistence and Supabase (`backend/app/common/db.py`, `repositories.py`, `persistence.py`, `supabase/`)

### 6.1 Database Driver, Pool & Schema
- **Driver & Config (`backend/app/common/db.py`):** Uses `asyncpg>=0.29,<1.0` with raw SQL (`MONITORING_INTERFACE_CONTRACT.md` D4).
  - `DatabaseConfig`: loaded from `DATABASE_URL` (`postgresql://` or `postgres://`), `repr=False` on `database_url`, defaults: `min_size=1`, `max_size=5`, `command_timeout=10.0`, `statement_cache_size=0` (compatible with Supabase transaction pooler), `ssl="require"`.
  - `sanitize_db_error(exc)`: redacts `postgresql://...` DSNs and `password=...` strings.
  - `DatabasePool`: `create()`, `close()` (idempotent), `ping()` (`SELECT 1` catching connection/DB errors).
- **Schema (`supabase/migrations/0001_monitoring_core_tables.sql`):**
  - `public.services` (`id uuid PK`, `key text UNIQUE`, `name`, `base_url`, `health_endpoint`, `metrics_endpoint`, `priority` CHECK `critical|normal|background`, `configured_rps_limit > 0`, `enabled`, `profile_description`, `created_at`, `updated_at`).
  - `public.experiments` (`id uuid PK`, `name`, `scenario_key` CHECK 6 keys, `policy_mode` CHECK `fixed|adaptive`, `status` CHECK 8 states, `configuration jsonb`, `traffic_config jsonb`, `runner_id`, `started_at`, `ended_at`, `created_at`, `summary jsonb`, `failure_reason`).
  - `public.metric_samples` (`id bigint GENERATED ALWAYS AS IDENTITY PK`, `experiment_id uuid FK -> experiments(id) ON DELETE RESTRICT`, `service_id uuid FK -> services(id) ON DELETE RESTRICT`, `source CHECK ('gateway','service')`, `observed_at timestamptz`, `window_start/end timestamptz` with `window_start <= window_end`, `cpu` 0–100, `latency_ms >= 0`, `rps >= 0`, `error_rate` 0–1, `queue_depth >= 0`, `sample_count >= 0`, `is_stale`, `metadata jsonb`, `CHECK (service_id IS NOT NULL OR source = 'gateway')`).
  - **Indexes:** `idx_metric_samples_experiment_observed_at`, `idx_metric_samples_service_observed_at`.
  - **RLS:** Enabled (`ALTER TABLE ... ENABLE ROW LEVEL SECURITY`) on all three tables with no `anon`/`authenticated` policies; `postgres` bypasses RLS.
  - **Seeded services & UUID parity:** All 5 rows match `service_id_for_key(key)`:
    - `identity`: `dcdfae02-af1e-5d75-ae61-2f00d6f07096`
    - `core_api`: `e71dc018-0592-50ab-bfe6-3ef74b771f21`
    - `query`: `a91fbc44-0ddb-5c7f-b98e-c1958a286bac`
    - `worker`: `6e43d4f8-3aad-5b94-b8f6-449688e2f751`
    - `heavy_compute`: `0f60def1-d699-5aa8-a208-e6304c0848e3`
  - **Verification script:** `supabase/verify_0001.sql` provides 7 read-only queries for Supabase SQL Editor.

### 6.2 Repository Layer (`backend/app/monitoring/repositories.py`)

| Repository | Status | Methods & Exact Signatures |
|---|---|---|
| `ServiceRepository` | **NOT IMPLEMENTED** | Missing from `repositories.py` |
| `ExperimentRepository` | **NOT IMPLEMENTED** | Missing from `repositories.py` |
| `MetricSampleRepository` | **Implemented** | `__init__(self, pool: Any)`<br>`async def insert_batch(self, records: Sequence[MetricSampleRecord]) -> int`<br>`async def list_by_experiment(self, experiment_id: UUID, from_: Optional[datetime] = None, to: Optional[datetime] = None, limit: int = 500) -> List[MetricSampleRecord]`<br>`async def list_by_service(self, service_id: UUID, from_: Optional[datetime] = None, to: Optional[datetime] = None, limit: int = 500) -> List[MetricSampleRecord]` |

- `MetricSampleRepository` validates `1 <= limit <= 5000`, timezone-aware UTC `from_`/`to` with `from_ <= to`, converts `Decimal` to `float`, decodes `jsonb` `metadata`, preserves `None` as SQL `NULL`, and orders by `observed_at ASC, id ASC`.

### 6.3 Buffered Persistence Sink (`BufferedMetricPersistenceSink` in `persistence.py`)

| Requirement | Agreed Default | Verified in Code (`persistence.py`) |
|---|---|---|
| Batch size | `50` | `DEFAULT_BATCH_SIZE = 50` (L19) |
| Flush interval | `1.0s` | `DEFAULT_FLUSH_INTERVAL_SECONDS = 1.0` (L20) |
| Buffer capacity | `2,000` | `DEFAULT_BUFFER_CAPACITY = 2000` (L21) |
| Overflow policy | Drop newest | Checks `len(self._buffer) >= self._buffer_capacity` and skips append (L178–181) |
| Retry backoff | `0.5s` up to `30s` | `DEFAULT_INITIAL_BACKOFF_SECONDS = 0.5`, `DEFAULT_MAX_BACKOFF_SECONDS = 30.0`, doubles per transient error (L22–23, L206–213) |
| Shutdown flush timeout | Max `5.0s` | `DEFAULT_STOP_TIMEOUT_SECONDS = 5.0`, `asyncio.wait_for(task, timeout=...)` (L24, L133) |
| `submit()` non-blocking & never raises | Required | Sync deque append; catches validation/iteration errors; never awaits DB (L150–188) |
| `experiment_id=None` skipped | Silent skip | Skipped without incrementing `dropped_count`/`rejected_count` or `evidence_incomplete` (L174–176) |
| Invalid records | Increment `rejected_count` | Increments `_rejected_count`, sets `_evidence_incomplete = True`; also poison-row isolation on non-transient DB batch errors (L167–172, L228–259) |
| Buffer overflow | Increment `dropped_count` | Increments `_dropped_count`, sets `_evidence_incomplete = True` (L178–181) |
| `status()` & `last_error` | All fields + sanitized | Returns `PersistenceStatus`; uses `sanitize_db_error()` (L190–201) |
| No DB writes on gateway request path | Required | Gateway `recorder` and `pipeline` have zero DB imports |

### 6.4 Verification Status Matrix

| Check | Status | Notes |
|---|---|---|
| Offline `test_persistence_buffer.py` & `test_repositories.py` execution | **BLOCKED / NOT RUN** | Collection failed in `.venv` (`ModuleNotFoundError: No module named 'asyncpg'`). Code & test files inspected statically only. |
| Migration `0001` run on live Supabase | **UNVERIFIED** | No live DB connection executed per task restrictions. |
| Live DB round-trip (`test_live_supabase_insert_and_query_round_trip`) | **UNVERIFIED** | Requires `DATABASE_URL`, `asyncpg` in `.venv`, and live Supabase. |
| End-to-end `MonitoringCollector` -> `BufferedMetricPersistenceSink` -> Supabase | **UNVERIFIED** | Collector & sink are not yet wired in `main.py` or tested end-to-end. |

---

## 7. Experiment ID and Application Lifecycle

### Current State
- `backend/app/main.py` does **not** instantiate `DatabasePool`, `MetricSampleRepository`, `BufferedMetricPersistenceSink`, `GatewayRollingWindow`, `ServiceMetricsSource`, `GatewayMetricsSource`, or `MonitoringCollector`.
- `BufferedMetricPersistenceSink.submit()` silently drops records with `experiment_id=None`.
- `MonitoringCollector.start(experiment_id: UUID)` **requires** a valid `UUID` object; it raises `ValueError` for `None` or string UUIDs.
- Manual smoke-test experiment UUID referenced in `tests/monitoring/test_repositories.py` (`SMOKE_TEST_EXPERIMENT_ID`): `11111111-1111-4111-8111-111111111111` (live existence in Supabase is external to this repo and unverified here).

### Verified Startup & Shutdown Integration Sequence (Exact Existing Signatures)

1. **Startup (in `main.py` `lifespan`):**
   ```python
   # 1. Database pool (optional/degraded-safe if DATABASE_URL unset)
   db = DatabasePool(DatabaseConfig.from_env())
   await db.create()

   # 2. Repository & Persistence Sink
   repo = MetricSampleRepository(db.pool)
   sink = BufferedMetricPersistenceSink(repo)
   await sink.start()

   # 3. Gateway rolling window & Recorder hook
   rolling_window = GatewayRollingWindow()
   rec.add_consumer(rolling_window.on_record)

   # 4. Metric sources & Collector (reuse dedicated or shared AsyncClient)
   service_source = ServiceMetricsSource(metrics_client)
   gateway_source = GatewayMetricsSource(
       rolling_window,
       queue_depth_provider=manager.queue_depth,
   )
   collector = MonitoringCollector(
       service_source=service_source,
       gateway_source=gateway_source,
       sink=sink,
       targets_provider=reg.list,
   )
   ```
   *(Note: `reg.list()` returns `List[ServiceRecord]`, which satisfies `ServiceTarget` protocol `key`, `base_url`, `metrics_endpoint`, `enabled`.)*

2. **Experiment Activation (Only with a valid `UUID`):**
   ```python
   await collector.start(UUID("11111111-1111-4111-8111-111111111111"))
   ```

3. **Shutdown (Strict order so collector stops before flush, and DB closes last):**
   ```python
   await collector.stop()   # stops 1s loop cleanly; does NOT touch sink
   await sink.stop()        # drains remaining buffer within 5.0s timeout
   await db.close()         # closes asyncpg pool last
   ```

### Missing Lifecycle & Experiment-Management Mechanisms
1. **No `main.py` lifespan wiring** for DB/Monitoring, nor a graceful fallback when `DATABASE_URL` is absent (tests calling `create_app()` expect startup to work without `DATABASE_URL`!).
2. **No `ExperimentRepository` or experiment control API (`/api/v1/experiments/*`)** to create/validate/transition experiment rows in `public.experiments` (`queued -> starting -> running -> stopping -> completed|failed|cancelled|incomplete`) before `collector.start(experiment_id)`.
3. **No `ServiceRepository` or startup reconciliation** between in-memory `ServiceRegistry` and `public.services`.
4. **No `metrics_client` lifecycle management** separate from or shared with Gateway `http_client` (remember `ServiceMetricsSource` takes an `httpx.AsyncClient` and does not own/close it).
5. **No `experiment_id` propagation into `LifecycleRecord`** (`main.py` calls `execute_gateway_request` without `experiment_id`, though `GatewayRollingWindow` does not currently filter by `experiment_id`).

---

## 8. Configuration and Environment Variables

All defaults below were verified in `.env.example`, `backend/app/gateway/config.py`, `backend/app/services/profiles.py`, and `backend/app/common/db.py`. No real secrets or `.env` values are shown.

| Variable | Default in Code | `.env.example` | Consumer | Required? |
|---|---|---|---|---|
| `SENTINELFLOW_HOST` | `127.0.0.1` | `127.0.0.1` | `GatewayConfig` | Optional |
| `SENTINELFLOW_PORT` | `8000` | `8000` | `GatewayConfig` | Optional |
| `SENTINELFLOW_<KEY>_URL` | `http://127.0.0.1:8001`–`8005` | Matches | `GatewayConfig`, `profiles.py` | Optional |
| `SENTINELFLOW_<KEY>_PORT` / `_HOST` | `8001`–`8005` / `127.0.0.1` | Not listed | `profiles.py` (`URL` vs `PORT` mismatch raises) | Optional |
| `SENTINELFLOW_<KEY>_NAME` / `_PRIORITY` | Canonical profile values | Not listed | `profiles.py` | Optional |
| `SENTINELFLOW_<KEY>_RPS_LIMIT` | `80`, `60`, `100`, `30`, `20` | Matches | `GatewayConfig`, `profiles.py` | Optional |
| `SENTINELFLOW_<KEY>_ENABLED` / `_READY` | `true` / `true` | Not listed | `profiles.py` | Optional |
| `SENTINELFLOW_<KEY>_BASE_LATENCY_MS`, `_LATENCY_JITTER_MS`, `_BASE_ERROR_RATE`, `_IDLE_CPU_PERCENT`, `_CPU_PER_INFLIGHT`, `_SATURATION_*`, `_DEGRADED*`, `_DEGRADE_*`, `_SEED` | Profile-specific defaults (`profiles.py`) | Not listed | `profiles.py` | Optional |
| `SENTINELFLOW_SEED` | `None` | Not listed | `profiles.py` (global RNG seed) | Optional |
| `SENTINELFLOW_QUEUE_GLOBAL_CAPACITY` | `200` | `200` | `GatewayConfig` | Optional |
| `SENTINELFLOW_QUEUE_PER_SERVICE_CAP` | `50` | `50` | `GatewayConfig` | Optional |
| `SENTINELFLOW_QUEUE_MAX_WAIT_SECONDS` | `2.0` | `2.0` | `GatewayConfig` | Optional |
| `SENTINELFLOW_DOWNSTREAM_TIMEOUT_SECONDS` | `3.0` | `3.0` | `GatewayConfig` | Optional |
| `SENTINELFLOW_DATA_PLANE_ENABLED` | `True` | `true` | `GatewayConfig` | Optional |
| v1 Gateway data-plane prefix | `/gateway/` (fixed) | `/gateway/` (fixed) | `GatewayConfig` | Not configurable |
| `SENTINELFLOW_REQUEST_ID_HEADER_ENABLED` | `True` | `true` | `GatewayConfig` | Optional |
| `SENTINELFLOW_REQUEST_ID_HEADER` | `X-Request-ID` | `X-Request-ID` | `GatewayConfig` | Optional |
| `SENTINELFLOW_MAX_PATH_LENGTH` | `2048` | `2048` | `GatewayConfig` | Optional |
| `DATABASE_URL` | None (raises if unset) | Placeholder URI | `DatabaseConfig.from_env()` | Required for DB |
| `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY` | Unused in code | Placeholders | None yet | Unused |

### Duplication & Conflicts Observed
- `DEFAULT_SERVICE_PROFILES` is defined separately in `backend/app/gateway/config.py` (tuples) and `backend/app/services/profiles.py` (rich `ServiceProfile` dataclasses), though defaults currently match.
- `CANONICAL_SERVICE_KEYS` is defined separately in `backend/app/services/profiles.py` and `backend/app/monitoring/models.py`.
- `backend/load_testing/locustfile.py` hard-codes endpoints; host (`http://127.0.0.1:8000`) is passed via CLI `--host`.
- No value conflicts exist between `.env.example` and code defaults.

---

## 9. Locust and Experiment Readiness

### 9.1 Canonical Scenarios vs. Actual Implementation

Only one generic user class (`SentinelFlowSmokeUser` in `backend/load_testing/locustfile.py`, 6 equally weighted `@task(1)` tasks, `wait_time = between(1, 2)`) exists today. None of the six named scenarios have dedicated Locust classes or Experiment Runner orchestration yet.

| Scenario | Intended Purpose | Target Services, Endpoints & Methods | Documented / Typical Load Profile | Expected Behavior, Metrics & Outcomes |
|---|---|---|---|---|
| `normal` | Steady baseline within limits | All 5 via Gateway: `POST /gateway/identity/verify`, `POST /gateway/core_api/process`, `GET /gateway/core_api/items`, `GET /gateway/query/search`, `POST /gateway/worker/jobs`, `POST /gateway/heavy_compute/compute` | Low steady load (e.g., Baseline `5` users, `1/s`, `60s`) | Tokens available; nearly all `forwarded` (`200`, rare simulated `503`); low `queueDepth`, low `latencyMs` & `errorRate`. |
| `ramp_up` | Gradual load increase (`LoadTestShape` planned) | Same 6 Gateway endpoints | Increasing users over time *(not implemented in `locustfile.py`)* | `rps` and `cpu` climb smoothly; lower-limit services (`heavy_compute` 20, `worker` 30) queue first. |
| `burst` | Short traffic spike testing bucket & priority queue | Same 6 Gateway endpoints (or skewed) | Burst spike (e.g., `15` users, `3/s`, `60s` or higher) | Bucket drains; queue fills (`critical` ahead of `normal`/`background`); possible `429 RATE_LIMITED` (`throttled`) and `503 QUEUE_FULL` (`rejected`). |
| `sustained_load` | Extended pressure near/above baseline | Same 6 Gateway endpoints | Multi-minute sustained users *(not implemented)* | Elevated `queueDepth`, concurrency saturation on `heavy_compute` (`>8`) and `worker` (`>12`), rising `latencyMs`. |
| `degraded_service` | Controlled degradation during load | Target degraded service(s) + healthy peers | Env `SENTINELFLOW_<KEY>_DEGRADED=true` or `DEGRADE_AFTER_SECONDS`/`DEGRADE_DURATION_SECONDS` + steady load | Target service `cpu >= degraded_cpu_floor`, elevated `latencyMs`, elevated `errorRate` (`0.10–0.28`), forwarded `503`s (`error` payload). |
| `recovery` | Recovery after scheduled degradation clears | Same 6 Gateway endpoints | `DEGRADE_AFTER_SECONDS` + `DEGRADE_DURATION_SECONDS` (`DEGRADE_REPEAT=false`) | Latency and `errorRate` drop back to baseline after `N + M` seconds; adaptive recovery requires 10 consecutive samples `< 0.30` risk. |

### 9.2 Nine Readiness Checks

1. **All traffic through Gateway?** **Yes** — all 6 tasks in `locustfile.py` hit `/gateway/{serviceKey}/...`.
2. **Monitoring probes excluded from workload traffic?** **Yes** — `locustfile.py` never calls `/health`, `/metrics`, or `/status`; `ServiceSimulator` excludes diagnostic probes from `totalRequests` and 10s observations.
3. **Experiment ID propagated/associated correctly?** **Partially** — Gateway `LifecycleRecord` has `experiment_id=None`, and Locust sends no experiment ID; `MonitoringCollector.start(experiment_id)` is the sole association mechanism in M4.
4. **Locust response-validation bug fixed?** **NO (CHANGED BUG):** Commit `7a34e31` removed the earlier nested `with response:` bug, **but** left lines 21–60 of `validate_response()` indented inside `if response.status_code != 200:` after `return`. Every HTTP `200` response skips all JSON, `serviceKey`, `route`, `status`, and `X-Request-ID` validation.
5. **Expected downstream `503` misclassified as Locust failures?** **Yes** — `validate_response()` calls `response.failure(...)` on any `status_code != 200`, failing simulated `503` workload responses (`status="error"`).
6. **Failure injection & recovery deterministic?** **Partially** — `ServiceSimulator` supports `SENTINELFLOW_SEED` / `SENTINELFLOW_<KEY>_SEED` and scheduled `DEGRADE_AFTER_SECONDS`/`DEGRADE_DURATION_SECONDS`, but no Experiment Runner orchestrates env/process setup per scenario yet.
7. **Scenario configurations reproducible?** **Not yet** — `locustfile.py` has only `SentinelFlowSmokeUser`; no scenario classes, `LoadTestShape`, seed recording, or runner automation exist.
8. **Sampling/experiment duration sufficient?** **Insufficient as-is for ML** — 60s at 1Hz yields only 60 samples per service per run (`~55` usable after 5s horizon trimming), requiring multiple repeated runs across scenarios for ML training.
9. **Fixed vs. adaptive runs comparable fairly?** **Not yet** — requires identical scenario/user/spawn/duration/seed settings, Experiment Runner lifecycle (`M5`), and Adaptive Controller (`M7`).

### 9.3 Locust Discrepancy Investigation (`1,112` vs `556` & `2` 503s)

Static inspection of the current `develop` codebase confirms:
- Gateway `forward_request()` makes exactly **one** HTTP attempt (`0` retries).
- Service workload handlers invoke `sim.execute_workload()` **once** and `/status` returns `self._total_requests` directly.
- In the **current committed** `backend/load_testing/locustfile.py` (`7a34e31`), there is **no** nested `with response:` inside `validate_response()` and no retry loop.
- **Conclusion:** If the `1,112` vs `556` (`2:1`) count occurred on the pre-commit draft that had `with response:` inside `validate_response()`, `locust.clients.ResponseContextManager.__exit__` firing `_request_event` twice per request explains it; **on the current committed `locustfile.py`, no code-level 2x multiplier exists**, so if the discrepancy recurs on `develop`, it is **unresolved** by static inspection and requires a controlled instrumentation check:
  1. Restart `app.services.runner` (or snapshot `/status` `totalRequests` on all 5 ports `8001–8005` before and after).
  2. Click **Reset Stats** in Locust, run 5 users / 60s, and log Locust `request` event hook counts alongside Gateway `InMemoryLifecycleRecorder` record counts and per-service `(after - before)` `/status` deltas.

### 9.4 Required Locust Fixes Before Serious Dataset Collection
1. Fix unreachable lines 21–60 in `backend/load_testing/locustfile.py` (`validate_response()`), and update stale nested-`with` note in `backend/load_testing/README.md` line 138.
2. Distinguish expected simulated downstream `503` JSON (`status == "error"`) vs unexpected HTTP errors vs Gateway `429`/`503` envelopes in Locust validation/reporting.
3. Add explicit scenario user classes / `LoadTestShape` for `normal`, `ramp_up`, `burst`, `sustained_load`, `degraded_service`, and `recovery`.
4. Add `locust` to `backend/pyproject.toml` (optional or dev dependency) so fresh environments install cleanly.

---

## 10. ML Teammate Technical Handoff

### A. System Architecture (Implemented vs. Planned)
- **Implemented now:** Clients/Locust -> FastAPI Gateway (`:8000`, Token Bucket + priority queue + forwarding) -> 5 simulated services (`:8001–8005`). Separately, `MonitoringCollector` polls `/metrics` (`source="service"`) and reads `GatewayRollingWindow` + `TrafficManager.queue_depth` (`source="gateway"`), passing rows to `BufferedMetricPersistenceSink` -> `MetricSampleRepository` -> PostgreSQL `metric_samples`.
- **Planned (not yet implemented):**
  1. `app/main.py` wiring to run Collector + Sink during experiments and persist to Supabase.
  2. `ml/` offline dataset builder, feature joiner, labeler, and 5-candidate training/evaluation pipeline -> versioned artifact.
  3. **ML Predictor (`backend/app/predictor/`):** loads the selected artifact, reads live valid 5-feature windows, and returns `status` (`available|unavailable|failed`), calibrated `riskScore` (`0–1`), `modelVersion`, and window metadata. **Never modifies gateway policy.**
  4. **Adaptive Controller (`backend/app/controller/`):** consumes valid metrics + predictions (`<= 1 Hz` per service), applies risk bands (`>=0.70` -> `-20%`, `0.45–<0.70` -> `-10%`, `0.30–<0.45` -> hold, `<0.30` for 10 valid samples -> `+10%` of baseline every 10s; clamped `25%–100%`; `5s` cooldown), and submits `PolicyProposal` to Gateway `apply_policy_proposal()`.

### B. Data and Feature Contract

Exact canonical feature order (`AGENTS.md` §7, `PRD.md` §4.3):

| Order | API / Feature Name | DB Column | Source Row | Unit / Valid Range | Window / Semantics |
|---:|---|---|---|---|---|
| 1 | `cpu` | `cpu` | `source="service"` | Percent `0–100` | Instantaneous simulated CPU at sample time |
| 2 | `latencyMs` | `latency_ms` | `source="gateway"` | ms, `>= 0` | Trailing `10s` p95 of `forwarded`+`failed` requests (`null` if `sample_count==0`) |
| 3 | `rps` | `rps` | `source="gateway"` | req/s, `>= 0` | Trailing `10s` completed requests / `10.0` (`0.0` when empty) |
| 4 | `errorRate` | `error_rate` | `source="gateway"` | Ratio `0–1` | Trailing `10s` `(failed + forwarded>=500) / sample_count` (`null` if `sample_count==0`; 4xx excluded) |
| 5 | `queueDepth` | `queue_depth` | `source="gateway"` | Integer `>= 0` | Instantaneous waiting count in Gateway queue for that service |

- **Sampling frequency & staleness:** 1 sample/sec per active service during experiments. Observations `> 3.0s` old are `is_stale = True`. Missing/unavailable values remain `NULL`/`None`—**never zero-fill** unavailable live inputs.
- **Two-row join rule (D1 Option A — Canonical Contract):**
  - Join `source="service"` and `source="gateway"` rows using the canonical pair key **`(experiment_id, service_id, observed_at)`** (both rows share the collector cycle's UTC `now_utc` timestamp as `observed_at`, and both carry `metadata["cycle_at"]`; healthy `source="service"` rows also preserve the downstream service's original `observedAt` in `metadata["service_observed_at"]`).
  - Keep `is_stale` flags from both rows so stale/unavailable rows (`is_stale=True`) are flagged and never silently treated as healthy.

### C. Label Generation (5-Second Horizon)
At sample time $t$ for a given `(experiment_id, service_id)`:
- Positive label (`y = 1`) iff within the future 5-second horizon $(t, t + 5\text{s}]$:
  - `errorRate >= 0.05` for **3 consecutive samples**, **OR**
  - `latencyMs >= 1000` for **3 consecutive samples**.
- **Leakage prevention & tail exclusion:**
  - Group strictly by `(experiment_id, service_id)` ordered by timestamp before computing forward windows.
  - Exclude trailing samples at the end of each run that lack 5 full seconds of future observations (`t + 5s > run_end`).
  - Handle gaps/missing samples (`null` `errorRate`/`latencyMs` or `is_stale=True`) explicitly—never bridge missing seconds as consecutive valid observations or zero-fill them.
  - Store `label_version` (e.g., `"degradation-5s-v1"`), `horizon_seconds=5`, `error_rate_threshold=0.05`, `latency_ms_threshold=1000.0`, and `consecutive_samples=3` with the dataset metadata.

### D. Approved Model Candidates & Preprocessing
Exactly **five** scikit-learn candidates are approved (`PRD.md` §6.2, `TRD.md` §8.2):
1. `LogisticRegression` (mandatory baseline) — **requires feature scaling** (`StandardScaler`) fitted inside training folds via `Pipeline`.
2. `DecisionTreeClassifier` — scaling not required.
3. `RandomForestClassifier` — scaling not required.
4. `SVC` (SVM) — **requires feature scaling** inside `Pipeline` + **group-aware probability calibration** (fit calibration strictly within training/validation folds, never on held-out runs).
5. `GradientBoostingClassifier` — scaling not required.

Do **not** introduce other model families (XGBoost, LightGBM, neural nets, etc.) without team approval.

### E. Training, Splitting, Evaluation & Threshold Rules
- **Run-aware splitting:** Group strictly by `experiment_id`. Keep all services/timestamps of one experiment run in the same fold. Use `StratifiedGroupKFold` when run count and positive-class distribution allow; otherwise document a group-only fallback (`GroupKFold`). **Never split adjacent time rows randomly.**
- **Training-fold-only transformations:** Fit imputation/dropping, scalers, class weighting/resampling (if tested), hyperparameter search, and SVM calibration **inside** each training fold.
- **Held-out set:** Hold out complete experiment runs untouched until candidate, hyperparameters, preprocessing, calibration, and validation classification threshold are locked. Evaluate once; do not tune against held-out scores.
- **Required metrics (degradation = positive class):** Accuracy, Precision, Recall, F1, Confusion Matrix (`TP`, `FP`, `TN`, `FN`), False Negatives, Class Distribution (overall and per run), Brier Score / calibration quality, Inference Latency, plus fold mean/std and pooled out-of-fold results. Prioritize **Recall** and **FN review** alongside precision/F1/calibration.
- **Threshold separation:** Tune the binary classification threshold on validation folds only. Keep it **separate** from the Adaptive Controller's risk bands (`0.30`, `0.45`, `0.70`), which consume calibrated probabilities.
- **Reproducibility:** Record random seeds, `scikit-learn`/`pandas`/`numpy` versions, feature order, dataset/label versions, and hyperparameters.

### F. What the ML Teammate Can Implement Immediately (Offline)
While live Supabase experiment data is still blocked on backend wiring + M5 collection, she can build and unit-test everything offline against synthetic/fixture DataFrames/records in `ml/` and `backend/app/predictor/`:

```text
ml/
  data/                 # Schema/version manifests (no large raw secrets)
  training/
    __init__.py
    features.py         # Ordered 5-feature contract, two-row joiner (cycle_at / observed_at), null/stale guards
    labels.py           # 5s horizon, 3-consecutive rule, tail exclusion, label-version metadata
    dataset.py          # Group-preserving run dataset builder & data-quality checks
    splits.py           # StratifiedGroupKFold + documented GroupKFold fallback, held-out run partitioner
    models.py           # Pipeline factory for exact 5 sklearn candidates + calibration wrapper
    train.py            # Run-aware CV tuning, validation threshold selection, reproducible artifact bundle
  evaluation/
    __init__.py
    metrics.py          # Accuracy, precision, recall, F1, TP/FP/TN/FN, Brier score, latency, fold summary
    report.py           # Candidate comparison & held-out evaluation report writer
  experiments/          # Saved offline test fixtures / run manifests
backend/app/predictor/
  __init__.py
  contracts.py          # InferenceResult (status: available|unavailable|failed, riskScore, modelVersion, window, reason)
  service.py            # Loads versioned artifact, validates non-stale/non-null 5-feature input, returns calibrated risk
backend/tests/predictor/
  test_features_and_join.py
  test_labels.py
  test_splits_and_pipelines.py
  test_evaluation_metrics.py
  test_predictor_service.py
```

**Do not fabricate training results or claim a winning model until real experiment runs are collected.**

---

## 11. Integration Gaps and Risks

### CRITICAL
1. **Two-row `observed_at` timestamp mismatch breaks D1 join**
   - **File & Function:** `backend/app/monitoring/validator.py` (`validate_service_metrics`, L211) & `backend/app/monitoring/collector.py` (`run_cycle`, L258–274).
   - **Current Behavior:** `service_row.observed_at` takes `payload["observedAt"]` (service clock), while `gateway_row.observed_at` takes `collector._clock()` (`now_utc`). Only `metadata["cycle_at"]` matches across both rows.
   - **Expected Behavior:** Both rows per service per cycle share the exact cycle `observed_at` (or ML joins explicitly on `metadata["cycle_at"]`) per `MONITORING_INTERFACE_CONTRACT.md` D1.
   - **Why It Matters:** Strict SQL/pandas joins on `(experiment_id, service_id, observed_at)` return **zero matched feature vectors** from live runs.
   - **Recommended Correction:** Either stamp `observed_at=now_utc` on both rows in `collector.py` (storing service-reported `observedAt` in `metadata["service_observed_at"]`) or formally document joining on `(experiment_id, service_id, metadata->>'cycle_at')` across contract, collector, and ML loader.
   - **Responsible:** Member 1 + Integration Lead (with ML teammate alignment).

2. **Monitoring & Persistence not wired into `app/main.py`**
   - **File & Function:** `backend/app/main.py` (`create_app`, `lifespan`).
   - **Current Behavior:** `DatabasePool`, `MetricSampleRepository`, `BufferedMetricPersistenceSink`, `GatewayRollingWindow`, `ServiceMetricsSource`, `GatewayMetricsSource`, and `MonitoringCollector` are never instantiated or connected.
   - **Expected Behavior:** Lifespan initializes DB pool, repository, sink, rolling window, `recorder.add_consumer`, and collector, with strict stop order (`collector.stop()` -> `sink.stop()` -> `db.close()`).
   - **Why It Matters:** No metrics are collected or persisted when running the Gateway today.
   - **Recommended Correction:** Wire components in `main.py` `lifespan` with safe degraded startup when `DATABASE_URL` is unset (so offline tests remain green).
   - **Responsible:** Integration Lead.

3. **Missing `ServiceRepository` and `ExperimentRepository`**
   - **File & Function:** `backend/app/monitoring/repositories.py`.
   - **Current Behavior:** Only `MetricSampleRepository` exists.
   - **Expected Behavior:** Repositories for `public.services` and `public.experiments` (creating/updating experiments, enforcing single active experiment, legal state transitions) are needed for M4/M5.
   - **Why It Matters:** Currently only manual SQL-seeded experiment UUIDs (like `11111111-...`) can be used.
   - **Recommended Correction:** Implement `ServiceRepository` and `ExperimentRepository` in `repositories.py` (or `app/common/`) aligned with `BACKEND_SCHEMA.md` §3.1–3.2.
   - **Responsible:** Member 2 / Integration Lead.

4. **`asyncpg` missing from active `.venv` (persistence tests fail collection)**
   - **File & Function:** `backend/pyproject.toml` (L15) vs `D:\Aun\SentinelFlow\.venv`.
   - **Current Behavior:** `pytest` fails collecting `test_persistence_buffer.py` and `test_repositories.py` (`ModuleNotFoundError: No module named 'asyncpg'`).
   - **Expected Behavior:** All 7 monitoring test modules collect and run offline.
   - **Why It Matters:** DB and persistence buffer tests are unexecuted in the local environment.
   - **Recommended Correction:** Run `.\.venv\Scripts\python.exe -m pip install -e ".\backend[dev]"` before integration work.
   - **Responsible:** Integration Lead / local environment owner.

### HIGH
5. **`locustfile.py` unreachable response validation & `503` failure classification**
   - **File & Function:** `backend/load_testing/locustfile.py` (`SentinelFlowSmokeUser.validate_response`, L13–60).
   - **Current Behavior:** Lines 21–60 are indented inside `if response.status_code != 200:` after `return`, making all HTTP `200` checks dead code; simulated `503`s trigger `response.failure(...)`; only one smoke user exists.
   - **Expected Behavior:** Validate every HTTP `200` JSON/ID; distinguish expected simulated `503`s (`status == "error"`) from Gateway/unexpected failures; support all 6 canonical scenarios.
   - **Why It Matters:** Corrupts load-test pass/fail signals and blocks reproducible scenario dataset collection.
   - **Recommended Correction:** Unindent L21–60, handle simulated `503`s properly, update `backend/load_testing/README.md` L138, and build scenario profiles.
   - **Responsible:** Integration Lead.

6. **Live Supabase migration & round-trip unverified**
   - **File & Function:** `supabase/migrations/0001_monitoring_core_tables.sql`, `tests/monitoring/test_repositories.py` (`test_live_supabase_insert_and_query_round_trip`).
   - **Current Behavior:** Live test skips when `DATABASE_URL` is unset; not yet verified post-merge in this environment.
   - **Expected Behavior:** Migration `0001`, `verify_0001.sql`, and live insert/query/cleanup round-trip pass against the shared Supabase project.
   - **Why It Matters:** Transaction pooler (`statement_cache_size=0`), TLS (`ssl="require"`), and `timestamptz`/`jsonb` encoding must be proven against real Supabase before data collection.
   - **Recommended Correction:** Install `asyncpg`, verify `0001` in Supabase SQL Editor, and run the live pytest with `DATABASE_URL` set.
   - **Responsible:** Integration Lead + Member 2.

7. **Missing `experiment_id` propagation & disabled-service metric omission**
   - **File & Function:** `backend/app/main.py` (`_handle_data_plane`), `backend/app/monitoring/collector.py` (`run_cycle`, L220–274).
   - **Current Behavior:** `main.py` passes `experiment_id=None` to `execute_gateway_request`; `collector.run_cycle` skips `enabled=False` services for both service and gateway rows.
   - **Expected Behavior:** Decide whether disabled services should still emit gateway rows or remain omitted; wire active `experiment_id` lifecycle cleanly.
   - **Why It Matters:** Affects dataset completeness if a service is disabled mid-run and prevents linking individual `LifecycleRecord`s to experiments.
   - **Recommended Correction:** Confirm policy in `MONITORING_INTERFACE_CONTRACT.md` and pass active `experiment_id` once Experiment Runner (M5) manages experiment state.
   - **Responsible:** Integration Lead + Member 1.

### MEDIUM
8. **p95 algorithm divergence between Service `/metrics` and Gateway `GatewayRollingWindow`**
   - **File & Function:** `backend/app/services/simulation.py` (`_percentile`, L38–49) vs `backend/app/monitoring/rolling_window.py` (`_nearest_rank_p95`, L47–53).
   - **Current Behavior:** Service `/metrics` uses linear interpolation; Gateway rolling window uses nearest-rank (`ceil(0.95 * n) - 1`).
   - **Why It Matters:** Minor numeric difference if someone compares service `latencyMs` to gateway `latencyMs` on small sample counts (`n < 20`), though ML uses Gateway `latencyMs` per D1.
   - **Recommended Correction:** Document clearly for ML/evaluation (no code change required unless unified).
   - **Responsible:** Member 1 + ML teammate.

9. **Unimplemented Monitoring REST endpoints & ML dependency packaging**
   - **File & Function:** `backend/app/monitoring/router.py` (missing), `backend/pyproject.toml`.
   - **Current Behavior:** No `/api/v1/metrics/latest`, `/services/{id}/metrics`, `/experiments/{id}/metrics`, or `/api/v1/experiments` routes exist yet; `scikit-learn`, `pandas`, `numpy`, and `locust` are not in `pyproject.toml`.
   - **Why It Matters:** Needed for M4/M5/M6/M8 integration.
   - **Recommended Correction:** Add `monitoring/router.py` and extra dependency groups (`[ml]`, `[load]`) in `pyproject.toml` at the appropriate milestones.
   - **Responsible:** Integration Lead / ML teammate.

### LOW
10. **Service profile / key constant duplication & unused `SUPABASE_*` env placeholders**
    - **File & Function:** `backend/app/gateway/config.py` vs `backend/app/services/profiles.py` vs `backend/app/monitoring/models.py`; `.env.example` L37–39.
    - **Current Behavior:** Duplicated constants (currently matching) and unused REST keys in `.env.example`.
    - **Recommended Correction:** Keep synchronized by tests or consolidate shared constants in `app/common/` later.
    - **Responsible:** Integration Lead.

---

## 12. Recommended Implementation Sequence

```text
[1. Install asyncpg in .venv & run offline DB tests]
         │
         ▼
[2. Resolve observed_at / cycle_at join rule] ──────► [Parallel: ML teammate builds ml/ & predictor/ offline]
         │
         ▼
[3. Wire main.py lifespan (DB -> Sink -> RollingWindow -> Collector)]
         │
         ▼
[4. Verify Supabase 0001 migration + live DB round-trip]
         │
         ▼
[5. Fix locustfile.py & run manual smoke test (UUID 11111111-...)]
         │
         ▼
[6. Implement ExperimentRepository + M4/M5 REST endpoints & Locust scenarios]
         │
         ▼
[7. Controlled data collection (6 scenarios, repeated fixed runs)]
         │
         ▼
[8. Data quality validation (missingness, staleness, class balance)]
         │
         ▼
[9. ML dataset generation (5s horizon labels) & 5-candidate CV + held-out eval (M6)]
```

1. **Integration preparation:** Run `.\.venv\Scripts\python.exe -m pip install -e ".\backend[dev]"` and verify `test_persistence_buffer.py` + `test_repositories.py` pass offline; align `observed_at` vs `metadata['cycle_at']` in `collector.py` / D1. *(In parallel: ML teammate starts `ml/` and `backend/app/predictor/` scaffolding offline.)*
2. **Application lifespan wiring (`app/main.py`):** Initialize `DatabasePool` (gracefully degraded if `DATABASE_URL` unset), `MetricSampleRepository`, `BufferedMetricPersistenceSink`, `GatewayRollingWindow`, `recorder.add_consumer`, `ServiceMetricsSource`, `GatewayMetricsSource`, and `MonitoringCollector` with strict shutdown ordering (`collector.stop()` -> `sink.stop()` -> `db.close()`).
3. **Collector + Persistence integration test:** Add an automated integration test wiring real `Gateway` + `Service` + `MonitoringCollector` + `BufferedMetricPersistenceSink` (with a fake writer or gated DB) verifying 2-row emission and clean flush on shutdown.
4. **Manual smoke test with Supabase:** Verify `0001_monitoring_core_tables.sql` + `verify_0001.sql`, run `test_live_supabase_insert_and_query_round_trip`, start services + Gateway with `11111111-1111-4111-8111-111111111111`, send traffic, and verify rows in `metric_samples`.
5. **Locust fixes:** Repair unreachable lines 21–60 in `locustfile.py`, fix simulated `503` handling, update `backend/load_testing/README.md`, and add scenario configs.
6. **Experiment configuration & M4/M5 APIs:** Implement `ServiceRepository`, `ExperimentRepository`, and `/api/v1/experiments` + `/api/v1/metrics` routes (`BACKEND_SCHEMA.md`).
7. **Controlled data collection:** Execute reproducible runs across `normal`, `ramp_up`, `burst`, `sustained_load`, `degraded_service`, and `recovery` (multiple runs/seeds).
8. **Data quality validation:** Audit row pairing, `is_stale` rates, `NULL` rates, timestamp monotonicity, and positive degradation class balance per run.
9. **ML dataset engineering (M6):** Join `service` + `gateway` rows, apply 5s-horizon 3-consecutive-sample labeling without leakage, exclude trailing 5s rows.
10. **Model training & evaluation (M6):** Run group-aware CV (`StratifiedGroupKFold`) across the 5 candidates, tune validation threshold, evaluate once on untouched held-out runs.

---

## 13. Acceptance Checklist

### Already Satisfied (Verified)
- [x] Gateway `/gateway/{serviceKey}/{downstreamPath}`, Token Bucket, bounded priority queue, `X-Request-ID`, raw-path preservation, and error mappings verified (`209` tests).
- [x] Five simulated microservices `/health`, `/metrics`, `/status`, 6 workload routes, CPU/degradation/saturation verified (`90` tests).
- [x] `MetricSampleRecord`, `PersistenceStatus`, `MetricPersistenceSink`, `service_id_for_key`, `GatewayRollingWindow`, `validator`, `ServiceMetricsSource`, `GatewayMetricsSource`, and `MonitoringCollector` verified offline (`124` tests).
- [x] `0001_monitoring_core_tables.sql` defines `services`, `experiments`, `metric_samples` with `ON DELETE RESTRICT` FKs, indexes, RLS, and matching UUID v5 seeds.

### Remaining Before M4 Completion & ML Training
- [ ] `asyncpg` installed in `.venv` and `test_persistence_buffer.py` + `test_repositories.py` passing.
- [ ] `observed_at` vs `metadata['cycle_at']` two-row join contract aligned and tested.
- [ ] `app/main.py` lifespan wiring (`db -> repo -> sink -> collector` and reverse shutdown) + graceful no-DB handling.
- [ ] Live Supabase migration (`0001`), `verify_0001.sql`, and live DB round-trip test verified.
- [ ] `ServiceRepository`, `ExperimentRepository`, and M4 `/api/v1/metrics` & `/api/v1/experiments` routes implemented.
- [ ] `backend/load_testing/locustfile.py` dead-code validation and `503` handling fixed; scenario configs implemented.
- [ ] End-to-end smoke test (`11111111-1111-4111-8111-111111111111`) verified in Supabase.
- [ ] Sufficient multi-run labeled dataset collected before ML model training begins.

---

## 14. Unverified Items

1. **`tests/monitoring/test_persistence_buffer.py` and `tests/monitoring/test_repositories.py` runtime pass:** Blocked in `.venv` by missing `asyncpg`.
2. **Supabase migration `0001_monitoring_core_tables.sql` execution & `verify_0001.sql` output on live Supabase:** Not executed (no DB access permitted).
3. **Live `DatabasePool` + `MetricSampleRepository` round-trip over Supabase pooler (`statement_cache_size=0`, SSL):** `test_live_supabase_insert_and_query_round_trip` not executed.
4. **Existence of manual smoke-test experiment `11111111-1111-4111-8111-111111111111` in live Supabase:** Not queried.
5. **End-to-end live `MonitoringCollector` -> `BufferedMetricPersistenceSink` -> Supabase pipeline:** Not yet wired in `main.py` or executed.
6. **Live Locust traffic runs after `7a34e31`:** Not executed per audit restrictions.

---

## Appendix: Audit Evidence

### Files Inspected
- **Docs & Config:** `AGENTS.md`, `PRD.md`, `TRD.md`, `APP_FLOW.md`, `BACKEND_SCHEMA.md`, `IMPLEMENTATION_PLAN.md`, `GATEWAY_ROUTE_CONTRACT.md`, `docs/SERVICES_WORKLOAD_CONTRACT.md`, `docs/MONITORING_INTERFACE_CONTRACT.md`, `README.md`, `backend/pyproject.toml`, `.env.example`, `.gitignore`.
- **Gateway & Services:** `backend/app/main.py`, `backend/app/gateway/{config,errors,forwarding,pipeline,policy,recorder,registry,request_id,routing,traffic_port}.py`, `backend/app/gateway/traffic/{manager,rate_limiter,priority_queue}.py`, `backend/app/services/{factory,instances,profiles,runner,simulation}.py`.
- **Monitoring, Persistence & Supabase:** `backend/app/common/db.py`, `backend/app/monitoring/{models,rolling_window,validator,sources,collector,repositories,persistence}.py`, `backend/tests/monitoring/{test_repositories,test_persistence_buffer}.py`, `supabase/migrations/0001_monitoring_core_tables.sql`, `supabase/verify_0001.sql`.
- **Load Testing:** `backend/load_testing/locustfile.py`, `backend/load_testing/README.md`.

### Tests Actually Executed and Results

Executed from `D:\Aun\SentinelFlow\SentinelFlow\backend` using `D:\Aun\SentinelFlow\.venv\Scripts\python.exe` (`Python 3.12.4`, `pytest 9.2.0`):

1. `..\.venv\Scripts\python.exe -m pytest tests/monitoring -v`
   - **Result:** **2 collection errors** (`test_persistence_buffer.py` and `test_repositories.py` failed with `ModuleNotFoundError: No module named 'asyncpg'`).
2. `..\.venv\Scripts\python.exe -m pytest -v`
   - **Result:** **2 collection errors, 2 warnings** (interrupted by the same missing `asyncpg` import in those 2 files).
3. `..\.venv\Scripts\python.exe -m pytest tests/monitoring/test_models.py tests/monitoring/test_rolling_window.py tests/monitoring/test_validator.py tests/monitoring/test_sources.py tests/monitoring/test_collector.py -v`
   - **Result:** **124 passed, 0 failed, 0 skipped, 0 warnings** in `1.16s`.
4. `..\.venv\Scripts\python.exe -m pytest tests/gateway tests/services -q`
   - **Result:** **299 passed, 0 failed, 0 skipped, 2 warnings** (`opentelemetry._logs` and `anyio.abc.BlockingPortal` third-party deprecation warnings) in `22.24s`.

### Files Created
- `docs/POST_MERGE_INTEGRATION_AND_ML_HANDOFF.md` (this report). No existing files were modified.

### Remaining Blockers
- Install `asyncpg` in `.venv` (`.\.venv\Scripts\python.exe -m pip install -e ".\backend[dev]"`), resolve the two-row `observed_at` vs `metadata['cycle_at']` alignment, wire `main.py` lifespan, repair `locustfile.py`, and verify against live Supabase before collecting ML training datasets.
