"""Run the six SentinelFlow Phase 5 workload experiments through the live Gateway."""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx


SCENARIOS = (
    ("baseline", "normal", 5, 1.0, 30, None),
    ("gradual_load_increase", "ramp_up", 20, 5.0, 40, None),
    ("sustained_high_load", "sustained_load", 30, 5.0, 30, None),
    ("service_degradation", "degraded_service", 20, 5.0, 30, "heavy_compute"),
    ("recovery", "recovery", 20, 4.0, 40, "heavy_compute"),
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def get_json(client: httpx.Client, path: str, timeout: float = 10.0) -> tuple[int, dict[str, Any]]:
    response = client.get(path, timeout=timeout)
    try:
        payload = response.json()
    except Exception:
        payload = {"raw": response.text}
    return response.status_code, payload


def post_json(client: httpx.Client, path: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    response = client.post(path, json=payload, timeout=15.0)
    try:
        body = response.json()
    except Exception:
        body = {"raw": response.text}
    return response.status_code, body


def parse_locust_stats(csv_prefix: Path) -> dict[str, Any]:
    stats_path = csv_prefix.with_name(csv_prefix.name + "_stats.csv")
    if not stats_path.exists():
        stats_path = csv_prefix.parent / f"{csv_prefix.name}_stats.csv"
    if not stats_path.exists():
        root_csv_dir = csv_prefix.parents[1] / "locust"
        stats_path = root_csv_dir / f"{csv_prefix.name}_stats.csv"
    if not stats_path.exists():
        return {"available": False, "reason": "Locust CSV statistics were not generated."}
    aggregate: dict[str, Any] | None = None
    with stats_path.open("r", newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if str(row.get("Name", "")).strip().lower() in ("aggregated", ""):
                aggregate = row
    if aggregate is None:
        return {"available": False, "reason": "Aggregated Locust row not found."}
    total = int(float(aggregate.get("Request Count", 0) or 0))
    failures = int(float(aggregate.get("Failure Count", 0) or 0))
    median = float(aggregate.get("Median Response Time", 0) or 0)
    p95 = float(aggregate.get("95%", 0) or 0)
    p99 = float(aggregate.get("99%", 0) or 0)
    rps = float(aggregate.get("Requests/s", 0) or 0)
    return {
        "available": True,
        "totalRequests": total,
        "successfulRequests": total - failures,
        "failedRequests": failures,
        "requestsPerSecond": rps,
        "medianLatencyMs": median,
        "p95LatencyMs": p95,
        "p99LatencyMs": p99,
    }


def route_verification(client: httpx.Client) -> list[dict[str, Any]]:
    operations = (
        ("identity", "POST", "/gateway/identity/verify", {"token": "phase5-route-check"}),
        ("core_api", "POST", "/gateway/core_api/process", {"operation": "phase5-route-check"}),
        ("query", "GET", "/gateway/query/search", None),
        ("worker", "POST", "/gateway/worker/jobs", {}),
        ("heavy_compute", "POST", "/gateway/heavy_compute/compute", {"iterations": 5}),
    )
    results: list[dict[str, Any]] = []
    for service_key, method, path, body in operations:
        request_id = str(uuid4())
        try:
            response = client.request(
                method,
                path,
                headers={"X-Request-ID": request_id},
                json=body if method != "GET" else None,
                params={"q": "sentinel", "limit": 10} if service_key == "query" else None,
                timeout=5.0,
            )
            payload = response.json()
            header_id = response.headers.get("X-Request-ID")
            data_service = payload.get("serviceKey") if isinstance(payload, dict) else None
            results.append({
                "serviceKey": service_key,
                "method": method,
                "path": path,
                "httpStatus": response.status_code,
                "requestIdMatched": header_id == request_id,
                "downstreamServiceKey": data_service,
                "passed": header_id == request_id,
            })
        except Exception as exc:
            results.append({
                "serviceKey": service_key,
                "method": method,
                "path": path,
                "httpStatus": None,
                "requestIdMatched": False,
                "downstreamServiceKey": None,
                "passed": False,
                "error": type(exc).__name__,
            })
    return results


def wait_for_terminal(
    client: httpx.Client,
    experiment_id: str,
    timeout_seconds: float,
) -> dict[str, Any]:
    terminal = {"completed", "failed", "cancelled", "incomplete"}
    deadline = time.monotonic() + timeout_seconds
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        status, payload = get_json(client, f"/api/v1/experiments/{experiment_id}")
        if status == 200:
            last = payload
            if payload.get("status") in terminal:
                return payload
        time.sleep(0.5)
    return last


def run_scenario(
    client: httpx.Client,
    output_dir: Path,
    scenario_name: str,
    scenario_key: str,
    users: int,
    spawn_rate: float,
    duration: int,
    target_service: str | None,
    policy_mode: str = "fixed",
) -> dict[str, Any]:
    traffic_config: dict[str, Any] = {
        "users": users,
        "spawnRate": spawn_rate,
        "durationSeconds": duration,
    }
    if target_service:
        traffic_config["targetService"] = target_service
    if scenario_key == "recovery":
        traffic_config["degradeAfterSeconds"] = 10.0
        traffic_config["degradeDurationSeconds"] = 12.0
    create_status, created = post_json(client, "/api/v1/experiments", {
        "name": f"Phase 5 - {scenario_name}",
        "scenarioKey": scenario_key,
        "policyMode": policy_mode,
        "trafficConfig": traffic_config,
        "configuration": {
            "seed": 4242,
            "automaticEnforcement": False,
            "phase": "5",
        },
    })
    if create_status != 201:
        return {
            "name": scenario_name,
            "scenarioKey": scenario_key,
            "status": "blocked",
            "createStatus": create_status,
            "createResponse": created,
            "measuredAt": utc_now(),
        }
    experiment_id = created["id"]
    start_status, started = post_json(
        client,
        f"/api/v1/experiments/{experiment_id}/start",
        {},
    )
    if start_status != 200:
        return {
            "name": scenario_name,
            "scenarioKey": scenario_key,
            "experimentId": experiment_id,
            "status": "blocked",
            "startStatus": start_status,
            "startResponse": started,
            "measuredAt": utc_now(),
        }

    terminal = wait_for_terminal(client, experiment_id, duration + 30.0)
    csv_prefix = output_dir / "locust" / experiment_id
    locust_stats = parse_locust_stats(csv_prefix)

    _, health = get_json(client, "/api/v1/health")
    _, latest_metrics = get_json(
        client,
        f"/api/v1/experiments/{experiment_id}/metrics",
    )
    _, predictions = get_json(
        client,
        f"/api/v1/experiments/{experiment_id}/predictions?limit=500",
    )
    _, control_events = get_json(
        client,
        f"/api/v1/experiments/{experiment_id}/control-events?limit=500",
    )
    _, results = get_json(
        client,
        f"/api/v1/experiments/{experiment_id}/results",
    )

    record = {
        "name": scenario_name,
        "scenarioKey": scenario_key,
        "experimentId": experiment_id,
        "status": terminal.get("status"),
        "configuration": {
            "policyMode": policy_mode,
            "users": users,
            "spawnRate": spawn_rate,
            "durationSeconds": duration,
            "targetService": target_service,
            "seed": 4242,
            "automaticEnforcement": False,
        },
        "locust": locust_stats,
        "health": health,
        "metrics": latest_metrics,
        "predictions": predictions,
        "controlEvents": control_events,
        "results": results,
        "measuredAt": utc_now(),
    }
    scenario_file = output_dir / f"{scenario_name}.json"
    scenario_file.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return record


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--gateway-url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--output-dir",
        default=str(
            Path(__file__).resolve().parents[2] / "reports" / "phase5"
        ),
    )
    args = parser.parse_args()

    base = args.gateway_url.rstrip("/")
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output_dir = Path(args.output_dir).expanduser() / timestamp
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "locust").mkdir(parents=True, exist_ok=True)

    with httpx.Client(base_url=base) as client:
        status, health = get_json(client, "/api/v1/health")
        if status != 200:
            print(json.dumps({"blocked": True, "reason": "Gateway health unavailable", "status": status}))
            return 2
        route_results = route_verification(client)

        records: list[dict[str, Any]] = []
        for name, key, users, spawn, duration, target in SCENARIOS:
            policy_mode = (
                "adaptive"
                if name
                in {
                    "gradual_load_increase",
                    "sustained_high_load",
                    "service_degradation",
                    "recovery",
                }
                else "fixed"
            )
            records.append(
                run_scenario(
                    client,
                    output_dir,
                    name,
                    key,
                    users,
                    spawn,
                    duration,
                    target,
                    policy_mode,
                )
            )

        isolation_a = run_scenario(
            client,
            output_dir,
            "isolation_experiment_a",
            "normal",
            5,
            1.0,
            20,
            None,
        )
        isolation_b = run_scenario(
            client,
            output_dir,
            "isolation_experiment_b",
            "normal",
            5,
            1.0,
            20,
            None,
        )
        isolation = {
            "experimentA": isolation_a,
            "experimentB": isolation_b,
            "differentExperimentIds": (
                isolation_a.get("experimentId") != isolation_b.get("experimentId")
            ),
        }

    report = {
        "phase": 5,
        "generatedAt": utc_now(),
        "gatewayUrl": base,
        "gatewayHealth": health,
        "automaticEnforcement": False,
        "routeVerification": route_results,
        "scenarios": records,
        "isolation": isolation,
        "outputDir": str(output_dir),
    }
    report_path = output_dir / "phase5_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(str(report_path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
