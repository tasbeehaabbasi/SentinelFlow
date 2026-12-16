"""Offline ML feature joining, labeling, and dataset preparation."""

from __future__ import annotations

from ml.training.dataset import (
    DatasetBuildResult,
    DatasetQualityReport,
    ExperimentRunSummary,
    build_dataset,
    split_feature_target_groups,
)
from ml.training.features import (
    API_TO_SNAKE_FEATURE_NAMES,
    CANONICAL_API_FEATURE_NAMES,
    CANONICAL_FEATURE_COLUMNS,
    FEATURE_SPEC_VERSION,
    SNAKE_TO_API_FEATURE_NAMES,
    JoinDiagnostics,
    JoinedSamplesResult,
    extract_feature_matrix,
    join_monitoring_samples,
    samples_to_dataframe,
)
from ml.training.labels import (
    DEFAULT_CONSECUTIVE_SAMPLES,
    DEFAULT_ERROR_RATE_THRESHOLD,
    DEFAULT_HORIZON_SECONDS,
    DEFAULT_LATENCY_MS_THRESHOLD,
    LABEL_SPEC_VERSION,
    LabelConfig,
    generate_degradation_labels,
)
from ml.training.models import (
    APPROVED_CANDIDATES,
    DEFAULT_CANDIDATE_SPECS,
    CandidateSpec,
    FittedModelMetadata,
    build_base_pipeline,
    fit_candidate_pipeline,
    validate_candidate_name,
)
from ml.training.splits import (
    GroupCVFold,
    GroupCVPlan,
    HeldOutPartition,
    create_group_cv_splits,
    partition_held_out_runs,
)
from ml.training.train import (
    CandidateEvaluationResult,
    TrainingConfig,
    TrainingRunResult,
    export_artifact_bundle,
    load_artifact_manifest,
    run_training_pipeline,
)

__all__ = [
    "API_TO_SNAKE_FEATURE_NAMES",
    "APPROVED_CANDIDATES",
    "CANONICAL_API_FEATURE_NAMES",
    "CANONICAL_FEATURE_COLUMNS",
    "CandidateEvaluationResult",
    "CandidateSpec",
    "DEFAULT_CANDIDATE_SPECS",
    "DEFAULT_CONSECUTIVE_SAMPLES",
    "DEFAULT_ERROR_RATE_THRESHOLD",
    "DEFAULT_HORIZON_SECONDS",
    "DEFAULT_LATENCY_MS_THRESHOLD",
    "DatasetBuildResult",
    "DatasetQualityReport",
    "ExperimentRunSummary",
    "FEATURE_SPEC_VERSION",
    "FittedModelMetadata",
    "GroupCVFold",
    "GroupCVPlan",
    "HeldOutPartition",
    "JoinDiagnostics",
    "JoinedSamplesResult",
    "LABEL_SPEC_VERSION",
    "LabelConfig",
    "SNAKE_TO_API_FEATURE_NAMES",
    "TrainingConfig",
    "TrainingRunResult",
    "build_base_pipeline",
    "build_dataset",
    "create_group_cv_splits",
    "export_artifact_bundle",
    "extract_feature_matrix",
    "fit_candidate_pipeline",
    "generate_degradation_labels",
    "join_monitoring_samples",
    "load_artifact_manifest",
    "partition_held_out_runs",
    "run_training_pipeline",
    "samples_to_dataframe",
    "split_feature_target_groups",
    "validate_candidate_name",
]
