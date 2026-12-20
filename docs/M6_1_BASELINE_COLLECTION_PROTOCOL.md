# SentinelFlow — M6.1 Baseline Data Collection Protocol & Scale Readiness Assessment

**Document Status:** M6.1 Audit & Collection Protocol Proposal  
**Branch / Baseline:** `Monitoring` (`6317c6d`) + M5.1/M5.3 verified pipeline  
**Canonical Contracts Referenced:** `AGENTS.md`, `IMPLEMENTATION_PLAN.md`, `BACKEND_SCHEMA.md`, `APP_FLOW.md`, `docs/SERVICES_WORKLOAD_CONTRACT.md`, `backend/load_testing/README.md`

> **Epistemic Discipline:** Throughout this document, **Verified Implementation Facts** (directly observed in source code, migrations, and M5.3 live Supabase pilots) are explicitly separated from **Estimates** and **Proposed Team Decisions** (requiring approval before bulk collection). No canonical project contracts, source files, or database schemas were modified.

---

## 1. Exact Verified Scenario Configurations (Implementation Truth)

### 1.1 Global Experiment & Locust Bounds (`models.py`, `runner.py`, `scenarios.py`)

Verified from `backend/app/monitoring/models.py` (`ExperimentTrafficConfig`, `ExperimentCreateInput`), `backend/app/monitoring/runner.py` (`LocustRunSpec`, `build_locust_env`, `build_locust_command`), and `backend/load_testing/scenarios.py`:

| Parameter | Verified Code Bound / Behavior | Source |
|---|---|---|
| `policyMode` | `"fixed"` or `"adaptive"` (M6 baseline collection uses `"fixed"` only) | `models.py` L365 |
| `users` | Integer `1 <= users <= 1000` (`bool` rejected) | `models.py` L60, L309 |
| `spawnRate` | Finite float `0.0 < spawnRate <= 500.0` (`bool` rejected) | `models.py` L61, L332 |
| `durationSeconds` | Integer `1 <= durationSeconds <= 3600`; `recovery` requires `>= 20` | `models.py` L62–63, L316, L408 |
| `targetService` | Optional `Literal["identity", "core_api", "query", "worker", "heavy_compute"]`; if set, `resolve_scenario_config()` boosts that service's operation weight(s) to `max(weight, 6)` | `models.py` L293–295; `scenarios.py` L370–373 |
| `degradeAfterSeconds` | Optional finite float `>= 0.0`; rejected for `normal`, `ramp_up`, `burst`, `sustained_load`; for `degraded_service`, must be `< durationSeconds` (default `5.0`, explicit `0.0` preserved); for `recovery`, must be `> 0.0` (default `round(duration * 0.25, 3)`) | `models.py` L65, L339, L380–426; `degradation.py` L128–160 |
| `degradeDurationSeconds` | Optional finite float `> 0.0`; rejected for non-degradation scenarios; for `degraded_service`, `None` means active until experiment termination; for `recovery`, default `round(duration * 0.55, 3)` and must satisfy `after + duration < durationSeconds` | `models.py` L345, L383, L427–431; `degradation.py` L141, L151–160 |
| `configuration` | Dict `<= 20` keys, no nested dicts, string values `<= 500` chars, forbidden secret keys rejected. `configuration.seed` (int/non-bool) propagates as `SENTINELFLOW_LOAD_SEED` | `models.py` L66–80, L436–448; `runner.py` L211–213 |
| **Gateway-only routing** | All Locust tasks target `http://127.0.0.1:8000/gateway/{serviceKey}/{downstreamPath}`; `validate_gateway_host()` rejects ports `8001`–`8005` | `scenarios.py` L58–60, L77–131, L302–309 |
| **Approved workload routes** | `POST /gateway/identity/verify`, `POST /gateway/core_api/process`, `GET /gateway/core_api/items`, `GET /gateway/query/search?q=sentinel&limit=10`, `POST /gateway/worker/jobs`, `POST /gateway/heavy_compute/compute` (`{"iterations": 5}`) | `scenarios.py` L77–131 |
| **Shared epoch** | `locustfile.py` `@events.test_start` prints `SENTINELFLOW_EPOCH=<monotonic>`; `ManagedLocustProcess` captures it; `ExperimentLifecycle.start()` requires it for `degraded_service` and `recovery` (no independent-clock fallback) | `locustfile.py` L142–159; `runner.py` L278–285; `lifecycle.py` L57–70, L153–163 |
| **Environment propagated to Locust** | `PYTHONUNBUFFERED=1`, `SENTINELFLOW_EXPERIMENT_ID`, `SENTINELFLOW_SCENARIO_KEY`, `SENTINELFLOW_POLICY_MODE`, `SENTINELFLOW_GATEWAY_URL`, `SENTINELFLOW_TRAFFIC_USERS`, `SENTINELFLOW_TRAFFIC_SPAWN_RATE`, `SENTINELFLOW_TRAFFIC_DURATION_SECONDS`, optional `SENTINELFLOW_TARGET_SERVICE`, `SENTINELFLOW_DEGRADE_AFTER_SECONDS`, `SENTINELFLOW_DEGRADE_DURATION_SECONDS`, `SENTINELFLOW_LOAD_SEED`. `SENTINELFLOW_INTERNAL_CONTROL_SECRET` is explicitly stripped | `runner.py` L191–215 |

### 1.2 Per-Scenario Exact Verified Settings (`scenarios.py`, `degradation.py`)

All six scenarios use `SentinelFlowUser.wait_time()` (`rng.uniform(wait_min_seconds, wait_max_seconds)` where each user RNG is seeded with `f"{seed}:{user_index}"` when `seed` is set) and `SentinelFlowLoadShape.tick()` (`compute_shape_tick(cfg, elapsed)`):

| Scenario (`scenarioKey`) | Wait Time (s) | Operation Weights (`id_verify : core_proc : core_items : query : worker : heavy`) | Load Shape Phases (`progress = elapsed / duration`) | Degradation & Recovery Behavior |
|---|---:|---|---|---|
| `normal` | `0.8–1.5` | `3 : 2 : 2 : 3 : 1 : 1` | Steady `(users, spawn_rate)` for `0%–100%` | None allowed (`degradeAfterSeconds` / `degradeDurationSeconds` rejected) |
| `ramp_up` | `0.35–0.75` | `3 : 2 : 2 : 3 : 2 : 1` | `0–25%`: `max(1, round(0.25*U))`; `25–50%`: `round(0.50*U)`; `50–75%`: `round(0.75*U)`; `75–100%`: `100%` at `spawn_rate` | None allowed |
| `burst` | `0.05–0.25` | `2 : 3 : 2 : 2 : 2 : 2` | `0–15%`: `max(1, round(0.25*U))` at `base_spawn`; `15–75%`: `100%` at `max(base_spawn, U)`; `75–100%`: `max(1, round(0.35*U))` | None allowed |
| `sustained_load` | `0.10–0.35` | `2 : 3 : 2 : 3 : 2 : 2` | Steady `(users, spawn_rate)` for `0%–100%` | None allowed |
| `degraded_service` | `0.25–0.65` | `2 : 2 : 1 : 2 : 1 : 1` (with `targetService` boosted to `max(w, 6)`) | Steady `(users, spawn_rate)` for `0%–100%` | Default target: `heavy_compute`; default delay: `5.0s`; default duration: `None` (until termination). Uses `InternalControlServer` lease (`degraded_extra_latency_ms`, `degraded_error_rate`, `degraded_cpu_floor`) and restores exact prior state |
| `recovery` | `0.30–0.70` | `3 : 2 : 2 : 3 : 1 : 1` (if `targetService` set, boosted to `max(w, 6)`) | `0–25%`: `round(0.30*U)`; `25–55%`: `100%`; `55–80%`: `round(0.50*U)`; `80–100%`: `round(0.25*U)` | Requires `durationSeconds >= 20`. Default `targetService="heavy_compute"`, `degradeAfterSeconds=0.25*D`, `degradeDurationSeconds=0.55*D` (active `25%–80%`, restored at `80%`, `80–100%` recovery window) |

### 1.3 Service Profile Baselines & Degradation Parameters (`docs/SERVICES_WORKLOAD_CONTRACT.md` §7.3, `profiles.py`)

| Service Key | Priority | Baseline RPS | Saturation Concurrency | Base Latency (ms) | Degraded Extra Latency (ms) | Base Error Rate | Degraded Error Rate | Degraded CPU Floor |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `identity` | `critical` | 80.0 | 40 | 12.0 | +250.0 | 0.001 | 0.12 | 70.0% |
| `core_api` | `critical` | 60.0 | 30 | 25.0 | +400.0 | 0.005 | 0.18 | 75.0% |
| `query` | `normal` | 100.0 | 50 | 18.0 | +300.0 | 0.001 | 0.10 | 72.0% |
| `worker` | `background` | 30.0 | 12 | 65.0 | +650.0 | 0.005 | 0.22 | 82.0% |
| `heavy_compute` | `background` | 20.0 | 8 | 110.0 | +900.0 | 0.008 | 0.28 | 90.0% |

### 1.4 Repeatability & Validity Pitfalls

1. **Missing `configuration.seed`:** Without `configuration.seed`, `SentinelFlowUser` falls back to unseeded `random.Random()`, making task selection and wait times non-repeatable.
2. **Non-deterministic `SentinelFlowUser._instance_counter` across multiple runs in one Locust process:** Not an issue in managed runs because `SubprocessLocustRunner` spawns a fresh child process per experiment (`_instance_counter` always starts at `0`).
3. **Missing `SENTINELFLOW_INTERNAL_CONTROL_SECRET`:** `degraded_service` and `recovery` fail closed at startup if the shared secret is absent or mismatched between `app.services.runner` and `uvicorn app.main:app`.
4. **Target service omitted on `recovery`:** `SCENARIO_DEFINITIONS["recovery"].default_target_service` is `None` in `scenarios.py` (no Locust weight boost unless `trafficConfig.targetService` is specified), whereas `DegradationOrchestrator` defaults `targetService` to `"heavy_compute"`. Always pass `targetService` explicitly in `trafficConfig` for both `degraded_service` and `recovery` so Locust weight boosting and orchestrator targeting match.
5. **Pre-existing static degradation or un-restored leases:** Always verify `/api/v1/health` and all 5 service `/status` endpoints show `degradationActive: false` before starting a collection batch.

---

## 2. Evaluation of the Proposed 30-Run Matrix & Approved Experiment Matrix

### 2.1 Audit of the Proposed 30-Run Plan

The proposed plan is: **6 scenarios × 5 repetitions × 60s × `policyMode="fixed"` × unique `seed` × sequential single active run**.

**Compatibility verdict:** Technically compatible with all backend bounds (`users`, `spawnRate`, `durationSeconds=60 >= 20`, `policyMode="fixed"`, sequential `ActiveExperimentConflictError` enforcement, and `5000`-row retrieval limit since `60s × 10 rows/s ≈ 600 rows/run << 5000`).

**Identified weaknesses if run with uniform/default load settings:**

1. **Default `users=5` or `users=15` in `burst`/`sustained_load`/`ramp_up` may under-trigger positive labels on high-capacity services (`identity` 80 RPS / sat 40, `query` 100 RPS / sat 50, `core_api` 60 RPS / sat 30):**
   - In `normal`, `users=5` with `0.8–1.5s` wait produces `~4–6` RPS total across 5 services — well below every service's Token Bucket and saturation concurrency (expected negative/healthy class).
   - In `burst` and `sustained_load`, `15` users with `0.10–0.35s` wait yields `~40–65` RPS total (~8–15 RPS per service), which approaches `heavy_compute` (20 RPS) / `worker` (30 RPS) limits, **but barely stresses `core_api` (60 RPS), `identity` (80 RPS), or `query` (100 RPS)**. Without enough concurrency/load, `burst` and `sustained_load` will produce few or zero `latencyMs >= 1000` / `errorRate >= 0.05` positives on `identity`/`core_api`/`query`.
2. **All `degraded_service` / `recovery` runs targeting only `heavy_compute`:**
   - If all 5 repetitions of `degraded_service` and `recovery` target only `heavy_compute`, then `identity`, `core_api`, `query`, and `worker` will have **zero controlled-degradation runs**, creating severe service-level class imbalance and preventing the classifier from learning how `critical`/`normal` services degrade.
3. **5 repetitions per scenario is too small for stratified group-aware train/val/test splitting:**
   - Splitting 5 runs per scenario into train/val/test leaves only 3 train, 1 validation, and 1 test run per scenario (extremely high variance in held-out evaluation and CV folds).

### 2.2 Approved / Recommended Experiment Configuration Matrix

**Phase A (30-run Qualification Baseline — 1 run per service-target / scenario configuration, or 5×6):**
Before launching a larger campaign, execute a **30-run baseline** (`6` scenarios × `5` repetitions, `60s` each, `policyMode="fixed"`) with **scenario-appropriate `users`/`spawnRate` and rotated `targetService`** across all 5 canonical services:

| Scenario | Duration (s) | Users | Spawn Rate | `targetService` Rotation (Across 5 Reps) | Degradation Timing | Expected Class Contribution |
|---|---:|---:|---:|---|---|---|
| `normal` | 60 | 5 | 2 | `null` (all 5 services) | None | Pure negative (healthy) baseline across all 5 services |
| `ramp_up` | 60 | 35 | 5 | `null` (all 5 services) | None | Transition from healthy to queue/saturation buildup (`worker`, `heavy_compute`, `core_api`) |
| `burst` | 60 | 60 | 20 | `null` (all 5 services) | None | Queueing (`429`/`503`), bucket depletion, and saturation spikes |
| `sustained_load` | 60 | 50 | 10 | `null` (all 5 services) | None | Prolonged saturation and elevated CPU/latency |
| `degraded_service` | 60 | 15 | 5 | Rep 1: `heavy_compute`, Rep 2: `worker`, Rep 3: `query`, Rep 4: `core_api`, Rep 5: `identity` | `degradeAfterSeconds: 15`, `degradeDurationSeconds: 30` (or `null` until stop; explicit `30s` captures pre/during/post!) | Balanced positive labels across **all 5 services** (`15–45s` degraded, `0–15s` & `45–60s` healthy) |
| `recovery` | 60 | 20 | 5 | Rep 1: `heavy_compute`, Rep 2: `worker`, Rep 3: `query`, Rep 4: `core_api`, Rep 5: `identity` | Default: `15.0s` delay (`25%`), `33.0s` duration (`55%`, ends at `48.0s` = `80%`) | Baseline (`0–15s`) -> degraded overload (`15–33s`) -> reduced degraded (`33–48s`) -> recovery (`48–60s`) |

> **Why `degradeDurationSeconds: 30` (or `null` on half) is noted:** Under `degraded_service`, `degradeAfterSeconds=15, degradeDurationSeconds=30` yields 15s pre-degradation (producing positive 5s-horizon labels in `10–15s` and negative labels in `0–10s`), 30s active degradation, and 15s post-restoration (useful negative/decay examples).

---

## 3. Repetition & Seed Strategy

- **Sequential execution:** Only one experiment may run at a time (`ActiveExperimentConflictError` HTTP `409`). Wait `2.0s` after each terminal state before starting the next run so `BufferedMetricPersistenceSink` (`flush_interval=1.0s`) and `GatewayRollingWindow` (`10.0s` window) settle cleanly.
  - *Note on `GatewayRollingWindow` carryover:* `GatewayRollingWindow` retains trailing `10.0s` entries in memory across consecutive runs in the same Gateway process. Either enforce a **10-second cool-down** between runs OR restart/wait `>= 10s` after high-load runs (`burst`, `sustained_load`) before `normal` runs so trailing overload entries do not bleed into the first 10s of the next experiment.
- **Deterministic Seed Scheme (Proposed):**
  Encode `(scenario_index, repetition_index)` deterministically, e.g., `seed = 1000 * scenario_idx + rep_idx` (e.g., `1001..1005` for `normal`, `2001..2005` for `ramp_up`, ..., `6001..6005` for `recovery`), and record `configuration: {"seed": seed, "collectionBatch": "m6_baseline_v1"}`.

---

## 4. Evidence Completeness Requirements (`BACKEND_SCHEMA.md`, `router.py`)

Every collected run **must** pass all of the following before inclusion in the M6 dataset:

1. `experiment.status == "completed"` (not `failed`, `cancelled`, or `incomplete`).
2. `results["completeness"]["evidenceComplete"] == True`.
3. `droppedCount == 0` and `rejectedCount == 0` and `lastPersistenceError is None`.
4. `staleSampleCount == 0` (or explicitly documented/excluded during M6 cleaning if transient).
5. `restorationStatus` is `"not_required"` (for non-degradation scenarios) or `"restored"` (for `degraded_service` / `recovery`).
6. All `5` canonical `serviceId`s are present with both `source="service"` and `source="gateway"` rows and `100%` `(experiment_id, service_id, observed_at)` pairing.

---

## 5. Expected Data Volume & Scale Estimates

### 5.1 Sampling & Pairing Assumptions
- **Cadence:** `1.0s` (`MonitoringCollector._interval_seconds = 1.0`).
- **Sources:** `2` raw rows per service per cycle (`source="service"` + `source="gateway"`), paired by `(experiment_id, service_id, observed_at)` into **`1` service-level observation** per service per second (`5` observations/sec across 5 services).
- **Effective duration:** A `60s` experiment typically records `~60–63` cycles (including `starting` -> `running` -> `stopping` collector ticks, as observed in M5.3 where a `30s` run yielded `34` cycles and a `20s` run yielded `23` cycles). Conservative lower-bound estimate uses `60` cycles/run.
- **Valid 5s-horizon labeled observations:** Under the canonical 5-second horizon (`t+1..t+5`), the **last 5 seconds** (`5` observations per service per run) cannot verify the full 5s future window and must be excluded (`~55` valid labeled observations per service per 60s run = `~275` labeled observations per 60s run).

### 5.2 Volume Table (60s Runs)

| Collection Scale | Runs (Reps × 6 Scenarios) | Raw DB Rows (`~600/run`) | Reconstructed Service-Level Obs (`~300/run`) | Valid Labeled Obs After 5s Horizon Exclusion (`~275/run`) | Approximate Runtime (incl. 10s cooldown) |
|---|---:|---:|---:|---:|---|
| **30 runs** | 30 (5 reps/scenario) | ~18,000 | ~9,000 | ~8,250 | ~35 min |
| **60 runs** | 60 (10 reps/scenario) | ~36,000 | ~18,000 | ~16,500 | ~70 min |
| **120 runs** | 120 (20 reps/scenario) | ~72,000 | ~36,000 | ~33,000 | ~2.3 hr |
| **180 runs** | 180 (30 reps/scenario) | ~108,000 | ~54,000 | ~49,500 | ~3.5 hr |

*(Note: A single 60s run produces `~600` raw rows, well under the `5,000`-row API limit; however, exporting an entire collection across multiple experiments must query **per experiment** or paginate by `serviceId` + `source` + `from`/`to`.)*

---

## 6. Dataset Scale, Coverage & Generalization Assessment (§7)

1. **Are 5 repetitions/scenario (30 runs) sufficient for group-aware CV + held-out test?**
   - **No for final generalization, yes for initial qualification.** With 5 runs/scenario, holding out 1–2 runs/scenario for final test leaves only 3–4 runs/scenario for 3- or 4-fold `GroupKFold` / `StratifiedGroupKFold`, and if `degraded_service` / `recovery` rotate across 5 services, each `(scenario, targetService)` pair has **only 1 run total** (impossible to put the same `(scenario, targetService)` in both train and held-out test!).
2. **Is 60s per run sufficient for scenario phases and 5s horizon?**
   - **Yes.** At 60s: `ramp_up` has 15s per stage; `burst` has 9s warm-up / 36s peak / 15s cool-down; `recovery` has 15s baseline / 18s degraded overload / 15s degraded step-down / 12s recovery; and 55/60 cycles (`91.7%`) retain a full 5s future horizon.
3. **Configurable variations supported without code changes:**
   - `users` (`1–1000`), `spawnRate` (`0.1–500`), `durationSeconds` (`1–3600`, `>=20` for `recovery`), `targetService`, `degradeAfterSeconds`, `degradeDurationSeconds`, and `configuration.seed`.
   - Service degradation intensity (`DEGRADED_EXTRA_LATENCY_MS`, `DEGRADED_ERROR_RATE`, `DEGRADED_CPU_FLOOR`) is configurable via env vars at `app.services.runner` startup, though keeping canonical defaults is recommended for baseline comparability.
4. **Canonical 5-feature representation across heterogeneous services:**
   - `identity` (80 RPS, sat 40, base 12ms) and `heavy_compute` (20 RPS, sat 8, base 110ms) have very different baseline operating regimes. A single shared model using only `[cpu, latencyMs, rps, errorRate, queueDepth]` may conflate healthy `heavy_compute` (110ms, 22% CPU) with early saturation on `identity` unless either: (a) service baseline/priority context or normalized ratios are evaluated in M6 feature engineering (within approved M6 experimentation, **without** altering the canonical 5-feature storage/API contract), or (b) per-service vs. shared model performance is explicitly compared in M6.
5. **Assessment of the 120-run (20 reps/scenario) planning proposal:**
   - **Practical and technically supported.** At 20 reps/scenario (120 runs, ~2.3 hours sequential), every `(degraded_service, targetService)` and `(recovery, targetService)` cell gets **4 independent runs** across all 5 services (`4 × 5 = 20`), enabling a clean **60% train (12 runs/scenario) / 20% validation (4 runs/scenario) / 20% untouched held-out test (4 runs/scenario)** split where **every scenario and every target service** is represented in train, validation, and held-out test with zero run-level or temporal leakage.
   - **Recommended evidence-based target:** Start with the **30-run qualification batch** to verify class balance, label counts, and zero data-integrity defects; then expand to **60–120 runs** (preferring **120 runs** if time permits) based on measured positive-label counts per service rather than assuming a fixed row count guarantees ML performance.

---

## 7. Supabase Export Procedure & Handoff to Data-Cleaning Teammate

### 7.1 Export Procedure (API-Based or Read-Only SQL)
- **Per-experiment API export (recommended for `< 500s` runs):**
  1. `GET /api/v1/experiments?policyMode=fixed&status=completed&limit=200`
  2. For each qualifying experiment, verify `GET /api/v1/experiments/{id}/results` has `completeness.evidenceComplete == true` and `restorationStatus in ("not_required", "restored")`.
  3. Fetch `GET /api/v1/experiments/{id}/metrics?limit=5000` and assert `completeness.truncated == false`. (If ever `true`, paginate by `serviceId` + `source` or `from`/`to` time windows.)
- **Pairing & Reconstruction Rule (D1 Option A):**
  - Join `source="service"` and `source="gateway"` rows on `(experiment_id, service_id, observed_at)`.
  - Canonical observation fields per `(experiment_id, service_id, observed_at)`:
    - `cpu`: from `service` row
    - `latencyMs`, `rps`, `errorRate`, `queueDepth`: from `gateway` row (per `MONITORING_INTERFACE_CONTRACT.md` D1 and `SERVICES_WORKLOAD_CONTRACT.md` §6)
    - `is_stale`: `service.is_stale or gateway.is_stale`

### 7.2 Handoff & Labeling Rules for Data-Cleaning / ML Teammate
1. **Target label (`degradation_within_5_seconds`):** At cycle `t` for `(experiment_id, service_id)`, examine the next `5` consecutive 1-second observations `t+1 .. t+5` **within the same `experiment_id` and `service_id`**.
   - Positive (`1`) if **within `t+1 .. t+5`** there exist 3 consecutive observations where `errorRate >= 0.05` **OR** 3 consecutive observations where `latencyMs >= 1000.0`.
   - Exclude rows where `< 5` future observations exist in the run, or where any observation in `t .. t+5` is missing, `is_stale == True`, has `null` `errorRate`/`latencyMs`, or has a timestamp gap `> 1.5s` (never treat missing/stale/discontinuous windows as healthy `0`).
2. **Leakage prevention:** Split strictly by `experiment_id` (group-aware split). Never split timestamps from the same experiment across train/validation/test.

---

## 8. Qualification-Run & Final Dataset Acceptance Criteria

| Criterion | Qualification (30 Runs) | Expanded Target (e.g., 120 Runs) |
|---|---|---|
| Independent completed runs | `30` (`5` per scenario, `policyMode="fixed"`) | `>= 60` (target `120`, `20` per scenario) |
| Evidence completeness | `100%` of included runs have `evidenceComplete=True`, `droppedCount=0`, `rejectedCount=0` | Same (`100%`) |
| Stale / missing rate | `< 1%` stale rows; `0` dropped/rejected; `>= 95%` 1 Hz cycle pairing | Same |
| Service & scenario coverage | All 5 services present in every run; all 5 services targeted at least once in `degraded_service` and `recovery` | All 5 services targeted `>= 4` times each in `degraded_service` and `recovery` |
| Valid labeled observations | Report exact count after 5s-horizon & null/stale exclusion | Report exact count (est. `~33,000` at 120 runs) |
| Class representation | Positive and negative labels present in **every** service and across both load-induced (`burst`/`sustained_load`) and controlled (`degraded_service`/`recovery`) scenarios | Sufficient positives (`>= 200` per service across independent runs) to support held-out evaluation |
| Held-out evaluation feasibility | Qualification only (check label yield & tune `users` if needed) | `>= 4` independent runs per scenario held out untouched for final test |

---

## 9. Risks & Limitations

- **GatewayRollingWindow 10s cross-run carryover:** Starting a new run immediately after a heavy run in the same Gateway process leaves up to 10s of prior completions in `GatewayRollingWindow`. Mitigation: enforce a `>= 10s` idle cooldown between runs.
- **Null warm-up rows:** The first `1–5s` of a run before a service completes its first request have `latencyMs=null`, `errorRate=null`, which must be excluded from labeling (already verified in M5.3).
- **Single-machine localhost contention:** Running 5 Uvicorn services + Gateway + Locust on one Windows host can introduce minor jitter under `users >= 60`; monitor `staleSampleCount` and `max_gap_s` during the 30-run qualification batch.
