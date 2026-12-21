"""Structured JSON and Markdown evaluation report serialization."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def build_evaluation_report_dict(training_result: Any) -> dict[str, Any]:
    """Build a JSON-serializable candidate comparison and held-out report."""
    return {
        "model_version": training_result.model_version,
        "dataset_version": training_result.dataset_version,
        "feature_spec_version": training_result.feature_spec_version,
        "label_spec_version": training_result.label_spec_version,
        "data_origin": training_result.data_origin,
        "random_seed": training_result.random_seed,
        "library_versions": dict(training_result.library_versions),
        "held_out_partition": {
            "strategy": training_result.held_out_partition.strategy,
            "dev_experiment_ids": list(training_result.held_out_partition.dev_experiment_ids),
            "held_out_experiment_ids": list(
                training_result.held_out_partition.held_out_experiment_ids
            ),
            "warnings": list(training_result.held_out_partition.warnings),
        },
        "committed_core_partition": {
            "strategy": training_result.committed_partition.strategy,
            "train_experiment_ids": list(training_result.committed_partition.train_experiment_ids),
            "validation_experiment_ids": list(
                training_result.committed_partition.validation_experiment_ids
            ),
            "test_experiment_ids": list(training_result.committed_partition.test_experiment_ids),
        },
        "cv_plan": {
            "strategy": training_result.cv_plan.strategy,
            "n_splits": training_result.cv_plan.n_splits,
            "fallback_reason": training_result.cv_plan.fallback_reason,
        },
        "candidates": {
            name: eval_res.to_dict()
            for name, eval_res in training_result.candidate_results.items()
        },
        "selected_candidate": training_result.selected_candidate,
        "selection_rationale": training_result.selection_rationale,
        "classification_threshold": training_result.classification_threshold,
        "controller_risk_bands": list(training_result.controller_risk_bands),
        "held_out_metrics": training_result.held_out_metrics.to_dict(),
        "limitations": list(training_result.limitations),
    }


def _format_markdown_report(report: dict[str, Any]) -> str:
    lines = [
        f"# SentinelFlow ML Evaluation Report — `{report['model_version']}`",
        "",
        f"- **Data origin:** `{report['data_origin']}`",
        f"- **Dataset version:** `{report['dataset_version']}`",
        f"- **Feature / Label spec:** `{report['feature_spec_version']}` / `{report['label_spec_version']}`",
        f"- **CV Strategy:** `{report['cv_plan']['strategy']}` ({report['cv_plan']['n_splits']} folds)",
        f"- **Selected Candidate:** `{report['selected_candidate']}` (threshold `{report['classification_threshold']}`)",
        f"- **Controller Risk Bands (separate):** `{report['controller_risk_bands']}`",
        "",
        "## Candidate Comparison (Train-only CV diagnostics)",
        "",
        "| Candidate | Accuracy | Precision | Recall | F1 | FN | Brier | Latency (ms/sample) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, c in report["candidates"].items():
        oof = c["pooled_oof_metrics"]
        lines.append(
            f"| `{name}` | {oof['accuracy']:.4f} | {oof['precision']:.4f} | "
            f"{oof['recall']:.4f} | {oof['f1']:.4f} | {oof['false_negatives']} | "
            f"{oof['brier_score']:.4f} | {oof['inference_latency_ms_per_sample']:.4f} |"
        )

    ho = report["held_out_metrics"]
    lines.extend(
        [
            "",
            "## Final Untouched Committed Test Evaluation",
            "",
            f"- **Accuracy:** {ho['accuracy']:.4f}",
            f"- **Precision:** {ho['precision']:.4f}",
            f"- **Recall:** {ho['recall']:.4f}",
            f"- **F1:** {ho['f1']:.4f}",
            f"- **Confusion Matrix (TP/FP/TN/FN):** {ho['confusion_matrix']}",
            f"- **Brier Score:** {ho['brier_score']:.4f}",
            "",
            "## Limitations",
            "",
        ]
    )
    for lim in report["limitations"]:
        lines.append(f"- {lim}")
    return "\n".join(lines) + "\n"


def write_evaluation_report(
    training_result: Any,
    output_dir: Path,
) -> tuple[Path, Path]:
    """Write `evaluation_report.json` and `evaluation_report.md` into `output_dir`."""
    output_dir.mkdir(parents=True, exist_ok=True)
    report_dict = build_evaluation_report_dict(training_result)

    json_path = output_dir / "evaluation_report.json"
    md_path = output_dir / "evaluation_report.md"
    json_path.write_text(json.dumps(report_dict, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(_format_markdown_report(report_dict), encoding="utf-8")
    return json_path, md_path
