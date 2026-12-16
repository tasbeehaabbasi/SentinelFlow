"""Versioned ML dataset builder and data-quality reporting."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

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
    join_diagnostics: JoinDiagnostics
    total_joined_rows: int
    usable_rows: int
    excluded_counts: dict[str, int]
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
            "join_diagnostics": self.join_diagnostics.to_dict(),
            "total_joined_rows": self.total_joined_rows,
            "usable_rows": self.usable_rows,
            "excluded_counts": dict(self.excluded_counts),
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


def build_dataset(
    samples: Iterable[Any] | pd.DataFrame,
    *,
    label_config: LabelConfig | None = None,
    dataset_tag: str | None = None,
    on_duplicate: str = "keep_last",
) -> DatasetBuildResult:
    """Join monitoring samples, compute 5s labels, filter usable rows, and audit quality."""
    cfg = label_config or LabelConfig()
    joined = join_monitoring_samples(samples, on_duplicate=on_duplicate)
    labeled_df = generate_degradation_labels(joined.frame, config=cfg)

    has_keys = labeled_df["experiment_id"].notna() & labeled_df["service_id"].notna()
    has_label = labeled_df["has_sufficient_horizon"] & labeled_df["label"].notna()
    usable_mask = has_keys & has_label & labeled_df["features_complete"]

    labeled_df["usable_for_training"] = usable_mask.astype("bool")
    training_df = labeled_df.loc[usable_mask].copy().reset_index(drop=True)

    total_rows = len(labeled_df)
    usable_rows = len(training_df)

    excluded_counts = {
        "missing_keys": int((~has_keys).sum()),
        "insufficient_horizon": int((has_keys & ~labeled_df["has_sufficient_horizon"]).sum()),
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
        join_diagnostics=joined.diagnostics,
        total_joined_rows=total_rows,
        usable_rows=usable_rows,
        excluded_counts=excluded_counts,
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
