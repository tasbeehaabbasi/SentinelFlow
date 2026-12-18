# SentinelFlow Simulated Microservices: Workload Contract

**Version:** 1.0
**Status:** Canonical five-service workload, diagnostic, response, degradation, and saturation contract. The five service-specific workload paths are approved by `docs/decisions/2026-12-17-gateway-workload-contract.md`. Gateway use of `X-Request-ID` for correlation and downstream propagation is separately approved in that record; this does not approve every other service behavior or downstream echo detail described here.
**Related contracts:** `GATEWAY_ROUTE_CONTRACT.md` (Gateway data-plane routing and error envelope), `BACKEND_SCHEMA.md` (control-plane API, database schema, and error envelope).

Generic academic simulation. There is no real authentication, billing, payments, or other business domain. Operation and route names are simulated workload labels only, not real business APIs.

---

## 1. Service Profiles (Prototype Simulation Defaults)

All five profiles are configurable (`SENTINELFLOW_<KEY>_*`). The baseline RPS values below are configurable prototype simulation defaults, **not** measured capacity, guaranteed throughput, or real-world performance benchmarks.

| Service key | Display name | Internal URL | Priority | Baseline RPS |
|---|---|---|---|---:|
| `identity` | Identity Service | `http://127.0.0.1:8001` | `critical` | 80 |
| `core_api` | Core API Service | `http://127.0.0.1:8002` | `critical` | 60 |
| `query` | Query Service | `http://127.0.0.1:8003` | `normal` | 100 |
| `worker` | Worker Service | `http://127.0.0.1:8004` | `background` | 30 |
| `heavy_compute` | Heavy Compute Service | `http://127.0.0.1:8005` | `background` | 20 |

Priorities, limits, ports, latency, error rates, and degradation settings come from validated configuration (`SENTINELFLOW_<KEY>_*`), never from service names. All five internal service destinations use `127.0.0.1` (`http://127.0.0.1:8001` through `http://127.0.0.1:8005`), matching their bind addresses.

---

## 2. Diagnostic Endpoints and Workload Operations

### 2.1 Diagnostic endpoints (all five services)

All five services expose:

- `GET /health`: health and readiness (`healthy` or `unavailable`).
- `GET /metrics`: trailing 10-second service-level performance metrics.
- `GET /status`: operational diagnostics.

These endpoints are **diagnostic**, not workload operations. Monitoring probes may call them directly through registered service addresses (`baseUrl`). They must **not** be counted as experiment workload traffic, and calls to them do not start the degradation schedule or record workload samples.

### 2.2 Approved workload operations

Service-specific simulated workload operations (mounted only on their own service; requests to another service's route return `404`):

| Service | Service key | Method | Path | Gateway URL (`http://127.0.0.1:8000`) |
|---|---|---|---|---|
| Identity | `identity` | `POST` | `/verify` | `/gateway/identity/verify` |
| Core API | `core_api` | `POST` | `/process` | `/gateway/core_api/process` |
| Core API | `core_api` | `GET` | `/items` | `/gateway/core_api/items` |
| Query | `query` | `GET` | `/search` | `/gateway/query/search` |
| Worker | `worker` | `POST` | `/jobs` | `/gateway/worker/jobs` |
| Heavy Compute | `heavy_compute` | `POST` | `/compute` | `/gateway/heavy_compute/compute` |

- These are simulated workload operations, not real business APIs.
- `GET` workload operations require no request body.
- `POST` workload operations accept an optional JSON body (read and ignored by the simulation).
- **Do not use generic `/work` routes for v1 Locust workload scenarios.** *(Note: `GET /work` and `POST /work` remain mounted in `backend/app/services/factory.py` for generic/unit checks, but v1 Locust scenarios must target the six approved service-specific operations above through the Gateway.)*

---

## 3. Workload Request and Response Contract

### 3.1 Request and correlation handling
- `GET` requests require no body; `POST` requests accept an optional JSON body.
- When `X-Request-ID` is supplied (as forwarded by the Gateway), the service echoes the same ID in the `X-Request-ID` response header and includes `requestId` in the JSON response body.
- The service sleeps for the simulated latency, then returns the response.
- Service not ready (`READY=false`): returns HTTP `503` immediately with `status: "error"` and records nothing in `/metrics`.
- Cancelled or disconnected requests release their in-flight slot without being counted as errors.

### 3.2 Workload response payload

Successful workload response (HTTP `200`):

```json
{
  "serviceKey": "identity",
  "route": "/verify",
  "status": "ok",
  "durationMs": 120,
  "degraded": false,
  "saturated": false,
  "requestId": "uuid"
}
```

- Common response fields (`serviceKey`, `route`, `status`, `durationMs`, `degraded`, `saturated`, plus `requestId` when supplied by the Gateway) are preserved across all five services.
- The `route` field is **path-only** (e.g., `"/verify"`, not `"POST /verify"`).
- Simulated workload failures return HTTP `503` with `"status": "error"` and the same response-field structure.
- **Separate contracts:** The simulated service response and the Gateway-generated error envelope (`BACKEND_SCHEMA.md` §5.5, `GATEWAY_ROUTE_CONTRACT.md` §8) are separate contracts. When the Gateway forwards a request to a service, the Gateway returns the downstream HTTP status (`200` or `503`) and workload JSON body unchanged rather than wrapping it in the Gateway error envelope.
- Do not invent additional fields or business-specific response behavior.

> **Implementation alignment verified:** `backend/app/services/factory.py` emits path-only `route` values (e.g., `"/verify"`) and `backend/tests/services/test_endpoints.py` verifies all six approved workload operations against this contract.

---

## 4. `/health` (Reachability / Readiness Only)

```json
{
  "status": "healthy|unavailable",
  "serviceKey": "...",
  "name": "...",
  "priority": "...",
  "timestamp": "<utc-iso8601>"
}
```

- `healthy` → HTTP `200`. `unavailable` → HTTP `503` with the same JSON body (only when `READY=false`).
- `/health` **never** reports `degraded` or `unknown`. It does not reflect performance, so simulated degradation or saturation does not change `/health`. Degradation is visible in `/status` and `/metrics`.

---

## 5. `/status` (Operational Diagnostics, Distinct from `/health`)

Returns: `serviceKey`, `name`, `priority`, `configuredRpsLimit`, `enabled`, `ready`, `operationalStatus` (`normal|degraded|unavailable`), `degradationActive`, `configuredDegraded`, `scheduleState` (`disabled|armed|waiting|degraded|recovered`), `saturated`, `inFlight`, `totalRequests`, `totalErrors`, `uptimeSeconds`, `workloadRoutes`, and `timestamp`.

---

## 6. `/metrics` (Simulated Service-Level Observations)

```json
{
  "serviceKey": "...",
  "source": "service",
  "observedAt": "<utc>",
  "windowStart": "<utc>",
  "windowEnd": "<utc>",
  "cpu": 0-100,
  "latencyMs": "p95 or null",
  "rps": "float",
  "errorRate": "0-1 or null",
  "queueDepth": null,
  "sampleCount": "int",
  "isStale": false
}
```

- Trailing 10-second window (`WINDOW_SECONDS = 10.0`) of completed workload requests. `/health`, `/metrics`, and `/status` are not sampled.
- `latencyMs` (p95) and `errorRate` are `null` when `sampleCount` is `0`. They are never zero-filled.
- `rps` = completed requests in the 10-second window / `10.0`. With `sampleCount` `0`, `rps` is `0.0` (a real observation of zero completions).
- `queueDepth` is always `null` at the service level (the Gateway owns the priority queue).
- `isStale` is always `false` at the service endpoint; staleness (`> 3` seconds) is determined by the Monitoring collector.
- Timestamps are UTC ISO-8601 with a `Z` suffix.
- **p95 calculation note (`M0-DEC-02`):** Service `/metrics` computes `latencyMs` using linear interpolation (`backend/app/services/simulation.py::_percentile`), whereas Gateway monitoring (`backend/app/monitoring/rolling_window.py::_nearest_rank_p95`) uses nearest-rank (`ceil(0.95 * n) - 1`). At small 10-second sample counts (`n < 20`), service and gateway `latencyMs` values differ due to both formula and proxy/queue overhead; per `MONITORING_INTERFACE_CONTRACT.md` D1, ML feature vectors consume the Gateway `latencyMs` series.

### Simulated CPU model (not hardware measurement)

```text
cpu = idle_cpu_percent + in_flight * cpu_per_inflight + max(0, in_flight - saturation_concurrency) * cpu_per_inflight * 0.5
```

When degradation is active, `cpu` is raised to at least `degraded_cpu_floor`, then clamped to `[0.0, 100.0]` and rounded to 2 decimal places. These values—together with simulated latency, error probability, and saturation—are **simulated indicators**, not actual OS/hardware measurements.

---

## 7. Degradation and Saturation Model

### 7.1 Activation mechanisms
There is **no public HTTP degradation-control endpoint**. Degradation and saturation come only from:

1. **Environment-driven static degradation:** `SENTINELFLOW_<KEY>_DEGRADED=true` keeps degradation active continuously.
2. **Optional scheduled degradation and automatic recovery:** configured via `DEGRADE_AFTER_SECONDS` (`N`) and `DEGRADE_DURATION_SECONDS` (`M`).
   - Timer starts when the first workload request arrives (`/health`, `/metrics`, and `/status` do not arm/start the timer; a warm-up workload request starts it).
   - Degradation activates at `N` seconds, lasts `M` seconds, and automatically recovers afterward without restarting the service.
   - **One-shot (default, `DEGRADE_REPEAT=false`):** runs once per process, then stays `recovered`.
   - **Repeat (`DEGRADE_REPEAT=true`):** repeats with cycle period `N + M`.
3. **Test-only runtime degradation hook:** `ServiceSimulator.set_runtime_degraded()` in `backend/app/services/simulation.py`. It is not exposed over HTTP.
4. **Experiment-scoped internal loopback control channel (`M5.1`):**
   - Each simulated service process starts an authenticated `InternalControlServer` (`backend/app/services/control.py`) bound exclusively to `127.0.0.1` inside its FastAPI lifespan (`18001`–`18005` by default, `service_port + 10000`, overrideable via `SENTINELFLOW_<KEY>_CONTROL_PORT`).
   - Uses a versioned (`version: 1`) newline-delimited JSON protocol over loopback TCP with only three typed commands: `get_state`, `activate`, `restore`, authenticated via HMAC-SHA256 using the shared environment secret `SENTINELFLOW_INTERNAL_CONTROL_SECRET` (minimum 16 characters, non-placeholder, fail-closed when missing or invalid).
   - `InternalControlServer` enforces bounded monotonic nonce replay protection (`REPLAY_DETECTED`, 300s default TTL, 4096-entry cap) and strict integer/boolean/schema validation; `LoopbackServiceControlClient` validates response schema, protocol version, `ok` boolean, and `action`/`serviceKey`/`experimentId` correlation.
   - `ServiceSimulator` enforces single-holder experiment degradation leases (`activate_experiment_degradation`, `restore_experiment_degradation`, `get_degradation_lease_state`), preserving the exact pre-experiment runtime override and static/scheduled state (underlying scheduled degradation continues advancing in real time), rejecting conflicting experiment IDs (`LEASE_CONFLICT`), preventing wrong-experiment restoration, and making repeated activation/restoration idempotent.
   - `DegradationOrchestrator` (`backend/app/monitoring/degradation.py`) and `ExperimentLifecycle` track `restorationStatus` (`not_required`, `pending`, `restored`, `failed`) independently from experiment outcome, retain unresolved leases for safe `retry_restoration()`, and run conservative Gateway startup orphan-lease reconciliation (`reconcile_orphaned_leases()`) across all five services without restarting service processes or exposing public HTTP degradation routes.
5. **Concurrency-based saturation:** triggered automatically when `in_flight > saturation_concurrency`.

### 7.2 Behavior while degraded or saturated
- **Degraded behavior:** adds `+degraded_extra_latency_ms` to request latency; effective base error probability becomes `max(base_error_rate, degraded_error_rate)`; simulated CPU floor becomes `degraded_cpu_floor`.
- **Saturation behavior:** each excess in-flight request (`excess = max(0, in_flight - saturation_concurrency)`) adds `excess * saturation_latency_ms_per_req` latency and `excess * saturation_error_rate_step` error probability (clamped to `[0.0, 1.0]`), plus the extra CPU contribution above.
- **Reproducibility:** `SENTINELFLOW_SEED` (global) or `SENTINELFLOW_<KEY>_SEED` seeds jitter and error draws.

### 7.3 Implementation numerical defaults (verified from `backend/app/services/profiles.py`)

All numerical defaults below match `DEFAULT_SERVICE_PROFILES` in `backend/app/services/profiles.py` (do not invent or alter defaults in documentation without updating code and tests together):

| Parameter (`SENTINELFLOW_<KEY>_*`) | `identity` | `core_api` | `query` | `worker` | `heavy_compute` | `ServiceProfile` fallback |
|---|---:|---:|---:|---:|---:|---:|
| `PORT` | 8001 | 8002 | 8003 | 8004 | 8005 | — |
| `CONTROL_PORT` | 18001 | 18002 | 18003 | 18004 | 18005 | `port + 10000` |
| `RPS_LIMIT` | 80.0 | 60.0 | 100.0 | 30.0 | 20.0 | — |
| `BASE_LATENCY_MS` | 12.0 | 25.0 | 18.0 | 65.0 | 110.0 | 20.0 |
| `LATENCY_JITTER_MS` | 4.0 | 12.0 | 6.0 | 20.0 | 35.0 | 5.0 |
| `BASE_ERROR_RATE` | 0.001 | 0.005 | 0.001 | 0.005 | 0.008 | 0.001 |
| `IDLE_CPU_PERCENT` | 8.0 | 12.0 | 10.0 | 15.0 | 22.0 | 10.0 |
| `CPU_PER_INFLIGHT` | 1.8 | 2.5 | 1.5 | 4.5 | 7.0 | 2.0 |
| `SATURATION_CONCURRENCY` | 40 | 30 | 50 | 12 | 8 | 25 |
| `SATURATION_LATENCY_MS_PER_REQ` | 15.0 | 25.0 | 12.0 | 60.0 | 120.0 | 20.0 |
| `SATURATION_ERROR_RATE_STEP` | 0.005 | 0.01 | 0.005 | 0.015 | 0.025 | 0.01 |
| `DEGRADED_EXTRA_LATENCY_MS` | 250.0 | 400.0 | 300.0 | 650.0 | 900.0 | 350.0 |
| `DEGRADED_ERROR_RATE` | 0.12 | 0.18 | 0.10 | 0.22 | 0.28 | 0.20 |
| `DEGRADED_CPU_FLOOR` | 70.0 | 75.0 | 72.0 | 82.0 | 90.0 | 75.0 |

Common boolean/schedule defaults across all profiles: `HOST = "127.0.0.1"`, `ENABLED = true`, `READY = true`, `DEGRADED = false`, `DEGRADE_AFTER_SECONDS = null`, `DEGRADE_DURATION_SECONDS = null`, `DEGRADE_REPEAT = false`, `SEED = null`.

---

## 8. Configuration Variables (`SENTINELFLOW_<KEY>_*`, `KEY` Uppercase)

`URL`, `PORT`, `CONTROL_PORT`, `HOST`, `NAME`, `PRIORITY`, `RPS_LIMIT`, `ENABLED`, `READY`, `BASE_LATENCY_MS`, `LATENCY_JITTER_MS`, `BASE_ERROR_RATE`, `IDLE_CPU_PERCENT`, `CPU_PER_INFLIGHT`, `SATURATION_CONCURRENCY`, `SATURATION_LATENCY_MS_PER_REQ`, `SATURATION_ERROR_RATE_STEP`, `DEGRADED`, `DEGRADED_EXTRA_LATENCY_MS`, `DEGRADED_ERROR_RATE`, `DEGRADED_CPU_FLOOR`, `DEGRADE_AFTER_SECONDS`, `DEGRADE_DURATION_SECONDS`, `DEGRADE_REPEAT`, `SEED`. Global: `SENTINELFLOW_SEED`, `SENTINELFLOW_INTERNAL_CONTROL_SECRET`.

- If both `URL` and `PORT` are set and their ports differ, startup fails with `"Conflicting configuration"`.
- `URL` is the address the Gateway calls (`base_url`). `PORT` and `HOST` are where the service binds.
- `ENABLED` only affects the exported registry record; the service process still runs.

---

## 9. Gateway Compatibility

`profiles.export_registry_records()` returns records matching the Gateway `ServiceRecord` fields (`key`, `name`, `base_url`, `priority`, `configured_rps_limit`, `enabled`, `health_endpoint`, `metrics_endpoint`) without importing `app.gateway`. The Gateway's default downstream timeout is `3.0` s (`GATEWAY_ROUTE_CONTRACT.md` §9.3). Normal latencies are well below `3.0` s, while degraded or saturated services can exceed it so Gateway `504 UPSTREAM_TIMEOUT` handling can be tested.

---

## 10. Startup (from `backend/`, Windows PowerShell)

```powershell
$env:SENTINELFLOW_INTERNAL_CONTROL_SECRET = (..\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))")
..\.venv\Scripts\python.exe -m app.services.runner                    # all five on 8001-8005 (control 18001-18005)
..\.venv\Scripts\python.exe -m app.services.runner --service query    # one service
```

If a port is already in use, the runner reports it and exits without killing other processes. Press `Ctrl+C` to stop the started child processes.
