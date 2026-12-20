"""Comprehensive automated tests for the independent M6 collection orchestrator."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any, Dict, List
from uuid import uuid4
import xml.etree.ElementTree as ET
import zipfile

import httpx
import pytest

from collection.orchestrator import (
    CANONICAL_SERVICE_IDS,
    CollectionHaltedError,
    CollectionOrchestrator,
    ManifestEntry,
    load_manifest,
    load_workbook_specs,
    main as orchestrator_main,
    save_manifest,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
REAL_WORKBOOK_PATH = REPO_ROOT / "SentinelFlow_M6_Experiment_Design.xlsx"


def _write_test_xlsx(path: Path, sheets: Dict[str, List[List[Any]]]) -> None:
    ns_main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    ns_rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/contenttypes">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            + "".join(
                f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                for i in range(1, len(sheets) + 1)
            )
            + "</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )

        wb_sheets_xml = []
        wb_rels_xml = []
        for idx, (name, rows) in enumerate(sheets.items(), start=1):
            wb_sheets_xml.append(f'<sheet name="{name}" sheetId="{idx}" r:id="rId{idx}"/>')
            wb_rels_xml.append(
                f'<Relationship Id="rId{idx}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{idx}.xml"/>'
            )

            ws = ET.Element(f"{{{ns_main}}}worksheet")
            sdata = ET.SubElement(ws, f"{{{ns_main}}}sheetData")
            for r_idx, row in enumerate(rows, start=1):
                r_el = ET.SubElement(sdata, f"{{{ns_main}}}row", r=str(r_idx))
                for c_idx, val in enumerate(row):
                    if val is None:
                        continue
                    col_letter = chr(ord("A") + c_idx)
                    ref = f"{col_letter}{r_idx}"
                    if isinstance(val, (int, float)) and not isinstance(val, bool):
                        c_el = ET.SubElement(r_el, f"{{{ns_main}}}c", r=ref)
                        v_el = ET.SubElement(c_el, f"{{{ns_main}}}v")
                        v_el.text = str(val)
                    else:
                        c_el = ET.SubElement(r_el, f"{{{ns_main}}}c", r=ref, t="inlineStr")
                        is_el = ET.SubElement(c_el, f"{{{ns_main}}}is")
                        t_el = ET.SubElement(is_el, f"{{{ns_main}}}t")
                        t_el.text = str(val)
            zf.writestr(f"xl/worksheets/sheet{idx}.xml", ET.tostring(ws, encoding="utf-8"))

        zf.writestr(
            "xl/workbook.xml",
            f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<workbook xmlns="{ns_main}" xmlns:r="{ns_rel}"><sheets>{"".join(wb_sheets_xml)}</sheets></workbook>',
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'{"".join(wb_rels_xml)}</Relationships>',
        )


def _sample_workbook(tmp_path: Path) -> Path:
    wb_path = tmp_path / "SentinelFlow_M6_Experiment_Design.xlsx"
    _write_test_xlsx(
        wb_path,
        {
            "Qualification 30": [
                [
                    "Run_Order",
                    "Run_ID",
                    "Campaign",
                    "Scenario",
                    "Target_Service",
                    "Users",
                    "Spawn_Rate",
                    "Duration_s",
                    "Degrade_After_s",
                    "Degrade_Duration_s",
                    "Policy_Mode",
                    "Seed",
                    "Collection_Batch",
                    "Cooldown_s",
                ],
                [1, "Q-01-01", "qualification", "normal", "None (balanced)", 5, 2, 60, None, None, "fixed", 1101001, "m6_qual", 10],
                [2, "Q-06-01", "qualification", "recovery", "heavy_compute", 20, 5, 60, 15, 33, "fixed", 1651001, "m6_qual", 10],
                [3, "Q-02-01", "qualification", "ramp_up", "identity", 25, 5, 60, None, None, "fixed", 1211001, "m6_qual", 10],
            ],
            "Read Me": [["SentinelFlow M6"], ["Ignored tab"]],
        },
    )
    return wb_path


def _full_five_service_samples() -> List[Dict[str, Any]]:
    rows = []
    for sid in CANONICAL_SERVICE_IDS.values():
        rows.append({"serviceId": sid, "source": "service", "observedAt": "2026-12-19T00:00:10Z"})
        rows.append({"serviceId": sid, "source": "gateway", "observedAt": "2026-12-19T00:00:10Z"})
    return rows


class _FakeBackend:
    def __init__(self) -> None:
        self.experiments: Dict[str, Dict[str, Any]] = {}
        self.health_ok = True
        self.persistence_status = "healthy"
        self.force_incomplete = False
        self.force_dropped = 0
        self.force_restoration = None
        self.force_truncated = False
        self.omit_service_id: str | None = None
        self.timeout_create_after_insert = False
        self.timeout_start_after_running = False
        self.stop_calls: List[str] = []
        self.create_calls = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/health":
            return httpx.Response(
                200,
                json={
                    "status": "healthy" if self.health_ok else "degraded",
                    "components": {
                        "gateway": "healthy",
                        "registry": "healthy",
                        "trafficManager": "healthy",
                        "monitoring": "healthy",
                        "persistence": self.persistence_status,
                    },
                    "serviceCount": 5,
                    "dataPlaneRouteMounted": True,
                },
            )
        if path == "/api/v1/experiments" and request.method == "GET":
            return httpx.Response(200, json={"experiments": list(self.experiments.values())})
        if path == "/api/v1/experiments" and request.method == "POST":
            self.create_calls += 1
            body = json.loads(request.content.decode("utf-8"))
            eid = str(uuid4())
            rec = {
                "id": eid,
                "name": body["name"],
                "scenarioKey": body["scenarioKey"],
                "policyMode": body["policyMode"],
                "trafficConfig": body["trafficConfig"],
                "configuration": body["configuration"],
                "status": "queued",
                "startedAt": None,
                "endedAt": None,
            }
            self.experiments[eid] = rec
            if self.timeout_create_after_insert:
                raise httpx.ReadTimeout("timed out after server created experiment", request=request)
            return httpx.Response(201, json=rec)
        if path.startswith("/api/v1/experiments/") and path.endswith("/start"):
            eid = path.split("/")[4]
            self.experiments[eid]["status"] = "running"
            self.experiments[eid]["startedAt"] = "2026-12-19T00:00:01Z"
            if self.timeout_start_after_running:
                raise httpx.ReadTimeout("timed out after server started experiment", request=request)
            return httpx.Response(200, json=self.experiments[eid])
        if path.startswith("/api/v1/experiments/") and path.endswith("/stop"):
            eid = path.split("/")[4]
            self.stop_calls.append(eid)
            self.experiments[eid]["status"] = "cancelled"
            self.experiments[eid]["endedAt"] = "2026-12-19T00:00:10Z"
            return httpx.Response(200, json=self.experiments[eid])
        if path.startswith("/api/v1/experiments/") and path.endswith("/results"):
            eid = path.split("/")[4]
            exp = self.experiments[eid]
            rest = self.force_restoration or (
                "restored" if exp["scenarioKey"] in {"degraded_service", "recovery"} else "not_required"
            )
            return httpx.Response(
                200,
                json={
                    "experiment": exp,
                    "restorationStatus": rest,
                    "completeness": {
                        "evidenceComplete": not self.force_incomplete and self.force_dropped == 0,
                        "droppedCount": self.force_dropped,
                        "rejectedCount": 0,
                        "staleSampleCount": 0,
                        "lastPersistenceError": None,
                    },
                },
            )
        if path.startswith("/api/v1/experiments/") and path.endswith("/metrics"):
            samples = [
                s
                for s in _full_five_service_samples()
                if s["serviceId"] != self.omit_service_id
            ]
            return httpx.Response(
                200,
                json={
                    "count": len(samples),
                    "samples": samples,
                    "completeness": {"truncated": self.force_truncated},
                },
            )
        if path.startswith("/api/v1/experiments/"):
            eid = path.split("/")[4]
            exp = self.experiments[eid]
            if exp["status"] == "running":
                exp["status"] = "completed"
                exp["endedAt"] = "2026-12-19T00:01:01Z"
            return httpx.Response(200, json=exp)
        return httpx.Response(404, json={"error": {"code": "NOT_FOUND"}})


@pytest.mark.skipif(not REAL_WORKBOOK_PATH.is_file(), reason="Real workbook not present")
def test_real_workbook_parses_exact_30_310_30_campaigns_and_dry_run_makes_no_http_calls():
    qual = load_workbook_specs(REAL_WORKBOOK_PATH, campaign="qualification")
    core = load_workbook_specs(REAL_WORKBOOK_PATH, campaign="core")
    chal = load_workbook_specs(REAL_WORKBOOK_PATH, campaign="challenge")
    all_specs = load_workbook_specs(REAL_WORKBOOK_PATH)

    assert len(qual) == 30
    assert len(core) == 310
    assert len(chal) == 30
    assert len(all_specs) == 370
    assert len({s.run_id for s in all_specs}) == 370
    assert [s.run_order for s in qual] == sorted(s.run_order for s in qual)
    assert any(s.target_service is None for s in qual)
    assert all(s.policy_mode == "fixed" for s in all_specs)
    assert any(s.spawn_rate == 2.5 for s in chal)

    rc = orchestrator_main(
        ["--workbook", str(REAL_WORKBOOK_PATH), "--campaign", "qualification", "--dry-run"]
    )
    assert rc == 0


def test_workbook_validation_rejects_duplicates_bad_policy_and_malformed_rows(tmp_path: Path):
    dup_wb = tmp_path / "dup.xlsx"
    _write_test_xlsx(
        dup_wb,
        {
            "Qualification 30": [
                ["Run_ID", "Campaign", "Scenario", "Users", "Spawn_Rate", "Duration_s", "Policy_Mode", "Seed"],
                ["Q-1", "qualification", "normal", 5, 2, 60, "fixed", 1],
                ["Q-1", "qualification", "normal", 5, 2, 60, "fixed", 2],
            ]
        },
    )
    with pytest.raises(ValueError, match="Duplicate run_id"):
        load_workbook_specs(dup_wb)

    adaptive_wb = tmp_path / "adaptive.xlsx"
    _write_test_xlsx(
        adaptive_wb,
        {
            "Qualification 30": [
                ["Run_ID", "Campaign", "Scenario", "Users", "Spawn_Rate", "Duration_s", "Policy_Mode", "Seed"],
                ["Q-1", "qualification", "normal", 5, 2, 60, "adaptive", 1],
            ]
        },
    )
    with pytest.raises(ValueError, match="fixed"):
        load_workbook_specs(adaptive_wb)

    bad_target_wb = tmp_path / "bad_target.xlsx"
    _write_test_xlsx(
        bad_target_wb,
        {
            "Qualification 30": [
                ["Run_ID", "Campaign", "Scenario", "Target_Service", "Users", "Spawn_Rate", "Duration_s", "Policy_Mode", "Seed"],
                ["Q-1", "qualification", "normal", "unknown_svc", 5, 2, 60, "fixed", 1],
            ]
        },
    )
    with pytest.raises(ValueError, match="target_service"):
        load_workbook_specs(bad_target_wb)


def test_resume_handles_completed_cancelled_failed_and_blocks_on_running(tmp_path: Path):
    wb_path = _sample_workbook(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    specs = load_workbook_specs(wb_path, campaign="qualification")
    backend = _FakeBackend()
    sleeps: List[float] = []
    client = httpx.Client(base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(backend.handler))
    orch = CollectionOrchestrator(
        manifest_path=manifest_path,
        cooldown_seconds=10.0,
        http_client=client,
        sleep_fn=sleeps.append,
    )

    # Run first experiment (Q-01-01)
    m1 = orch.run_campaign(specs, batch_size=1)
    assert m1["Q-01-01"].verified_complete is True

    # Simulate Q-06-01 was cancelled earlier (preserved, not retried, not marked successful)
    # and resume finishes Q-02-01!
    cancelled_id = str(uuid4())
    backend.experiments[cancelled_id] = {
        "id": cancelled_id,
        "name": "cancelled-run",
        "scenarioKey": "recovery",
        "policyMode": "fixed",
        "trafficConfig": {"users": 20, "spawnRate": 5.0, "durationSeconds": 60, "targetService": "heavy_compute"},
        "configuration": {"workbookRunId": "Q-06-01"},
        "status": "cancelled",
        "startedAt": "2026-12-19T00:02:00Z",
        "endedAt": "2026-12-19T00:02:10Z",
    }
    m1["Q-06-01"] = ManifestEntry.from_spec(specs[1])
    m1["Q-06-01"].experiment_id = cancelled_id
    save_manifest(manifest_path, m1)

    m2 = orch.run_campaign(specs, resume=True)
    assert m2["Q-01-01"].verified_complete is True
    assert m2["Q-06-01"].terminal_status == "cancelled"
    assert m2["Q-06-01"].verified_complete is False
    assert m2["Q-02-01"].verified_complete is True
    assert backend.create_calls == 2  # Q-01-01 + Q-02-01 only; Q-06-01 never silently retried!

    # If an experiment is still running on backend, resume halts.
    q2_id = m2["Q-02-01"].experiment_id
    assert q2_id is not None
    backend.experiments[q2_id]["status"] = "running"
    with pytest.raises(CollectionHaltedError, match="currently 'running'"):
        orch.run_campaign(specs, resume=True)


def test_ambiguous_create_and_start_timeouts_prevent_duplicate_creation(tmp_path: Path):
    wb_path = _sample_workbook(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    specs = load_workbook_specs(wb_path, campaign="qualification")
    backend = _FakeBackend()
    client = httpx.Client(base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(backend.handler))
    orch = CollectionOrchestrator(
        manifest_path=manifest_path,
        cooldown_seconds=10.0,
        http_client=client,
        sleep_fn=lambda _s: None,
    )

    # 1. Create request times out after backend accepted it -> reconciles ID, marks ambiguous, halts.
    backend.timeout_create_after_insert = True
    with pytest.raises(CollectionHaltedError, match="Create timed out"):
        orch.run_campaign(specs)
    saved = load_manifest(manifest_path)
    assert saved["Q-01-01"].ambiguous is True
    assert saved["Q-01-01"].experiment_id is not None
    assert backend.create_calls == 1

    # Retrying without --resume refuses duplicate creation.
    backend.timeout_create_after_insert = False
    with pytest.raises(CollectionHaltedError, match="already exists"):
        orch.run_campaign(specs, resume=False)
    assert backend.create_calls == 1

    # 2. Start request times out after backend marked it running -> recovers cleanly without duplicate POST.
    manifest_path.unlink()
    backend.experiments.clear()
    backend.create_calls = 0
    backend.timeout_start_after_running = True
    saved2 = orch.run_campaign([specs[0]])
    assert saved2["Q-01-01"].ambiguous is False
    assert saved2["Q-01-01"].verified_complete is True
    assert backend.create_calls == 1

    # 3. Start request times out and status lookup fails -> marks ambiguous and halts safely.
    manifest_path.unlink()
    backend.experiments.clear()
    backend.create_calls = 0
    orig_handler = backend.handler

    def start_timeout_and_lookup_500(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.startswith("/api/v1/experiments/"):
            return httpx.Response(500, json={"error": {"message": "DB down"}})
        return orig_handler(request)

    client_broken = httpx.Client(
        base_url="http://127.0.0.1:8000",
        transport=httpx.MockTransport(start_timeout_and_lookup_500),
    )
    orch_broken = CollectionOrchestrator(
        manifest_path=manifest_path,
        cooldown_seconds=10.0,
        http_client=client_broken,
        sleep_fn=lambda _s: None,
    )
    with pytest.raises(CollectionHaltedError, match="Start timed out"):
        orch_broken.run_campaign([specs[0]])
    saved3 = load_manifest(manifest_path)
    assert saved3["Q-01-01"].ambiguous is True
    assert backend.create_calls == 1


def test_health_truncation_missing_service_restoration_and_corrupt_manifest(tmp_path: Path):
    wb_path = _sample_workbook(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    specs = load_workbook_specs(wb_path, campaign="qualification")
    backend = _FakeBackend()
    client = httpx.Client(base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(backend.handler))
    orch = CollectionOrchestrator(
        manifest_path=manifest_path,
        cooldown_seconds=10.0,
        http_client=client,
        sleep_fn=lambda _s: None,
    )

    # Truncated metrics -> halts
    backend.force_truncated = True
    with pytest.raises(CollectionHaltedError, match="truncated"):
        orch.run_campaign([specs[0]])

    # Missing service in metrics -> halts
    manifest_path.unlink()
    backend.experiments.clear()
    backend.force_truncated = False
    backend.omit_service_id = CANONICAL_SERVICE_IDS["worker"]
    with pytest.raises(CollectionHaltedError, match="Missing service metrics"):
        orch.run_campaign([specs[0]])

    # Corrupt manifest is never overwritten
    manifest_path.write_text("{corrupt json", encoding="utf-8")
    with pytest.raises(CollectionHaltedError, match="corrupt or unreadable"):
        orch.run_campaign([specs[0]], resume=True)
    assert manifest_path.read_text(encoding="utf-8") == "{corrupt json"


def test_interruption_stops_active_experiment_confirms_terminal_and_persists_atomically(tmp_path: Path):
    wb_path = _sample_workbook(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    specs = load_workbook_specs(wb_path, campaign="qualification")
    backend = _FakeBackend()
    orig_handler = backend.handler

    def sticky_running(request: httpx.Request) -> httpx.Response:
        if (
            request.method == "GET"
            and request.url.path.startswith("/api/v1/experiments/")
            and not request.url.path.endswith(("/results", "/metrics"))
        ):
            eid = request.url.path.split("/")[4]
            return httpx.Response(200, json=backend.experiments[eid])
        return orig_handler(request)

    client = httpx.Client(base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(sticky_running))
    orch = CollectionOrchestrator(
        manifest_path=manifest_path,
        cooldown_seconds=10.0,
        http_client=client,
        sleep_fn=lambda _s: orch.request_stop(),
    )

    with pytest.raises(CollectionHaltedError, match="Interrupted"):
        orch.run_campaign(specs)
    assert len(backend.stop_calls) == 1
    assert not manifest_path.with_suffix(".json.tmp").exists()
    saved = load_manifest(manifest_path)
    assert saved["Q-01-01"].terminal_status == "cancelled"
    assert saved["Q-01-01"].ambiguous is False
    assert saved["Q-01-01"].verified_complete is False
    assert "Q-06-01" not in saved


def test_list_experiments_retries_transient_500_and_succeeds_without_extra_create(tmp_path: Path):
    wb_path = _sample_workbook(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    specs = load_workbook_specs(wb_path, campaign="qualification")
    backend = _FakeBackend()
    list_attempts = 0
    sleeps: List[float] = []

    def flaky_500_handler(request: httpx.Request) -> httpx.Response:
        nonlocal list_attempts
        if request.method == "GET" and request.url.path == "/api/v1/experiments":
            list_attempts += 1
            if list_attempts == 1:
                return httpx.Response(500, json={"error": {"message": "TimeoutError"}})
        return backend.handler(request)

    client = httpx.Client(base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(flaky_500_handler))
    orch = CollectionOrchestrator(
        manifest_path=manifest_path,
        cooldown_seconds=10.0,
        http_client=client,
        sleep_fn=sleeps.append,
    )

    orch.run_campaign([specs[0]])
    assert list_attempts >= 2
    assert sleeps[0] == 1.0
    assert backend.create_calls == 1
    saved = load_manifest(manifest_path)
    assert saved["Q-01-01"].verified_complete is True


def test_list_experiments_retries_timeout_and_succeeds_without_extra_create(tmp_path: Path):
    wb_path = _sample_workbook(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    specs = load_workbook_specs(wb_path, campaign="qualification")
    backend = _FakeBackend()
    list_attempts = 0
    sleeps: List[float] = []

    def timeout_then_ok_handler(request: httpx.Request) -> httpx.Response:
        nonlocal list_attempts
        if request.method == "GET" and request.url.path == "/api/v1/experiments":
            list_attempts += 1
            if list_attempts == 1:
                raise httpx.ReadTimeout("simulated read timeout", request=request)
        return backend.handler(request)

    client = httpx.Client(base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(timeout_then_ok_handler))
    orch = CollectionOrchestrator(
        manifest_path=manifest_path,
        cooldown_seconds=10.0,
        http_client=client,
        sleep_fn=sleeps.append,
    )

    orch.run_campaign([specs[0]])
    assert list_attempts >= 2
    assert sleeps[0] == 1.0
    assert backend.create_calls == 1
    saved = load_manifest(manifest_path)
    assert saved["Q-01-01"].verified_complete is True


def test_list_experiments_halts_safely_after_three_failed_attempts(tmp_path: Path):
    wb_path = _sample_workbook(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    specs = load_workbook_specs(wb_path, campaign="qualification")
    backend = _FakeBackend()
    list_attempts = 0
    sleeps: List[float] = []

    def always_500_handler(request: httpx.Request) -> httpx.Response:
        nonlocal list_attempts
        if request.method == "GET" and request.url.path == "/api/v1/experiments":
            list_attempts += 1
            return httpx.Response(500, json={"error": {"message": "TimeoutError"}})
        return backend.handler(request)

    client = httpx.Client(base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(always_500_handler))
    orch = CollectionOrchestrator(
        manifest_path=manifest_path,
        cooldown_seconds=10.0,
        http_client=client,
        sleep_fn=sleeps.append,
    )

    with pytest.raises(CollectionHaltedError, match=r"/api/v1/experiments\?limit=200.*3 attempt\(s\).*HTTP 500"):
        orch.run_campaign([specs[0]])
    assert list_attempts == 3
    assert sleeps == [1.0, 2.0]
    assert backend.create_calls == 0


def test_list_experiments_does_not_retry_non_retryable_4xx(tmp_path: Path):
    wb_path = _sample_workbook(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    specs = load_workbook_specs(wb_path, campaign="qualification")
    backend = _FakeBackend()
    list_attempts = 0
    sleeps: List[float] = []

    def bad_request_handler(request: httpx.Request) -> httpx.Response:
        nonlocal list_attempts
        if request.method == "GET" and request.url.path == "/api/v1/experiments":
            list_attempts += 1
            return httpx.Response(400, json={"error": {"message": "Bad Request"}})
        return backend.handler(request)

    client = httpx.Client(base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(bad_request_handler))
    orch = CollectionOrchestrator(
        manifest_path=manifest_path,
        cooldown_seconds=10.0,
        http_client=client,
        sleep_fn=sleeps.append,
    )

    with pytest.raises(CollectionHaltedError, match=r"/api/v1/experiments\?limit=200.*1 attempt\(s\).*HTTP 400"):
        orch.run_campaign([specs[0]])
    assert list_attempts == 1
    assert sleeps == []
    assert backend.create_calls == 0


def test_transient_get_retries_on_health_detail_results_and_metrics(tmp_path: Path):
    wb_path = _sample_workbook(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    specs = load_workbook_specs(wb_path, campaign="qualification")
    backend = _FakeBackend()
    counts = {"health": 0, "detail": 0, "results": 0, "metrics": 0}
    sleeps: List[float] = []

    def flaky_gets_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path == "/api/v1/health":
            counts["health"] += 1
            if counts["health"] == 1:
                return httpx.Response(503)
        elif request.method == "GET" and path.startswith("/api/v1/experiments/") and path.endswith("/results"):
            counts["results"] += 1
            if counts["results"] == 1:
                raise httpx.ReadTimeout("results timeout", request=request)
        elif request.method == "GET" and path.startswith("/api/v1/experiments/") and path.endswith("/metrics"):
            counts["metrics"] += 1
            if counts["metrics"] == 1:
                raise httpx.ReadTimeout("metrics timeout", request=request)
        elif request.method == "GET" and path.startswith("/api/v1/experiments/"):
            counts["detail"] += 1
            if counts["detail"] == 1:
                return httpx.Response(502)
        return backend.handler(request)

    client = httpx.Client(base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(flaky_gets_handler))
    orch = CollectionOrchestrator(
        manifest_path=manifest_path,
        cooldown_seconds=10.0,
        http_client=client,
        sleep_fn=sleeps.append,
    )

    saved = orch.run_campaign([specs[0]])
    assert saved["Q-01-01"].verified_complete is True
    assert counts["health"] == 3
    assert counts["detail"] >= 2
    assert counts["results"] == 2
    assert counts["metrics"] == 2
    assert backend.create_calls == 1
    assert sleeps.count(1.0) >= 4


def test_start_timeout_recovery_when_running_then_completed_no_duplicate_start(tmp_path: Path):
    wb_path = _sample_workbook(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    specs = load_workbook_specs(wb_path, campaign="qualification")
    backend = _FakeBackend()
    start_calls = 0
    detail_calls = 0

    def running_then_completed_handler(request: httpx.Request) -> httpx.Response:
        nonlocal start_calls, detail_calls
        path = request.url.path
        if request.method == "POST" and path.endswith("/start"):
            start_calls += 1
            eid = path.split("/")[4]
            backend.experiments[eid]["status"] = "running"
            backend.experiments[eid]["startedAt"] = "2026-12-19T00:00:01Z"
            raise httpx.ReadTimeout("start read timeout", request=request)
        if (
            request.method == "GET"
            and path.startswith("/api/v1/experiments/")
            and not path.endswith(("/results", "/metrics"))
        ):
            detail_calls += 1
            eid = path.split("/")[4]
            exp = backend.experiments[eid]
            if detail_calls == 1:
                return httpx.Response(200, json=exp)  # still "running"
            exp["status"] = "completed"
            exp["endedAt"] = "2026-12-19T00:01:01Z"
            return httpx.Response(200, json=exp)
        return backend.handler(request)

    client = httpx.Client(
        base_url="http://127.0.0.1:8000",
        transport=httpx.MockTransport(running_then_completed_handler),
    )
    orch = CollectionOrchestrator(
        manifest_path=manifest_path,
        cooldown_seconds=10.0,
        http_client=client,
        sleep_fn=lambda _s: None,
    )

    saved = orch.run_campaign([specs[0]])
    assert start_calls == 1
    assert backend.create_calls == 1
    assert detail_calls >= 2
    assert saved["Q-01-01"].verified_complete is True
    assert saved["Q-01-01"].ambiguous is False
    assert saved["Q-01-01"].terminal_status == "completed"


def test_resume_reconciles_ambiguous_run_and_handles_elapsed_and_remaining_cooldown(tmp_path: Path):
    wb_path = _sample_workbook(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    specs = load_workbook_specs(wb_path, campaign="qualification")
    backend = _FakeBackend()

    # Pre-seed an ambiguous run in manifest whose backend record is already completed
    exp_id = str(uuid4())
    ended_at = datetime(2026, 12, 19, 0, 1, 1, tzinfo=timezone.utc)
    backend.experiments[exp_id] = {
        "id": exp_id,
        "name": "m6_qual | Q-01-01 | normal",
        "scenarioKey": specs[0].scenario_key,
        "policyMode": specs[0].policy_mode,
        "trafficConfig": {
            "users": specs[0].users,
            "spawnRate": specs[0].spawn_rate,
            "durationSeconds": specs[0].duration_seconds,
            "targetService": specs[0].target_service,
        },
        "configuration": {"workbookRunId": specs[0].run_id},
        "status": "completed",
        "startedAt": "2026-12-19T00:00:01Z",
        "endedAt": ended_at.isoformat().replace("+00:00", "Z"),
    }
    entry = ManifestEntry.from_spec(specs[0])
    entry.experiment_id = exp_id
    entry.terminal_status = "running"
    entry.ambiguous = True
    entry.cooldown_completed = False
    entry.failure_detail = "Start timed out (ReadTimeout); backend status='running'."
    save_manifest(manifest_path, {specs[0].run_id: entry})

    # Case A: Cooldown already elapsed (now = ended_at + 30s) -> no cooldown sleep for Q-01-01
    sleeps_elapsed: List[float] = []
    client = httpx.Client(base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(backend.handler))
    orch_elapsed = CollectionOrchestrator(
        manifest_path=manifest_path,
        cooldown_seconds=10.0,
        http_client=client,
        sleep_fn=sleeps_elapsed.append,
        now_fn=lambda: ended_at + timedelta(seconds=30),
    )
    m_elapsed = orch_elapsed.run_campaign([specs[0]], resume=True)
    assert m_elapsed["Q-01-01"].verified_complete is True
    assert m_elapsed["Q-01-01"].ambiguous is False
    assert m_elapsed["Q-01-01"].failure_detail is None
    assert m_elapsed["Q-01-01"].cooldown_completed is True
    assert sleeps_elapsed == []
    assert backend.create_calls == 0  # Skips already-created/verified run

    # Case B: Cooldown NOT yet elapsed (now = ended_at + 4s) -> waits remaining 6.0s
    entry.cooldown_completed = False
    entry.ambiguous = True
    save_manifest(manifest_path, {specs[0].run_id: entry})
    sleeps_remaining: List[float] = []
    orch_remaining = CollectionOrchestrator(
        manifest_path=manifest_path,
        cooldown_seconds=10.0,
        http_client=client,
        sleep_fn=sleeps_remaining.append,
        now_fn=lambda: ended_at + timedelta(seconds=4),
    )
    m_remaining = orch_remaining.run_campaign([specs[0]], resume=True)
    assert m_remaining["Q-01-01"].cooldown_completed is True
    assert sleeps_remaining == [6.0]
    assert backend.create_calls == 0


def test_persistent_outage_exhausts_retry_budget_and_genuine_failed_experiment_preserved(tmp_path: Path):
    wb_path = _sample_workbook(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    specs = load_workbook_specs(wb_path, campaign="qualification")
    backend = _FakeBackend()
    sleeps: List[float] = []

    def persistent_results_503(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/results"):
            return httpx.Response(503)
        return backend.handler(request)

    client = httpx.Client(
        base_url="http://127.0.0.1:8000",
        transport=httpx.MockTransport(persistent_results_503),
    )
    orch = CollectionOrchestrator(
        manifest_path=manifest_path,
        cooldown_seconds=10.0,
        http_client=client,
        sleep_fn=sleeps.append,
    )

    with pytest.raises(CollectionHaltedError, match="Results lookup failed"):
        orch.run_campaign([specs[0]])
    assert sleeps == [1.0, 2.0] or sleeps[-2:] == [1.0, 2.0]
    saved = load_manifest(manifest_path)
    assert saved["Q-01-01"].experiment_id is not None
    assert saved["Q-01-01"].verified_complete is False

    # Genuine failed experiment is preserved on resume without retrying it
    eid = saved["Q-01-01"].experiment_id
    backend.experiments[eid]["status"] = "failed"
    backend.experiments[eid]["failureReason"] = "locust exited 1"
    client_ok = httpx.Client(base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(backend.handler))
    orch_ok = CollectionOrchestrator(
        manifest_path=manifest_path,
        cooldown_seconds=10.0,
        http_client=client_ok,
        sleep_fn=lambda _s: None,
    )
    resumed = orch_ok.run_campaign([specs[0]], resume=True)
    assert resumed["Q-01-01"].terminal_status == "failed"
    assert resumed["Q-01-01"].verified_complete is False
    assert backend.create_calls == 1
