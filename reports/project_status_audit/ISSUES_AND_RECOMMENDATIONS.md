# SentinelFlow — Problems, Risks, Blockers & Recommended Action Plan

**Audit Date:** 2026-12-20  
**Scope:** Confirmed issues, architectural/data/ML risks, and ordered next steps (audit-only; no files altered).

---

## 1. Problems, Risks, and Blockers Register (Section 8)

> **Distinction:** **Confirmed Problems** are directly observed facts in the repository/environment; **Possible Risks** are credible failure modes inferred from code inspection or missing evidence.

| ID | Problem / Risk | Classification | Evidence | Impact | Priority | Recommended Action |
|---|---|---|---|---|---|---|
| **P-01** | **Physical M6 datasets & cleaning files are missing from repository** | **Confirmed Problem** | No raw datasets, `clean_m6.py`, `core_paired.csv`, `core_run_table.csv`, Qualification datasets, `cleaning_report.md`, or `validation_results.json` exist in `SentinelFlow/` or in Git history (`ml/data/` has `.gitkeep` only). | M6 cleaning and real ML model training cannot be verified or executed from this repository. | **Critical (P0)** | Locate external dataset/cleaning files from the data-cleaning owner or execute `collection/orchestrator.py` + `exporter.py` (from `origin/develop`) to generate and version raw/cleaned datasets. |
| **P-02** | **Severe branch divergence between `ML-Module` and `origin/develop`** | **Confirmed Problem** | `ML-Module` (`7c981c6`) branched from `1d5436a`, missing 16 commits on `origin/develop` (`f990cc7`: `router.py`, `lifecycle.py`, `degradation.py`, `runner.py`, `scenarios.py`, `collection/*`, updated `errors.py`, `main.py` lifespan). Meanwhile `origin/develop` lacks `ml/` and `app/predictor/`. | Gateway error codes conflict (`ROUTE_NOT_FOUND` vs `INVALID_ROUTE`), `ML-Module` cannot run M5 scenarios/exports, and `develop` cannot run ML. | **Critical (P0)** | Reconcile and merge `origin/develop` into `ML-Module` (preserving `origin/develop`'s approved Gateway error catalogue and `main.py` wiring alongside `ml/` and `app/predictor/`). |
| **P-03** | **No trained ML model artifact & no real-data training CLI** | **Confirmed Problem** | `ml/artifacts/` contains only `.gitkeep`; `ml/training/train.py` has no CLI entrypoint or CSV loader for `core_paired.csv` / `exporter.py` CSVs. | `PredictorService` cannot run in production/demo mode; no real ML evaluation metrics exist. | **Critical (P0)** | Add a verified dataset loader/CLI (`scripts/` or `ml/training/`) once real cleaned data is available, run candidate comparison, and export a versioned artifact. |
| **P-04** | **Adaptive Controller (M7) completely unimplemented** | **Confirmed Problem** | `backend/app/controller/` and `backend/tests/controller/` contain only `.gitkeep`. | The **Decide** step of `Observe → Predict → Decide → Enforce → Evaluate` does not exist; adaptive-mode experiments cannot run. | **High (P1)** | Implement M7 controller module, cooldown/bounds/recovery state machine, `policy_states` + `control_events` persistence, and controller unit/integration tests after M6 model is ready. |
| **P-05** | **Frontend Dashboard (M8) completely unimplemented** | **Confirmed Problem** | `frontend/src/*` and `frontend/public/` contain only `.gitkeep`; no `package.json` or UI code exists. | No visual dashboard, live WebSocket updates, or fixed-vs-adaptive UI comparisons exist. | **High (P1)** | Initialize React + TypeScript + Vite + Tailwind + Recharts app and implement missing backend `/api/v1/*` and WebSocket `/api/v1/events` routes. |
| **P-06** | **Live Supabase database & schema migrations `0002+` unverified/missing** | **Confirmed Problem** | No `.env` / `DATABASE_URL` in workspace; `0001_monitoring_core_tables.sql` has never been verified against live Supabase here; `predictions`, `policy_states`, `control_events`, `experiment_comparisons` tables have no SQL migrations (`PROPOSED_PREDICTIONS_SCHEMA.md` is a note only). | Persistence of ML predictions, policy changes, control events, and comparisons cannot work end-to-end yet. | **High (P1)** | Verify `0001` against live Supabase (`verify_0001.sql`), then author and apply `0002` migration for `predictions`, `policy_states`, `control_events`, and `experiment_comparisons`. |
| **P-07** | **ROC-AUC metric missing from `ml/evaluation/metrics.py`** | **Confirmed Problem** | Read-only inspection of `ml/evaluation/metrics.py` L1–273 confirms `roc_auc_score` is absent. | Required M6 evaluation audit metric (ROC-AUC) is missing from candidate comparison reports. | **Medium (P2)** | Add `roc_auc` (guarded when only one class is present in a fold) to `ClassificationMetrics`, `compute_classification_metrics()`, `aggregate_fold_metrics()`, and `report.py`. |
| **P-08** | **`ML-Module` has broken `locustfile.py` and missing `locust` in `.venv`** | **Confirmed Problem** | `backend/load_testing/locustfile.py` L19 `return` makes L21–60 unreachable; `pip list` in `.venv` shows `locust` is not installed. | Load testing cannot execute from `ML-Module` until `origin/develop` is merged and `locust` is installed. | **High (P1)** | Fixed by merging `origin/develop` (which contains `scenarios.py` and fixed `locustfile.py`) and installing `locust`. |
| **P-09** | **M0 Governance Sign-off and Packet Tracer (M9) pending** | **Confirmed Problem** | `origin/develop:docs/decisions/M0_DECISION_REGISTER.md` marks all M0 decisions `PROPOSED — awaiting team/project authorization`; `packet-tracer/screenshots/` contains only `.gitkeep`. | Formal M0 closure and CN networking demonstration are incomplete. | **Medium (P2)** | Obtain team sign-off on `M0_DECISION_REGISTER.md` and create/document Packet Tracer topology separately. |
| **R-01** | **CSV boolean string parsing bug in `ml/training/features.py`** | **Possible Risk** | `features.py` L287 uses `bool(raw_is_stale)`; `exporter.py` writes `"true"`/`"false"`. If `pd.read_csv()` yields string `"false"`, `bool("false")` evaluates to `True`. | All rows loaded from CSV could erroneously be marked `is_stale=True` and discarded as `usable_rows=0`. | **High (P1)** | Replace `bool(raw_is_stale)` with explicit string-aware parsing (`"true"`/`"1"` vs `"false"`/`"0"`). |
| **R-02** | **False-negative `label=0` when future cycles in `(t, t+5s]` are missing/stale** | **Possible Risk** | `ml/training/labels.py` L173–220 only checks `t + 5s <= run_end_ns`; missing/stale intermediate frames break positive streaks instead of marking `label=pd.NA` (unlike `M6_1_BASELINE_COLLECTION_PROTOCOL.md` §7.2). | Degraded windows interrupted by 1–2 missing/stale cycles could be mislabeled as healthy `0`. | **High (P1)** | Confirm with team and update `labels.py` so windows lacking complete valid samples across `(t, t+5s]` (or exceeding gap tolerance) are excluded (`pd.NA`). |
| **R-03** | **Gap-tolerance mismatch (`1.25s` in `labels.py` vs `1.5s` in `M6_1` protocol)** | **Confirmed Discrepancy / Risk** | `labels.py` L28 sets `step_tolerance_seconds=0.25` (max step `1.25s`); `M6_1_BASELINE_COLLECTION_PROTOCOL.md` §7.2 states `> 1.5s`. | Inconsistent exclusion thresholds between collection docs and ML labeler. | **Medium (P2)** | Align `step_tolerance_seconds` and `M6_1` protocol doc by team decision. |
| **R-04** | **Unfiltered `campaign`/`split` columns & cross-run rolling-window carryover** | **Possible Risk** | `features.py` drops `campaign`/`split`; `GatewayRollingWindow` retains trailing 10s entries across consecutive runs if cooldown `< 10s`. | Qualification runs could leak into Core splits, or warmup seconds could carry prior-run latency/error rates. | **High (P1)** | Filter `campaign == "core"` explicitly, honor workbook `test` split for `held_out_experiment_ids`, and enforce/tag warmup & cooldown boundaries. |
| **R-05** | **Cross-service scale heterogeneity with single 5-feature vector** | **Possible Risk** | Baseline RPS spans `20` (`heavy_compute`) to `100` (`query`), base latency `12ms` to `110ms`; model sees only raw 5 metrics. | A shared classifier may confuse healthy `heavy_compute` latency with early saturation on `identity`. | **Medium (P2)** | Evaluate per-service error analysis during M6 model comparison; document whether `features-v1` suffices or requires approved feature/model adjustments. |
| **R-06** | **Async/socket tests unverified in current sandbox environment** | **Confirmed Limitation** | 230 async/socket tests in `tests/{monitoring,services,gateway}` hung or failed on loopback sockets in Windows sandbox (`test_port_in_use_detects_listening_socket` failed). | Async/HTTP/DB tests on `ML-Module` remain unverified in this audit session. | **Medium (P2)** | Run full `pytest -v` in an unsandboxed local PowerShell terminal after branch merge. |

---

## 2. Ordered Action Plan (Section 9)

### Phase 0 — Repository Reconciliation & M6 Data Recovery (Prerequisites)

1. **Task: Locate / Recover Missing M6 Datasets & `clean_m6.py` (or Run Collection Campaign)**
   - **Why necessary:** No raw or cleaned datasets exist in the repo; ML cannot be trained on real data without them.
   - **Files involved:** `ml/data/`, `backend/collection/{orchestrator.py,exporter.py}` (on `origin/develop`), external cleaning deliverables (`core_paired.csv`, `core_run_table.csv`, `clean_m6.py`, `validation_results.json`).
   - **Prerequisites:** Team check with data-collection/cleaning owner.
   - **Expected result:** Verified raw + cleaned Core and Qualification datasets placed in `ml/data/` (or documented local path) with `SHA256SUMS.txt` and `validation_results.json`.
   - **Verification method:** Inspect row/run counts, `SHA256SUMS.txt`, and `evidenceComplete=True` across runs.
   - **Priority:** **P0 (Immediate Blocker)**.

2. **Task: Merge `origin/develop` into `ML-Module` (Unify Codebase)**
   - **Why necessary:** Combines M4/M5 lifecycle, `collection/`, `router.py`, and updated Gateway error catalogue with `ml/` and `app/predictor/`.
   - **Files involved:** `backend/app/main.py`, `backend/app/gateway/{errors,config,pipeline,routing}.py`, `backend/app/monitoring/*`, `backend/load_testing/*`, `backend/pyproject.toml`.
   - **Prerequisites:** Commit/preserve audit reports or clean branch state.
   - **Expected result:** Single unified branch passing all Gateway, Services, Monitoring, Collection, and Predictor tests.
   - **Verification method:** Run full `pytest -v` from `backend/` in local unsandboxed PowerShell.
   - **Priority:** **P0 (Immediate Blocker)**.

---

### Phase 1 — Ordered M6 Activities (Decision Freeze → Preparation → Training → Evaluation)

3. **Task 1 (M6): Confirm the Degradation-Label Definition**
   - **Why necessary:** Verify team sign-off on `error_rate >= 0.05` or `latency_ms >= 1000.0` for 3 consecutive samples within `(t, t+5s]` and decide whether missing/stale future frames inside `(t, t+5s]` must force `label = pd.NA` instead of `0`.
   - **Files involved:** `ml/training/labels.py`, `backend/tests/predictor/test_labels.py`, `docs/M6_1_BASELINE_COLLECTION_PROTOCOL.md`, `docs/decisions/M0_DECISION_REGISTER.md`.
   - **Prerequisites:** Task 1–2 complete.
   - **Expected result:** Unambiguous, team-approved labeling rule and matching unit tests.
   - **Verification method:** Run `pytest tests/predictor/test_labels.py -v` and inspect label distribution on real Core data.
   - **Priority:** **P0**.

4. **Task 2 (M6): Decide Between Gateway-Side and Service-Side Measurements**
   - **Why necessary:** Formally ratify `M0-DEC-04` (D1 Option A: `cpu` from `service`, `latencyMs`/`rps`/`errorRate`/`queueDepth` from `gateway`) and note the nearest-rank vs linear-interpolation p95 difference.
   - **Files involved:** `docs/decisions/M0_DECISION_REGISTER.md`, `docs/MONITORING_INTERFACE_CONTRACT.md`, `ml/training/features.py`.
   - **Prerequisites:** None.
   - **Expected result:** Signed-off feature provenance specification (`features-v1`).
   - **Verification method:** Verify `extract_feature_matrix()` matches D1 columns (`cpu` service, 4 gateway metrics).
   - **Priority:** **P0**.

5. **Task 3 (M6): Confirm Sampling-Gap Handling**
   - **Why necessary:** Resolve the `1.25s` (`labels.py`) vs `1.5s` (`M6_1_BASELINE_COLLECTION_PROTOCOL.md`) discrepancy and define gap behavior across `(t, t+5s]`.
   - **Files involved:** `ml/training/labels.py`, `docs/M6_1_BASELINE_COLLECTION_PROTOCOL.md`, `backend/tests/predictor/test_labels.py`.
   - **Prerequisites:** Task 3 (label definition).
   - **Expected result:** Consistent `step_tolerance_seconds` across docs and code.
   - **Verification method:** Unit test verifying gap exclusion at the agreed threshold.
   - **Priority:** **P1**.

6. **Task 4 (M6): Finalize Warmup and Zero-Request Treatment**
   - **Why necessary:** Decide how early-run warmup rows (first 1–10s, especially if rolling-window carryover occurred) and `sample_count == 0` rows (`latency_ms=None`, `error_rate=None`, `rps=0.0`) are treated in training vs live inference.
   - **Files involved:** `ml/training/dataset.py`, `ml/training/features.py`, `backend/app/predictor/service.py`.
   - **Prerequisites:** Inspect actual real Core/Qualification dataset warmup & zero-request counts.
   - **Expected result:** Explicit documented rules for warmup and idle windows with diagnostic counts in `DatasetQualityReport`.
   - **Verification method:** Audit `DatasetQualityReport.excluded_counts` on Qualification and Core runs.
   - **Priority:** **P1**.

7. **Task 5 (M6): Prepare Leakage-Safe Features & Real-Data Loader**
   - **Why necessary:** Add safe CSV/Parquet loading (fixing the `bool("false")` `isStale` bug), filter `campaign == "core"` (isolating `qualification`), and pass the workbook's `test` runs as `held_out_experiment_ids` to `TrainingConfig`.
   - **Files involved:** `ml/training/features.py`, `ml/training/dataset.py`, `ml/training/splits.py`, `backend/tests/predictor/test_features_and_join.py`.
   - **Prerequisites:** Tasks 3–6 and real dataset availability.
   - **Expected result:** Reproducible dataset builder that ingests real Core CSVs with zero run/campaign/split leakage.
   - **Verification method:** Assert disjoint `experiment_id` sets across train, validation folds, and held-out test, and `campaign == "core"` only.
   - **Priority:** **P1**.

8. **Task 6 (M6): Generate Labels on Real Core Dataset**
   - **Why necessary:** Produce versioned labeled training/dev/test frames from cleaned Core data.
   - **Files involved:** `ml/training/dataset.py`, `ml/training/labels.py`, `ml/data/` (versioned output).
   - **Prerequisites:** Tasks 3–7.
   - **Expected result:** Versioned labeled dataset with class-balance and per-service/per-scenario coverage report.
   - **Verification method:** Inspect `DatasetQualityReport` (`positive`, `negative`, `positive_rate`, `per_experiment_summary`, `warnings`).
   - **Priority:** **P1**.

9. **Task 7 (M6): Validate Labels**
   - **Why necessary:** Ensure labels align with actual scenario timelines (e.g., `degraded_service` / `recovery` windows, `burst` overload) and contain zero horizon/stale/gap leakage.
   - **Files involved:** Validation script / notebook or pytest check against real dataset.
   - **Prerequisites:** Task 8.
   - **Expected result:** Verified spot-checks confirming positive labels precede degradation by `1–5s`, trailing 5s rows are excluded, and `normal` runs behave as expected.
   - **Verification method:** Automated sanity checks + manual timeline inspection on sample `experiment_id`s.
   - **Priority:** **P1**.

10. **Task 8 (M6): Train Logistic Regression Baseline**
    - **Why necessary:** Establish the mandatory baseline (`PRD.md` §6.2) with run-aware CV and training-fold `StandardScaler`.
    - **Files involved:** `ml/training/train.py`, `ml/evaluation/metrics.py` (after adding `roc_auc_score`).
    - **Prerequisites:** Tasks 8–9 + adding `roc_auc` to `ml/evaluation/metrics.py`.
    - **Expected result:** Reproducible baseline CV metrics (accuracy, precision, recall, F1, ROC-AUC, TP/FP/TN/FN, Brier score, inference latency).
    - **Verification method:** Inspect `evaluation_report.json` / `.md` for `logistic_regression`.
    - **Priority:** **P1**.

11. **Task 9 (M6): Compare All Five Approved Models**
    - **Why necessary:** Fairly compare Logistic Regression, Decision Tree, Random Forest, SVM (group-calibrated), and Gradient Boosting on identical run-aware CV folds and tuning budgets, selecting a winner based on recall/FN review, F1, precision, calibration, and latency.
    - **Files involved:** `ml/training/train.py`, `ml/training/models.py`, `ml/evaluation/report.py`, `ml/artifacts/`.
    - **Prerequisites:** Task 10.
    - **Expected result:** Candidate comparison table (`evaluation_report.md`/`.json`) and selected pipeline + validation-tuned threshold.
    - **Verification method:** Verify all 5 candidates completed identical `GroupCVPlan` folds with zero fold leakage.
    - **Priority:** **P1**.

12. **Task 10 (M6): Evaluate Final Model Once on Untouched Test Split**
    - **Why necessary:** Produce unbiased generalization evidence (`PRD.md` §6.2) without re-tuning on held-out runs.
    - **Files involved:** `ml/training/train.py`, `ml/artifacts/<model_version>/{model.joblib,manifest.json,evaluation_report.json,evaluation_report.md}`.
    - **Prerequisites:** Task 11 (model & threshold locked).
    - **Expected result:** Final held-out metrics, confusion matrix, limitations disclosed, and registered artifact ready for `PredictorService`.
    - **Verification method:** Load exported bundle in `PredictorService(artifact_dir=...)` and verify `is_ready == True` and valid predictions.
    - **Priority:** **P1**.

---

### Phase 2 — Post-M6 Integration & Remaining Milestones (M7–M10)

13. **Task (M6 Integration + DB):** Wire `PredictorService` into `backend/app/main.py`, add `0002` SQL migration (`predictions`, `policy_states`, `control_events`, `experiment_comparisons`), and implement `/api/v1/predictions/*`. (**Priority: P1**)
14. **Task (M7):** Implement `backend/app/controller/` (thresholds `0.30`/`0.45`/`0.70`, 25%–100% bounds, 5s cooldown, 10-sample recovery, stale/unavailable hold, Gateway `apply_policy_proposal` integration, and full controller tests). (**Priority: P1**)
15. **Task (M8):** Implement missing backend REST/WS endpoints (`/api/v1/overview`, `/api/v1/services*`, `/api/v1/policies/*`, `/api/v1/control-events`, `/api/v1/comparisons*`, WS `/api/v1/events`) and build the React + TypeScript + Vite + Tailwind + Recharts frontend with Vitest tests. (**Priority: P2**)
16. **Task (M9–M10):** Run fixed vs adaptive comparison experiments, create Cisco Packet Tracer topology & documentation under `packet-tracer/`, run full regression/E2E suite, and compile final academic handoff evidence. (**Priority: P2**)
