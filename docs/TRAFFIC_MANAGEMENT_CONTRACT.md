# SentinelFlow API Gateway — Traffic Management Interface Contract

**Contract version:** 3.0 (Approved)
**Status:** APPROVED — Member 1 and Member 2 approvals recorded
**Target branch:** `Api-Gateway` (shared branch for Members 1 and 2)
**Scope note:** Based on the consolidated Markdown baseline (`AGENTS.md`, `PRD.md`, `TRD.md`, `APP_FLOW.md`, `BACKEND_SCHEMA.md`, `IMPLEMENTATION_PLAN.md`) and the approved `GATEWAY_ROUTE_CONTRACT.md`. `SentinelFlow SRS-3.docx` is not in the repository and nothing is assumed from it. This file adds no endpoint, enum, database field, threshold or algorithm to the project baseline; it only defines the Python interface between two gateway workstreams.

---

## 1. Responsibilities

### Member 1 — Gateway Core and Registry (`backend/app/gateway/`)
- FastAPI lifecycle, dependency wiring, configuration injection (rate limits, queue bounds, timeouts).
- Data-plane route handling (`/gateway/{serviceKey}/{downstreamPath}`) per the approved `GATEWAY_ROUTE_CONTRACT.md`.
- Service Registry lookup: `key`, `baseUrl`, `enabled`, `priority`, `configuredRpsLimit`.
- Request/correlation ID generation and propagation.
- Single-attempt downstream forwarding with `httpx` (3 s timeout, no retries in v1).
- Mapping traffic exceptions to HTTP status and the `BACKEND_SCHEMA.md` §5.5 error envelope.
- Recording request lifecycle outcomes, including `queued` (via `on_queued`).
- Validating controller policy proposals and applying them through `update_service_policy`.

### Member 2 — Traffic Management and DSA (`backend/app/gateway/traffic/`)
- Per-service Token Bucket limiter with fractional rates and atomic runtime updates.
- One bounded global priority queue with per-service caps and per-service depth.
- `TrafficManager` facade coordinating limiter and queue.
- Concurrency safety, cancellation/timeout/shutdown cleanup, and tests.

### Hard boundaries for Member 2
Never import `fastapi`, `httpx`, or the database layer. Never build HTTP responses. Never read the registry (Member 1 passes plain strings and numbers). Never edit Member 1's files without agreement. Never change public names, signatures, exceptions or exports without approval.

---

## 2. Layout and imports

```text
backend/
├── pyproject.toml
├── app/gateway/traffic/
│   ├── __init__.py        # public exports only
│   ├── errors.py
│   ├── models.py
│   ├── rate_limiter.py
│   ├── priority_queue.py
│   └── manager.py
└── tests/gateway/traffic/
    ├── test_rate_limiter.py
    ├── test_priority_queue.py
    ├── test_traffic_manager.py
    └── test_concurrency.py
```

**Import root:** `app.gateway.traffic`, with commands run from `backend/` and `pythonpath = ["."]` configured in `backend/pyproject.toml` so `app` and `tests` resolve. Do not use `backend.app...`.

**Python version:** `requires-python = ">=3.10"` declared in `backend/pyproject.toml`. Use no syntax or stdlib feature newer than Python 3.10 (no `asyncio.timeout`, no `TaskGroup`).

Member 1 imports only from the package root:

```python
from app.gateway.traffic import (
    TrafficManager, AdmissionResult, ServicePriority,
    QueueFullError, QueueTimeoutError, UnknownServiceError, TrafficManagerClosedError,
)
```

`TokenBucketRateLimiter`, `BoundedPriorityQueue`, `RateLimitResult`, `BucketSnapshot` and `QueueStats` are also exported so each part can be tested alone, but **Member 1 integrates only through `TrafficManager`**.

---

## 3. Public types and exceptions (`models.py`, `errors.py`)

```python
class ServicePriority(IntEnum):          # lower value = served first
    CRITICAL = 0
    NORMAL = 1
    BACKGROUND = 2

    @classmethod
    def coerce(cls, value: "ServicePriority | str") -> "ServicePriority":
        """Accepts the enum or canonical strings 'critical'|'normal'|'background'.
        Anything else raises ValueError. Never infers priority from a service name."""

@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    remaining: float        # tokens left after the check, >= 0
    retry_after: float      # seconds until 1 token is available; 0.0 when allowed

@dataclass(frozen=True)
class BucketSnapshot:
    service_key: str
    capacity: float
    refill_rate: float
    tokens: float
    last_refill_at: float

@dataclass(frozen=True)
class AdmissionResult:
    service_key: str
    was_queued: bool
    wait_seconds: float         # 0.0 on the immediate path
    remaining_tokens: float     # balance right after this request's token was consumed

@dataclass(frozen=True)
class QueueStats:
    global_depth: int
    max_size: int
    per_service_depth: dict[str, int]
    max_per_service: int
```

```python
class QueueFullError(Exception):
    scope: str                  # "global" or "service"; constructed via QueueFullError(message="", *, scope="global")
class QueueTimeoutError(Exception): ...
class UnknownServiceError(KeyError): ...
class TrafficManagerClosedError(RuntimeError): ...   # acquire after / during close()
```

Exceptions carry no HTTP logic and no secrets.

---

## 4. Signatures

### 4.1 `TokenBucketRateLimiter` (`rate_limiter.py`)

```python
class TokenBucketRateLimiter:
    def __init__(self, service_limits: Mapping[str, float] | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None: ...
    def register_service(self, service_key: str, rps_limit: float) -> BucketSnapshot: ...
    def update_rate_limit(self, service_key: str, rps_limit: float) -> BucketSnapshot: ...
    def check(self, service_key: str) -> RateLimitResult: ...          # consumes 1 token if allowed
    def time_until_available(self, service_key: str) -> float: ...     # no mutation besides refill
    def get_snapshot(self, service_key: str) -> BucketSnapshot: ...
    def list_snapshots(self) -> dict[str, BucketSnapshot]: ...
    def _refund(self, service_key: str) -> None: ...                   # internal, used by TrafficManager
```

### 4.2 `BoundedPriorityQueue` (`priority_queue.py`)

```python
class BoundedPriorityQueue:
    def __init__(self, max_size: int, max_per_service: int, default_timeout: float,
                 try_admit: Callable[[str], bool],
                 next_ready_delay: Callable[[str], float],
                 clock: Callable[[], float] = time.monotonic) -> None: ...
    async def enqueue_and_wait(self, service_key: str, priority: ServicePriority | str,
                               timeout: float | None = None,
                               on_queued: Callable[[], Awaitable[None] | None] | None = None) -> float: ...
    def notify_capacity_change(self, service_key: str | None = None) -> None: ...
    def queue_depth(self, service_key: str) -> int: ...
    def all_queue_depths(self) -> dict[str, int]: ...
    def stats(self) -> QueueStats: ...
    async def close(self) -> None: ...
```

`try_admit(service_key)` is supplied by `TrafficManager`; it **consumes a token and returns True**, or returns False without side effects. The queue never touches buckets directly.

### 4.3 `TrafficManager` (`manager.py`) — Member 1's only integration surface

```python
class TrafficManager:
    def __init__(self, rate_limiter: TokenBucketRateLimiter,
                 priority_queue: BoundedPriorityQueue) -> None: ...
    @classmethod
    def from_config(cls, service_limits: Mapping[str, float],
                    max_queue_size: int = 200, max_per_service_queue: int = 50,
                    max_queue_wait_seconds: float = 2.0,
                    clock: Callable[[], float] = time.monotonic) -> "TrafficManager": ...
    async def acquire(self, service_key: str, priority: ServicePriority | str,
                      timeout: float | None = None,
                      on_queued: Callable[[], Awaitable[None] | None] | None = None) -> AdmissionResult: ...
    def register_service(self, service_key: str, rps_limit: float) -> BucketSnapshot: ...
    def update_service_policy(self, service_key: str, rps_limit: float) -> BucketSnapshot: ...
    def snapshot(self, service_key: str) -> BucketSnapshot: ...
    def queue_depth(self, service_key: str) -> int: ...
    def queue_stats(self) -> QueueStats: ...
    async def close(self) -> None: ...
```

The defaults 200 / 50 / 2.0 equal the canonical PRD/TRD values; Member 1 should still pass them from configuration rather than relying on defaults.

---

## 5. Request lifecycle

1. Member 1 receives the request and applies approved `X-Request-ID` correlation: accept and normalize a valid UUID or generate UUID v4, then use that ID through the lifecycle, downstream request, response header, and Gateway error `requestId`. It is not an authentication or authorization credential. Member 1 validates the `/gateway/{serviceKey}/{downstreamPath}` route and HTTP method (`GET`, `POST`, `PUT`, `PATCH`, `DELETE`), resolves `service_key` and `priority` from the registry, and returns `404 INVALID_ROUTE` (unknown service or invalid path), `405 METHOD_NOT_ALLOWED` (unsupported method), or `503 SERVICE_UNAVAILABLE` (disabled service) itself. `acquire()` is never called for those.
2. Member 1 calls `await traffic_manager.acquire(service_key, priority, on_queued=...)`.
3. **Immediate path.** If the service has **no waiting requests** *and* its bucket has a token, one token is consumed and `AdmissionResult(was_queued=False, wait_seconds=0.0)` is returned. The waiter-count check and token consumption happen with no `await` between them, so no other coroutine can interleave.
4. **Queue path.** Otherwise, no token is consumed. The queue checks capacity:
   - global waiting count `>= max_size` or service waiting count `>= max_per_service` → `QueueFullError` immediately (`scope="global"` or `"service"`). The request is never recorded as queued and no state changes.
   - otherwise the request is retained, its service depth is incremented, and `on_queued()` is invoked (Member 1 records `queued` only now).
5. **Dispatch.** The dispatcher admits waiters in `(priority, seq)` order. For each candidate service it calls `try_admit`; a service without a token is skipped for that cycle so it cannot block others. The token is consumed at this moment, and `acquire()` returns `AdmissionResult(was_queued=True, wait_seconds=...)`.
6. Member 1 forwards once with `httpx` (3 s timeout, no automatic retries, redirects disabled) and returns downstream HTTP 4xx/5xx responses unchanged without wrapping in the error envelope (downstream 4xx counts as `forwarded` and does not count toward `errorRate`; 5xx counts as `forwarded` and counts toward `errorRate`). The traffic manager holds no resource after `acquire()` returns, so there is nothing to release.
7. Policy change: Member 1 validates the controller proposal (bounds, version) and calls `update_service_policy`, then reports applied or rejected. The call wakes the dispatcher.

**Token policy.** A token is consumed only when a request is admitted to forwarding. A request that fails with `QueueFullError`, `QueueTimeoutError`, cancellation, or manager closure never keeps a token.

---

## 6. Token Bucket semantics

- One bucket per `service_key`, seeded from Member 1's configuration (baselines: identity 80, core_api 60, query 100, worker 30, heavy_compute 20; injected, never hard-coded in this package).
- `capacity = refill_rate = rps_limit`, stored as floats. Fractional values (e.g. 16.2) are supported.
- Each bucket starts full at registration.
- Lazy refill using the injected monotonic clock: `elapsed = max(0.0, now - last_refill_at)`; `tokens = min(capacity, tokens + elapsed * refill_rate)`.
- **Cost is fixed at 1 token per request.** There is no `cost` parameter, so "cost greater than capacity" cannot occur.
- **Minimum rate.** `rps_limit` must be finite and `>= 1.0`; otherwise `ValueError` from `register_service`, `update_rate_limit`, `update_service_policy`, and `from_config`. Reason: capacity equals the rate, so a limit below 1.0 would make a single token unreachable and every request would wait for nothing. The 25% floor keeps seeded services at or above 5 RPS, so this should never fire in normal operation. Member 1 must validate the proposal and report it as `rejected` rather than let the `ValueError` reach the request path.
- Float tolerance: a request is allowed when `tokens >= 1.0 - 1e-9`; balances never go below 0.
- Allowed: subtract 1, return `RateLimitResult(True, remaining, 0.0)`. Rejected: no mutation except refill; `retry_after = max(0.0, (1.0 - tokens) / refill_rate)`.
- Atomic update (under the lock): refill to now, set `capacity` and `refill_rate` to the new limit, clamp `tokens = min(tokens, capacity)`. Tokens never exceed capacity or go negative.
- `_refund` adds one token back, clamped to capacity. It is used only when an already-admitted waiter is cancelled before it resumes (see §7).
- `threading.Lock` guards bucket state. The limiter never sleeps or awaits.
- Unknown key → `UnknownServiceError`. Registering an existing key → `ValueError` (use update).

---

## 7. Queue and dispatcher semantics

- **Bounds:** global waiting `max_size` (200), per-service `max_per_service` (50), default wait 2.0 s. Counts include active waiters only; cancelled or timed-out entries are removed from counts immediately, so dead entries never consume capacity. Per-call `timeout` must be a finite number `> 0`; `None` uses the default.
- **Ordering:** key `(priority_value, seq)`, `seq` a monotonic counter assigned at enqueue. Critical before normal before background; strict FIFO within a priority (trusted service configuration only). No priority aging in v1, no dynamic queue-capacity changes in v1, and no queue enable/disable configuration toggle. No `max_concurrent` slot limit, and priority never preempts forwarding already in progress.
- **No head-of-line blocking.** Each cycle the dispatcher walks waiters in `(priority, seq)` order. A service whose `try_admit` returns False is skipped for the rest of the cycle, and the walk continues to other services. Within one service, entries are admitted strictly in `(priority, seq)` order, so a newer same-priority request never overtakes an older one.
- **No queue jumping.** Because the immediate path requires zero waiters for that service (§5.3), a new request cannot take a token ahead of an older waiter of the same service.
- **Event-driven, no busy polling.** The dispatcher task starts lazily on the first enqueue. When nothing is eligible it sleeps until the earliest of: a new enqueue, `notify_capacity_change`, the minimum `next_ready_delay` among waiting services, or the earliest waiter deadline.
- **Timeout order.** In each cycle, admissions are processed before expiries, so a waiter whose token becomes available at its deadline is admitted rather than timed out. Expired waiters raise `QueueTimeoutError`.
- **Cancellation.** A cancelled waiter is removed in a `finally`, depth counters are updated in the same place, and no token is consumed for a waiter whose future is already done. If the dispatcher has already consumed a token for a waiter that is cancelled before it resumes, the token is refunded with `_refund`.
- **Shutdown.** `close()` rejects all waiters with `TrafficManagerClosedError`, stops the dispatcher task, leaves no pending tasks or counts, and is idempotent. `acquire()` after close raises `TrafficManagerClosedError`.
- **Threading model.** The queue and dispatcher are asyncio-only and must be used from one event loop. `update_service_policy` and `notify_capacity_change` must be called on that loop's thread.
- **Testability.** All time reads use the injected `clock`. The implementation exposes an internal deterministic hook (`_run_cycle()`) so tests can advance a fake clock and drive dispatch without real sleeps.
- **`queue_depth` and `UnknownServiceError` scope:** `TrafficManager.queue_depth(service_key)` validates `service_key` against registered services and raises `UnknownServiceError` for unregistered keys, backing the `queueDepth` metric. Standalone `BoundedPriorityQueue` does not read registry/service definitions and returns `0` from `BoundedPriorityQueue.queue_depth(service_key)` for any key with no active waiters. `all_queue_depths()` returns current non-zero waiting counts per service.

---

## 8. Error mapping (Member 1)

| Signal | HTTP | Error code | Outcome | Notes |
|---|---:|---|---|---|
| invalid request | 400 | `INVALID_REQUEST` | `rejected` | Member 1 request validation |
| unknown route/service or invalid path | 404 | `INVALID_ROUTE` | `rejected` | Member 1 route resolution |
| unsupported method | 405 | `METHOD_NOT_ALLOWED` | `rejected` | Member 1 route resolution |
| explicit rate-limit rejection | 429 | `RATE_LIMITED` | `throttled` | distinct from queue wait expiry |
| `QueueFullError` | 503 | `QUEUE_FULL` | `rejected` | global 200 or per-service 50 reached |
| `QueueTimeoutError` | 429 | `QUEUE_TIMEOUT` | `throttled` | queue wait expired; never 504 |
| `TrafficManagerClosedError` | 503 | `SERVICE_UNAVAILABLE` | `rejected` | gateway shutting down |
| `UnknownServiceError` | 500 | `INTERNAL_ERROR` | `failed` | defensive fallback; Member 1 resolves registry first |
| unexpected internal error | 500 | `INTERNAL_ERROR` | `failed` | standard envelope with `requestId`; no stack traces or secrets |
| downstream timeout (3 s) | 504 | `UPSTREAM_TIMEOUT` | `failed` | Member 1 / `httpx` only |
| downstream connection error | 502 | `UPSTREAM_CONNECTION_FAILED` | `failed` | Member 1 / `httpx` only |

Pre-admission request/route/method/service errors handled by Member 1 before `acquire()` map to `400 INVALID_REQUEST`, `404 INVALID_ROUTE` (unknown service or invalid path), `405 METHOD_NOT_ALLOWED` (unsupported HTTP method), and `503 SERVICE_UNAVAILABLE` (disabled service). Responses use the `BACKEND_SCHEMA.md` §5.5 envelope with `requestId` matching `X-Request-ID`, and `error.code` names align with the approved `GATEWAY_ROUTE_CONTRACT.md` §8.2 catalogue. No `Retry-After` header is defined by the baseline; Member 1 adds none unless the team approves it.

---

## 9. Tests (`backend/tests/gateway/traffic/`)

Use an injectable fake clock and `asyncio.Event` gates, never arbitrary `sleep()`. Run coroutines with `asyncio.run()` inside plain pytest functions.

---

## 10. Decisions recorded by this version

| # | Decision | Choice |
|---|---|---|
| 1 | Integration surface | `TrafficManager` facade only |
| 2 | Method names | `acquire`, `update_service_policy` |
| 3 | Priority type | `IntEnum`; accepts canonical strings |
| 4 | Cost | Fixed at 1; no parameter |
| 5 | Minimum rate | `>= 1.0`, `ValueError` otherwise; Member 1 pre-validates |
| 6 | Queue jumping | Immediate path only when the service has no waiters |
| 7 | `remaining` type | `float` |
| 8 | Token timing | Consumed at admission to forwarding only |
| 9 | Queue timeout | `QueueTimeoutError` → 429; 504 reserved for downstream |
| 10 | Queue scope | One global queue with per-service caps |
| 11 | Python version | `requires-python = ">=3.10"`, nothing above 3.10 features |
| 12 | Import root | `app.gateway.traffic` from `backend/` |
| 13 | Dependencies | Isolated uncommitted `.venv`; `pytest` only |
| 14 | `queue_depth` validation | `TrafficManager.queue_depth` raises `UnknownServiceError` for unregistered keys; standalone `BoundedPriorityQueue.queue_depth` returns `0` when no waiters exist |
| 15 | `QueueFullError` `scope` | `QueueFullError(message="", *, scope="global")` with `scope in {"global", "service"}` |

## 11. Approval checklist

- [x] Member 1 approves the signatures, §5 lifecycle, §8 mapping, and `queue_depth` / `QueueFullError` notes.
- [x] Member 2 approves the boundaries and test plan.
- [x] Python minimum version (`>=3.10`) and import root (`app.gateway.traffic` from `backend/`) recorded in `backend/pyproject.toml`.
- [x] `GATEWAY_ROUTE_CONTRACT.md` is approved separately by the team; this contract aligns with its approved route, method (`405 METHOD_NOT_ALLOWED`), `X-Request-ID`, and error mappings (`BACKEND_SCHEMA.md` §5.5 / `GATEWAY_ROUTE_CONTRACT.md` §8.2).
