# SentinelFlow Simulated Microservices: Workload Contract

Generic academic simulation. No real authentication, billing, payments or other
business domain. Route names are generic simulation labels only.

## 1. Service profiles (defaults, all overridable by configuration)

| key | name | priority | baseline RPS | port |
|---|---|---|---:|---:|
| identity | Identity Service | critical | 80 | 8001 |
| core_api | Core API Service | critical | 60 | 8002 |
| query | Query Service | normal | 100 | 8003 |
| worker | Worker Service | background | 30 | 8004 |
| heavy_compute | Heavy Compute Service | background | 20 | 8005 |

Priorities, limits, ports, latency, error rates and degradation settings come from
configuration (`SENTINELFLOW_<KEY>_*`), never from service names.

## 2. Routes

On every service: `GET /health`, `GET /metrics`, `GET /status`, `GET /work`, `POST /work`.

Service-specific workload routes (mounted only on their own service; others return 404):

| service | routes |
|---|---|
| identity | `POST /verify` |
| core_api | `POST /process`, `GET /items` |
| query | `GET /search` |
| worker | `POST /jobs` |
| heavy_compute | `POST /compute` |

## 3. Workload behavior (`/work` and service routes)

- Request body is optional and ignored. If `X-Request-ID` is sent it is echoed in the
  response header and as `requestId` in the body.
- The service sleeps for the simulated latency, then answers.
- Success: HTTP 200, `{"serviceKey","route","status":"ok","durationMs","degraded","saturated"}`.
- Simulated error: HTTP 503 with `"status":"error"`.
- Service not ready (`READY=false`): HTTP 503 immediately, nothing is recorded in metrics.
- Cancelled or disconnected requests free their in-flight slot but are NOT counted as errors.

## 4. `/health` (reachability/readiness only)

```json
{"status": "healthy|unavailable", "serviceKey": "...", "name": "...", "priority": "...", "timestamp": "<utc-iso8601>"}
```

- `healthy` -> HTTP 200. `unavailable` -> HTTP 503 with the same JSON body (only when `READY=false`).
- `/health` NEVER reports `degraded` or `unknown`. It does not reflect performance, so simulated
  degradation or saturation does not change it. Degradation is visible in `/status` and `/metrics`.

## 5. `/status` (operational information, distinct from `/health`)

Returns identity, configured RPS limit, `ready`, `operationalStatus` (`normal|degraded|unavailable`),
`degradationActive`, `configuredDegraded`, `scheduleState` (`disabled|armed|waiting|degraded|recovered`),
`saturated`, `inFlight`, `totalRequests`, `totalErrors`, `uptimeSeconds`, `workloadRoutes`, `timestamp`.

## 6. `/metrics` (service-level observations)

```json
{"serviceKey": "...", "source": "service", "observedAt": "<utc>", "windowStart": "<utc>", "windowEnd": "<utc>",
 "cpu": 0-100, "latencyMs": p95 or null, "rps": float, "errorRate": 0-1 or null,
 "queueDepth": null, "sampleCount": int, "isStale": false}
```

- Trailing 10-second window of completed workload requests. `/health`, `/metrics`, `/status` are not sampled.
- `latencyMs` (p95) and `errorRate` are `null` when `sampleCount` is 0. They are never zero-filled.
- `rps` = completed requests in the window / 10. With `sampleCount` 0 it is `0.0`, a real observation of zero
  completions (`BACKEND_SCHEMA.md` allows `rps` to be numeric).
- `queueDepth` is always `null` (the Gateway owns the queue). `isStale` is always `false` here;
  staleness is decided by the Monitoring collector.
- Timestamps are UTC ISO-8601 with a `Z` suffix.

### CPU is simulated, not measured

`cpu = idle_cpu_percent + in_flight * cpu_per_inflight + max(0, in_flight - saturation_concurrency) * cpu_per_inflight * 0.5`,
raised to at least `degraded_cpu_floor` while degradation is active, then clamped to [0, 100] and rounded to 2 decimals.
These values are a documented model and are not operating-system measurements.

## 7. Degradation and recovery

No HTTP endpoint can change degradation. It comes only from configuration, the schedule below, and load.

- **Static:** `SENTINELFLOW_<KEY>_DEGRADED=true` keeps degradation always active.
- **Degraded behavior:** `+DEGRADED_EXTRA_LATENCY_MS` latency; error probability becomes
  `max(BASE_ERROR_RATE, DEGRADED_ERROR_RATE)`; CPU floor `DEGRADED_CPU_FLOOR`.
- **Load-induced saturation:** requests beyond `SATURATION_CONCURRENCY` in flight add
  `SATURATION_LATENCY_MS_PER_REQ` latency and `SATURATION_ERROR_RATE_STEP` error probability per excess request.
- **Scheduled degradation:** set both `DEGRADE_AFTER_SECONDS` (N) and `DEGRADE_DURATION_SECONDS` (M).
  - The timer starts when the first workload request arrives. `/health`, `/metrics` and `/status` do not start it.
    A warm-up request therefore starts the clock.
  - Degradation activates at N seconds, lasts M seconds, then normal behavior returns automatically, without a restart.
  - **One-shot (default):** runs once per process, then stays `recovered`.
  - **Repeat (`DEGRADE_REPEAT=true`):** degraded at N, recovered at N+M, degraded again at (N+M)+N, and so on,
    with a cycle period of N+M.
  - For a second experiment in one-shot mode, restart the service.
- `set_runtime_degraded()` in `simulation.py` is a test-only hook. It is not exposed over HTTP.
- Reproducibility: `SENTINELFLOW_SEED` (global) or `SENTINELFLOW_<KEY>_SEED` seeds jitter and error draws.

## 8. Configuration variables (`SENTINELFLOW_<KEY>_` prefix, KEY in upper case)

`URL`, `PORT`, `HOST`, `NAME`, `PRIORITY`, `RPS_LIMIT`, `ENABLED`, `READY`, `BASE_LATENCY_MS`, `LATENCY_JITTER_MS`,
`BASE_ERROR_RATE`, `IDLE_CPU_PERCENT`, `CPU_PER_INFLIGHT`, `SATURATION_CONCURRENCY`, `SATURATION_LATENCY_MS_PER_REQ`,
`SATURATION_ERROR_RATE_STEP`, `DEGRADED`, `DEGRADED_EXTRA_LATENCY_MS`, `DEGRADED_ERROR_RATE`, `DEGRADED_CPU_FLOOR`,
`DEGRADE_AFTER_SECONDS`, `DEGRADE_DURATION_SECONDS`, `DEGRADE_REPEAT`, `SEED`. Global: `SENTINELFLOW_SEED`.

- If both `URL` and `PORT` are set and their ports differ, startup fails with "Conflicting configuration".
- `URL` is the address the Gateway calls (`base_url`). `PORT` and `HOST` are where the service binds.
- `ENABLED` only affects the exported registry record. The process still runs.

## 9. Gateway compatibility

`profiles.export_registry_records()` returns records with the fields of the Gateway `ServiceRecord`
(`key, name, base_url, priority, configured_rps_limit, enabled, health_endpoint, metrics_endpoint`)
without importing the gateway package. The Gateway's default downstream timeout is 3.0 s, and normal latencies
are far below it. Degraded or saturated services can exceed it, so Gateway 504 handling can be tested.

## 10. Startup (from `backend/`, Windows PowerShell)

```
..\.venv\Scripts\python.exe -m app.services.runner                    # all five on 8001-8005
..\.venv\Scripts\python.exe -m app.services.runner --service query    # one service
```

If a port is already in use, the runner reports it and exits. It never kills other processes.
Press Ctrl+C to stop the services it started.
