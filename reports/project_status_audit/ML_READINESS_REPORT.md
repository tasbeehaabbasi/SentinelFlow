# SentinelFlow — M6 Machine Learning Readiness & Model Preparation Report

**Audit Date:** 2026-12-20  
**Audited Codebase:** `ML-Module` (`7c981c6`) — `ml/training/*`, `ml/evaluation/*`, `backend/app/predictor/*`, `backend/tests/predictor/*`  

> **Overall ML Readiness Verdict:**  
> **Code & Pipeline Architecture: READY (42/42 synthetic unit tests pass).**  
> **Dataset Readiness for ML Training: NOT READY (No real Core or Qualification datasets exist in the repository, and CSV ingestion/split alignment gaps remain).**

---

## 1. Twelve-Point M6 Machine Learning Readiness Inspection (Section 4)

| # | Checkpoint | Implementation Status | Decision / Governance Status | Detailed Audit Findings |
|---|---|---|---|---|
| **1** | **Target-label generation implementation** | **Implemented** (`ml/training/labels.py`) | Rule locked in `BACKEND_SCHEMA.md` §8 & `PRD.md` §6.1; not yet run on real CSVs | `generate_degradation_labels()` computes `label` (`1`/`0`/`pd.NA`), `has_sufficient_horizon`, `label_reason`, and `label_version` (`degradation-5s-v1`). Tested on synthetic fixtures (`test_labels.py`). |
| **2** | **Five-second prediction horizon** | **Implemented** | Locked (`DEFAULT_HORIZON_SECONDS = 5.0`) | Checks `(t, t + 5.0s]` within each `(experiment_id, service_id)` group. Trailing samples where `t + 5s > run_end` get `has_sufficient_horizon=False` and `label=pd.NA`, and are excluded from `training_df`. |
| **3** | **Degradation definition** | **Implemented** | Operational prototype default (`PRD.md` §6.1); calibration optional | Positive if `error_rate >= 0.05` OR `latency_ms >= 1000.0` (uses Gateway-side `error_rate` and `latency_ms` after two-row join). |
| **4** | **Three-consecutive-sample rule** | **Implemented** | Locked (`DEFAULT_CONSECUTIVE_SAMPLES = 3`) | `_check_consecutive_condition()` requires 3 consecutive valid samples meeting the threshold within `(t, t + 5s]`. Nulls and `is_stale=True` reset the streak. |
| **5** | **Gateway-side vs service-side measurements** | **Implemented per D1** | Proposed in `M0-DEC-04` (`M0_DECISION_REGISTER.md`), awaiting formal sign-off | `features.py` takes `cpu` from `source="service"` and `latency_ms`, `rps`, `error_rate`, `queue_depth` from `source="gateway"` per `MONITORING_INTERFACE_CONTRACT.md` D1. Note: `services/simulation.py` uses linear-interpolated p95 whereas `monitoring/rolling_window.py` uses nearest-rank p95 (`SERVICES_WORKLOAD_CONTRACT.md` §6). |
| **6** | **Sampling-gap tolerance** | **Implemented with Doc Discrepancy** | **Unresolved discrepancy** (`1.25s` vs `1.5s`) | `labels.py` requires step between consecutive future triggered samples in `[0.75s, 1.25s]` (`1.0 ± 0.25s`). However, `origin/develop:docs/M6_1_BASELINE_COLLECTION_PROTOCOL.md` §7.2 specifies excluding windows with gap `> 1.5s`. Also, `labels.py` only enforces step continuity between consecutive *triggered* samples, not rejecting a sample `t` if intermediate *non-triggered* seconds in `(t, t+5s]` were missing! |
| **7** | **Warmup treatment** | **Implicit Only** | **Needs team confirmation** | Rows where no requests have completed yet have `latency_ms=None`/`error_rate=None`, so `features_complete=False` drops them from `training_df`. However, early warmup rows *after* 1 completion (or with 10s rolling-window carryover from a prior run if cooldown `< 10s`) are **not** tagged or excluded. |
| **8** | **Zero-request window treatment** | **Implicit Only** | **Needs team confirmation** | When `gateway_sample_count == 0`, `GatewayRollingWindow` emits `rps=0.0`, `latency_ms=None`, `error_rate=None`. `features_complete=False` excludes these rows from `training_df` (never zero-filled). Note: this prevents the live `PredictorService` from scoring idle intervals (`status="unavailable"`). |
| **9** | **Feature columns** | **Implemented** | Locked (`CANONICAL_FEATURE_COLUMNS`) | Exact 5 features: `("cpu", "latency_ms", "rps", "error_rate", "queue_depth")` (`features-v1`). **Risk:** All 5 services share one feature vector despite baseline RPS ranging 20–100 and base latency 12–110ms; no service key/baseline normalization feature is included in `features-v1`. |
| **10** | **Potential data leakage** | **Well-mitigated in ML code; data-level risks remain** | Code follows `PRD.md` §6.2; CSV/collection edges need care | **Implemented safeguards:** `partition_held_out_runs()` reserves test runs *before* CV; `StandardScaler` fits inside `Pipeline` per training fold; `SVC` uses group-aware `CalibratedClassifierCV(cv=valid_inner_splits, ensemble=False)`; threshold selection uses dev OOF only. **Remaining risks:** (a) cross-run `GatewayRollingWindow` 10s carryover if runs ran `< 10s` apart; (b) `labels.py` checks gaps within future horizon but does not check if missing cycles in `(t, t+5]` caused a false-negative `0` when 3+ samples were absent. |
| **11** | **Experiment/run-based train-val-test splitting** | **Implemented** (`ml/training/splits.py`) | Code ready; **workbook `split` alignment missing** | `partition_held_out_runs()` and `create_group_cv_splits()` (`StratifiedGroupKFold` with `GroupKFold` fallback) keep every `experiment_id` wholly within one split/fold. However, `train.py` does not yet automatically read a pre-assigned `split` column (`train`/`val`/`test`) from an exported CSV. |
| **12** | **Qualification dataset separation** | **Not Implemented in `ml/training/`** | **Must be enforced before training** | `samples_to_dataframe()` and `build_dataset()` do not inspect or filter the `campaign` column (`qualification` vs `core` vs `challenge`). If a combined export were passed in, qualification runs could accidentally enter `core` training/test splits unless filtered upstream. |

### Subtle Labeling Edge Case Found in `ml/training/labels.py`
In `labels.py` L169–220, if sample `t` has `t + 5s <= run_end_ns`, `has_sufficient_horizon` is set to `True` even if **all 5 intermediate timestamps `t+1..t+5` are missing** (e.g., due to collector outage or disabled service), which would assign `label = 0` ("negative") instead of excluding the window! `M6_1_BASELINE_COLLECTION_PROTOCOL.md` §7.2 explicitly warns: *"Exclude rows where `< 5` future observations exist in the run, or where any observation in `t .. t+5` is missing, `is_stale == True`, has `null` `errorRate`/`latencyMs`, or has a timestamp gap `> 1.5s` (never treat missing/stale/discontinuous windows as healthy `0`)."* Right now, `labels.py` resets streaks on missing/stale/null samples (preventing false positives) but **can emit false negatives (`label = 0`) when future observations in `(t, t+5]` are missing/stale/null**!

---

## 2. ML Model Preparation Status (Section 5)

### A. Status of the Five Approved Candidate Models (`ml/training/models.py`)

| Candidate Model | Key in Code | scikit-learn Estimator | Scaling in Pipeline | Probability Calibration | Tuning Grid Defined | Real-Data Training Status |
|---|---|---|---|---|---|---|
| **Logistic Regression (Baseline)** | `logistic_regression` | `LogisticRegression` | `StandardScaler` inside `Pipeline` | Native `predict_proba` | 4 configs (`C` ∈ {0.1, 1.0}, `class_weight` ∈ {None, `"balanced"`}) | **Not trained on real data** (synthetic unit tests only) |
| **Decision Tree** | `decision_tree` | `DecisionTreeClassifier` | None (tree-based) | Native `predict_proba` | 4 configs (`max_depth` ∈ {3, 5, None}, `min_samples_leaf`, `class_weight`) | **Not trained on real data** |
| **Random Forest** | `random_forest` | `RandomForestClassifier` | None (tree-based) | Native `predict_proba` | 4 configs (`n_estimators` ∈ {50, 100}, `max_depth`, `class_weight`) | **Not trained on real data** |
| **Support Vector Machine** | `svc` | `SVC` | `StandardScaler` inside `Pipeline` | Group-aware `CalibratedClassifierCV(method="sigmoid", cv=valid_inner_splits, ensemble=False)` | 4 configs (`C` ∈ {0.5, 1.0}, `kernel` ∈ {`"rbf"`, `"linear"`}, `class_weight`) | **Not trained on real data** |
| **Gradient Boosting** | `gradient_boosting` | `GradientBoostingClassifier` | None (tree-based) | Native `predict_proba` | 4 configs (`n_estimators` ∈ {50, 100}, `learning_rate` ∈ {0.05, 0.1}, `max_depth` ∈ {2, 3}) | **Not trained on real data** |

### B. ML Infrastructure Checklist

| Component | Status | Evidence / Location | Gaps & Notes |
|---|---|---|---|
| **Feature engineering** | **Implemented (v1)** | `ml/training/features.py` | Joins `service` (`cpu`) + `gateway` (`latency_ms`, `rps`, `error_rate`, `queue_depth`). Drops CSV metadata columns (`campaign`, `split`, `scenario_key`, `service_key`). |
| **Label generation** | **Implemented** | `ml/training/labels.py` | 5s horizon, 3-consecutive rule. Needs fix/decision for missing/stale future frames producing `0` instead of `NA`. |
| **Preprocessing pipeline** | **Implemented** | `ml/training/models.py` | Fold-isolated `StandardScaler` for `logistic_regression` & `svc`; no zero-filling. |
| **Model training scripts** | **Library Ready; No CLI / Runner** | `ml/training/train.py` | `run_training_pipeline()` works end-to-end in Python, **but there is no CLI entrypoint (`__main__` or script in `scripts/`) to load real CSV/DB data and run training**. |
| **Hyperparameter tuning** | **Implemented** | `ml/training/train.py::_evaluate_candidate_cv()` | Exhaustive grid over `spec.param_grid` (4 configs per candidate) scored on dev OOF `(F2, recall, -brier)`. |
| **Cross-validation** | **Implemented** | `ml/training/splits.py` | `StratifiedGroupKFold` (default `n_splits=5`) with `GroupKFold` fallback, grouped strictly by `experiment_id`. |
| **Evaluation metrics** | **Partially Implemented** | `ml/evaluation/metrics.py` | Computes `accuracy`, `precision`, `recall`, `f1`, `brier_score`, `calibration_bins`, `inference_latency_ms`. |
| **Confusion matrix** | **Implemented** | `ml/evaluation/metrics.py` | Returns explicit `tp`, `fp`, `tn`, `fn`, `false_negatives` via `confusion_matrix(..., labels=[0, 1])`. |
| **Precision / Recall / F1** | **Implemented** | `ml/evaluation/metrics.py` | Computed per CV fold, pooled OOF, and held-out set, plus threshold tuning (`select_validation_threshold` via F2). |
| **ROC-AUC** | **MISSING** | `ml/evaluation/metrics.py` | `roc_auc_score` is **not imported or computed** anywhere in `ml/evaluation/metrics.py` or `report.py`. |
| **Model serialization** | **Implemented (No Real Artifact Yet)** | `ml/training/train.py::export_artifact_bundle()` | Saves `model.joblib`, `manifest.json`, `evaluation_report.json`, `evaluation_report.md`. Currently `ml/artifacts/` has **only `.gitkeep`**. |
| **Prediction API (`PredictorService`)** | **Implemented Offline; No HTTP Route** | `backend/app/predictor/{contracts.py,service.py}` | Validates inputs, enforces `<= 3.0s` staleness & `<= 1.0s` future tolerance, returns `PredictionResult` (`available`/`unavailable`/`failed`). **No `/api/v1/predictions/*` endpoint exists**. |
| **Model integration with SentinelFlow** | **MISSING** | `backend/app/main.py`, `supabase/migrations/` | `PredictorService` is **not instantiated in `main.py`**, not called by `MonitoringCollector` or a control loop, not persisted (`docs/PROPOSED_PREDICTIONS_SCHEMA.md` is a design note only, not a SQL migration), and not consumed by any Adaptive Controller. |
