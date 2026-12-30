# SentinelFlow Integration Handoff

## Checkpoint

B1–B3 are implemented and B4 offline integration verification is complete.
Phase A5 remains **DEFERRED — IMPLEMENTATION COMPLETE, RUNTIME VERIFICATION PENDING**.
The integration branch contains uncommitted work. No live database or operational
experiment was used for B4.

## Completed integration

- Normal-mode service list, service detail and overview GETs use existing
  repositories. The overview includes gateway-acknowledged policy snapshots
  when the live traffic manager is available. Service readiness remains unknown
  without an independent check.
- The Services page reads persisted configuration where available. Existing
  dashboards retain their layout and navigation.
- Prediction history follows bounded offset pages in stable ID-tiebroken order.
  Repeated IDs cause a retryable error. Concurrent inserts can still change an
  offset-based result set.
- Controller visibility uses gateway health, acknowledged active policy
  snapshots and recorded control events. Missing enforcement flags, evaluation
  timing and cooldown state remain unknown. Read-only mode does not request
  live policy snapshots.
- Comparison validation checks fixed/adaptive modes, scenario, traffic,
  configured and recorded duration, recorded service profiles and complete
  loaded evidence. Mismatches and missing evidence are explained. Comparative
  deltas and charts require a compatible pair; individual run details remain
  available.

## Verification

B4 focused offline checks passed.

| Check | Result |
|---|---|
| Backend read views, prediction repository and prediction API | 14 passed |
| Frontend historical API, comparison, controller, services, overview and simulation tests | 31 passed |
| Production TypeScript and Vite build | Passed, existing chunk-size warning |

The tests use isolated repositories and mocked frontend responses. They check
overview and service policy consistency, prediction ordering and pagination,
controller status and read-only behavior, comparison validation, and navigation
and constellation structure. The simulated browser environment emits existing
canvas and React act warnings.

Earlier B1/B2 verification recorded 809 isolated backend tests passed, one
skipped, 49 loopback HTTP tests passed and 30 frontend tests passed. B3 recorded
11 focused tests passed. These are prior runs, not B4 live verification.

## Limitations and deferred work

- The service and overview GETs are outside the read-only gateway allowlist.
  Service PATCH remains unimplemented.
- Standard runs do not record service-profile snapshots. Local comparison
  validation therefore marks them unverified. Recognized configuration
  snapshots are not independently verified runtime measurements.
- Comparison metrics currently load up to 1,000 samples per run. A larger
  result remains incomplete for comparison when the loaded count differs from
  the recorded total.
- Persistent comparisons and WebSockets remain deferred. REST polling continues.
- Live controller enforcement, operational experiments and actual service
  connectivity remain unverified in this phase.
- The existing privilege verifier may reject the reported executable
  SECURITY DEFINER event-trigger function. Inspect its catalog metadata
  read-only if startup rejects it. Keep permissions and RLS intact.

## Resume Phase A5 only after separate approval

1. Have the authorized administrator inject the dedicated read-only URL into a
   fresh gateway process using the approved secret provider. Never use the
   writable URL as a fallback.
2. Launch in read-only mode with adaptive enforcement disabled. Verify the
   dedicated session identity, effective privileges and active RLS for all
   six required tables.
3. Verify health, historical GETs, mutation and workload rejection, and
   read-only transaction behavior across connection reuse.
4. Record actual results before declaring A5 complete. Operational experiments
   and enforcement require separate authorization.
