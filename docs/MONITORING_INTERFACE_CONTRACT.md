# SentinelFlow — Module 3 (Monitoring & Persistence): Interface Contract

**Branch:** `Monitoring` (shared by Member 1 and Member 2; capital M, case-sensitive)
**Replaces:** the earlier `MEMBER2_MONITORING_PERSISTENCE_BRIEF.md` (paths there were provisional; use this file).
**Basis:** the read-only repo inspection of the `Monitoring` branch, `BACKEND_SCHEMA.md`, `TRD.md`, `AGENTS.md`, `docs/SERVICES_WORKLOAD_CONTRACT.md`, `GATEWAY_ROUTE_CONTRACT.md`.
**Status:** Decisions D1–D6 are **PROPOSED — awaiting formal team approval** (tracked as `M0-DEC-04` through `M0-DEC-09` in `docs/decisions/M0_DECISION_REGISTER.md`). Do not cite D1–D6 as approved without recorded sign-off. Where this file conflicts with `BACKEND_SCHEMA.md`, the schema wins; report it, don't resolve silently.

> **Status reconciliation (2026-12-17 — `Monitoring` branch after commit `68cd975`):** Several implementation details on `Monitoring` go beyond the initial §1–§2 draft below while preserving its core boundaries (**all D1–D6 items still require formal team/project authorization**):
> - **D1 (`M0-DEC-04`):** `MonitoringCollector` implements two-row cycle stamping (`observed_at = now_utc`, `metadata["cycle_at"]`, and `metadata["service_observed_at"]` when healthy; unavailable rows emit `is_stale=True`, `None` metrics, and `metadata["unavailable_reason"]` without fabricating zeros). Note that disabled services (`enabled=False`) are skipped for **both** service and gateway rows (`collector.py` L225–229), which creates 1Hz missing-timestamp gaps if a service is disabled mid-run. Also note `SERVICES_WORKLOAD_CONTRACT.md` §6 p95 (linear interpolation) vs `GatewayRollingWindow` nearest-rank p95 (`M0-DEC-02`): ML uses Gateway `latency_ms` per D1.
> - **D2 (`M0-DEC-05`):** Contrary to §1 line 21 below (`"always None"`), commit `68cd975` updated `backend/app/main.py` L384–405 to pass `active_collector.active_experiment_id` to `execute_gateway_request(..., experiment_id=...)`, and `MonitoringCollector.start(experiment_id: UUID)` requires a non-null `UUID` (while `run_cycle()` still skips persistence when `experiment_id=None`).
> - **D4 & D5 (`M0-DEC-07`, `M0-DEC-08`):** `backend/app/monitoring/repositories.py` now implements `MetricSampleRepository`, `ServiceRepository`, and `ExperimentRepository`; `backend/app/monitoring/router.py` exposes implemented M4 endpoints (`GET /api/v1/metrics/latest`, `/services/{serviceId}/metrics`, `/experiments/{experimentId}/metrics`, `GET`/`POST /experiments`, `GET /experiments/{experimentId}`, `GET /experiments/{experimentId}/results`), while active-only sampling remains intact and remaining M4/M5 endpoints (`/api/v1/overview`, `/services`, `PATCH /services/{id}`, `POST /experiments/{id}/start`, `/stop`, WebSocket `/api/v1/events`) remain deferred/pending.
> - **D6 (`M0-DEC-09`):** `backend/load_testing/locustfile.py` (`validate_response()` unreachable L21–60 + `503` failure classification) remains unfixed and is **explicitly deferred to M5**; no baseline run, pilot, or ML training data collection is permitted until M5 validation passes.
>
> **Subsequent predictor integration detail (does not close D1–D6):** The collector supports an optional cycle observer. During experiment-scoped collection, the Gateway rolling window tags request records with the active experiment ID and can return an isolated ten-second snapshot. The prediction coordinator pairs service/Gateway rows by experiment ID, canonical service UUID, and shared `cycle_at`; it persists explicit unavailable/failed results without a score when the pair is invalid, stale, incomplete, or the pinned model is unavailable. This runtime integration does not grant Monitoring policy authority or activate the controller.

---

## 1. Facts about the current repo that shape this contract

- Gateway keeps raw per-request `LifecycleRecord`s (`duration_ms`, `final_outcome`, `status_code`, `completed_at`, `service_key`) and exposes `recorder.add_consumer(callable)` and `app.state.traffic_manager.queue_depth(service_key)` / `queue_stats()`. It has **no** rolling window, no metrics endpoint.
- Each service `GET /metrics` returns `serviceKey, source="service", observedAt, windowStart, windowEnd, cpu (simulated), latencyMs|null, rps, errorRate|null, queueDepth=null, sampleCount, isStale`. `/health`, `/metrics`, `/status` are **direct probes** (`baseUrl` + endpoint), never via `/gateway/...`.
- Registry is **config-backed, in-memory**, keyed by `key`. There is **no UUID** for services yet. There is **no experiment record or runner** yet. There is **no DB code, driver, `DATABASE_URL`**, or migration yet.
- `main.py` passes no `experiment_id` to the gateway pipeline (always `None`).
- Error rate: downstream 5xx and gateway `failed` (502/504) count; downstream 4xx, 429, 503-admission do not (`GATEWAY_ROUTE_CONTRACT.md` §8.3).

## 2. Decisions

| # | Decision | Reason |
|---|---|---|
| **D1** | **Two rows per service per sampling cycle, same `observed_at` (Option A approved).** (a) `source="service"`: `cpu`, service-side `latency_ms/rps/error_rate/sample_count`, `queue_depth=NULL`. (b) `source="gateway"` **with `service_id` set**: gateway-side `latency_ms/rps/error_rate/sample_count` from the gateway rolling window and `queue_depth` from `TrafficManager`, `cpu=NULL`. No gateway-aggregate (`service_id` NULL) row in M4. `MonitoringCollector` stamps the cycle's UTC `now_utc` as `observed_at` on both rows, validates the service payload's original `observedAt` for staleness/future tolerance, and preserves it in `metadata["service_observed_at"]` alongside `metadata["cycle_at"]`. | Keeps `source` honest; schema already allows it; the ML step joins the two rows by `(experiment_id, service_id, observed_at)` to build the 5-feature vector (cpu from service row; latency/rps/errorRate/queueDepth from gateway row). |
| **D2** | **Collector owns `experiment_id`.** `collector.start(experiment_id: UUID \| None)`; the gateway pipeline is **not** changed in M4. During M4 smoke tests the integration lead supplies a manually created experiment UUID. **No persistence of samples when `experiment_id` is None.** | M5 (runner) doesn't exist yet; avoids touching gateway code. |
| **D3** | **Deterministic service UUIDs:** `service_id_for_key(key) = uuid5(NAMESPACE_DNS, f"sentinelflow.service.{key}")`, defined once in `monitoring/models.py`. Member 2's migration seeds `services` with exactly these IDs (and a test asserts they match). The in-memory gateway registry is **not** modified. | Collector works without a DB; gateway routing never depends on Supabase. Still a valid UUID per schema. |
| **D4** | **DB stack: `asyncpg` directly, raw SQL migrations in `supabase/migrations/`, no ORM.** `DATABASE_URL` env var. | Fewer layers for a prototype. (The planning doc suggested SQLAlchemy + asyncpg; either is acceptable, but do not mix. Member 2 may propose switching **before** writing code.) |
| **D5** | **Sampling/persistence only while an experiment is active.** No idle probing or `/metrics/latest` in M4. | Matches `AGENTS.md` §7. Idle/latest snapshot is a later addition. |
| **D6** | **Locust file bug** (`backend/load_testing/locustfile.py` L19–60: unreachable validation after `return`; treats expected simulated 503 as failure) is fixed by the **integration lead in a separate commit** before M4 smoke tests. Neither Member 1 nor Member 2 touches it. | Not monitoring code; avoids file clash. |

Documented, accepted nuance: service `/metrics` returns `rps = 0.0` when `sampleCount == 0` (a measured zero over an active window) while `latencyMs`/`errorRate` are `null`. The collector keeps this as-is and never converts `null` to `0`.

## 3. File ownership (no file has two owners)

**Shared contract (Member 1 creates first, then frozen):**
- `backend/app/monitoring/models.py`

**Member 1 — collection, validation, rolling windows:**
- `backend/app/monitoring/rolling_window.py`, `validator.py`, `sources.py`, `collector.py`
- `backend/tests/monitoring/test_models.py`, `test_rolling_window.py`, `test_validator.py`, `test_sources.py`, `test_collector.py`
- Uses only `httpx` and the stdlib (p95 via sorted list); no pandas, no DB imports.

**Member 2 — database and persistence:**
- `supabase/migrations/0001_monitoring_core_tables.sql`
- `backend/app/common/db.py`
- `backend/app/monitoring/repositories.py`, `persistence.py`
- `backend/tests/monitoring/test_persistence_buffer.py`, `test_repositories.py`
- She **also owns** the small edits to `backend/pyproject.toml` (add `asyncpg`) and `.env.example` (add `DATABASE_URL` placeholder). Pull first, make that one commit early and push, so nobody else edits those files in parallel.

**Integration lead only:**
- `backend/app/main.py` (lifespan wiring, `recorder.add_consumer`, shutdown flush), `backend/app/monitoring/router.py`, `backend/app/monitoring/__init__.py`, `locustfile.py` fix, Supabase project and credentials.

Rules for everyone: never commit `.env`; never print connection strings; no DB write on the gateway request path; no fabricated results; do not modify gateway/services code unless the integration lead agrees.

## 4. The interface (implemented in `monitoring/models.py`)

### 4.1 `MetricSampleRecord` (pydantic model; field names = `metric_samples` columns)

| Field | Type | Rule |
|---|---|---|
| `experiment_id` | `UUID \| None` | |
| `service_id` | `UUID \| None` | Required when `source == "service"`; in M4 also set for gateway rows |
| `source` | `Literal["gateway","service"]` | |
| `observed_at` | `datetime` | tz-aware UTC (reject naive) |
| `window_start`, `window_end` | `datetime \| None` | tz-aware UTC; `window_start <= window_end` |
| `cpu` | `float \| None` | 0–100 |
| `latency_ms` | `float \| None` | ≥ 0 |
| `rps` | `float \| None` | ≥ 0 |
| `error_rate` | `float \| None` | 0–1 |
| `queue_depth` | `int \| None` | ≥ 0 |
| `sample_count` | `int \| None` | ≥ 0 |
| `is_stale` | `bool` | default `False` |
| `metadata` | `dict[str, Any]` | non-sensitive only |

`None` is stored as SQL `NULL`. Persistence never alters, defaults, or zero-fills values; out-of-range records are **rejected and counted**.

### 4.2 `MetricPersistenceSink` (Member 2 implements; Member 1's collector calls)

```python
class MetricPersistenceSink(Protocol):
    async def start(self) -> None: ...
    async def stop(self) -> None: ...                  # flush remaining buffer within a bounded time
    def submit(self, samples: Sequence[MetricSampleRecord]) -> None: ...
        # NON-BLOCKING; never awaits the DB; never raises on DB problems.
        # Buffer full -> drop, dropped_count += 1, evidence_incomplete = True.
    def status(self) -> "PersistenceStatus": ...

class PersistenceStatus(BaseModel):
    db_connected: bool
    buffer_size: int
    buffer_capacity: int
    dropped_count: int
    rejected_count: int          # failed validation
    evidence_incomplete: bool
    last_error: str | None       # sanitized; no credentials or connection strings
    last_flush_at: datetime | None
```

Behavior: batch inserts (size **or** interval trigger); outage → keep buffering to the bound, retry with backoff, `db_connected=False`, gateway keeps running.

### 4.3 Read side (Member 2; for later API/ML use)
`list_by_experiment(experiment_id, from_, to, limit)` and `list_by_service(service_id, from_, to, limit)`: `limit` default 500, max 5000; reject `from_ > to`; ordered by `observed_at`; return `MetricSampleRecord`.

### 4.4 Database facts (from `BACKEND_SCHEMA.md`)
`metric_samples.id` generated `bigint`; other PKs UUID; `timestamptz`; indexes `(experiment_id, observed_at)` and `(service_id, observed_at)`; FKs enabled; **no cascade delete** of evidence. Scope now: `services`, `experiments`, `metric_samples`. Add no invented columns.

## 5. Order of work

1. Member 1 pushes `models.py` + tests + this file as the **first commit**; tells Member 2.
2. Member 2: `git pull origin Monitoring`; first commit = `pyproject.toml` + `.env.example`; then migration/DB/persistence.
3. Member 1: rolling window → validator → sources → collector.
4. Both pull before every push; small commits.
5. Integration lead wires `collector → sink`, fixes Locust file, runs Locust, verifies rows in Supabase.

## 6. Open risks for Member 2 to verify, not assume

- **Supabase connection mode:** direct connections may be IPv6-only; the pooler may be required from your network. With asyncpg through a transaction pooler, disable the prepared-statement cache (`statement_cache_size=0`). Test with a real connection.
- **Credentials:** one shared Supabase project owned by the integration lead; `DATABASE_URL` only in local `.env`.
- Use `executemany`/`copy_records_to_table` for batches; set UTC and `timestamptz` correctly.

## 7. Prompt for Member 2's AI agent (copy-paste)

```
You are working on SentinelFlow Module 3 as MEMBER 2 (database & persistence owner). Branch: `Monitoring` (case-sensitive).
Run `git pull origin Monitoring`. Read AGENTS.md, BACKEND_SCHEMA.md (sections 1-3, 7), TRD.md section 7, IMPLEMENTATION_PLAN.md M4,
and docs/MONITORING_INTERFACE_CONTRACT.md. The contract file defines your files, decisions D1-D6, and the interface.

Rules:
- Inspect the repo before editing. Reuse existing code. No duplicate modules.
- Own ONLY the Member 2 files in section 3 of the contract (including the pyproject.toml/.env.example edits).
- Do NOT edit backend/app/monitoring/models.py. Import MetricSampleRecord, PersistenceStatus, MetricPersistenceSink and
  service_id_for_key from it. If it is missing or wrong, STOP and report.
- Do NOT write collection, rolling-window or validation-for-collection code. Do NOT touch gateway/services code, main.py or locustfile.py.
- No DB writes on the gateway request path. Bounded buffer, batched writes, outage handling, dropped/rejected counters.
- Never alter or zero-fill values. NULL stays NULL.
- Never commit secrets or print connection strings.
- Tests must not need real credentials by default; any live-DB test must be clearly marked and skipped when DATABASE_URL is unset.
- Never fabricate results. Report files changed, exact commands run, actual output, limitations.

FIRST TASK (no code yet): confirm you understand the contract, list the exact files you will create, flag any conflict with
BACKEND_SCHEMA.md or the repo, and confirm the asyncpg + raw SQL decision (D4) or propose an alternative before coding.
```
