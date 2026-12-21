"""Versioned ML dataset builder and data-quality reporting."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

import pandas as pd

from ml.training.features import (
    CANONICAL_API_FEATURE_NAMES,
    CANONICAL_FEATURE_COLUMNS,
    FEATURE_SPEC_VERSION,
    JoinDiagnostics,
    extract_feature_matrix,
    join_monitoring_samples,
)
from ml.training.labels import LabelConfig, generate_degradation_labels


CORE_CAMPAIGN = "core"
CORE_SPLITS: frozenset[str] = frozenset({"train", "validation", "test"})
DEFAULT_CORE_DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "core"

_CORE_LONG_REQUIRED_COLUMNS = frozenset(
    {
        "campaign", "run_id", "experiment_id", "split", "source", "service_id",
        "observed_at", "cycle_at", "cpu", "latency_ms", "rps", "error_rate",
        "queue_depth", "sample_count", "is_stale", "has_requests", "latency_status",
        "error_rate_status", "cpu_applicable", "queue_applicable", "after_gap", "in_warmup",
    }
)
_CORE_PAIRED_REQUIRED_COLUMNS = frozenset(
    {
        "campaign", "run_id", "experiment_id", "split", "service_id", "cycle_at",
        "after_gap", "in_warmup", "cpu_svc", "latency_ms_gw", "rps_gw",
        "error_rate_gw", "queue_depth_gw", "is_stale_svc", "is_stale_gw",
        "observed_at_svc", "observed_at_gw",
    }
)
_CORE_RUN_TABLE_REQUIRED_COLUMNS = frozenset(
    {"run_id", "campaign", "experiment_id", "split", "started_at", "completed_at"}
)


@dataclass(frozen=True)
class CoreDatasetLoad:
    """Validated, unmodified frames from the committed Core dataset files."""

    data_dir: Path
    long_samples: pd.DataFrame
    paired_samples: pd.DataFrame
    run_table: pd.DataFrame


@dataclass(frozen=True)
class ExperimentRunSummary:
    """Per-experiment class balance and data-quality summary."""

    experiment_id: str
    total_rows: int
    usable_rows: int
    positive_count: int
    negative_count: int
    stale_count: int
    unpaired_count: int
    services_present: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "experiment_id": self.experiment_id,
            "total_rows": self.total_rows,
            "usable_rows": self.usable_rows,
            "positive_count": self.positive_count,
            "negative_count": self.negative_count,
            "stale_count": self.stale_count,
            "unpaired_count": self.unpaired_count,
            "services_present": list(self.services_present),
        }


@dataclass(frozen=True)
class DatasetQualityReport:
    """Audit report for joined, labeled, and usable training data."""

    dataset_version: str
    feature_spec_version: str
    label_spec_version: str
    feature_columns: tuple[str, ...]
    api_feature_columns: tuple[str, ...]
    label_config: dict[str, Any]
    dataset_provenance: str | None
    join_diagnostics: JoinDiagnostics
    total_joined_rows: int
    usable_rows: int
    excluded_counts: dict[str, int]
    label_reason_counts: dict[str, int]
    feature_missing_counts: dict[str, int]
    feature_missing_rates: dict[str, float]
    class_distribution: dict[str, Any]
    per_experiment_summary: tuple[ExperimentRunSummary, ...]
    warnings: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "dataset_version": self.dataset_version,
            "feature_spec_version": self.feature_spec_version,
            "label_spec_version": self.label_spec_version,
            "feature_columns": list(self.feature_columns),
            "api_feature_columns": list(self.api_feature_columns),
            "label_config": dict(self.label_config),
            "dataset_provenance": self.dataset_provenance,
            "join_diagnostics": self.join_diagnostics.to_dict(),
            "total_joined_rows": self.total_joined_rows,
            "usable_rows": self.usable_rows,
            "excluded_counts": dict(self.excluded_counts),
            "label_reason_counts": dict(self.label_reason_counts),
            "feature_missing_counts": dict(self.feature_missing_counts),
            "feature_missing_rates": dict(self.feature_missing_rates),
            "class_distribution": dict(self.class_distribution),
            "per_experiment_summary": [item.to_dict() for item in self.per_experiment_summary],
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class DatasetBuildResult:
    """Complete dataset output including audit rows, clean training rows, and quality report."""

    all_rows: pd.DataFrame
    training_df: pd.DataFrame
    quality_report: DatasetQualityReport


def _compute_dataset_version(
    *,
    feature_spec_version: str,
    label_cfg: LabelConfig,
    training_df: pd.DataFrame,
    dataset_tag: str | None,
) -> str:
    exp_ids = sorted(training_df["experiment_id"].dropna().astype(str).unique().tolist())
    pos_count = int((training_df["label"] == 1).sum()) if not training_df.empty else 0
    neg_count = int((training_df["label"] == 0).sum()) if not training_df.empty else 0
    fingerprint_payload = json.dumps(
        {
            "feature_spec": feature_spec_version,
            "label_cfg": label_cfg.to_dict(),
            "experiments": exp_ids,
            "rows": len(training_df),
            "pos": pos_count,
            "neg": neg_count,
            "tag": dataset_tag,
        },
        sort_keys=True,
    )
    digest = hashlib.sha256(fingerprint_payload.encode("utf-8")).hexdigest()[:10]
    prefix = f"{dataset_tag}-" if dataset_tag else ""
    return f"{prefix}{feature_spec_version}+{label_cfg.label_version}-{digest}"


def _require_columns(frame: pd.DataFrame, required: frozenset[str], *, file_name: str) -> None:
    missing = sorted(required.difference(frame.columns))
    if missing:
        raise ValueError(f"{file_name} is missing required columns: {missing}")


def _require_non_null(frame: pd.DataFrame, columns: tuple[str, ...], *, file_name: str) -> None:
    missing_counts = {column: int(frame[column].isna().sum()) for column in columns}
    invalid = {column: count for column, count in missing_counts.items() if count > 0}
    if invalid:
        raise ValueError(f"{file_name} has null required identifiers/timestamps: {invalid}")


def _validate_uuid_column(frame: pd.DataFrame, column: str, *, file_name: str) -> None:
    invalid: list[str] = []
    for value in frame[column].dropna().astype(str):
        try:
            UUID(value)
        except (TypeError, ValueError, AttributeError):
            invalid.append(value)
            if len(invalid) >= 3:
                break
    if invalid:
        raise ValueError(f"{file_name}.{column} contains non-UUID value(s): {invalid}")


def _validate_utc_timestamp_column(frame: pd.DataFrame, column: str, *, file_name: str) -> None:
    dtype = frame[column].dtype
    if not isinstance(dtype, pd.DatetimeTZDtype):
        raise ValueError(f"{file_name}.{column} must be a timezone-aware timestamp column, got {dtype}")
    if str(dtype.tz).upper() != "UTC":
        raise ValueError(f"{file_name}.{column} must be UTC, got {dtype.tz}")


def _validate_core_provenance(frame: pd.DataFrame, *, file_name: str) -> None:
    campaign_values = set(frame["campaign"].dropna().astype(str))
    if frame["campaign"].isna().any() or campaign_values != {CORE_CAMPAIGN}:
        raise ValueError(
            f"{file_name} is not an authorized Core-only dataset; expected campaign={{'core'}}, "
            f"got {sorted(campaign_values)!r}"
        )
    split_values = set(frame["split"].dropna().astype(str))
    if frame["split"].isna().any() or not split_values.issubset(CORE_SPLITS):
        raise ValueError(
            f"{file_name} has invalid committed split values {sorted(split_values)!r}; "
            f"expected a subset of {sorted(CORE_SPLITS)!r}"
        )


def _validate_experiment_split_mapping(
    frame: pd.DataFrame,
    *,
    file_name: str,
) -> pd.DataFrame:
    mapping = frame[["experiment_id", "split"]].drop_duplicates()
    duplicates = mapping["experiment_id"].duplicated(keep=False)
    if duplicates.any():
        bad_ids = sorted(mapping.loc[duplicates, "experiment_id"].astype(str).unique().tolist())[:5]
        raise ValueError(
            f"{file_name} assigns experiment(s) to more than one committed split: {bad_ids}"
        )
    return mapping.sort_values("experiment_id", kind="mergesort").reset_index(drop=True)


def load_committed_core_dataset(data_dir: Path | str | None = None) -> CoreDatasetLoad:
    """Read and validate committed Core Parquet/CSV files without altering their values.

    Missing metrics are deliberately permitted and left nullable. Only structural,
    identifier, timestamp, provenance, and split invariants are enforced here.
    """
    root = Path(data_dir) if data_dir is not None else DEFAULT_CORE_DATA_DIR
    long_path = root / "core_long_clean.parquet"
    paired_path = root / "core_paired.parquet"
    runs_path = root / "core_run_table.csv"
    absent = [str(path) for path in (long_path, paired_path, runs_path) if not path.is_file()]
    if absent:
        raise FileNotFoundError(f"Committed Core dataset file(s) not found: {absent}")

    try:
        long_samples = pd.read_parquet(long_path, engine="pyarrow")
        paired_samples = pd.read_parquet(paired_path, engine="pyarrow")
    except ImportError as exc:
        raise RuntimeError(
            "Core Parquet loading requires pyarrow; install the project's ML dependency extra."
        ) from exc
    run_table = pd.read_csv(runs_path)

    _require_columns(long_samples, _CORE_LONG_REQUIRED_COLUMNS, file_name=long_path.name)
    _require_columns(paired_samples, _CORE_PAIRED_REQUIRED_COLUMNS, file_name=paired_path.name)
    _require_columns(run_table, _CORE_RUN_TABLE_REQUIRED_COLUMNS, file_name=runs_path.name)
    if long_samples.empty or paired_samples.empty or run_table.empty:
        raise ValueError("Committed Core dataset files must not be empty")

    for frame, file_name in (
        (long_samples, long_path.name),
        (paired_samples, paired_path.name),
        (run_table, runs_path.name),
    ):
        _validate_core_provenance(frame, file_name=file_name)
        _require_non_null(frame, ("run_id", "experiment_id", "split"), file_name=file_name)
        _validate_uuid_column(frame, "experiment_id", file_name=file_name)

    _require_non_null(
        long_samples, ("service_id", "observed_at", "cycle_at", "source"), file_name=long_path.name
    )
    _require_non_null(
        paired_samples, ("service_id", "cycle_at", "observed_at_svc", "observed_at_gw"), file_name=paired_path.name
    )
    _validate_uuid_column(long_samples, "service_id", file_name=long_path.name)
    _validate_uuid_column(paired_samples, "service_id", file_name=paired_path.name)
    for frame, file_name, columns in (
        (long_samples, long_path.name, ("observed_at", "cycle_at")),
        (paired_samples, paired_path.name, ("cycle_at", "observed_at_svc", "observed_at_gw")),
    ):
        for column in columns:
            _validate_utc_timestamp_column(frame, column, file_name=file_name)

    source_values = set(long_samples["source"].dropna().astype(str))
    if source_values != {"service", "gateway"}:
        raise ValueError(
            f"{long_path.name}.source must contain exactly service and gateway rows, got {sorted(source_values)!r}"
        )
    for frame, file_name, columns in (
        (long_samples, long_path.name, ("is_stale", "after_gap", "in_warmup")),
        (paired_samples, paired_path.name, ("after_gap", "in_warmup", "is_stale_svc", "is_stale_gw")),
    ):
        non_boolean = [column for column in columns if not pd.api.types.is_bool_dtype(frame[column])]
        if non_boolean:
            raise ValueError(f"{file_name} has non-boolean cleaner metadata columns: {non_boolean}")

    long_dupes = long_samples.duplicated(
        subset=["experiment_id", "service_id", "source", "cycle_at"]
    )
    paired_dupes = paired_samples.duplicated(subset=["experiment_id", "service_id", "cycle_at"])
    if long_dupes.any() or paired_dupes.any():
        raise ValueError(
            "Committed Core data contains duplicate monitoring join keys: "
            f"long={int(long_dupes.sum())}, paired={int(paired_dupes.sum())}"
        )

    mappings = [
        _validate_experiment_split_mapping(long_samples, file_name=long_path.name),
        _validate_experiment_split_mapping(paired_samples, file_name=paired_path.name),
        _validate_experiment_split_mapping(run_table, file_name=runs_path.name),
    ]
    reference = mappings[0]
    for mapping, file_name in zip(mappings[1:], (paired_path.name, runs_path.name), strict=True):
        if not reference.equals(mapping):
            raise ValueError(
                f"Committed split/provenance mapping in {file_name} does not match {long_path.name}"
            )

    return CoreDatasetLoad(
        data_dir=root,
        long_samples=long_samples,
        paired_samples=paired_samples,
        run_table=run_table,
    )


def build_dataset(
    samples: Iterable[Any] | pd.DataFrame,
    *,
    label_config: LabelConfig | None = None,
    dataset_tag: str | None = None,
    on_duplicate: str = "keep_last",
    expected_campaign: str | None = None,
    allowed_splits: frozenset[str] | None = None,
) -> DatasetBuildResult:
    """Join monitoring samples, compute 5s labels, filter usable rows, and audit quality."""
    cfg = label_config or LabelConfig()
    joined = join_monitoring_samples(samples, on_duplicate=on_duplicate)
    labeled_df = generate_degradation_labels(joined.frame, config=cfg)

    if expected_campaign is not None:
        if "campaign" not in labeled_df.columns:
            raise ValueError("Dataset is missing required campaign provenance")
        campaigns = set(labeled_df["campaign"].dropna().astype(str))
        if labeled_df["campaign"].isna().any() or campaigns != {expected_campaign}:
            raise ValueError(
                f"Dataset provenance must be exactly {expected_campaign!r}; got {sorted(campaigns)!r}"
            )
    if allowed_splits is not None:
        if "split" not in labeled_df.columns:
            raise ValueError("Dataset is missing committed split assignments")
        split_values = set(labeled_df["split"].dropna().astype(str))
        if labeled_df["split"].isna().any() or not split_values.issubset(allowed_splits):
            raise ValueError(
                f"Dataset has invalid split assignments {sorted(split_values)!r}; "
                f"expected a subset of {sorted(allowed_splits)!r}"
            )

    has_keys = labeled_df["experiment_id"].notna() & labeled_df["service_id"].notna()
    has_label = labeled_df["label"].notna()
    is_warmup = labeled_df["in_warmup"].fillna(False).astype("bool")
    usable_mask = has_keys & has_label & labeled_df["features_complete"] & ~is_warmup

    labeled_df["usable_for_training"] = usable_mask.astype("bool")
    training_df = labeled_df.loc[usable_mask].copy().reset_index(drop=True)

    total_rows = len(labeled_df)
    usable_rows = len(training_df)

    excluded_counts = {
        "missing_keys": int((~has_keys).sum()),
        "warmup": int(is_warmup.sum()),
        "insufficient_horizon": int((has_keys & ~labeled_df["has_sufficient_horizon"]).sum()),
        "incomplete_future_evidence": int(
            (has_keys & labeled_df["has_sufficient_horizon"] & ~has_label).sum()
        ),
        "unpaired": int((~labeled_df["is_paired"]).sum()),
        "stale": int(labeled_df["is_stale"].sum()),
        "missing_features": int(
            (
                labeled_df["cpu"].isna()
                | labeled_df["latency_ms"].isna()
                | labeled_df["rps"].isna()
                | labeled_df["error_rate"].isna()
                | labeled_df["queue_depth"].isna()
            ).sum()
        ),
        "total_excluded": total_rows - usable_rows,
    }
    label_reason_counts = {
        str(reason): int(count)
        for reason, count in labeled_df["label_reason"].value_counts(dropna=False).items()
    }

    missing_counts = {
        col: int(labeled_df[col].isna().sum()) for col in CANONICAL_FEATURE_COLUMNS
    }
    missing_rates = {
        col: (missing_counts[col] / total_rows if total_rows > 0 else 0.0)
        for col in CANONICAL_FEATURE_COLUMNS
    }

    pos_total = int((training_df["label"] == 1).sum()) if usable_rows > 0 else 0
    neg_total = int((training_df["label"] == 0).sum()) if usable_rows > 0 else 0
    class_distribution = {
        "positive": pos_total,
        "negative": neg_total,
        "positive_rate": (pos_total / usable_rows if usable_rows > 0 else None),
    }

    per_exp: list[ExperimentRunSummary] = []
    if total_rows > 0:
        valid_exp = labeled_df.loc[labeled_df["experiment_id"].notna()]
        for exp_id, grp in valid_exp.groupby("experiment_id", sort=True):
            grp_usable = grp.loc[grp["usable_for_training"]]
            services = tuple(sorted(grp["service_id"].dropna().astype(str).unique().tolist()))
            per_exp.append(
                ExperimentRunSummary(
                    experiment_id=str(exp_id),
                    total_rows=len(grp),
                    usable_rows=len(grp_usable),
                    positive_count=int((grp_usable["label"] == 1).sum()),
                    negative_count=int((grp_usable["label"] == 0).sum()),
                    stale_count=int(grp["is_stale"].sum()),
                    unpaired_count=int((~grp["is_paired"]).sum()),
                    services_present=services,
                )
            )

    warnings: list[str] = []
    if usable_rows == 0:
        warnings.append("No usable training rows remain after filtering.")
    else:
        if pos_total == 0:
            warnings.append("No positive degradation labels present in usable training rows.")
        if neg_total == 0:
            warnings.append("No negative labels present in usable training rows.")
    if len(per_exp) < 2:
        warnings.append(
            f"Only {len(per_exp)} experiment run(s) present; multi-run CV and held-out evaluation require multiple independent runs."
        )
    if joined.diagnostics.unpaired_service_rows > 0 or joined.diagnostics.unpaired_gateway_rows > 0:
        warnings.append("Dataset contains unpaired service or gateway rows.")
    if joined.diagnostics.stale_rows > 0:
        warnings.append("Dataset contains stale rows excluded from training.")
    if joined.diagnostics.fallback_cycle_at_rows > 0:
        warnings.append(
            "Some rows lacked metadata['cycle_at'] and fell back to observed_at."
        )

    dataset_version = _compute_dataset_version(
        feature_spec_version=FEATURE_SPEC_VERSION,
        label_cfg=cfg,
        training_df=training_df,
        dataset_tag=dataset_tag,
    )

    report = DatasetQualityReport(
        dataset_version=dataset_version,
        feature_spec_version=FEATURE_SPEC_VERSION,
        label_spec_version=cfg.label_version,
        feature_columns=CANONICAL_FEATURE_COLUMNS,
        api_feature_columns=CANONICAL_API_FEATURE_NAMES,
        label_config=cfg.to_dict(),
        dataset_provenance=expected_campaign,
        join_diagnostics=joined.diagnostics,
        total_joined_rows=total_rows,
        usable_rows=usable_rows,
        excluded_counts=excluded_counts,
        label_reason_counts=label_reason_counts,
        feature_missing_counts=missing_counts,
        feature_missing_rates=missing_rates,
        class_distribution=class_distribution,
        per_experiment_summary=tuple(per_exp),
        warnings=tuple(warnings),
    )
    return DatasetBuildResult(
        all_rows=labeled_df,
        training_df=training_df,
        quality_report=report,
    )


def build_committed_core_dataset(
    data_dir: Path | str | None = None,
    *,
    label_config: LabelConfig | None = None,
) -> DatasetBuildResult:
    """Build a Core-only supervised dataset from validated committed files.

    The paired Parquet is validated by ``load_committed_core_dataset`` as a
    cross-check. The long table is then passed through the normal service/gateway
    joiner using its preserved ``cycle_at`` column; it is never mistaken for a
    long table or zero-filled.
    """
    core = load_committed_core_dataset(data_dir)
    return build_dataset(
        core.long_samples,
        label_config=label_config,
        dataset_tag=CORE_CAMPAIGN,
        expected_campaign=CORE_CAMPAIGN,
        allowed_splits=CORE_SPLITS,
        on_duplicate="raise",
    )


def split_feature_target_groups(
    training_df: pd.DataFrame,
    *,
    api_names: bool = False,
) -> tuple[pd.DataFrame, pd.Series, pd.Series]:
    """Extract `(X, y, groups)` from a clean `training_df` without zero-filling."""
    if training_df.empty:
        X_empty = extract_feature_matrix(training_df, api_names=api_names)
        return (
            X_empty,
            pd.Series(dtype="int64", name="label"),
            pd.Series(dtype="object", name="experiment_id"),
        )

    if training_df["label"].isna().any():
        raise ValueError("training_df contains NA labels")
    if training_df["experiment_id"].isna().any():
        raise ValueError("training_df contains missing experiment_id values")

    X = extract_feature_matrix(training_df, api_names=api_names)
    if X.isna().any().any():
        raise ValueError("training_df contains missing feature values")

    y = training_df["label"].astype("int64").rename("label")
    groups = training_df["experiment_id"].astype(str).rename("experiment_id")
    return X, y, groups
