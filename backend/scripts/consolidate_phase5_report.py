"""Consolidate the Phase 5 report with Locust CSV and recovery retry evidence."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path


def parse_locust_stats(csv_prefix: Path) -> dict[str, object]:
    stats_path = csv_prefix.with_name(csv_prefix.name + "_stats.csv")
    if not stats_path.exists():
        stats_path = csv_prefix.parent / f"{csv_prefix.name}_stats.csv"
    if not stats_path.exists():
        return {
            "available": False,
            "reason": "Locust CSV statistics were not generated.",
        }
    aggregate: dict[str, str] | None = None
    with stats_path.open("r", newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if str(row.get("Name", "")).strip().lower() in ("aggregated", ""):
                aggregate = row
    if aggregate is None:
        return {"available": False, "reason": "Aggregated Locust row not found."}
    total = int(float(aggregate.get("Request Count", 0) or 0))
    failures = int(float(aggregate.get("Failure Count", 0) or 0))
    return {
        "available": True,
        "totalRequests": total,
        "successfulRequests": total - failures,
        "failedRequests": failures,
        "requestsPerSecond": float(aggregate.get("Requests/s", 0) or 0),
        "medianLatencyMs": float(aggregate.get("Median Response Time", 0) or 0),
        "p95LatencyMs": float(aggregate.get("95%", 0) or 0),
        "p99LatencyMs": float(aggregate.get("99%", 0) or 0),
    }


def add_measurements(record: dict[str, object]) -> None:
    metrics_payload = record.get("metrics")
    samples = (
        metrics_payload.get("samples", [])
        if isinstance(metrics_payload, dict)
        else []
    )
    service_samples = [
        sample for sample in samples
        if isinstance(sample, dict) and sample.get("source") == "service"
    ]
    gateway_samples = [
        sample for sample in samples
        if isinstance(sample, dict) and sample.get("source") == "gateway"
    ]

    def numeric_values(rows: list[dict[str, object]], field: str) -> list[float]:
        values: list[float] = []
        for row in rows:
            value = row.get(field)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                values.append(float(value))
        return values

    cpu = numeric_values(service_samples, "cpu")
    queue_depth = numeric_values(gateway_samples, "queueDepth")
    error_rate = numeric_values(gateway_samples, "errorRate")
    gateway_latency = numeric_values(gateway_samples, "latencyMs")
    gateway_rps = numeric_values(gateway_samples, "rps")

    def stats(values: list[float]) -> dict[str, float | None]:
        if not values:
            return {"min": None, "average": None, "maximum": None}
        ordered = sorted(values)
        p95_index = max(0, min(len(ordered) - 1, int(len(ordered) * 0.95)))
        return {
            "min": ordered[0],
            "average": sum(values) / len(values),
            "maximum": ordered[-1],
            "p95": ordered[p95_index],
        }

    predictions_payload = record.get("predictions")
    prediction_rows = (
        predictions_payload.get("predictions", [])
        if isinstance(predictions_payload, dict)
        else []
    )
    prediction_status = {"available": 0, "unavailable": 0, "failed": 0}
    for prediction in prediction_rows:
        if isinstance(prediction, dict):
            status = prediction.get("status")
            if status in prediction_status:
                prediction_status[status] += 1

    control_payload = record.get("controlEvents")
    control_rows = (
        control_payload.get("events", [])
        if isinstance(control_payload, dict)
        else []
    )
    decision_status = {"proposed": 0, "applied": 0, "rejected": 0, "failed": 0}
    for event in control_rows:
        if isinstance(event, dict) and event.get("status") in decision_status:
            decision_status[event["status"]] += 1

    record["measurements"] = {
        "cpu": stats(cpu),
        "gatewayLatencyMs": stats(gateway_latency),
        "gatewayRps": stats(gateway_rps),
        "gatewayErrorRate": stats(error_rate),
        "queueDepth": stats(queue_depth),
        "predictionStatus": prediction_status,
        "controllerControlEvents": decision_status,
        "metricCompleteness": (
            metrics_payload.get("completeness")
            if isinstance(metrics_payload, dict)
            else None
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", required=True)
    parser.add_argument("--phase5-root", required=True)
    args = parser.parse_args()

    report_path = Path(args.report)
    root = Path(args.phase5_root)
    report = json.loads(report_path.read_text(encoding="utf-8"))

    all_records = list(report.get("scenarios", []))
    isolation = report.get("isolation", {})
    all_records.extend(
        record
        for record in (
            isolation.get("experimentA"),
            isolation.get("experimentB"),
        )
        if isinstance(record, dict)
    )
    for record in all_records:
        experiment_id = record.get("experimentId")
        if experiment_id:
            record["locust"] = parse_locust_stats(
                root / "locust" / experiment_id
            )

    scenario_files = (
        "baseline",
        "gradual_load_increase",
        "sustained_high_load",
        "service_degradation",
        "recovery",
        "isolation_experiment_a",
        "isolation_experiment_b",
    )
    for name in scenario_files:
        scenario_path = report_path.parent / f"{name}.json"
        if not scenario_path.exists():
            continue
        record = json.loads(scenario_path.read_text(encoding="utf-8"))
        experiment_id = record.get("experimentId")
        if experiment_id:
            record["locust"] = parse_locust_stats(
                root / "locust" / experiment_id
            )
        if name.startswith("isolation"):
            if name == "isolation_experiment_a":
                report.setdefault("isolation", {})["experimentA"] = record
            elif name == "isolation_experiment_b":
                report.setdefault("isolation", {})["experimentB"] = record
        else:
            report["scenarios"] = [
                existing
                for existing in report.get("scenarios", [])
                if existing.get("name") != name
            ] + [record]

    scenario_order = {
        "baseline": 0,
        "gradual_load_increase": 1,
        "sustained_high_load": 2,
        "service_degradation": 3,
        "recovery": 4,
    }
    report["scenarios"] = sorted(
        report.get("scenarios", []),
        key=lambda record: scenario_order.get(record.get("name", ""), 99),
    )

    for record in report.get("scenarios", []):
        add_measurements(record)
    isolation = report.get("isolation", {})
    for record in (isolation.get("experimentA"), isolation.get("experimentB")):
        if isinstance(record, dict):
            add_measurements(record)

    report_path.write_text(
        json.dumps(report, indent=2),
        encoding="utf-8",
    )
    print(str(report_path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
