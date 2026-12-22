# SentinelFlow — M6 Data Engineering Audit

**Audit Date:** 2026-12-20  
**Repository Branch:** `ML-Module` (`7c981c6`), cross-checked read-only against `origin/develop` (`f990cc7`) and `origin/Monitoring` (`45ee280`)  
**Priority:** Highest-priority audit section  

> **Critical Verified Finding (Read First):**  
> None of the external raw/cleaned M6 dataset files or cleaning scripts named in the audit checklist — specifically **Core raw dataset**, **Qualification raw dataset**, **`clean_m6.py`**, **`core_paired.csv`**, **`core_run_table.csv`**, **Qualification cleaned equivalents**, **`cleaning_report.md`**, or **`validation_results.json`** — **exist anywhere in the repository (`SentinelFlow/`) or anywhere in Git history** (`git rev-list --all --objects` returned zero matches).  
>
> Consequently, row counts, missing-value counts, run distributions, and checksums of those physical CSV/JSON files **cannot be verified** from this repository. This audit documents **(1)** the exact status of those missing external artifacts and **(2)** a complete line-by-line audit of the **actual M6 data-engineering, collection, export, joining, labeling, and validation code** that *does* exist in the repository across `ML-Module` and `origin/develop`.

---

## 1. Inventory of M6 Data-Engineering Artifacts in Repository

| Expected / Relevant Artifact | Present on `ML-Module`? | Present on `origin/develop`? | Actual Location & Verified State |
|---|---|---|---|
| **Core Raw Dataset** (CSV/JSONL) | **No** | **No** | Absent from workspace and Git history (`ml/data/` has only `.gitkeep`) |
| **Qualification Raw Dataset** | **No** | **No** | Absent from workspace and Git history |
| **`clean_m6.py`** | **No** | **No** | Does not exist anywhere in repository or Git history |
| **`core_paired.csv` / `core_run_table.csv`** | **No** | **No** | Does not exist anywhere in repository or Git history |
| **Qualification Cleaned Equivalents** | **No** | **No** | Does not exist anywhere in repository or Git history |
| **`cleaning_report.md` / `validation_results.json`** | **No** | **No** | Does not exist anywhere in repository or Git history |
| **M6 Experiment Design Matrix** | No | **Yes** | `SentinelFlow_M6_Experiment_Design.xlsx` (49,558 bytes on `origin/develop`, unmerged into `ML-Module`) |
| **Collection Protocol Doc** | No | **Yes** | `docs/M6_1_BASELINE_COLLECTION_PROTOCOL.md` (201 lines on `origin/develop`) |
| **Collection Orchestrator** | No | **Yes** | `backend/collection/orchestrator.py` (1,366 lines) + `manifest.sample.json` |
| **Raw Dataset Exporter & SHA-256** | No | **Yes** | `backend/collection/exporter.py` (819 lines) |
| **Sample Joiner & Feature Matrix** | **Yes** | No | `ml/training/features.py` (548 lines) |
| **5s Degradation Labeler** | **Yes** | No | `ml/training/labels.py` (226 lines) |
| **Dataset Builder & Quality Report** | **Yes** | No | `ml/training/dataset.py` (277 lines) |

---

## 2. Raw Dataset Audit (Section 3.A)

### Physical Datasets
- **Core dataset location:** **Missing from repository** (expected under `ml/data/` or `backend/exports/`, neither of which contains data files; `ml/data/` holds only `.gitkeep`).
- **Qualification dataset location:** **Missing from repository**.
- **Number of runs & records (actual):** **Unverifiable** because no exported CSV/JSONL/Parquet files exist in the repo.
- **Excluded runs & manifest files (actual):** Only `backend/collection/manifest.sample.json` exists on `origin/develop` as a schema example. Notably, `backend/collection/exporter.py` L36–39 hardcodes `MANUALLY_RECONCILED_CORE_RUNS = {"C-04-03-1-01": "c6955ed9-28c7-4ba1-81b8-115dd7d25444", "C-06-04-1-02": "733e9eee-da8c-4796-aca1-b5e08372ec0e"}`, which is circumstantial evidence that collection runs were executed on another machine/directory outside this repository, though the exported files themselves are not here.

### Expected Raw Export Schema (Verified in `origin/develop:backend/collection/exporter.py` & `docs/M6_1_BASELINE_COLLECTION_PROTOCOL.md`)
- **Planned / Designed Scale (from protocol docs, unverified on disk):**
  - Qualification campaign: 30 runs (`6` scenarios × `5` reps, `60s` each, `~18,000` raw rows estimated).
  - Core campaign: referenced as up to `310` runs in `backend/collection/README.md` (with `120`–`180` runs also analyzed in `M6_1_BASELINE_COLLECTION_PROTOCOL.md`).
- **Raw Export Formats Defined by `exporter.py`:** CSV (`METRIC_CSV_COLUMNS`, 24 columns) + JSONL + run manifest CSV (`RUN_MANIFEST_CSV_COLUMNS`, 27 columns) + `SHA256SUMS.txt`.
- **Available Raw Metric CSV Columns (`METRIC_CSV_COLUMNS` in `exporter.py` L43–68):**
  `campaign`, `run_id`, `workbook_run_id`, `experiment_id`, `split`, `run_order`, `scenario_key`, `target_service`, `collection_batch`, `export_classification`, `service_key`, `serviceId`, `source`, `observedAt`, `windowStart`, `windowEnd`, `cpu`, `latencyMs`, `rps`, `errorRate`, `queueDepth`, `sampleCount`, `isStale`, `metadata`.
- **Dataset Split Information:** `exporter.py` preserves a `split` column from the design workbook (`train` / `val` / `test` or similar) and `campaign` (`qualification`, `core`, `challenge`), though no actual split counts can be verified without the files.

---

## 3. Data Cleaning Audit (Section 3.B)

Because **`clean_m6.py` is absent**, no external cleaning script could be audited. Instead, we audited the **in-repo data normalization, joining, and filtering pipeline** implemented in `ml/training/features.py`, `ml/training/labels.py`, and `ml/training/dataset.py` (on `ML-Module`):

| Cleaning / Normalization Step | Implemented? | Exact Implementation & Behavior (`ml/training/`) | Potential Gap / Left Unchanged |
|---|---|---|---|
| **Timestamp conversion** | **Yes** | `_parse_utc_timestamp()` (`features.py` L105–130) parses ISO-8601 strings / `datetime` / `pd.Timestamp`, **rejects naive timestamps** (`ValueError`), and converts all timestamps to UTC (`datetime64[ns, UTC]`). | Verified in `test_features_and_join.py`. |
| **Numeric data conversion** | **Yes** | `_to_optional_float()` & `_to_optional_int()` (`features.py` L146–168) convert numeric fields, **reject booleans** and `Inf`/`NaN` strings/non-integers (`ValueError`), and store `queue_depth`/`sample_count` as nullable `Int64`. | `extract_feature_matrix()` converts `Int64` `queue_depth` to `float64` (`NaN` preserved) for scikit-learn. |
| **Boolean conversion** | **Partial / Risk** | `features.py` L286–287: `is_stale = False if raw_is_stale is None or pd.isna(raw_is_stale) else bool(raw_is_stale)`. | **Confirmed Risk:** If raw CSV (`exporter.py` writes `"false"`/`"true"`) is loaded via `pd.read_csv()` as string `"false"`, Python `bool("false")` evaluates to **`True`**! |
| **Metadata extraction** | **Yes** | `_parse_metadata()` (`features.py` L133–143) parses dict or JSON string; extracts `metadata['cycle_at']` (recording `cycle_at_source` = `metadata_cycle_at` vs `observed_at_fallback`) and `metadata['unavailable_reason']`. | Does **not** extract `metadata['service_observed_at']` or other custom keys. |
| **Service & gateway record pairing** | **Yes** | `join_monitoring_samples()` (`features.py` L364–528) performs an **outer merge** on `(experiment_id, service_id, cycle_at)`: `service` supplies `cpu`; `gateway` supplies `latency_ms`, `rps`, `error_rate`, `queue_depth`. Sets `has_service_row`, `has_gateway_row`, `is_paired`, `is_stale = service_is_stale \| gateway_is_stale`. | Outer join preserves unpaired rows in `all_rows`; `dataset.py` filters `training_df` via `features_complete`. Note: `exporter.py` CSVs also carry `campaign`, `split`, `scenario_key`, `target_service`, which `samples_to_dataframe()` currently **drops**. |
| **Missing-value handling** | **Yes** | Missing values remain `NaN` / `pd.NA`; **never zero-filled**. `features_complete` (`features.py` L494–496) requires `is_paired & ~is_stale & all 5 features notna()`. | Intentionally left un-imputed (`NaN` rows excluded from `training_df`, retained in `all_rows`). |
| **Duplicate detection** | **Yes** | `_deduplicate_side()` (`features.py` L336–347) checks duplicates on `(experiment_id, service_id, cycle_at)` per `source`; supports `on_duplicate="keep_last"` (default) or `"raise"`, counting `duplicate_rows_collapsed`. | Verified in `test_features_and_join.py`. |
| **Sampling gaps** | **Yes (in labeling)** | `labels.py` L88–92 & L123–124: consecutive streaks in the 5s horizon require `0.75s <= (ts_j - prev_ts) <= 1.25s` (`expected_step_seconds=1.0`, `step_tolerance_seconds=0.25`). Larger gaps reset streaks. | **Discrepancy:** `docs/M6_1_BASELINE_COLLECTION_PROTOCOL.md` §7.2 states gap `> 1.5s`, whereas `labels.py` implements `> 1.25s` (`1.0 + 0.25`). Also, `labels.py` checks gaps within `future_times`, not backward-looking feature continuity. |
| **Warmup identification** | **Implicit only** | No explicit `is_warmup` column exists. Initial warmup rows where no request completed yet have `latency_ms=None, error_rate=None`, so `features_complete == False` excludes them from `training_df`. | **Gap:** Warmup rows that *do* have 1+ completions (or carryover from a previous run in `GatewayRollingWindow`) are **not** tagged or excluded. |
| **No-request windows** | **Implicit only** | When `sample_count == 0`, `GatewayRollingWindow` sets `rps=0.0`, `latency_ms=None`, `error_rate=None`. `features_complete == False` excludes them from `training_df`, and `labels.py` treats `NaN` as non-triggered (breaks streak). | No explicit `is_no_request_window` flag or exclusion-reason breakdown for `sample_count == 0` vs `service` unavailable. |
| **Outlier handling** | **Left unchanged** | No winsorization, clipping, or outlier removal is performed in `ml/training/`. | Upstream `validator.py` rejects physically invalid ranges (`cpu` outside 0–100, negative `latency_ms`/`rps`/`queue_depth`, `error_rate` outside 0–1). |
| **Raw-data preservation** | **Yes** | `DatasetBuildResult.all_rows` retains all joined rows (including unpaired, stale, null, and insufficient-horizon rows); `exporter.py` is strictly read-only and generates `SHA256SUMS.txt`. | Verified in `test_dataset.py`. |

---

## 4. Validation Audit (Section 3.C)

- **External Validation Reports / JSON Results:** `validation_results.json` and `cleaning_report.md` **do not exist** in the repository.
- **In-Repo Validation & Audit Reports:** `ml/training/dataset.py::DatasetQualityReport` computes structured per-run and overall diagnostics (`excluded_counts`, `feature_missing_counts`, `feature_missing_rates`, `class_distribution`, `per_experiment_summary`, `warnings`).
- **Independently Verified Tests (Executed in This Audit Session):**
  - `backend/tests/predictor/test_features_and_join.py`: **4 passed** (canonical feature ordering, `cycle_at` vs `observed_at` pairing, unpaired/stale/null preservation, duplicate detection & input validation).
  - `backend/tests/predictor/test_labels.py`: **4 passed** (3-consecutive rule for error/latency, boundary exclusion of `t+6`, gap/stale/null streak resets, cross-experiment & cross-service isolation).
  - `backend/tests/predictor/test_dataset.py`: **2 passed** (`build_dataset` filtering without zero-filling, `DatasetQualityReport` counts, empty/single-run warnings).
  - `backend/tests/predictor/test_splits_and_pipelines.py`: **6 passed**.
  - `backend/tests/predictor/test_evaluation_metrics.py`: **3 passed**.
  - `backend/tests/predictor/test_predictor_service.py`: **23 passed** (including parametrized cases).
  - **Total verified passing in `tests/predictor/`:** **42 / 42 tests passed in 18.30s** (all using synthetic fixtures).
- **Unverified Collection Tests (Exist on `origin/develop` Only):**
  - `backend/tests/collection/test_exporter.py` and `test_orchestrator.py` exist on `origin/develop` (not on `ML-Module`) and were **not executed**.
- **Checksum Verification:** `exporter.py::generate_sha256_sums()` is implemented on `origin/develop` to write `SHA256SUMS.txt`, but **no exported dataset or `SHA256SUMS.txt` exists in the repo to verify**.

---

## 5. Cleaned Dataset Structure Audit (Section 3.D)

Because **`core_paired.csv`**, **`core_run_table.csv`**, **Qualification cleaned equivalents**, **`cleaning_report.md`**, **`validation_results.json`**, and **`clean_m6.py`** are **not present in the repository**, we cannot report actual row/column counts, missing-value counts, unique run counts, or train/validation/test distributions of any real collected dataset.

Instead, below is the exact **schema produced by `ml/training/dataset.py::build_dataset()`** (when given monitoring sample records):

### `DatasetBuildResult.all_rows` / `training_df` Schema (29 Columns)
1. **Identifiers & Timestamps:** `experiment_id` (`object`), `service_id` (`object`), `cycle_at` (`datetime64[ns, UTC]`), `cycle_at_source` (`object`), `service_observed_at` (`datetime64[ns, UTC]`), `gateway_observed_at` (`datetime64[ns, UTC]`), `service_window_start`, `service_window_end`, `gateway_window_start`, `gateway_window_end` (all `datetime64[ns, UTC]`).
2. **Canonical 5 Features:** `cpu` (`float64`), `latency_ms` (`float64`), `rps` (`float64`), `error_rate` (`float64`), `queue_depth` (`Int64`).
3. **Diagnostic & Quality Flags:** `service_sample_count` (`Int64`), `gateway_sample_count` (`Int64`), `service_is_stale` (`boolean`), `gateway_is_stale` (`boolean`), `is_stale` (`bool`), `has_service_row` (`bool`), `has_gateway_row` (`bool`), `is_paired` (`bool`), `unavailable_reason` (`object`), `features_complete` (`bool`).
4. **Labeling & Usability Columns (added by `labels.py` & `dataset.py`):** `label` (`Int64`), `has_sufficient_horizon` (`bool`), `label_reason` (`object`), `label_version` (`object`), `usable_for_training` (`bool`).

### Potential Data-Quality Concerns Identified in Code Review
1. **Physical data absent:** No real run evidence exists in `ml/data/` or `backend/exports/`.
2. **Workbook metadata dropped on ingestion:** `samples_to_dataframe()` drops `campaign`, `split`, `scenario_key`, `target_service`, and `service_key` present in `exporter.py` CSVs.
3. **CSV boolean coercion hazard:** `"false"` parsed as `str` from CSV becomes `True` in `bool(raw_is_stale)`.
4. **Rolling-window carryover risk:** Unless a `>= 10s` cooldown was enforced before every run (or Gateway restarted), the first `1–10s` of a run can inherit trailing requests from the prior run.
