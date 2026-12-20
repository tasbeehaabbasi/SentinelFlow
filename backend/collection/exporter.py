"""Read-only M6 raw dataset exporter and handover packager for SentinelFlow.

Exports verified Core and Qualification experiment evidence from the local
SentinelFlow REST API without modifying the database, manifest, or records.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import shutil
import sys
import time
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import httpx

from collection.orchestrator import (
    CANONICAL_SERVICE_IDS,
    DEFAULT_GATEWAY_URL,
    DEFAULT_MANIFEST_PATH,
    GET_RETRY_BASE_DELAY_SECONDS,
    GET_RETRY_MAX_ATTEMPTS,
    GET_RETRY_MAX_DELAY_SECONDS,
    ManifestEntry,
    RETRYABLE_GET_STATUSES,
    load_manifest,
)

logger = logging.getLogger("sentinelflow.collection.exporter")

SERVICE_KEY_BY_ID: Dict[str, str] = {sid: key for key, sid in CANONICAL_SERVICE_IDS.items()}

MANUALLY_RECONCILED_CORE_RUNS: Dict[str, str] = {
    "C-04-03-1-01": "c6955ed9-28c7-4ba1-81b8-115dd7d25444",
    "C-06-04-1-02": "733e9eee-da8c-4796-aca1-b5e08372ec0e",
}

DEFAULT_EXPORTS_DIR = Path(__file__).resolve().parents[2] / "exports"

METRIC_CSV_COLUMNS: Tuple[str, ...] = (
    "campaign",
    "run_id",
    "workbook_run_id",
    "experiment_id",
    "split",
    "run_order",
    "scenario_key",
    "target_service",
    "collection_batch",
    "export_classification",
    "service_key",
    "serviceId",
    "source",
    "observedAt",
    "windowStart",
    "windowEnd",
    "cpu",
    "latencyMs",
    "rps",
    "errorRate",
    "queueDepth",
    "sampleCount",
    "isStale",
    "metadata",
)

RUN_MANIFEST_CSV_COLUMNS: Tuple[str, ...] = (
    "campaign",
    "run_id",
    "experiment_id",
    "export_classification",
    "scenario_key",
    "target_service",
    "users",
    "spawn_rate",
    "duration_seconds",
    "degrade_after_seconds",
    "degrade_duration_seconds",
    "seed",
    "collection_batch",
    "split",
    "run_order",
    "started_at",
    "completed_at",
    "terminal_status",
    "manifest_verified_complete",
    "api_evidence_complete",
    "api_sample_count",
    "stale_sample_count",
    "dropped_count",
    "rejected_count",
    "truncated",
    "restoration_status",
    "reason",
)


class ExportValidationError(RuntimeError):
    """Raised when an exported run or dataset fails integrity validation."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _csv_cell(value: Any) -> Any:
    """Preserve None as empty string in CSV without converting to 0."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def _flatten_sample_for_csv(
    sample: Mapping[str, Any],
    *,
    entry: ManifestEntry,
    export_classification: str,
) -> Dict[str, Any]:
    service_id = sample.get("serviceId")
    metadata_val = sample.get("metadata")
    metadata_json = (
        json.dumps(metadata_val, sort_keys=True) if metadata_val is not None else ""
    )
    return {
        "campaign": _csv_cell(entry.campaign),
        "run_id": _csv_cell(entry.run_id),
        "workbook_run_id": _csv_cell(entry.run_id),
        "experiment_id": _csv_cell(sample.get("experimentId") or entry.experiment_id),
        "split": _csv_cell(entry.split),
        "run_order": _csv_cell(entry.run_order),
        "scenario_key": _csv_cell(entry.scenario_key),
        "target_service": _csv_cell(entry.target_service),
        "collection_batch": _csv_cell(entry.collection_batch),
        "export_classification": _csv_cell(export_classification),
        "service_key": _csv_cell(SERVICE_KEY_BY_ID.get(str(service_id or ""))),
        "serviceId": _csv_cell(service_id),
        "source": _csv_cell(sample.get("source")),
        "observedAt": _csv_cell(sample.get("observedAt")),
        "windowStart": _csv_cell(sample.get("windowStart")),
        "windowEnd": _csv_cell(sample.get("windowEnd")),
        "cpu": _csv_cell(sample.get("cpu")),
        "latencyMs": _csv_cell(sample.get("latencyMs")),
        "rps": _csv_cell(sample.get("rps")),
        "errorRate": _csv_cell(sample.get("errorRate")),
        "queueDepth": _csv_cell(sample.get("queueDepth")),
        "sampleCount": _csv_cell(sample.get("sampleCount")),
        "isStale": _csv_cell(sample.get("isStale")),
        "metadata": metadata_json,
    }


def _build_jsonl_record(
    sample: Mapping[str, Any],
    *,
    entry: ManifestEntry,
    export_classification: str,
) -> Dict[str, Any]:
    service_id = sample.get("serviceId")
    return {
        "provenance": {
            "campaign": entry.campaign,
            "run_id": entry.run_id,
            "workbook_run_id": entry.run_id,
            "experiment_id": entry.experiment_id,
            "split": entry.split,
            "run_order": entry.run_order,
            "scenario_key": entry.scenario_key,
            "target_service": entry.target_service,
            "collection_batch": entry.collection_batch,
            "export_classification": export_classification,
            "service_key": SERVICE_KEY_BY_ID.get(str(service_id or "")),
        },
        "sample": dict(sample),
    }


def generate_sha256_sums(root_dir: Path, *, output_filename: str = "SHA256SUMS.txt") -> Path:
    """Compute deterministic SHA-256 checksums for all files under `root_dir`."""
    lines: List[str] = []
    files = sorted(
        p for p in root_dir.rglob("*") if p.is_file() and p.name != output_filename
    )
    for file_path in files:
        digest = hashlib.sha256()
        with file_path.open("rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                digest.update(chunk)
        rel = file_path.relative_to(root_dir).as_posix()
        lines.append(f"{digest.hexdigest()}  {rel}")
    out_path = root_dir / output_filename
    out_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return out_path


def _validate_included_metrics(
    *,
    expected_experiment_id: str,
    exp_payload: Mapping[str, Any],
    results_payload: Mapping[str, Any],
    metrics_payload: Mapping[str, Any],
) -> Tuple[int, Dict[str, Any]]:
    if str(exp_payload.get("id") or "") != expected_experiment_id:
        raise ExportValidationError(
            f"Experiment ID mismatch: expected {expected_experiment_id}, got {exp_payload.get('id')!r}"
        )
    if exp_payload.get("status") != "completed":
        raise ExportValidationError(
            f"Experiment status is {exp_payload.get('status')!r}, expected 'completed'"
        )

    res_comp = results_payload.get("completeness") or {}
    met_comp = metrics_payload.get("completeness") or {}
    samples = metrics_payload.get("samples")
    if not isinstance(samples, list):
        raise ExportValidationError("Metrics response 'samples' is not a list")

    reported_count = metrics_payload.get("count")
    comp_sample_count = met_comp.get("sampleCount")
    if reported_count != len(samples) or (
        comp_sample_count is not None and comp_sample_count != len(samples)
    ):
        raise ExportValidationError(
            f"Sample count mismatch: len(samples)={len(samples)}, count={reported_count}, completeness.sampleCount={comp_sample_count}"
        )
    if len(samples) == 0:
        raise ExportValidationError("Metrics response returned 0 samples")

    if res_comp.get("evidenceComplete") is not True or met_comp.get("evidenceComplete") is not True:
        raise ExportValidationError(
            f"evidenceComplete is not true (results={res_comp.get('evidenceComplete')!r}, metrics={met_comp.get('evidenceComplete')!r})"
        )
    if met_comp.get("truncated") is not False:
        raise ExportValidationError(f"Metrics response truncated={met_comp.get('truncated')!r}")

    for src_name, comp in (("results", res_comp), ("metrics", met_comp)):
        for field_name in ("staleSampleCount", "droppedCount", "rejectedCount"):
            val = int(comp.get(field_name, 0) or 0)
            if val != 0:
                raise ExportValidationError(f"{src_name}.completeness.{field_name}={val} != 0")

    seen_keys: set[Tuple[str, str, str]] = set()
    for sample in samples:
        sid_exp = str(sample.get("experimentId") or "")
        if sid_exp != expected_experiment_id:
            raise ExportValidationError(
                f"Sample experimentId mismatch: expected {expected_experiment_id}, got {sid_exp!r}"
            )
        svc_id = str(sample.get("serviceId") or "")
        source = str(sample.get("source") or "")
        observed_at = str(sample.get("observedAt") or "")
        if not svc_id or not source or not observed_at:
            raise ExportValidationError("Sample missing serviceId, source, or observedAt")
        key = (svc_id, source, observed_at)
        if key in seen_keys:
            raise ExportValidationError(f"Duplicate sample identity {key}")
        seen_keys.add(key)

    return len(samples), {
        "evidenceComplete": True,
        "sampleCount": len(samples),
        "staleSampleCount": int(met_comp.get("staleSampleCount", 0) or 0),
        "droppedCount": int(met_comp.get("droppedCount", 0) or 0),
        "rejectedCount": int(met_comp.get("rejectedCount", 0) or 0),
        "truncated": False,
        "restorationStatus": results_payload.get("restorationStatus"),
    }


def _render_handover_readme(audit: Mapping[str, Any]) -> str:
    counts = audit["counts"]
    core_c = counts["byCampaign"].get("core", {})
    qual_c = counts["byCampaign"].get("qualification", {})
    return f"""# SentinelFlow M6 Raw Dataset Handover

**Exported At (UTC):** {audit["exportedAt"]}  
**Manifest Source:** `collection_manifest_original.json` (unmodified copy of `backend/collection/manifest.json`)

---

## 1. Directory Contents

- `README_HANDOVER.md` — This handover guide.
- `collection_manifest_original.json` — Verbatim copy of the original collection manifest.
- `export_audit.json` / `export_audit.csv` — Machine- and human-readable per-run classification, sample counts, and completeness audit.
- `SHA256SUMS.txt` — SHA-256 checksums for all files in this handover package.
- `core/` — Primary Core dataset (`core_metrics_raw.jsonl`, `core_metrics_raw.csv`, `core_run_manifest.csv`, `raw_api_responses/`).
- `qualification/` — Separate Qualification dataset (`qualification_metrics_raw.jsonl`, `qualification_metrics_raw.csv`, `qualification_run_manifest.csv`, `raw_api_responses/`).
- `excluded/` — Excluded failed/incomplete runs (`excluded_runs.csv` and `partial_metrics/`).

---

## 2. Campaign Scope & Eligibility

- **Core campaign (`core/`):** {core_c.get("plannedOrDiscovered", 0)} discovered runs -> **{core_c.get("included", 0)} eligible completed runs exported** ({core_c.get("verified", 0)} manifest-verified + {core_c.get("manuallyReconciled", 0)} manually reconciled), {core_c.get("excluded", 0)} excluded, {core_c.get("exportError", 0)} export errors.
  - Why 308 instead of 310: `C-01-02-2-01` failed during startup (`experiment_start_failed: TimeoutError`) and `C-03-02-2-02` finished with `status="incomplete"` (`evidenceComplete=false`). Both are preserved in `excluded/`.
  - Why 2 runs are `manually_reconciled`: `C-04-03-1-01` (`c6955ed9-28c7-4ba1-81b8-115dd7d25444`) and `C-06-04-1-02` (`733e9eee-da8c-4796-aca1-b5e08372ec0e`) completed normally during collection, hit transient `ReadTimeout` errors during the orchestrator's post-run metrics verification check, and were subsequently verified via the API (`640` samples each, `evidenceComplete=true`, `stale=0`, `dropped=0`, `rejected=0`, `truncated=false`). Their original `manifest.json` records were left untouched, and they were re-validated during this export.
- **Qualification campaign (`qualification/`):** {qual_c.get("included", 0)} completed runs exported separately. Do **not** merge Qualification rows into Core training/validation/test splits.
- **Challenge campaign:** Designed in the workbook, not collected or exported here.

---

## 3. Raw Data & Metric Contract Notes

- **Intentionally uncleaned:** No normalization, imputation, filtering, relabeling, resampling, or aggregation has been applied.
- **Nulls vs. zero:** Null values (`null` in JSONL, empty cell `""` in CSV) represent unavailable/unmeasurable metrics (e.g., `latencyMs`/`errorRate` when `sampleCount=0`, `cpu` on `gateway` rows, `queueDepth` on `service` rows). **Never interpret nulls as `0`.**
- **Complementary sources (`service` vs `gateway`):**
  - `source = "service"` provides `cpu` (0–100%), service-side `latencyMs`, `rps`, `errorRate` (0.0–1.0), and `sampleCount` (`queueDepth` is `null`).
  - `source = "gateway"` provides gateway-observed `latencyMs`, `rps`, `errorRate` (0.0–1.0), `sampleCount`, and `queueDepth` (`cpu` is `null`).
- **Observed single-experiment pairing check:** A prior read-only check on verified experiment `cb6be333-ff41-4a5b-a934-5c8b30ada266` observed all 5 canonical services, 65 `service` rows and 65 `gateway` rows per service, unique `metadata.cycle_at` keys, 1:1 `(service, gateway)` pairs, and matching `observedAt` timestamps. That was a single-experiment check, not yet a dataset-wide invariant across all 308 Core runs.
"""


class DatasetExporter:
    """Read-only M6 dataset exporter querying SentinelFlow's local REST API."""

    def __init__(
        self,
        *,
        manifest_path: Path = DEFAULT_MANIFEST_PATH,
        gateway_url: str = DEFAULT_GATEWAY_URL,
        exports_dir: Path = DEFAULT_EXPORTS_DIR,
        http_client: Optional[httpx.Client] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._manifest_path = manifest_path
        self._gateway_url = gateway_url.rstrip("/")
        self._exports_dir = exports_dir
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(base_url=self._gateway_url, timeout=30.0)
        self._sleep = sleep_fn

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _get_with_retry(
        self,
        path: str,
        *,
        params: Optional[Mapping[str, Any]] = None,
        allow_404: bool = False,
    ) -> httpx.Response:
        endpoint = f"{path}?{'&'.join(f'{k}={v}' for k, v in params.items())}" if params else path
        for attempt in range(1, GET_RETRY_MAX_ATTEMPTS + 1):
            try:
                resp = self._client.get(path, params=params)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if attempt < GET_RETRY_MAX_ATTEMPTS:
                    delay = min(
                        GET_RETRY_MAX_DELAY_SECONDS,
                        GET_RETRY_BASE_DELAY_SECONDS * (2 ** (attempt - 1)),
                    )
                    logger.warning(
                        "GET %s failed (%s) attempt %d/%d; retrying in %.1fs",
                        endpoint,
                        type(exc).__name__,
                        attempt,
                        GET_RETRY_MAX_ATTEMPTS,
                        delay,
                    )
                    self._sleep(delay)
                    continue
                raise ExportValidationError(
                    f"GET {endpoint} failed after {attempt} attempts: {type(exc).__name__}"
                ) from exc
            except httpx.HTTPError as exc:
                raise ExportValidationError(f"GET {endpoint} failed: {type(exc).__name__}") from exc

            if resp.status_code == 200 or (allow_404 and resp.status_code == 404):
                return resp
            if resp.status_code in RETRYABLE_GET_STATUSES and attempt < GET_RETRY_MAX_ATTEMPTS:
                delay = min(
                    GET_RETRY_MAX_DELAY_SECONDS,
                    GET_RETRY_BASE_DELAY_SECONDS * (2 ** (attempt - 1)),
                )
                logger.warning(
                    "GET %s returned HTTP %d attempt %d/%d; retrying in %.1fs",
                    endpoint,
                    resp.status_code,
                    attempt,
                    GET_RETRY_MAX_ATTEMPTS,
                    delay,
                )
                self._sleep(delay)
                continue
            raise ExportValidationError(
                f"GET {endpoint} returned HTTP {resp.status_code} after {attempt} attempt(s)"
            )
        raise ExportValidationError(f"GET {endpoint} exhausted retries")

    @staticmethod
    def classify_entry(entry: ManifestEntry) -> Tuple[str, Optional[str]]:
        if entry.verified_complete and entry.terminal_status == "completed":
            return "verified", None
        expected_reconciled_id = MANUALLY_RECONCILED_CORE_RUNS.get(entry.run_id)
        if (
            expected_reconciled_id is not None
            and entry.campaign == "core"
            and entry.experiment_id == expected_reconciled_id
            and entry.terminal_status == "completed"
        ):
            return "manually_reconciled", "Manually reconciled after transient collection ReadTimeout"
        reason = entry.failure_detail or f"Excluded terminal_status={entry.terminal_status!r}"
        return "excluded", reason

    def plan_from_manifest(self) -> Dict[str, Any]:
        raw_text = self._manifest_path.read_text(encoding="utf-8")
        raw_obj = json.loads(raw_text)
        raw_runs = raw_obj.get("runs") or {}
        entries = load_manifest(self._manifest_path)
        if len(raw_runs) != len(entries):
            raise ExportValidationError("Duplicate run_id detected in manifest")

        seen_exp_ids: set[str] = set()
        planned: List[Tuple[ManifestEntry, str, Optional[str]]] = []
        for entry in sorted(
            entries.values(),
            key=lambda e: (e.campaign, e.run_order is None, e.run_order or 0, e.run_id),
        ):
            classification, reason = self.classify_entry(entry)
            if classification in {"verified", "manually_reconciled"}:
                if not entry.experiment_id:
                    raise ExportValidationError(
                        f"Eligible run {entry.run_id!r} is missing experiment_id"
                    )
                if entry.experiment_id in seen_exp_ids:
                    raise ExportValidationError(
                        f"Duplicate experiment_id {entry.experiment_id!r} among eligible runs"
                    )
                seen_exp_ids.add(entry.experiment_id)
            planned.append((entry, classification, reason))

        return {"entries": planned}

    def export(
        self,
        *,
        output_dir: Optional[Path] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        plan = self.plan_from_manifest()
        planned: List[Tuple[ManifestEntry, str, Optional[str]]] = plan["entries"]

        if dry_run:
            summary: Dict[str, Dict[str, int]] = {}
            for entry, classification, _ in planned:
                c = summary.setdefault(
                    entry.campaign,
                    {"discovered": 0, "verified": 0, "manually_reconciled": 0, "excluded": 0},
                )
                c["discovered"] += 1
                c[classification] += 1
            return {"dryRun": True, "summary": summary, "totalRuns": len(planned)}

        package_dir = output_dir or (self._exports_dir / f"M6_Handover_{_utc_stamp()}")
        if package_dir.exists():
            raise ExportValidationError(f"Output directory already exists: {package_dir}")

        core_dir = package_dir / "core"
        qual_dir = package_dir / "qualification"
        excl_dir = package_dir / "excluded"
        (core_dir / "raw_api_responses").mkdir(parents=True, exist_ok=True)
        (qual_dir / "raw_api_responses").mkdir(parents=True, exist_ok=True)
        (excl_dir / "partial_metrics").mkdir(parents=True, exist_ok=True)

        shutil.copy2(self._manifest_path, package_dir / "collection_manifest_original.json")

        audit_rows: List[Dict[str, Any]] = []
        run_manifest_rows: Dict[str, List[Dict[str, Any]]] = {"core": [], "qualification": []}
        excluded_rows: List[Dict[str, Any]] = []
        raw_sample_totals: Dict[str, int] = {"core": 0, "qualification": 0}
        jsonl_row_totals: Dict[str, int] = {"core": 0, "qualification": 0}
        csv_row_totals: Dict[str, int] = {"core": 0, "qualification": 0}

        core_jsonl = (core_dir / "core_metrics_raw.jsonl").open("w", encoding="utf-8", newline="\n")
        qual_jsonl = (qual_dir / "qualification_metrics_raw.jsonl").open("w", encoding="utf-8", newline="\n")
        core_csv_f = (core_dir / "core_metrics_raw.csv").open("w", encoding="utf-8", newline="")
        qual_csv_f = (qual_dir / "qualification_metrics_raw.csv").open("w", encoding="utf-8", newline="")

        try:
            core_writer = csv.DictWriter(core_csv_f, fieldnames=METRIC_CSV_COLUMNS)
            qual_writer = csv.DictWriter(qual_csv_f, fieldnames=METRIC_CSV_COLUMNS)
            core_writer.writeheader()
            qual_writer.writeheader()

            for entry, classification, reason in planned:
                if entry.campaign not in {"core", "qualification"}:
                    continue

                if classification == "excluded":
                    partial_count = 0
                    partial_error: Optional[str] = None
                    if entry.experiment_id:
                        try:
                            met_resp = self._get_with_retry(
                                f"/api/v1/experiments/{entry.experiment_id}/metrics",
                                params={"limit": 5000},
                                allow_404=True,
                            )
                            if met_resp.status_code == 200:
                                met_data = met_resp.json()
                                partial_count = int(met_data.get("count", len(met_data.get("samples", []))))
                                raw_name = f"{entry.run_id}__{entry.experiment_id}.json"
                                (excl_dir / "partial_metrics" / raw_name).write_text(
                                    json.dumps(met_data, indent=2), encoding="utf-8"
                                )
                        except ExportValidationError as exc:
                            partial_error = str(exc)

                    excl_record = {
                        **asdict(entry),
                        "export_classification": "excluded",
                        "exclusion_reason": reason,
                        "partial_sample_count": partial_count,
                        "partial_retrieval_error": partial_error,
                    }
                    excluded_rows.append(excl_record)
                    audit_rows.append(
                        {
                            "campaign": entry.campaign,
                            "run_id": entry.run_id,
                            "experiment_id": entry.experiment_id,
                            "run_order": entry.run_order,
                            "scenario_key": entry.scenario_key,
                            "target_service": entry.target_service,
                            "manifest_terminal_status": entry.terminal_status,
                            "manifest_verified_complete": entry.verified_complete,
                            "export_classification": "excluded",
                            "sample_count": partial_count,
                            "evidence_complete": False,
                            "stale_sample_count": entry.stale_sample_count,
                            "dropped_count": entry.dropped_count,
                            "rejected_count": entry.rejected_count,
                            "truncated": None,
                            "restoration_status": entry.restoration_status,
                            "reason": reason,
                        }
                    )
                    continue

                assert entry.experiment_id is not None
                exp_id = entry.experiment_id
                try:
                    exp_payload = self._get_with_retry(f"/api/v1/experiments/{exp_id}").json()
                    res_payload = self._get_with_retry(f"/api/v1/experiments/{exp_id}/results").json()
                    met_payload = self._get_with_retry(
                        f"/api/v1/experiments/{exp_id}/metrics", params={"limit": 5000}
                    ).json()
                    sample_count, comp_summary = _validate_included_metrics(
                        expected_experiment_id=exp_id,
                        exp_payload=exp_payload,
                        results_payload=res_payload,
                        metrics_payload=met_payload,
                    )
                except ExportValidationError as exc:
                    err_msg = str(exc)
                    logger.error("Run %s (%s) failed export validation: %s", entry.run_id, exp_id, err_msg)
                    audit_rows.append(
                        {
                            "campaign": entry.campaign,
                            "run_id": entry.run_id,
                            "experiment_id": exp_id,
                            "run_order": entry.run_order,
                            "scenario_key": entry.scenario_key,
                            "target_service": entry.target_service,
                            "manifest_terminal_status": entry.terminal_status,
                            "manifest_verified_complete": entry.verified_complete,
                            "export_classification": "export_error",
                            "sample_count": 0,
                            "evidence_complete": False,
                            "stale_sample_count": None,
                            "dropped_count": None,
                            "rejected_count": None,
                            "truncated": None,
                            "restoration_status": None,
                            "reason": err_msg,
                        }
                    )
                    continue

                target_dir = core_dir if entry.campaign == "core" else qual_dir
                raw_path = target_dir / "raw_api_responses" / f"{entry.run_id}__{exp_id}.json"
                raw_path.write_text(json.dumps(met_payload, indent=2), encoding="utf-8")

                jsonl_file = core_jsonl if entry.campaign == "core" else qual_jsonl
                csv_writer = core_writer if entry.campaign == "core" else qual_writer

                for sample in met_payload["samples"]:
                    jsonl_file.write(
                        json.dumps(
                            _build_jsonl_record(
                                sample, entry=entry, export_classification=classification
                            )
                        )
                        + "\n"
                    )
                    jsonl_row_totals[entry.campaign] += 1
                    csv_writer.writerow(
                        _flatten_sample_for_csv(
                            sample, entry=entry, export_classification=classification
                        )
                    )
                    csv_row_totals[entry.campaign] += 1

                raw_sample_totals[entry.campaign] += sample_count
                run_manifest_rows[entry.campaign].append(
                    {
                        "campaign": entry.campaign,
                        "run_id": entry.run_id,
                        "experiment_id": exp_id,
                        "export_classification": classification,
                        "scenario_key": entry.scenario_key,
                        "target_service": _csv_cell(entry.target_service),
                        "users": entry.users,
                        "spawn_rate": entry.spawn_rate,
                        "duration_seconds": entry.duration_seconds,
                        "degrade_after_seconds": _csv_cell(entry.degrade_after_seconds),
                        "degrade_duration_seconds": _csv_cell(entry.degrade_duration_seconds),
                        "seed": entry.seed,
                        "collection_batch": entry.collection_batch,
                        "split": _csv_cell(entry.split),
                        "run_order": _csv_cell(entry.run_order),
                        "started_at": _csv_cell(entry.started_at),
                        "completed_at": _csv_cell(entry.completed_at),
                        "terminal_status": entry.terminal_status,
                        "manifest_verified_complete": _csv_cell(entry.verified_complete),
                        "api_evidence_complete": _csv_cell(comp_summary["evidenceComplete"]),
                        "api_sample_count": sample_count,
                        "stale_sample_count": comp_summary["staleSampleCount"],
                        "dropped_count": comp_summary["droppedCount"],
                        "rejected_count": comp_summary["rejectedCount"],
                        "truncated": _csv_cell(comp_summary["truncated"]),
                        "restoration_status": _csv_cell(comp_summary["restorationStatus"]),
                        "reason": _csv_cell(reason),
                    }
                )
                audit_rows.append(
                    {
                        "campaign": entry.campaign,
                        "run_id": entry.run_id,
                        "experiment_id": exp_id,
                        "run_order": entry.run_order,
                        "scenario_key": entry.scenario_key,
                        "target_service": entry.target_service,
                        "manifest_terminal_status": entry.terminal_status,
                        "manifest_verified_complete": entry.verified_complete,
                        "export_classification": classification,
                        "sample_count": sample_count,
                        "evidence_complete": comp_summary["evidenceComplete"],
                        "stale_sample_count": comp_summary["staleSampleCount"],
                        "dropped_count": comp_summary["droppedCount"],
                        "rejected_count": comp_summary["rejectedCount"],
                        "truncated": comp_summary["truncated"],
                        "restoration_status": comp_summary["restorationStatus"],
                        "reason": reason,
                    }
                )
        finally:
            core_jsonl.close()
            qual_jsonl.close()
            core_csv_f.close()
            qual_csv_f.close()

        for camp in ("core", "qualification"):
            if not (
                raw_sample_totals[camp] == jsonl_row_totals[camp] == csv_row_totals[camp]
            ):
                raise ExportValidationError(
                    f"Row count mismatch for {camp}: raw={raw_sample_totals[camp]}, jsonl={jsonl_row_totals[camp]}, csv={csv_row_totals[camp]}"
                )

        for camp, fname in (("core", "core_run_manifest.csv"), ("qualification", "qualification_run_manifest.csv")):
            out_dir = core_dir if camp == "core" else qual_dir
            with (out_dir / fname).open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=RUN_MANIFEST_CSV_COLUMNS)
                w.writeheader()
                w.writerows(run_manifest_rows[camp])

        excl_cols = list(ManifestEntry.__dataclass_fields__.keys()) + [
            "export_classification",
            "exclusion_reason",
            "partial_sample_count",
            "partial_retrieval_error",
        ]
        with (excl_dir / "excluded_runs.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=excl_cols)
            w.writeheader()
            for r in excluded_rows:
                w.writerow({k: _csv_cell(r.get(k)) for k in excl_cols})

        by_campaign: Dict[str, Dict[str, int]] = {}
        for row in audit_rows:
            c = by_campaign.setdefault(
                row["campaign"],
                {
                    "plannedOrDiscovered": 0,
                    "included": 0,
                    "verified": 0,
                    "manuallyReconciled": 0,
                    "excluded": 0,
                    "exportError": 0,
                    "exportedSamples": 0,
                },
            )
            c["plannedOrDiscovered"] += 1
            cls = row["export_classification"]
            if cls == "verified":
                c["included"] += 1
                c["verified"] += 1
                c["exportedSamples"] += int(row["sample_count"] or 0)
            elif cls == "manually_reconciled":
                c["included"] += 1
                c["manuallyReconciled"] += 1
                c["exportedSamples"] += int(row["sample_count"] or 0)
            elif cls == "excluded":
                c["excluded"] += 1
            elif cls == "export_error":
                c["exportError"] += 1

        audit_payload = {
            "exportedAt": _utc_now_iso(),
            "manifestPath": str(self._manifest_path),
            "outputDir": str(package_dir),
            "counts": {
                "totalDiscovered": len(audit_rows),
                "byCampaign": by_campaign,
                "rowTotalsCheck": {
                    camp: {
                        "rawApiSamples": raw_sample_totals[camp],
                        "jsonlRows": jsonl_row_totals[camp],
                        "csvRows": csv_row_totals[camp],
                        "matches": raw_sample_totals[camp]
                        == jsonl_row_totals[camp]
                        == csv_row_totals[camp],
                    }
                    for camp in ("core", "qualification")
                },
            },
            "runs": audit_rows,
        }
        (package_dir / "export_audit.json").write_text(
            json.dumps(audit_payload, indent=2), encoding="utf-8"
        )

        audit_csv_cols = [
            "campaign",
            "run_id",
            "experiment_id",
            "run_order",
            "scenario_key",
            "target_service",
            "manifest_terminal_status",
            "manifest_verified_complete",
            "export_classification",
            "sample_count",
            "evidence_complete",
            "stale_sample_count",
            "dropped_count",
            "rejected_count",
            "truncated",
            "restoration_status",
            "reason",
        ]
        with (package_dir / "export_audit.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=audit_csv_cols)
            w.writeheader()
            for r in audit_rows:
                w.writerow({k: _csv_cell(r.get(k)) for k in audit_csv_cols})

        (package_dir / "README_HANDOVER.md").write_text(
            _render_handover_readme(audit_payload), encoding="utf-8"
        )
        generate_sha256_sums(package_dir)
        return audit_payload


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Export SentinelFlow M6 raw datasets for handover.")
    p.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST_PATH)
    p.add_argument("--gateway-url", default=DEFAULT_GATEWAY_URL)
    p.add_argument("--exports-dir", type=Path, default=DEFAULT_EXPORTS_DIR)
    p.add_argument("--output-dir", type=Path, default=None)
    p.add_argument("--dry-run", action="store_true")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = _build_parser().parse_args(argv)
    exporter = DatasetExporter(
        manifest_path=args.manifest,
        gateway_url=args.gateway_url,
        exports_dir=args.exports_dir,
    )
    try:
        result = exporter.export(output_dir=args.output_dir, dry_run=args.dry_run)
        print(json.dumps(result["summary"] if args.dry_run else result["counts"], indent=2))
        return 0
    finally:
        exporter.close()


if __name__ == "__main__":
    sys.exit(main())
