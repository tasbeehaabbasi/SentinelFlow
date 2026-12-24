"""Tests for the read-only M6 raw dataset exporter."""
from __future__ import annotations

import csv
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List
from uuid import uuid4

import httpx
import pytest

from collection.exporter import (
    DatasetExporter,
    ExportValidationError,
    MANUALLY_RECONCILED_CORE_RUNS,
)
from collection.orchestrator import CANONICAL_SERVICE_IDS, ManifestEntry, save_manifest


def _make_sample(
    exp_id: str,
    svc_id: str,
    source: str,
    observed_at: str,
    *,
    cpu: float | None = 12.5,
    latency_ms: float | None = 15.0,
    rps: float = 4.0,
    error_rate: float | None = 0.0,
    queue_depth: int | None = 0,
    sample_count: int = 2,
) -> Dict[str, Any]:
    return {
        "experimentId": exp_id,
        "serviceId": svc_id,
        "source": source,
        "observedAt": observed_at,
        "windowStart": observed_at,
        "windowEnd": observed_at,
        "cpu": cpu if source == "service" else None,
        "latencyMs": latency_ms,
        "rps": rps,
        "errorRate": error_rate,
        "queueDepth": queue_depth if source == "gateway" else None,
        "sampleCount": sample_count,
        "isStale": False,
        "metadata": {"cycle_at": observed_at},
    }


class _FakeExportBackend:
    def __init__(self) -> None:
        self.experiments: Dict[str, Dict[str, Any]] = {}
        self.samples_by_exp: Dict[str, List[Dict[str, Any]]] = {}
        self.completeness_overrides: Dict[str, Dict[str, Any]] = {}
        self.transient_failures_left: Dict[str, int] = {}

    def seed_run(
        self,
        exp_id: str,
        *,
        status: str = "completed",
        evidence_complete: bool = True,
        samples: List[Dict[str, Any]] | None = None,
    ) -> None:
        self.experiments[exp_id] = {
            "id": exp_id,
            "status": status,
        }
        if samples is None:
            sid = CANONICAL_SERVICE_IDS["identity"]
            samples = [
                _make_sample(
                    exp_id,
                    sid,
                    "service",
                    "2026-12-19T00:00:10Z",
                    latency_ms=None,
                    error_rate=None,
                    sample_count=0,
                ),
                _make_sample(
                    exp_id,
                    sid,
                    "gateway",
                    "2026-12-19T00:00:10Z",
                    latency_ms=12.0,
                    error_rate=0.0,
                    queue_depth=1,
                    sample_count=1,
                ),
            ]
        self.samples_by_exp[exp_id] = samples
        self.completeness_overrides[exp_id] = {
            "evidenceComplete": evidence_complete,
            "sampleCount": len(samples),
            "staleSampleCount": 0,
            "droppedCount": 0,
            "rejectedCount": 0,
            "truncated": False,
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        key = f"{request.method} {request.url.path}"
        if self.transient_failures_left.get(key, 0) > 0:
            self.transient_failures_left[key] -= 1
            if "metrics" in request.url.path:
                raise httpx.ReadTimeout("transient read timeout", request=request)
            return httpx.Response(503, json={"error": "transient"})

        parts = request.url.path.strip("/").split("/")
        if len(parts) < 4 or parts[:3] != ["api", "v1", "experiments"]:
            return httpx.Response(404)
        exp_id = parts[3]
        if exp_id not in self.experiments:
            return httpx.Response(404)

        if len(parts) == 4:
            return httpx.Response(200, json=self.experiments[exp_id])
        if parts[4] == "results":
            comp = self.completeness_overrides[exp_id]
            return httpx.Response(
                200,
                json={
                    "experiment": self.experiments[exp_id],
                    "restorationStatus": "not_required",
                    "completeness": comp,
                },
            )
        if parts[4] == "metrics":
            samples = self.samples_by_exp[exp_id]
            comp = self.completeness_overrides[exp_id]
            return httpx.Response(
                200,
                json={
                    "experimentId": exp_id,
                    "count": len(samples),
                    "samples": samples,
                    "completeness": comp,
                },
            )
        return httpx.Response(404)


def test_exporter_end_to_end_classification_null_preservation_retries_and_checksums(tmp_path: Path):
    manifest_path = tmp_path / "manifest.json"
    exports_dir = tmp_path / "exports"
    backend = _FakeExportBackend()

    # 1. Verified core run
    e_core_ver = str(uuid4())
    backend.seed_run(e_core_ver)
    # 2. Manually reconciled core run
    rec_run_id, e_core_rec = next(iter(MANUALLY_RECONCILED_CORE_RUNS.items()))
    backend.seed_run(e_core_rec)
    # 3. Excluded failed core run (with partial samples)
    e_core_fail = str(uuid4())
    backend.seed_run(e_core_fail, status="failed", evidence_complete=False)
    # 4. Verified qualification run
    e_qual_ver = str(uuid4())
    backend.seed_run(e_qual_ver)

    # Inject transient 503 + ReadTimeout on first attempts
    backend.transient_failures_left[f"GET /api/v1/experiments/{e_core_ver}/results"] = 1
    backend.transient_failures_left[f"GET /api/v1/experiments/{e_core_rec}/metrics"] = 1

    entries = {
        "C-01-01-1-01": ManifestEntry(
            run_id="C-01-01-1-01",
            campaign="core",
            experiment_id=e_core_ver,
            scenario_key="normal",
            target_service=None,
            users=5,
            spawn_rate=2.0,
            duration_seconds=60,
            seed=1001,
            collection_batch="m6_core_v1",
            split="train",
            run_order=1,
            terminal_status="completed",
            verified_complete=True,
        ),
        rec_run_id: ManifestEntry(
            run_id=rec_run_id,
            campaign="core",
            experiment_id=e_core_rec,
            scenario_key="sustained_load",
            target_service="query",
            users=25,
            spawn_rate=5.0,
            duration_seconds=60,
            seed=1002,
            collection_batch="m6_core_v1",
            split="train",
            run_order=2,
            terminal_status="completed",
            verified_complete=False,
            failure_detail="Metrics retrieval failed: ReadTimeout",
        ),
        "C-01-02-2-01": ManifestEntry(
            run_id="C-01-02-2-01",
            campaign="core",
            experiment_id=e_core_fail,
            scenario_key="normal",
            target_service="core_api",
            users=8,
            spawn_rate=3.0,
            duration_seconds=60,
            seed=1003,
            collection_batch="m6_core_v1",
            split="train",
            run_order=3,
            terminal_status="failed",
            verified_complete=False,
            failure_detail="experiment_start_failed: TimeoutError",
        ),
        "Q-01-01": ManifestEntry(
            run_id="Q-01-01",
            campaign="qualification",
            experiment_id=e_qual_ver,
            scenario_key="normal",
            target_service=None,
            users=5,
            spawn_rate=2.0,
            duration_seconds=60,
            seed=2001,
            collection_batch="m6_qual",
            split="qualification",
            run_order=1,
            terminal_status="completed",
            verified_complete=True,
        ),
    }
    save_manifest(manifest_path, entries)
    original_manifest_bytes = manifest_path.read_bytes()

    sleeps: List[float] = []
    client = httpx.Client(base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(backend.handler))
    exporter = DatasetExporter(
        manifest_path=manifest_path,
        exports_dir=exports_dir,
        http_client=client,
        sleep_fn=sleeps.append,
    )

    dry = exporter.export(dry_run=True)
    assert dry["summary"]["core"] == {"discovered": 3, "verified": 1, "manually_reconciled": 1, "excluded": 1}
    assert dry["summary"]["qualification"] == {"discovered": 1, "verified": 1, "manually_reconciled": 0, "excluded": 0}

    pkg_dir = exports_dir / "M6_Handover_test"
    audit = exporter.export(output_dir=pkg_dir)

    # Original manifest untouched
    assert manifest_path.read_bytes() == original_manifest_bytes
    assert sleeps == [1.0, 1.0]

    assert audit["counts"]["byCampaign"]["core"]["included"] == 2
    assert audit["counts"]["byCampaign"]["core"]["manuallyReconciled"] == 1
    assert audit["counts"]["byCampaign"]["core"]["excluded"] == 1
    assert audit["counts"]["byCampaign"]["core"]["exportedSamples"] == 4
    assert audit["counts"]["byCampaign"]["qualification"]["included"] == 1
    assert audit["counts"]["byCampaign"]["qualification"]["exportedSamples"] == 2
    assert audit["counts"]["rowTotalsCheck"]["core"]["matches"] is True
    assert audit["counts"]["rowTotalsCheck"]["qualification"]["matches"] is True

    # Null preservation in CSV (latencyMs/errorRate/queueDepth stay "" not "0")
    with (pkg_dir / "core" / "core_metrics_raw.csv").open("r", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 4
    svc_row = next(r for r in rows if r["run_id"] == "C-01-01-1-01" and r["source"] == "service")
    assert svc_row["latencyMs"] == ""
    assert svc_row["errorRate"] == ""
    assert svc_row["queueDepth"] == ""
    assert svc_row["cpu"] == "12.5"
    assert json.loads(svc_row["metadata"]) == {"cycle_at": "2026-12-19T00:00:10Z"}
    assert svc_row["service_key"] == "identity"

    # Excluded partial metrics preserved separately
    assert (pkg_dir / "excluded" / "partial_metrics" / f"C-01-02-2-01__{e_core_fail}.json").is_file()

    # Checksums verify cleanly
    sums_lines = (pkg_dir / "SHA256SUMS.txt").read_text(encoding="utf-8").strip().splitlines()
    assert len(sums_lines) >= 10
    for line in sums_lines:
        expected_hex, rel_path = line.split("  ", 1)
        actual_hex = hashlib.sha256((pkg_dir / rel_path).read_bytes()).hexdigest()
        assert actual_hex == expected_hex


def test_exporter_rejects_bad_completeness_and_duplicate_ids(tmp_path: Path):
    manifest_path = tmp_path / "manifest.json"
    exports_dir = tmp_path / "exports"
    backend = _FakeExportBackend()

    exp_id = str(uuid4())
    sid = CANONICAL_SERVICE_IDS["identity"]
    # Duplicate sample identity
    dup_samples = [
        _make_sample(exp_id, sid, "service", "2026-12-19T00:00:10Z"),
        _make_sample(exp_id, sid, "service", "2026-12-19T00:00:10Z"),
    ]
    backend.seed_run(exp_id, samples=dup_samples)

    entries = {
        "C-01-01-1-01": ManifestEntry(
            run_id="C-01-01-1-01",
            campaign="core",
            experiment_id=exp_id,
            scenario_key="normal",
            users=5,
            spawn_rate=2.0,
            duration_seconds=60,
            seed=1,
            collection_batch="m6_core_v1",
            terminal_status="completed",
            verified_complete=True,
        )
    }
    save_manifest(manifest_path, entries)
    client = httpx.Client(base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(backend.handler))
    exporter = DatasetExporter(manifest_path=manifest_path, exports_dir=exports_dir, http_client=client)

    audit = exporter.export(output_dir=exports_dir / "dup_sample_pkg")
    assert audit["counts"]["byCampaign"]["core"]["included"] == 0
    assert audit["counts"]["byCampaign"]["core"]["exportError"] == 1
    assert "Duplicate sample identity" in audit["runs"][0]["reason"]

    # Duplicate experiment_id among eligible runs raises before export
    entries["C-01-01-1-02"] = ManifestEntry(
        run_id="C-01-01-1-02",
        campaign="core",
        experiment_id=exp_id,
        scenario_key="normal",
        users=5,
        spawn_rate=2.0,
        duration_seconds=60,
        seed=2,
        collection_batch="m6_core_v1",
        terminal_status="completed",
        verified_complete=True,
    )
    save_manifest(manifest_path, entries)
    with pytest.raises(ExportValidationError, match="Duplicate experiment_id"):
        exporter.export(dry_run=True)

    # Non-retryable 404 is not retried
    sleeps: List[float] = []
    exporter_404 = DatasetExporter(
        manifest_path=manifest_path,
        exports_dir=exports_dir,
        http_client=client,
        sleep_fn=sleeps.append,
    )
    with pytest.raises(ExportValidationError, match="HTTP 404"):
        exporter_404._get_with_retry("/api/v1/experiments/nonexistent")
    assert sleeps == []
