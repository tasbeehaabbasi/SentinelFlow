"""Independent M6 experiment collection orchestrator for SentinelFlow.

Reads approved experiment configurations from `SentinelFlow_M6_Experiment_Design.xlsx`
and drives the existing SentinelFlow REST API sequentially without requiring an
active Antigravity session.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import logging
import math
import os
from pathlib import Path
import re
import signal
import sys
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple
from uuid import NAMESPACE_DNS, UUID, uuid5
import xml.etree.ElementTree as ET
import zipfile

import httpx

logger = logging.getLogger("sentinelflow.collection")

VALID_CAMPAIGNS = ("qualification", "core", "challenge")
CANONICAL_SERVICE_KEYS: Tuple[str, ...] = (
    "identity",
    "core_api",
    "query",
    "worker",
    "heavy_compute",
)
CANONICAL_SERVICE_IDS: Dict[str, str] = {
    k: str(uuid5(NAMESPACE_DNS, f"sentinelflow.service.{k}"))
    for k in CANONICAL_SERVICE_KEYS
}
VALID_SCENARIOS = frozenset(
    {"normal", "ramp_up", "burst", "sustained_load", "degraded_service", "recovery"}
)
ACTIVE_STATUSES = frozenset({"starting", "running", "stopping"})
TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled", "incomplete"})
MIN_COOLDOWN_SECONDS = 10.0
POST_COMPLETION_FLUSH_WAIT_SECONDS = 2.0
STOP_CONFIRM_TIMEOUT_SECONDS = 30.0
DEFAULT_GATEWAY_URL = "http://127.0.0.1:8000"
DEFAULT_WORKBOOK_PATH = (
    Path(__file__).resolve().parents[2] / "SentinelFlow_M6_Experiment_Design.xlsx"
)
DEFAULT_MANIFEST_PATH = Path(__file__).resolve().parent / "manifest.json"
DEFAULT_POLL_INTERVAL_SECONDS = 1.0
DEFAULT_TIMEOUT_BUFFER_SECONDS = 45.0
LIST_EXPERIMENTS_MAX_ATTEMPTS = 3
LIST_EXPERIMENTS_BACKOFF_SECONDS: Tuple[float, ...] = (1.0, 2.0)
LIST_EXPERIMENTS_RETRY_STATUSES = frozenset({500, 502, 503, 504})
GET_RETRY_MAX_ATTEMPTS = 3
GET_RETRY_BASE_DELAY_SECONDS = 1.0
GET_RETRY_MAX_DELAY_SECONDS = 4.0
RETRYABLE_GET_STATUSES = frozenset({500, 502, 503, 504})

_CELL_COL_RE = re.compile(r"^([A-Z]+)")
_NONE_STRINGS = frozenset({"none", "none (balanced)", "null", "na", "n/a", "-"})


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_iso_utc(value: Optional[str]) -> Optional[datetime]:
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _normalize_header(raw: Any) -> str:
    text = str(raw or "").strip().lower()
    text = re.sub(r"\([^)]*\)", "", text)
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return text


_HEADER_ALIASES: Dict[str, str] = {
    "run_order": "run_order",
    "runorder": "run_order",
    "run_id": "run_id",
    "runid": "run_id",
    "id": "run_id",
    "campaign": "campaign",
    "tier": "campaign",
    "phase": "campaign",
    "scenario": "scenario_key",
    "scenario_key": "scenario_key",
    "scenariokey": "scenario_key",
    "scenario_rep": "scenario_rep",
    "intensity": "intensity",
    "policy": "policy_mode",
    "policy_mode": "policy_mode",
    "policymode": "policy_mode",
    "target_service": "target_service",
    "targetservice": "target_service",
    "target": "target_service",
    "users": "users",
    "user_count": "users",
    "spawn_rate": "spawn_rate",
    "spawnrate": "spawn_rate",
    "duration": "duration_seconds",
    "duration_s": "duration_seconds",
    "duration_seconds": "duration_seconds",
    "durationseconds": "duration_seconds",
    "degrade_after": "degrade_after_seconds",
    "degrade_after_s": "degrade_after_seconds",
    "degrade_after_seconds": "degrade_after_seconds",
    "degradeafterseconds": "degrade_after_seconds",
    "degrade_duration": "degrade_duration_seconds",
    "degrade_duration_s": "degrade_duration_seconds",
    "degrade_duration_seconds": "degrade_duration_seconds",
    "degradedurationseconds": "degrade_duration_seconds",
    "seed": "seed",
    "load_seed": "seed",
    "collection_batch": "collection_batch",
    "collectionbatch": "collection_batch",
    "batch": "collection_batch",
    "split": "split",
    "cooldown": "cooldown_seconds",
    "cooldown_s": "cooldown_seconds",
    "cooldown_seconds": "cooldown_seconds",
    "purpose": "purpose",
    "name": "name",
    "experiment_name": "name",
    "notes": "notes",
}


def _col_index(col_letters: str) -> int:
    idx = 0
    for ch in col_letters:
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def _read_xlsx_stdlib(workbook_path: Path) -> Dict[str, List[List[Any]]]:
    """Read `.xlsx` sheets using Python stdlib (`zipfile` + `ElementTree`)."""
    ns_main = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    ns_rel = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    ns_pkg = "{http://schemas.openxmlformats.org/package/2006/relationships}"

    sheets: Dict[str, List[List[Any]]] = {}
    with zipfile.ZipFile(workbook_path, "r") as zf:
        shared_strings: List[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sst_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sst_root.findall(f"{ns_main}si"):
                parts = [t.text or "" for t in si.iter(f"{ns_main}t")]
                shared_strings.append("".join(parts))

        wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
        rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        rel_targets: Dict[str, str] = {}
        for rel in rels_root.findall(f"{ns_pkg}Relationship"):
            rid = rel.attrib.get("Id", "")
            target = rel.attrib.get("Target", "").lstrip("/")
            if not target.startswith("xl/"):
                target = f"xl/{target}"
            rel_targets[rid] = target

        for sheet_el in wb_root.findall(f".//{ns_main}sheet"):
            name = sheet_el.attrib.get("name", "")
            rid = sheet_el.attrib.get(f"{ns_rel}id", "")
            target = rel_targets.get(rid)
            if not target or target not in zf.namelist():
                continue

            ws_root = ET.fromstring(zf.read(target))
            rows_out: List[List[Any]] = []
            for row_el in ws_root.findall(f".//{ns_main}sheetData/{ns_main}row"):
                row_cells: Dict[int, Any] = {}
                max_col = -1
                for cell_el in row_el.findall(f"{ns_main}c"):
                    ref = cell_el.attrib.get("r", "")
                    match = _CELL_COL_RE.match(ref)
                    c_idx = _col_index(match.group(1)) if match else (max_col + 1)
                    max_col = max(max_col, c_idx)
                    ctype = cell_el.attrib.get("t", "")

                    val: Any = None
                    if ctype == "inlineStr":
                        parts = [t.text or "" for t in cell_el.iter(f"{ns_main}t")]
                        val = "".join(parts)
                    else:
                        v_el = cell_el.find(f"{ns_main}v")
                        raw_v = v_el.text if v_el is not None else None
                        if raw_v is not None:
                            if ctype == "s":
                                val = shared_strings[int(raw_v)]
                            elif ctype == "b":
                                val = raw_v == "1"
                            elif ctype in {"str", "e"}:
                                val = raw_v
                            else:
                                try:
                                    num = float(raw_v)
                                    val = int(num) if num.is_integer() else num
                                except ValueError:
                                    val = raw_v
                    row_cells[c_idx] = val

                if max_col >= 0:
                    rows_out.append([row_cells.get(i) for i in range(max_col + 1)])
            sheets[name] = rows_out
    return sheets


def _parse_optional_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    cleaned = str(value).strip()
    if not cleaned or cleaned.lower() in _NONE_STRINGS:
        return None
    return cleaned


def _parse_optional_float(value: Any, field_name: str) -> Optional[float]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, str) and value.strip().lower() in _NONE_STRINGS:
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field_name} cannot be boolean")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{field_name} must be finite, got {value!r}")
    return num


def _parse_int(value: Any, field_name: str) -> int:
    if value is None or isinstance(value, bool):
        raise ValueError(f"{field_name} must be an integer, got {value!r}")
    if isinstance(value, str):
        value = value.strip()
        if not value:
            raise ValueError(f"{field_name} is empty")
    num = float(value)
    if not math.isfinite(num) or not num.is_integer():
        raise ValueError(f"{field_name} must be an integer, got {value!r}")
    return int(num)


@dataclass(frozen=True)
class ExperimentSpec:
    """One approved experiment specification parsed from the Excel workbook."""

    run_id: str
    campaign: str
    scenario_key: str
    policy_mode: str
    target_service: Optional[str]
    users: int
    spawn_rate: float
    duration_seconds: int
    degrade_after_seconds: Optional[float]
    degrade_duration_seconds: Optional[float]
    seed: int
    collection_batch: str
    run_order: Optional[int] = None
    scenario_rep: Optional[int] = None
    intensity: Optional[str] = None
    split: Optional[str] = None
    cooldown_seconds: float = MIN_COOLDOWN_SECONDS
    name: Optional[str] = None
    notes: Optional[str] = None

    def to_create_payload(self) -> Dict[str, Any]:
        traffic: Dict[str, Any] = {
            "users": self.users,
            "spawnRate": self.spawn_rate,
            "durationSeconds": self.duration_seconds,
        }
        if self.target_service is not None:
            traffic["targetService"] = self.target_service
        if self.degrade_after_seconds is not None:
            traffic["degradeAfterSeconds"] = self.degrade_after_seconds
        if self.degrade_duration_seconds is not None:
            traffic["degradeDurationSeconds"] = self.degrade_duration_seconds

        config: Dict[str, Any] = {
            "seed": self.seed,
            "collectionBatch": self.collection_batch,
            "workbookRunId": self.run_id,
            "campaign": self.campaign,
        }
        if self.split:
            config["split"] = self.split
        if self.intensity:
            config["intensity"] = self.intensity
        if self.scenario_rep is not None:
            config["scenarioRep"] = self.scenario_rep
        if self.run_order is not None:
            config["runOrder"] = self.run_order
        if self.notes:
            config["notes"] = self.notes[:500]

        exp_name = self.name or f"{self.collection_batch} | {self.run_id} | {self.scenario_key}"
        return {
            "name": exp_name[:200],
            "scenarioKey": self.scenario_key,
            "policyMode": self.policy_mode,
            "trafficConfig": traffic,
            "configuration": config,
        }


def _validate_spec(spec: ExperimentSpec) -> None:
    if spec.target_service is not None and spec.target_service not in CANONICAL_SERVICE_KEYS:
        raise ValueError(
            f"{spec.run_id}: invalid target_service {spec.target_service!r}; expected one of {CANONICAL_SERVICE_KEYS}"
        )
    if not (1 <= spec.users <= 1000):
        raise ValueError(f"{spec.run_id}: users must be in [1, 1000], got {spec.users}")
    if not math.isfinite(spec.spawn_rate) or not (0.0 < spec.spawn_rate <= 500.0):
        raise ValueError(f"{spec.run_id}: spawn_rate must be in (0, 500], got {spec.spawn_rate}")
    if not (1 <= spec.duration_seconds <= 3600):
        raise ValueError(f"{spec.run_id}: duration_seconds must be in [1, 3600], got {spec.duration_seconds}")
    if spec.cooldown_seconds < MIN_COOLDOWN_SECONDS:
        raise ValueError(
            f"{spec.run_id}: cooldown_seconds must be >= {MIN_COOLDOWN_SECONDS}, got {spec.cooldown_seconds}"
        )

    if spec.scenario_key not in {"degraded_service", "recovery"}:
        if spec.degrade_after_seconds is not None or spec.degrade_duration_seconds is not None:
            raise ValueError(
                f"{spec.run_id}: scenario {spec.scenario_key!r} must not define degradation timing"
            )
    elif spec.scenario_key == "degraded_service":
        after = 5.0 if spec.degrade_after_seconds is None else spec.degrade_after_seconds
        if after < 0.0 or after >= float(spec.duration_seconds):
            raise ValueError(f"{spec.run_id}: invalid degraded_service degrade_after_seconds={after}")
        if spec.degrade_duration_seconds is not None and spec.degrade_duration_seconds <= 0.0:
            raise ValueError(f"{spec.run_id}: degrade_duration_seconds must be > 0")
    else:
        # recovery
        if spec.duration_seconds < 20:
            raise ValueError(f"{spec.run_id}: recovery requires duration_seconds >= 20")
        after = (
            round(spec.duration_seconds * 0.25, 3)
            if spec.degrade_after_seconds is None
            else spec.degrade_after_seconds
        )
        dur = (
            round(spec.duration_seconds * 0.55, 3)
            if spec.degrade_duration_seconds is None
            else spec.degrade_duration_seconds
        )
        if after <= 0.0 or dur <= 0.0 or (after + dur) >= float(spec.duration_seconds):
            raise ValueError(
                f"{spec.run_id}: invalid recovery phase timing after={after}, dur={dur}, total={spec.duration_seconds}"
            )


def load_workbook_specs(
    workbook_path: Path,
    *,
    campaign: Optional[str] = None,
) -> List[ExperimentSpec]:
    """Load and validate experiment specs from `SentinelFlow_M6_Experiment_Design.xlsx`."""
    if not workbook_path.is_file():
        raise FileNotFoundError(f"Experiment workbook not found: {workbook_path}")
    if campaign is not None and campaign not in VALID_CAMPAIGNS:
        raise ValueError(f"campaign must be one of {VALID_CAMPAIGNS}, got {campaign!r}")

    raw_sheets = _read_xlsx_stdlib(workbook_path)
    specs: List[ExperimentSpec] = []
    seen_run_ids: set[str] = set()

    for sheet_name, rows in raw_sheets.items():
        if not rows:
            continue
        headers_raw = rows[0]
        col_map: Dict[int, str] = {}
        for idx, h in enumerate(headers_raw):
            canonical = _HEADER_ALIASES.get(_normalize_header(h))
            if canonical is not None:
                col_map[idx] = canonical

        required_cols = {"run_id", "scenario_key", "users", "spawn_rate", "duration_seconds", "seed"}
        if not required_cols.issubset(set(col_map.values())):
            continue

        lowered_sheet = sheet_name.strip().lower()
        sheet_campaign = next(
            (c for c in VALID_CAMPAIGNS if lowered_sheet == c or lowered_sheet.startswith(f"{c} ")),
            None,
        )

        for row_num, row in enumerate(rows[1:], start=2):
            if not any(cell is not None and str(cell).strip() != "" for cell in row):
                continue
            record: Dict[str, Any] = {}
            for idx, key in col_map.items():
                record[key] = row[idx] if idx < len(row) else None

            run_id = _parse_optional_str(record.get("run_id"))
            if not run_id:
                raise ValueError(f"{sheet_name} row {row_num}: missing run_id")
            if run_id in seen_run_ids:
                raise ValueError(f"Duplicate run_id in workbook: {run_id!r}")
            seen_run_ids.add(run_id)

            row_campaign = _parse_optional_str(record.get("campaign"))
            resolved_campaign = row_campaign.lower() if row_campaign else sheet_campaign
            if resolved_campaign not in VALID_CAMPAIGNS:
                raise ValueError(
                    f"{sheet_name} row {row_num}: invalid or missing campaign {resolved_campaign!r}"
                )

            scenario_key = _parse_optional_str(record.get("scenario_key"))
            if scenario_key not in VALID_SCENARIOS:
                raise ValueError(f"{sheet_name} row {row_num}: invalid scenarioKey {scenario_key!r}")

            policy_mode = _parse_optional_str(record.get("policy_mode")) or "fixed"
            if policy_mode != "fixed":
                raise ValueError(
                    f"{sheet_name} row {row_num}: M6 baseline collection requires policyMode='fixed', got {policy_mode!r}"
                )

            raw_cooldown = _parse_optional_float(record.get("cooldown_seconds"), f"{run_id}.Cooldown_s")
            cooldown = MIN_COOLDOWN_SECONDS if raw_cooldown is None else raw_cooldown

            raw_run_order = record.get("run_order")
            run_order = (
                _parse_int(raw_run_order, f"{run_id}.Run_Order")
                if raw_run_order is not None and str(raw_run_order).strip() != ""
                else None
            )
            raw_rep = record.get("scenario_rep")
            scenario_rep = (
                _parse_int(raw_rep, f"{run_id}.Scenario_Rep")
                if raw_rep is not None and str(raw_rep).strip() != ""
                else None
            )

            collection_batch = (
                _parse_optional_str(record.get("collection_batch"))
                or f"m6_{resolved_campaign}"
            )
            spawn_rate_val = _parse_optional_float(record.get("spawn_rate"), f"{run_id}.Spawn_Rate")
            if spawn_rate_val is None:
                raise ValueError(f"{sheet_name} row {row_num}: missing Spawn_Rate")

            spec = ExperimentSpec(
                run_id=run_id,
                campaign=resolved_campaign,
                scenario_key=scenario_key,
                policy_mode=policy_mode,
                target_service=_parse_optional_str(record.get("target_service")),
                users=_parse_int(record.get("users"), f"{run_id}.Users"),
                spawn_rate=spawn_rate_val,
                duration_seconds=_parse_int(record.get("duration_seconds"), f"{run_id}.Duration_s"),
                degrade_after_seconds=_parse_optional_float(
                    record.get("degrade_after_seconds"), f"{run_id}.Degrade_After_s"
                ),
                degrade_duration_seconds=_parse_optional_float(
                    record.get("degrade_duration_seconds"), f"{run_id}.Degrade_Duration_s"
                ),
                seed=_parse_int(record.get("seed"), f"{run_id}.Seed"),
                collection_batch=collection_batch,
                run_order=run_order,
                scenario_rep=scenario_rep,
                intensity=_parse_optional_str(record.get("intensity")),
                split=_parse_optional_str(record.get("split")),
                cooldown_seconds=cooldown,
                name=_parse_optional_str(record.get("name")),
                notes=_parse_optional_str(record.get("notes")),
            )
            _validate_spec(spec)
            if campaign is None or spec.campaign == campaign:
                specs.append(spec)

    if campaign is not None and not specs:
        raise ValueError(f"Campaign {campaign!r} contains 0 experiment rows in {workbook_path}")

    # Preserve workbook Run_Order if present
    specs.sort(key=lambda s: (s.run_order is None, s.run_order if s.run_order is not None else 0))
    return specs


@dataclass
class ManifestEntry:
    """Persistent execution record for one workbook experiment run."""

    run_id: str
    campaign: str
    experiment_id: Optional[str] = None
    scenario_key: str = ""
    target_service: Optional[str] = None
    users: int = 0
    spawn_rate: float = 0.0
    duration_seconds: int = 0
    degrade_after_seconds: Optional[float] = None
    degrade_duration_seconds: Optional[float] = None
    seed: int = 0
    collection_batch: str = ""
    split: Optional[str] = None
    run_order: Optional[int] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    terminal_status: Optional[str] = None
    evidence_complete: Optional[bool] = None
    dropped_count: Optional[int] = None
    rejected_count: Optional[int] = None
    stale_sample_count: Optional[int] = None
    last_persistence_error: Optional[str] = None
    restoration_status: Optional[str] = None
    metrics_retrieval_status: Optional[str] = None
    retrieved_sample_count: Optional[int] = None
    cooldown_completed: bool = False
    verified_complete: bool = False
    ambiguous: bool = False
    failure_detail: Optional[str] = None

    @classmethod
    def from_spec(cls, spec: ExperimentSpec) -> "ManifestEntry":
        return cls(
            run_id=spec.run_id,
            campaign=spec.campaign,
            scenario_key=spec.scenario_key,
            target_service=spec.target_service,
            users=spec.users,
            spawn_rate=spec.spawn_rate,
            duration_seconds=spec.duration_seconds,
            degrade_after_seconds=spec.degrade_after_seconds,
            degrade_duration_seconds=spec.degrade_duration_seconds,
            seed=spec.seed,
            collection_batch=spec.collection_batch,
            split=spec.split,
            run_order=spec.run_order,
        )


def load_manifest(path: Path) -> Dict[str, ManifestEntry]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CollectionHaltedError(
            f"Manifest {path} is corrupt or unreadable ({type(exc).__name__}); refusing to overwrite."
        ) from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("runs"), dict):
        raise CollectionHaltedError(
            f"Manifest {path} has invalid structure (expected object with 'runs' map); refusing to overwrite."
        )
    entries: Dict[str, ManifestEntry] = {}
    allowed_fields = set(ManifestEntry.__dataclass_fields__.keys())
    for run_id, item in raw["runs"].items():
        if not isinstance(item, dict):
            raise CollectionHaltedError(f"Manifest entry {run_id!r} is malformed.")
        filtered = {k: v for k, v in item.items() if k in allowed_fields}
        entries[run_id] = ManifestEntry(**filtered)
    return entries


def save_manifest(path: Path, entries: Mapping[str, ManifestEntry]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "updatedAt": _utc_now_iso(),
        "runs": {run_id: asdict(entry) for run_id, entry in entries.items()},
    }
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(tmp_path, path)


class CollectionHaltedError(RuntimeError):
    """Raised when safety, pre-flight, ambiguity, or evidence verification halts a campaign."""


class CollectionOrchestrator:
    """Sequential M6 experiment runner driving SentinelFlow's REST API."""

    def __init__(
        self,
        *,
        gateway_url: str = DEFAULT_GATEWAY_URL,
        manifest_path: Path = DEFAULT_MANIFEST_PATH,
        cooldown_seconds: float = MIN_COOLDOWN_SECONDS,
        poll_interval_seconds: float = DEFAULT_POLL_INTERVAL_SECONDS,
        http_client: Optional[httpx.Client] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
        now_fn: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        if cooldown_seconds < MIN_COOLDOWN_SECONDS:
            raise ValueError(f"cooldown_seconds must be >= {MIN_COOLDOWN_SECONDS}")
        if not gateway_url.startswith(("http://", "https://")):
            raise ValueError(f"gateway_url must be http:// or https://, got {gateway_url!r}")
        self._gateway_url = gateway_url.rstrip("/")
        self._manifest_path = manifest_path
        self._cooldown_seconds = float(cooldown_seconds)
        self._poll_interval = float(poll_interval_seconds)
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(base_url=self._gateway_url, timeout=15.0)
        self._sleep = sleep_fn
        self._clock = clock_fn
        self._now = now_fn
        self._stop_requested = False

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def request_stop(self) -> None:
        self._stop_requested = True

    def _get_with_retry(
        self,
        path: str,
        *,
        params: Optional[Mapping[str, Any]] = None,
        context: str = "GET request failed",
    ) -> httpx.Response:
        if params:
            query = "&".join(f"{k}={v}" for k, v in params.items())
            endpoint = f"{path}?{query}"
        else:
            endpoint = path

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
                        "GET %s failed on attempt %d/%d (%s); retrying in %.1fs",
                        endpoint,
                        attempt,
                        GET_RETRY_MAX_ATTEMPTS,
                        type(exc).__name__,
                        delay,
                    )
                    self._sleep(delay)
                    continue
                raise CollectionHaltedError(
                    f"{context} (GET {endpoint}) after {attempt} attempt(s): {type(exc).__name__}"
                ) from exc
            except httpx.HTTPError as exc:
                raise CollectionHaltedError(
                    f"{context} (GET {endpoint}) after {attempt} attempt(s): {type(exc).__name__}"
                ) from exc

            if resp.status_code == 200:
                return resp

            if (
                resp.status_code in RETRYABLE_GET_STATUSES
                and attempt < GET_RETRY_MAX_ATTEMPTS
            ):
                delay = min(
                    GET_RETRY_MAX_DELAY_SECONDS,
                    GET_RETRY_BASE_DELAY_SECONDS * (2 ** (attempt - 1)),
                )
                logger.warning(
                    "GET %s returned HTTP %d on attempt %d/%d; retrying in %.1fs",
                    endpoint,
                    resp.status_code,
                    attempt,
                    GET_RETRY_MAX_ATTEMPTS,
                    delay,
                )
                self._sleep(delay)
                continue

            raise CollectionHaltedError(
                f"{context} (GET {endpoint}) after {attempt} attempt(s): HTTP {resp.status_code}"
            )

        raise CollectionHaltedError(
            f"{context} (GET {endpoint}) after {GET_RETRY_MAX_ATTEMPTS} attempt(s)"
        )

    def check_backend_health(self) -> Dict[str, Any]:
        resp = self._get_with_retry("/api/v1/health", context="Backend health check failed")
        data = resp.json()
        if data.get("status") != "healthy":
            raise CollectionHaltedError(f"Backend status is {data.get('status')!r}, expected 'healthy'")
        comps = data.get("components") or {}
        for key in ("gateway", "registry", "trafficManager", "monitoring", "persistence"):
            if comps.get(key) != "healthy":
                raise CollectionHaltedError(
                    f"Backend component {key!r} is {comps.get(key)!r}, expected 'healthy'"
                )
        if data.get("serviceCount") != 5:
            raise CollectionHaltedError(
                f"Expected 5 services registered, got {data.get('serviceCount')!r}"
            )
        if data.get("dataPlaneRouteMounted") is not True:
            raise CollectionHaltedError("Gateway data-plane route is not mounted")
        return data

    def _list_recent_experiments(self) -> List[Dict[str, Any]]:
        resp = self._get_with_retry(
            "/api/v1/experiments",
            params={"limit": 200},
            context="Failed to list experiments",
        )
        return list(resp.json().get("experiments", []))

    def ensure_no_active_experiment(self) -> List[Dict[str, Any]]:
        exps = self._list_recent_experiments()
        for exp in exps:
            if exp.get("status") in ACTIVE_STATUSES:
                raise CollectionHaltedError(
                    f"Another experiment {exp.get('id')} is currently {exp.get('status')!r}."
                )
        return exps

    def _find_existing_by_run_id(self, run_id: str) -> Optional[Dict[str, Any]]:
        for exp in self._list_recent_experiments():
            cfg = exp.get("configuration") or {}
            if cfg.get("workbookRunId") == run_id:
                return exp
        return None

    def verify_experiment_record(
        self, entry: ManifestEntry, *, spec: ExperimentSpec
    ) -> ManifestEntry:
        """Query authoritative backend state for `entry.experiment_id` and validate evidence."""
        if not entry.experiment_id:
            entry.verified_complete = False
            entry.ambiguous = True
            entry.failure_detail = "Missing experiment_id in manifest."
            return entry

        try:
            exp_resp = self._get_with_retry(
                f"/api/v1/experiments/{entry.experiment_id}",
                context="Backend lookup failed",
            )
        except CollectionHaltedError as exc:
            entry.verified_complete = False
            entry.ambiguous = True
            entry.failure_detail = str(exc)
            return entry

        exp_data = exp_resp.json()
        entry.terminal_status = exp_data.get("status")
        entry.started_at = exp_data.get("startedAt") or entry.started_at
        entry.completed_at = exp_data.get("endedAt") or entry.completed_at
        entry.ambiguous = entry.terminal_status in ACTIVE_STATUSES

        # Verify backend configuration matches workbook spec
        tc = exp_data.get("trafficConfig") or {}
        if (
            exp_data.get("scenarioKey") != spec.scenario_key
            or exp_data.get("policyMode") != spec.policy_mode
            or tc.get("users") != spec.users
            or float(tc.get("spawnRate", -1)) != float(spec.spawn_rate)
            or tc.get("durationSeconds") != spec.duration_seconds
            or tc.get("targetService") != spec.target_service
        ):
            entry.verified_complete = False
            entry.failure_detail = "Backend experiment configuration mismatch against workbook."
            return entry

        if entry.terminal_status != "completed":
            entry.verified_complete = False
            entry.failure_detail = (
                f"Terminal status is {entry.terminal_status!r} "
                f"(failureReason={exp_data.get('failureReason')!r})"
            )
            return entry

        try:
            res_resp = self._get_with_retry(
                f"/api/v1/experiments/{entry.experiment_id}/results",
                context="Results lookup failed",
            )
        except CollectionHaltedError as exc:
            entry.verified_complete = False
            entry.failure_detail = str(exc)
            return entry

        res_data = res_resp.json()
        comp = res_data.get("completeness") or {}
        entry.evidence_complete = bool(comp.get("evidenceComplete"))
        entry.dropped_count = int(comp.get("droppedCount", 0) or 0)
        entry.rejected_count = int(comp.get("rejectedCount", 0) or 0)
        entry.stale_sample_count = int(comp.get("staleSampleCount", 0) or 0)
        entry.last_persistence_error = comp.get("lastPersistenceError")
        entry.restoration_status = res_data.get("restorationStatus")

        expected_restorations = (
            {"restored"}
            if spec.scenario_key in {"degraded_service", "recovery"}
            else {"not_required", "restored"}
        )
        if entry.restoration_status not in expected_restorations:
            entry.verified_complete = False
            entry.failure_detail = f"Invalid restorationStatus={entry.restoration_status!r}"
            return entry
        if (
            entry.dropped_count > 0
            or entry.rejected_count > 0
            or entry.last_persistence_error is not None
            or not entry.evidence_complete
        ):
            entry.verified_complete = False
            entry.failure_detail = (
                f"Evidence incomplete (evidenceComplete={entry.evidence_complete}, "
                f"dropped={entry.dropped_count}, rejected={entry.rejected_count}, "
                f"lastPersistenceError={entry.last_persistence_error!r})"
            )
            return entry

        try:
            met_resp = self._get_with_retry(
                f"/api/v1/experiments/{entry.experiment_id}/metrics",
                params={"limit": 5000},
                context="Metrics retrieval failed",
            )
        except CollectionHaltedError as exc:
            entry.metrics_retrieval_status = "error"
            entry.verified_complete = False
            entry.failure_detail = str(exc)
            return entry

        met_data = met_resp.json()
        samples = list(met_data.get("samples", []))
        entry.retrieved_sample_count = int(met_data.get("count", len(samples)))
        met_comp = met_data.get("completeness") or {}
        if met_comp.get("truncated"):
            entry.metrics_retrieval_status = "truncated"
            entry.verified_complete = False
            entry.failure_detail = "Metrics retrieval truncated at 5000-row limit."
            return entry
        if entry.retrieved_sample_count <= 0 or not samples:
            entry.metrics_retrieval_status = "empty"
            entry.verified_complete = False
            entry.failure_detail = "Metrics retrieval returned 0 samples."
            return entry

        # Verify all 5 canonical services, both sources, and timestamp pairing
        sources_by_svc: Dict[str, set[str]] = defaultdict(set)
        pairs: Dict[Tuple[str, str], set[str]] = defaultdict(set)
        seen_keys: set[Tuple[str, str, str]] = set()
        for s in samples:
            sid = str(s.get("serviceId") or "")
            src = str(s.get("source") or "")
            obs = str(s.get("observedAt") or "")
            if not sid or not obs or src not in {"service", "gateway"}:
                entry.metrics_retrieval_status = "malformed"
                entry.verified_complete = False
                entry.failure_detail = "Metrics contain malformed serviceId, source, or observedAt."
                return entry
            row_key = (sid, src, obs)
            if row_key in seen_keys:
                entry.metrics_retrieval_status = "duplicate_timestamps"
                entry.verified_complete = False
                entry.failure_detail = f"Duplicate metric row detected for {row_key}."
                return entry
            seen_keys.add(row_key)
            sources_by_svc[sid].add(src)
            pairs[(sid, obs)].add(src)

        missing_svcs = [k for k, sid in CANONICAL_SERVICE_IDS.items() if sid not in sources_by_svc]
        if missing_svcs:
            entry.metrics_retrieval_status = "missing_services"
            entry.verified_complete = False
            entry.failure_detail = f"Missing service metrics for: {missing_svcs}"
            return entry
        incomplete_src_svcs = [
            k
            for k, sid in CANONICAL_SERVICE_IDS.items()
            if sources_by_svc[sid] != {"service", "gateway"}
        ]
        if incomplete_src_svcs:
            entry.metrics_retrieval_status = "missing_sources"
            entry.verified_complete = False
            entry.failure_detail = f"Missing service/gateway source pair for: {incomplete_src_svcs}"
            return entry
        paired_cycles = sum(1 for srcs in pairs.values() if srcs == {"service", "gateway"})
        if paired_cycles == 0:
            entry.metrics_retrieval_status = "unpaired"
            entry.verified_complete = False
            entry.failure_detail = "No paired (service, gateway) cycles found."
            return entry

        entry.metrics_retrieval_status = "ok"
        entry.verified_complete = True
        entry.ambiguous = False
        entry.failure_detail = None
        return entry

    def _complete_resumed_cooldown(
        self, entry: ManifestEntry, *, spec: ExperimentSpec
    ) -> None:
        """Ensure required cooldown has elapsed for a resumed completed experiment."""
        if entry.cooldown_completed:
            return
        effective_cooldown = max(MIN_COOLDOWN_SECONDS, self._cooldown_seconds, spec.cooldown_seconds)
        ended_dt = _parse_iso_utc(entry.completed_at)
        if ended_dt is not None:
            elapsed = max(0.0, (self._now() - ended_dt).total_seconds())
            remaining = max(0.0, effective_cooldown - elapsed)
        else:
            remaining = effective_cooldown
        if remaining > 0.0:
            logger.info(
                "Waiting %.1fs remaining cooldown for resumed run_id=%s",
                remaining,
                spec.run_id,
            )
            self._sleep(remaining)
        entry.cooldown_completed = True

    def reconcile_manifest_on_resume(
        self, specs: Sequence[ExperimentSpec], manifest: Dict[str, ManifestEntry]
    ) -> List[ExperimentSpec]:
        """Reconcile manifest against backend state; skip verified runs, preserve failed/cancelled, continue unexecuted."""
        specs_by_id = {s.run_id: s for s in specs}
        pending: List[ExperimentSpec] = []
        for spec in specs:
            entry = manifest.get(spec.run_id)
            if entry is None:
                # Guard against a crash between POST /experiments and save_manifest()
                existing_backend = self._find_existing_by_run_id(spec.run_id)
                if existing_backend is not None:
                    entry = ManifestEntry.from_spec(spec)
                    entry.experiment_id = str(existing_backend["id"])
                    manifest[spec.run_id] = entry
                else:
                    pending.append(spec)
                    continue

            if entry.ambiguous and not entry.experiment_id:
                existing_backend = self._find_existing_by_run_id(spec.run_id)
                if existing_backend is not None:
                    entry.experiment_id = str(existing_backend["id"])
                else:
                    save_manifest(self._manifest_path, manifest)
                    raise CollectionHaltedError(
                        f"Run {spec.run_id!r} has an ambiguous record without experiment_id; investigate before resuming."
                    )

            verified = self.verify_experiment_record(entry, spec=specs_by_id[spec.run_id])
            if verified.ambiguous or verified.terminal_status in ACTIVE_STATUSES:
                save_manifest(self._manifest_path, manifest)
                raise CollectionHaltedError(
                    f"Run {spec.run_id!r} ({entry.experiment_id}) is still active or ambiguous ({verified.terminal_status!r}); investigate before resuming."
                )
            if verified.verified_complete:
                self._complete_resumed_cooldown(verified, spec=specs_by_id[spec.run_id])
            save_manifest(self._manifest_path, manifest)
            # Verified complete -> skip; cancelled/failed/incomplete -> preserved as-is, not retried, not blocking remaining unexecuted runs.
        return pending

    def _stop_and_confirm_interrupted(
        self, exp_id: str, entry: ManifestEntry
    ) -> None:
        """Send stop request and wait boundedly for backend terminal confirmation."""
        try:
            self._client.post(f"/api/v1/experiments/{exp_id}/stop")
        except httpx.HTTPError as exc:
            entry.ambiguous = True
            entry.failure_detail = f"Interrupted; stop request failed: {type(exc).__name__}"
            return

        stop_deadline = self._clock() + STOP_CONFIRM_TIMEOUT_SECONDS
        while True:
            try:
                poll_resp = self._get_with_retry(
                    f"/api/v1/experiments/{exp_id}",
                    context="Interrupted status confirmation failed",
                )
            except CollectionHaltedError as exc:
                entry.ambiguous = True
                entry.failure_detail = f"Interrupted; {exc}"
                return
            data = poll_resp.json()
            status = data.get("status")
            if status in TERMINAL_STATUSES:
                entry.terminal_status = status
                entry.ended_at = data.get("endedAt")
                entry.completed_at = data.get("endedAt")
                entry.verified_complete = False
                entry.ambiguous = False
                entry.failure_detail = f"Interrupted by operator (SIGINT/SIGTERM); backend status={status!r}"
                return
            if self._clock() >= stop_deadline:
                entry.ambiguous = True
                entry.failure_detail = "Interrupted; backend did not reach terminal state before timeout."
                return
            self._sleep(self._poll_interval)

    def _poll_until_terminal(
        self,
        exp_id: str,
        entry: ManifestEntry,
        spec: ExperimentSpec,
        manifest: Dict[str, ManifestEntry],
    ) -> str:
        deadline = self._clock() + float(spec.duration_seconds) + DEFAULT_TIMEOUT_BUFFER_SECONDS
        while True:
            if self._stop_requested:
                self._stop_and_confirm_interrupted(exp_id, entry)
                save_manifest(self._manifest_path, manifest)
                raise CollectionHaltedError(
                    entry.failure_detail or "Campaign interrupted by operator."
                )

            try:
                poll_resp = self._get_with_retry(
                    f"/api/v1/experiments/{exp_id}",
                    context="Polling failed",
                )
            except CollectionHaltedError as exc:
                entry.ambiguous = True
                entry.failure_detail = str(exc)
                save_manifest(self._manifest_path, manifest)
                raise

            data = poll_resp.json()
            status = data.get("status")
            entry.terminal_status = status
            entry.started_at = data.get("startedAt") or entry.started_at
            if status in TERMINAL_STATUSES:
                entry.completed_at = data.get("endedAt") or entry.completed_at
                return str(status)
            if self._clock() >= deadline:
                self._stop_and_confirm_interrupted(exp_id, entry)
                entry.failure_detail = f"Experiment {exp_id} exceeded polling timeout."
                save_manifest(self._manifest_path, manifest)
                raise CollectionHaltedError(entry.failure_detail)
            self._sleep(self._poll_interval)

    def run_campaign(
        self,
        specs: Sequence[ExperimentSpec],
        *,
        batch_size: Optional[int] = None,
        resume: bool = False,
    ) -> Dict[str, ManifestEntry]:
        manifest = load_manifest(self._manifest_path)
        self.check_backend_health()
        self.ensure_no_active_experiment()

        if resume:
            eligible = self.reconcile_manifest_on_resume(specs, manifest)
        else:
            for spec in specs:
                if spec.run_id in manifest:
                    raise CollectionHaltedError(
                        f"Run {spec.run_id!r} already exists in manifest {self._manifest_path}. Use --resume to continue."
                    )
                if self._find_existing_by_run_id(spec.run_id) is not None:
                    raise CollectionHaltedError(
                        f"Run {spec.run_id!r} already exists on the backend; use --resume or investigate."
                    )
            eligible = list(specs)

        if batch_size is not None:
            if batch_size < 1:
                raise ValueError("batch_size must be >= 1")
            eligible = eligible[:batch_size]

        for idx, spec in enumerate(eligible):
            if self._stop_requested:
                break
            self.check_backend_health()
            self.ensure_no_active_experiment()

            entry = ManifestEntry.from_spec(spec)
            manifest[spec.run_id] = entry
            save_manifest(self._manifest_path, manifest)

            logger.info(
                "Creating run_id=%s campaign=%s scenario=%s target=%s users=%s spawn=%s duration=%ss seed=%s",
                spec.run_id,
                spec.campaign,
                spec.scenario_key,
                spec.target_service,
                spec.users,
                spec.spawn_rate,
                spec.duration_seconds,
                spec.seed,
            )
            try:
                create_resp = self._client.post("/api/v1/experiments", json=spec.to_create_payload())
            except httpx.TimeoutException as exc:
                existing = self._find_existing_by_run_id(spec.run_id)
                if existing is not None:
                    entry.experiment_id = str(existing["id"])
                    entry.terminal_status = existing.get("status")
                entry.ambiguous = True
                entry.failure_detail = f"Create timed out ({type(exc).__name__}); reconciled before any retry."
                save_manifest(self._manifest_path, manifest)
                raise CollectionHaltedError(entry.failure_detail) from exc
            except httpx.HTTPError as exc:
                entry.ambiguous = True
                entry.failure_detail = f"Create HTTP error: {type(exc).__name__}"
                save_manifest(self._manifest_path, manifest)
                raise CollectionHaltedError(entry.failure_detail) from exc

            if create_resp.status_code != 201:
                entry.failure_detail = f"Create failed: HTTP {create_resp.status_code}"
                save_manifest(self._manifest_path, manifest)
                raise CollectionHaltedError(entry.failure_detail)

            created = create_resp.json()
            exp_id = str(created["id"])
            entry.experiment_id = exp_id
            save_manifest(self._manifest_path, manifest)

            need_poll = True
            try:
                start_resp = self._client.post(f"/api/v1/experiments/{exp_id}/start")
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                try:
                    lookup_resp = self._get_with_retry(
                        f"/api/v1/experiments/{exp_id}",
                        context="Start recovery lookup failed",
                    )
                except CollectionHaltedError as get_exc:
                    entry.ambiguous = True
                    entry.failure_detail = f"Start timed out ({type(exc).__name__}); {get_exc}"
                    save_manifest(self._manifest_path, manifest)
                    raise CollectionHaltedError(entry.failure_detail) from get_exc

                exp_data = lookup_resp.json()
                recovered_status = exp_data.get("status")
                entry.terminal_status = recovered_status
                entry.started_at = exp_data.get("startedAt") or entry.started_at
                entry.completed_at = exp_data.get("endedAt") or entry.completed_at
                if recovered_status in {"starting", "running"}:
                    logger.warning(
                        "Start %s for run_id=%s (%s); backend reports %r, continuing polling",
                        type(exc).__name__,
                        spec.run_id,
                        exp_id,
                        recovered_status,
                    )
                    entry.ambiguous = False
                    save_manifest(self._manifest_path, manifest)
                elif recovered_status == "completed":
                    logger.warning(
                        "Start %s for run_id=%s (%s); backend already completed, verifying evidence",
                        type(exc).__name__,
                        spec.run_id,
                        exp_id,
                    )
                    entry.ambiguous = False
                    save_manifest(self._manifest_path, manifest)
                    need_poll = False
                elif recovered_status in TERMINAL_STATUSES:
                    self.verify_experiment_record(entry, spec=spec)
                    save_manifest(self._manifest_path, manifest)
                    raise CollectionHaltedError(
                        entry.failure_detail or f"Start failed with terminal status={recovered_status!r}"
                    ) from exc
                else:
                    entry.ambiguous = True
                    entry.failure_detail = (
                        f"Start timed out ({type(exc).__name__}); backend status={recovered_status!r}."
                    )
                    save_manifest(self._manifest_path, manifest)
                    raise CollectionHaltedError(entry.failure_detail) from exc
            except httpx.HTTPError as exc:
                entry.ambiguous = True
                entry.failure_detail = f"Start HTTP error: {type(exc).__name__}"
                save_manifest(self._manifest_path, manifest)
                raise CollectionHaltedError(entry.failure_detail) from exc
            else:
                if start_resp.status_code != 200:
                    entry.failure_detail = f"Start failed: HTTP {start_resp.status_code}"
                    self.verify_experiment_record(entry, spec=spec)
                    save_manifest(self._manifest_path, manifest)
                    raise CollectionHaltedError(entry.failure_detail)

            if need_poll:
                self._poll_until_terminal(exp_id, entry, spec, manifest)

            # Wait for BufferedMetricPersistenceSink (1s flush interval) before querying results/metrics
            self._sleep(POST_COMPLETION_FLUSH_WAIT_SECONDS)
            self.verify_experiment_record(entry, spec=spec)
            save_manifest(self._manifest_path, manifest)

            if not entry.verified_complete:
                logger.error("Run %s (%s) failed verification: %s", spec.run_id, exp_id, entry.failure_detail)
                raise CollectionHaltedError(
                    f"Run {spec.run_id!r} ({exp_id}) failed verification: {entry.failure_detail}"
                )

            logger.info(
                "Run %s (%s) verified complete: samples=%s restoration=%s",
                spec.run_id,
                exp_id,
                entry.retrieved_sample_count,
                entry.restoration_status,
            )

            if idx + 1 < len(eligible):
                effective_cooldown = max(MIN_COOLDOWN_SECONDS, self._cooldown_seconds, spec.cooldown_seconds)
                if self._stop_requested:
                    break
                logger.info("Cooldown %.1fs after run_id=%s", effective_cooldown, spec.run_id)
                self._sleep(effective_cooldown)
                entry.cooldown_completed = True
                save_manifest(self._manifest_path, manifest)
            else:
                entry.cooldown_completed = True
                save_manifest(self._manifest_path, manifest)

        return manifest


def print_campaign_summary(
    specs: Sequence[ExperimentSpec],
    manifest: Mapping[str, ManifestEntry],
    *,
    manifest_path: Path,
    campaign: Optional[str],
    halted: bool,
) -> None:
    planned = len(specs)
    verified = sum(1 for s in specs if s.run_id in manifest and manifest[s.run_id].verified_complete)
    cancelled = sum(
        1 for s in specs if s.run_id in manifest and manifest[s.run_id].terminal_status == "cancelled"
    )
    failed = sum(
        1
        for s in specs
        if s.run_id in manifest
        and not manifest[s.run_id].verified_complete
        and manifest[s.run_id].terminal_status != "cancelled"
    )
    not_started = sum(1 for s in specs if s.run_id not in manifest)
    ambiguous = any(manifest[s.run_id].ambiguous for s in specs if s.run_id in manifest)

    print("\n=== M6 Collection Campaign Summary ===")
    print(f"Campaign: {campaign or 'all'} | Status: {'HALTED' if halted else 'COMPLETE'}")
    print(
        f"Planned={planned} | Verified={verified} | Failed/Incomplete={failed} | "
        f"Cancelled={cancelled} | Not-started={not_started}"
    )
    print(f"Manifest: {manifest_path}")
    if halted and not ambiguous and not_started > 0 and campaign:
        print(
            f"Next safe command: python -m collection.orchestrator --campaign {campaign} --resume"
        )
    elif ambiguous:
        print("Manual investigation required: an ambiguous or active experiment was recorded.")


def _print_status(manifest_path: Path) -> int:
    manifest = load_manifest(manifest_path)
    if not manifest:
        print(f"No manifest found at {manifest_path}")
        return 0
    total = len(manifest)
    verified = sum(1 for e in manifest.values() if e.verified_complete)
    failed = sum(1 for e in manifest.values() if not e.verified_complete)
    print(f"Manifest: {manifest_path} | total={total} verified={verified} incomplete_or_failed={failed}")
    for run_id, entry in manifest.items():
        print(
            f"  {run_id}: exp={entry.experiment_id} scenario={entry.scenario_key} "
            f"status={entry.terminal_status} complete={entry.evidence_complete} "
            f"restoration={entry.restoration_status} samples={entry.retrieved_sample_count} "
            f"ambiguous={entry.ambiguous} verified={entry.verified_complete}"
        )
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )
    parser = argparse.ArgumentParser(description="SentinelFlow M6 Experiment Collection Orchestrator")
    parser.add_argument("--workbook", type=Path, default=DEFAULT_WORKBOOK_PATH)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST_PATH)
    parser.add_argument("--campaign", choices=VALID_CAMPAIGNS, default=None)
    parser.add_argument("--batch-size", type=int, default=None)
    parser.add_argument("--cooldown", type=float, default=MIN_COOLDOWN_SECONDS)
    parser.add_argument(
        "--gateway-url",
        default=os.environ.get("SENTINELFLOW_GATEWAY_URL", DEFAULT_GATEWAY_URL),
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--status", action="store_true")
    args = parser.parse_args(argv)

    if args.status:
        return _print_status(args.manifest)

    specs = load_workbook_specs(args.workbook, campaign=args.campaign)
    if args.dry_run:
        shown = specs[: args.batch_size] if args.batch_size else specs
        print(f"DRY RUN: {len(shown)} experiment(s) from {args.workbook}")
        for s in shown:
            print(
                f"  #{s.run_order} {s.run_id} [{s.campaign}] scenario={s.scenario_key} "
                f"target={s.target_service} users={s.users} spawn={s.spawn_rate} "
                f"dur={s.duration_seconds}s deg=({s.degrade_after_seconds},{s.degrade_duration_seconds}) "
                f"seed={s.seed} split={s.split} cooldown={s.cooldown_seconds}s"
            )
        return 0

    if not args.campaign and not args.resume:
        parser.error("--campaign is required unless --dry-run, --resume, or --status is specified")

    orch = CollectionOrchestrator(
        gateway_url=args.gateway_url,
        manifest_path=args.manifest,
        cooldown_seconds=args.cooldown,
    )

    def _handle_sig(_signum: int, _frame: Any) -> None:
        logger.warning("Interruption requested; stopping active run cleanly...")
        orch.request_stop()

    signal.signal(signal.SIGINT, _handle_sig)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_sig)

    halted = False
    try:
        manifest = orch.run_campaign(specs, batch_size=args.batch_size, resume=args.resume)
    except CollectionHaltedError as exc:
        halted = True
        logger.error("Campaign halted: %s", exc)
        manifest = load_manifest(args.manifest)
    finally:
        orch.close()

    print_campaign_summary(
        specs,
        manifest,
        manifest_path=args.manifest,
        campaign=args.campaign,
        halted=halted,
    )
    return 1 if halted else 0


if __name__ == "__main__":
    raise SystemExit(main())
