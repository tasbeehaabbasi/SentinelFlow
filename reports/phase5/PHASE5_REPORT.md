# SentinelFlow Phase 5 — Locust Experimentation Report

**Verdict:** PHASE 5 COMPLETE — ALL EXPERIMENTS VERIFIED

**Execution date:** 2026-12-23

**Automatic Gateway enforcement:** Disabled

**Environment:** Windows, `.venv` Python, local loopback services, isolated file/in-memory experiment harness

## 1. Implementation summary

Phase 5 uses the existing approved Locust workload operations and experiment lifecycle. Locust traffic targeted only the Gateway `/gateway/{serviceKey}/{downstreamPath}` routes. The managed runner now:

- Confirms Locust startup and requires the shared Locust epoch.
- Writes `--csv` and `--csv-full-history` evidence by experiment UUID.
- Uses a 3-second workload request timeout.
- Cleans up child processes through existing lifecycle shutdown paths.

The Phase 5 harness provides isolated experiment, metric, prediction, and control-event repositories without live Supabase access or automatic enforcement.

## 2. Files created or modified

- [locustfile.py](../../backend/load_testing/locustfile.py)
- [runner.py](../../backend/app/monitoring/runner.py)
- [main.py](../../backend/app/main.py)
- [router.py](../../backend/app/monitoring/router.py)
- [run_phase5_experiments.py](../../backend/scripts/run_phase5_experiments.py)
- [consolidate_phase5_report.py](../../backend/scripts/consolidate_phase5_report.py)
- [phase5_gateway_harness.py](../../backend/scripts/phase5_gateway_harness.py)
- [README.md](../../backend/load_testing/README.md)
- [test_locust_runner.py](../../backend/tests/monitoring/test_locust_runner.py)
- [test_multiprocess_smoke.py](../../backend/tests/monitoring/test_multiprocess_smoke.py)
- [test_locustfile.py](../../backend/tests/load_testing/test_locustfile.py)

## 3. Execution instructions

From `backend`:

```powershell
$env:SENTINELFLOW_INTERNAL_CONTROL_SECRET = "<shared-random-secret>"
$env:SENTINELFLOW_PHASE5_STATE_FILE = "..\reports\phase5\phase5_state.json"
$env:SENTINELFLOW_LOCUST_CSV_DIR = "..\reports\phase5\locust"
$env:SENTINELFLOW_ADAPTIVE_ENFORCEMENT_ENABLED = "false"

..\.venv\Scripts\python.exe -m app.services.runner
```

In a second terminal:

```powershell
$env:SENTINELFLOW_INTERNAL_CONTROL_SECRET = "<shared-random-secret>"
$env:SENTINELFLOW_PHASE5_STATE_FILE = "..\reports\phase5\phase5_state.json"
$env:SENTINELFLOW_LOCUST_CSV_DIR = "..\reports\phase5\locust"
$env:SENTINELFLOW_ADAPTIVE_ENFORCEMENT_ENABLED = "false"

..\.venv\Scripts\python.exe -m uvicorn scripts.phase5_gateway_harness:app --host 127.0.0.1 --port 8000
```

In a third terminal:

```powershell
Set-Location backend
..\.venv\Scripts\python.exe scripts\run_phase5_experiments.py `
  --gateway-url http://127.0.0.1:8000 `
  --output-dir ..\reports\phase5
```

## 4. Scenario configurations and actual results

| Scenario | Policy mode | Users | Spawn rate | Duration | Locust requests | Successful | Failed | RPS | Median ms | p95 ms | p99 ms | Result |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Baseline / normal | Fixed | 5 | 1.0/s | 30s | 120 | 120 | 0 | 3.997 | 42 | 130 | 150 | Completed |
| Gradual load / ramp_up | Adaptive | 20 | 5.0/s | 40s | 822 | 822 | 0 | 20.288 | 50 | 150 | 230 | Completed |
| Sustained high load | Adaptive | 30 | 5.0/s | 30s | 1,473 | 1,462 | 11 | 42.367 | 140 | 2,100 | 5,100 | Completed |
| Service degradation / heavy_compute | Adaptive | 20 | 5.0/s | 30s | 593 | 593 | 0 | 19.555 | 95 | 1,600 | 2,000 | Completed |
| Recovery | Adaptive | 20 | 4.0/s | 40s | 583 | 583 | 0 | 14.516 | 59 | 1,400 | 1,600 | Completed |
| Isolation experiment A | Fixed | 5 | 1.0/s | 20s | 75 | 75 | 0 | 3.603 | 56 | 290 | 768 | Completed |
| Isolation experiment B | Fixed | 5 | 1.0/s | 20s | 75 | 75 | 0 | 3.795 | 52 | 140 | 169 | Completed |

The sustained-load CSV recorded 11 Locust contract failures. The visible CSV failures were missing or mismatched `X-Request-ID` response-header failures, not a complete claim of admission/throttling behavior.

## 5. Five-service routing verification

All approved workload routes returned HTTP 200 and matched the sent and returned `X-Request-ID`:

- `identity`: `POST /gateway/identity/verify`
- `core_api`: `POST /gateway/core_api/process`
- `query`: `GET /gateway/query/search`
- `worker`: `POST /gateway/worker/jobs`
- `heavy_compute`: `POST /gateway/heavy_compute/compute`

## 6. Monitoring, ML, and controller evidence

Every scenario completed with `evidenceComplete=true`, zero stale samples, zero dropped records, and zero rejected metric records.

| Scenario | Available predictions | Unavailable predictions | Failed predictions | Proposed control events | Applied / rejected / failed |
|---|---:|---:|---:|---:|---|
| Baseline | 129 | 46 | 0 | 0 | 0 / 0 / 0 |
| Gradual load | 185 | 50 | 0 | 235 | 0 / 0 / 0 |
| Sustained load | 125 | 55 | 0 | 180 | 0 / 0 / 0 |
| Service degradation | 120 | 50 | 0 | 170 | 0 / 0 / 0 |
| Recovery | 175 | 50 | 0 | 224 | 0 / 0 / 0 |

Unavailable predictions were not treated as negative predictions. The model version recorded by every available result was:

`sf-degradation-gradient_boosting-f888a052b6-calibrated-sigmoid-81fd296c9e`

## 7. Measured CPU, latency, RPS, error rate, and queue depth

| Scenario | Avg CPU | Max CPU | Avg Gateway latency ms | Max Gateway latency ms | Avg Gateway RPS | Max Gateway RPS | Avg Gateway error ratio | Max queue depth |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Baseline | 13.466 | 29.0 | 76.662 | 155.751 | 0.568 | 1.7 | 0.005132 | 0 |
| Gradual load | 13.858 | 29.0 | 100.702 | 289.735 | 2.891 | 9.8 | 0.000882 | 0 |
| Sustained load | 14.934 | 43.0 | 1,020.395 | 4,716.202 | 7.180 | 29.2 | 0.003178 | 0 |
| Service degradation | 25.356 | 100.0 | 396.140 | 2,165.541 | 3.041 | 10.1 | 0.047173 | 0 |
| Recovery | 17.744 | 100.0 | 243.360 | 1,664.392 | 2.468 | 8.1 | 0.031581 | 0 |

The measured queue depth remained zero in these runs; no scenario exceeded an observed queue depth sufficient to demonstrate queue build-up. This is a limitation of the actual workload and environment, not evidence that the queue implementation was bypassed.

## 8. Proposal-only behavior

The live harness health state confirmed:

- `enforcementEnabled=false`
- `enforcementActive=false`
- `automaticEnforcement=false`
- No REDUCE or RECOVER proposal was applied.
- No control event reported `applied`.
- Fixed baseline and isolation experiments produced no adaptive policy events.

## 9. Experiment isolation

Isolation experiment IDs differed:

- Experiment A: `eb8b18fd-d89e-4767-8c31-83bd49212cc6`
- Experiment B: `a259c245-606a-4634-a1a8-e0eb53e56508`

Both completed without stale evidence or incomplete samples. Prediction, metric, and control-event records remained associated with their separate experiment IDs.

## 10. Database and migration verification

The live migrations were **not applied**. `psql` and Docker were unavailable in the environment, so no isolated PostgreSQL migration server could be created.

Verified locally:

- Migration 0001 existing experiment/metric schema.
- Migration 0002 prediction evidence and deduplication constraints.
- Migration 0003 control-event/policy-state schema.
- Migration 0004 logical prediction de-duplication index.
- Repository and prediction/control-event serialization tests.

Live Supabase execution and the migration 0004 live-database constraint remain environment blockers.

## 11. Test and verification results

- Final full backend suite: **747 passed, 1 skipped**.
- Focused Locust runner tests and locustfile tests passed.
- Real multiprocess recovery smoke test passed.
- Early-exit startup test passed 10/10 stress executions.
- Python compilation passed.

## 12. Saved evidence

- Consolidated report JSON: [20261223T115816Z/phase5_report.json](./20261223T115816Z/phase5_report.json)
- Per-scenario JSON: [20261223T115816Z](./20261223T115816Z/)
- Locust CSV files: [locust](./locust/)
- File-backed experiment state: [phase5_state.json](./phase5_state.json)

## 13. Remaining limitations

- Live Supabase migrations were not applied.
- Queue depth remained 0 in all captured runs, so queue saturation was not demonstrated as a measured state.
- The sustained-load Locust run reported 11 `X-Request-ID` contract failures.
- Existing 8000–8005 loopback processes may need cleanup before repeating the same external harness commands.
- Automatic enforcement remains disabled by governance and environment configuration.
