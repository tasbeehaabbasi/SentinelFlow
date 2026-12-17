# SentinelFlow — Local Backend & Locust Load-Testing Guide

Windows PowerShell guide for starting the five simulated microservices, the FastAPI API Gateway, and Locust workload traffic (`backend/load_testing/locustfile.py`).

All Locust workload traffic **must** target the Gateway (`http://127.0.0.1:8000/gateway/{serviceKey}/{downstreamPath}`), never the internal service ports (`8001`–`8005`) directly.

---

## A. Prerequisites

### 1. Python version
- **Required:** `Python >= 3.10` (`backend/pyproject.toml`).
- **Recommended / verified target:** `Python 3.12` (verified on `Python 3.12.4`).

Verify your Python version in PowerShell:

```powershell
python --version
```

### 2. Virtual environment creation & activation

From the repository root (`SentinelFlow/`):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

*(Note: If you keep `.venv` one directory above the cloned repository root, replace `.\.venv` / `..\.venv` in the commands below with your actual `.venv` path.)*

### 3. Required packages & installation

From `backend/pyproject.toml`:

- **Core backend dependencies:** `fastapi>=0.115,<1.0`, `uvicorn>=0.30,<1.0`, `httpx>=0.27,<1.0`, `starlette>=0.37,<1.0`
- **Dev/test dependencies (`[dev]`):** `pytest>=8.0,<10.0`, `pytest-asyncio>=0.24,<2.0`
- **Load testing:** `locust` (verified on `locust 2.48.0`; not yet listed in `backend/pyproject.toml`)

Install the editable backend package and dev tools from the repository root (`SentinelFlow/`):

```powershell
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".\backend[dev]"
```

Verify Locust is installed (and install it into `.venv` if missing):

```powershell
.\.venv\Scripts\python.exe -m locust --version
```

If `No module named locust` is reported:

```powershell
.\.venv\Scripts\python.exe -m pip install locust
```

### 4. Environment variables

All Gateway and simulated-service defaults work out of the box on loopback (`127.0.0.1:8000`–`8005`) with no `.env` file required. Reference placeholders live in `.env.example`:

- Gateway bind address: `SENTINELFLOW_HOST=127.0.0.1`, `SENTINELFLOW_PORT=8000`
- Downstream service URLs: `SENTINELFLOW_IDENTITY_URL=http://127.0.0.1:8001`, `SENTINELFLOW_CORE_API_URL=http://127.0.0.1:8002`, `SENTINELFLOW_QUERY_URL=http://127.0.0.1:8003`, `SENTINELFLOW_WORKER_URL=http://127.0.0.1:8004`, `SENTINELFLOW_HEAVY_COMPUTE_URL=http://127.0.0.1:8005`
- Baseline limits (RPS): `80` (`identity`), `60` (`core_api`), `100` (`query`), `30` (`worker`), `20` (`heavy_compute`)
- Queue & forwarding bounds: `SENTINELFLOW_QUEUE_GLOBAL_CAPACITY=200`, `SENTINELFLOW_QUEUE_PER_SERVICE_CAP=50`, `SENTINELFLOW_QUEUE_MAX_WAIT_SECONDS=2.0`, `SENTINELFLOW_DOWNSTREAM_TIMEOUT_SECONDS=3.0`
- The v1 data-plane prefix is fixed at `/gateway/`. `X-Request-ID` is the required canonical correlation header and is not configurable. Related flags: `SENTINELFLOW_DATA_PLANE_ENABLED=true`, `SENTINELFLOW_MAX_PATH_LENGTH=2048`.

Never commit `.env` or real secrets (Supabase keys, tokens) to Git.

---

## B. Starting the Five Simulated Services

Working directory: `SentinelFlow\backend`

Start all five services (`identity` `8001`, `core_api` `8002`, `query` `8003`, `worker` `8004`, `heavy_compute` `8005`):

```powershell
..\.venv\Scripts\python.exe -m app.services.runner
```

*(Optional: start one service only with `..\.venv\Scripts\python.exe -m app.services.runner --service query`.)*

Verify all five services are listening and healthy:

```powershell
8001..8005 | ForEach-Object {
    Invoke-RestMethod -Uri "http://127.0.0.1:$_/health" | Select-Object serviceKey, status, priority
}
```

Each service should return `status: healthy`. You can also inspect cumulative operational counters with `/status` (`http://127.0.0.1:8001/status` through `8005/status`) or trailing 10-second observations with `/metrics`.

Press `Ctrl+C` in the runner terminal to stop all five child processes cleanly.

---

## C. Starting the Gateway

Working directory: `SentinelFlow\backend`

Start the FastAPI Gateway on `http://127.0.0.1:8000`:

```powershell
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Verify Gateway health:

```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/v1/health"
```

Expected response fields include:

- `"status": "healthy"`
- `"serviceCount": 5`
- `"dataPlaneRouteMounted": true`

---

## D. Starting Locust

Working directory: `SentinelFlow\backend`

Locust file: `backend/load_testing/locustfile.py` (`SentinelFlowSmokeUser`, 6 equally weighted `@task(1)` operations hitting `/gateway/{serviceKey}/...`).

Start Locust with the Web UI pointing at the Gateway (`http://127.0.0.1:8000`):

```powershell
..\.venv\Scripts\python.exe -m locust -f load_testing\locustfile.py --host http://127.0.0.1:8000
```

- **Target host:** `http://127.0.0.1:8000`
- **Locust Web UI:** `http://127.0.0.1:8089` (or `http://localhost:8089`)

*(Note on `locustfile.py` request counts: if you observe Locust displaying exactly 2x the sum of service `/status` `totalRequests`, check `validate_response()` in `backend/load_testing/locustfile.py` — calling `with response:` inside a task that already opened `with self.client.<method>(..., catch_response=True) as response:` causes Locust's `ResponseContextManager.__exit__` to fire the `request` event twice per HTTP request.)*

---

## E. Initial Experiments

### Recommended run configurations

1. **Baseline run:**
   - **Number of users:** `5`
   - **Spawn rate:** `1` user/second
   - **Run time / duration:** `60s`
   - **Host:** `http://127.0.0.1:8000`

2. **Burst run:**
   - **Number of users:** `15`
   - **Spawn rate:** `3` users/second
   - **Run time / duration:** `60s`
   - **Host:** `http://127.0.0.1:8000`

### Resetting statistics between runs

- **Locust:** Click **Reset Stats** in the Locust Web UI (`http://127.0.0.1:8089`) before starting a new run, or stop and restart Locust between independent runs.
- **Simulated services:** `/status` fields (`totalRequests`, `totalErrors`) are **cumulative** for the lifetime of the service process. Record baseline `/status` values before a run (or restart `app.services.runner` between runs) and compute `after - before` deltas for that run. `/metrics` reports only the trailing 10-second sliding window.

### Interpreting Locust metrics

- **Total requests:** Total HTTP requests recorded by Locust during the run.
- **Failures:** Requests marked failed by Locust (transport errors, non-200 responses, or failed `validate_response()` checks).
- **Median / P95 / P99 / Average latency (ms):** End-to-end client-observed round-trip latency through the Gateway (`127.0.0.1:8000`) to the downstream service and back.
- **Throughput (RPS):** Completed requests per second observed by Locust across all six tasks.
- **Per-endpoint statistics:** Breakdown grouped by `name`:
  - `POST identity/verify` (`/gateway/identity/verify`)
  - `POST core_api/process` (`/gateway/core_api/process`)
  - `GET core_api/items` (`/gateway/core_api/items`)
  - `GET query/search` (`/gateway/query/search?q=sentinel&limit=10`)
  - `POST worker/jobs` (`/gateway/worker/jobs`)
  - `POST heavy_compute/compute` (`/gateway/heavy_compute/compute`)
- **Downstream simulated HTTP 503 vs. Gateway admission/transport errors:**
  - **Downstream simulated `503`:** Returned when a simulated service draws a simulated error (`base_error_rate` > 0, `degraded=true`, or concurrency saturation) and the Gateway forwards that response unchanged. Its JSON body has `"serviceKey"`, `"route"`, `"status": "error"`, `"durationMs"`, `"degraded"`, `"saturated"`, `"requestId"` — it is **forwarded** by the Gateway, **not** evidence that the Gateway rejected the request.
  - **Gateway admission/transport errors:** Generated by the Gateway itself using the `BACKEND_SCHEMA.md` §5.5 envelope (`{"error": {"code": ..., "message": ..., "requestId": ..., "details": {}}}`):
    - `429 QUEUE_TIMEOUT` (`throttled` after 2s max queue wait; explicit rate-limit rejections use `RATE_LIMITED`)
    - `503 QUEUE_FULL` (`rejected` when global 200 or per-service 50 cap is full)
    - `503 SERVICE_UNAVAILABLE` (`rejected` when disabled in registry)
    - `502 UPSTREAM_CONNECTION_FAILED` (`failed` on connection error)
    - `504 UPSTREAM_TIMEOUT` (`failed` after 3s downstream timeout)

Do **not** modify service `base_error_rate` or queue limits just to eliminate expected simulated `503` or `429`/`503` overload responses.

---

## F. Troubleshooting

- **Port already in use (`8000`–`8005` or `8089`):**
  - `app.services.runner` exits without killing existing processes if any port `8001`–`8005` is busy.
  - Inspect listeners in PowerShell:
    ```powershell
    Get-NetTCPConnection -LocalPort 8000,8001,8002,8003,8004,8005,8089 -ErrorAction SilentlyContinue |
        Select-Object LocalAddress, LocalPort, State, OwningProcess
    ```
  - Stop only the stale SentinelFlow/Locust PID (`Stop-Process -Id <PID>`).
- **Service unavailable (`503 SERVICE_UNAVAILABLE`) vs. Gateway cannot reach service (`502 UPSTREAM_CONNECTION_FAILED`):**
  - `502 UPSTREAM_CONNECTION_FAILED` means the Gateway received a connection failure because one or more services on `8001`–`8005` are not running or `SENTINELFLOW_<KEY>_URL` points to the wrong port.
  - `503 SERVICE_UNAVAILABLE` means the service is marked `enabled=false` in the Gateway registry or the Gateway's `TrafficManager` is unavailable.
  - If a running service has `READY=false`, its `/health` and workload endpoints return `503` directly from the service.
- **Gateway unavailable:**
  - Verify Terminal 2 (`uvicorn app.main:app --host 127.0.0.1 --port 8000`) is running and `Invoke-RestMethod http://127.0.0.1:8000/api/v1/health` succeeds.
- **Missing Python package (`No module named locust`, `No module named app`, `No module named uvicorn`):**
  - Ensure you run `..\.venv\Scripts\python.exe` from `SentinelFlow\backend` (not the global system Python), and run `.\.venv\Scripts\python.exe -m pip install -e ".\backend[dev]"` + `pip install locust` if needed.
- **Locust cannot connect:**
  - Confirm `--host http://127.0.0.1:8000` is passed (or entered in the Locust Web UI `Host` field) and matches `SENTINELFLOW_HOST`/`SENTINELFLOW_PORT`.
- **Invalid environment configuration:**
  - Startup raises `ValueError` if `SENTINELFLOW_<KEY>_URL` and `SENTINELFLOW_<KEY>_PORT` disagree on port, if a numeric env var is non-finite/non-positive, or if `SENTINELFLOW_QUEUE_PER_SERVICE_CAP > SENTINELFLOW_QUEUE_GLOBAL_CAPACITY`. Check `$env:SENTINELFLOW_*` in PowerShell (`Get-ChildItem Env:SENTINELFLOW_*`).
- **HTTP `429`, `502`, `503`, and `504` summary:**
  - `429 QUEUE_TIMEOUT`: queue wait > 2.0s expired (`throttled`); `429 RATE_LIMITED` is an explicit rate-limit rejection.
  - `502 UPSTREAM_CONNECTION_FAILED`: downstream service not reachable (`failed`).
  - `503` (Gateway envelope): `QUEUE_FULL` or `SERVICE_UNAVAILABLE` (`rejected`).
  - `503` (Service workload JSON with `"status": "error"`): simulated downstream failure forwarded unchanged (`forwarded`).
  - `504 UPSTREAM_TIMEOUT`: downstream took > 3.0s (`failed`).
- **Stale or cumulative service counters:**
  - `/status` `totalRequests` and `totalErrors` never reset automatically between Locust runs; use before/after snapshots or restart `app.services.runner`. `/metrics` `sampleCount` reflects only the trailing 10-second window.

---

## G. Recommended Windows PowerShell Terminal Layout

| Terminal | Working directory | Command | Purpose |
|---|---|---|---|
| **Terminal 1** | `SentinelFlow\backend` | `..\.venv\Scripts\python.exe -m app.services.runner` | Runs the 5 simulated services (`127.0.0.1:8001`–`8005`) |
| **Terminal 2** | `SentinelFlow\backend` | `..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000` | Runs the FastAPI Gateway (`127.0.0.1:8000`) |
| **Terminal 3** | `SentinelFlow\backend` | `..\.venv\Scripts\python.exe -m locust -f load_testing\locustfile.py --host http://127.0.0.1:8000` | Runs Locust Web UI (`http://127.0.0.1:8089`) |
| **Terminal 4** *(optional)* | `SentinelFlow\backend` | `..\.venv\Scripts\python.exe -m pytest -v` or `Invoke-RestMethod` checks | Health/status inspection and backend regression tests |
