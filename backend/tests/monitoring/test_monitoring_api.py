"""Offline API tests for Experiment management and Metrics REST endpoints (M4)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4

import httpx
from fastapi.testclient import TestClient

from app.gateway.config import DEFAULT_SERVICE_PROFILES, GatewayConfig
from app.main import create_app
from app.monitoring.models import (
    ACTIVE_EXPERIMENT_STATUSES,
    TERMINAL_EXPERIMENT_STATUSES,
    VALID_EXPERIMENT_TRANSITIONS,
    ExperimentCreateInput,
    ExperimentRecord,
    MetricSampleRecord,
    PersistedService,
    PersistenceStatus,
    service_id_for_key,
)
from app.monitoring.repositories import (
    ActiveExperimentConflictError,
    ExperimentNotFoundError,
    InvalidExperimentTransitionError,
)
from app.monitoring.runner import LocustRunSpec, RunnerStartupError
from app.predictor.contracts import PredictionResult
from app.predictor.coordinator import EXPECTED_PREDICTOR_MODEL_VERSION


def _utc(offset_seconds: float = 0.0) -> datetime:
    return datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc) + timedelta(
        seconds=offset_seconds
    )


class _FakeServiceRepo:
    def __init__(self) -> None:
        now = _utc(0)
        self.services: Dict[UUID, PersistedService] = {}
        for key, (name, prio, rps, port) in DEFAULT_SERVICE_PROFILES.items():
            sid = service_id_for_key(key)
            self.services[sid] = PersistedService(
                id=sid,
                key=key,
                name=name,
                base_url=f"http://127.0.0.1:{port}",
                priority=prio,  # type: ignore[arg-type]
                configured_rps_limit=rps,
                enabled=True,
                created_at=now,
                updated_at=now,
            )

    async def list_all(self) -> List[PersistedService]:
        return list(self.services.values())

    async def get_by_id(self, service_id: UUID) -> Optional[PersistedService]:
        return self.services.get(service_id)


class _FakeExperimentRepo:
    def __init__(self) -> None:
        self.experiments: Dict[UUID, ExperimentRecord] = {}

    async def create(self, payload: ExperimentCreateInput) -> ExperimentRecord:
        exp = ExperimentRecord(
            id=uuid4(),
            name=payload.name,
            scenario_key=payload.scenario_key,
            policy_mode=payload.policy_mode,
            status="queued",
            configuration=dict(payload.configuration),
            traffic_config=payload.traffic_config.model_dump(by_alias=True, exclude_none=True),
            created_at=_utc(0),
        )
        self.experiments[exp.id] = exp
        return exp

    async def get_by_id(self, experiment_id: UUID) -> Optional[ExperimentRecord]:
        return self.experiments.get(experiment_id)

    async def get_active(self) -> Optional[ExperimentRecord]:
        for exp in self.experiments.values():
            if exp.status in ACTIVE_EXPERIMENT_STATUSES:
                return exp
        return None

    async def transition_status(
        self,
        experiment_id: UUID,
        target_status: str,
        *,
        runner_id: Optional[str] = None,
        summary: Optional[Dict[str, Any]] = None,
        failure_reason: Optional[str] = None,
        evidence_incomplete: Optional[bool] = None,
        dropped_count: int = 0,
        rejected_count: int = 0,
        last_error: Optional[str] = None,
    ) -> ExperimentRecord:
        current = self.experiments.get(experiment_id)
        if current is None:
            raise ExperimentNotFoundError(str(experiment_id))
        incomplete = bool(evidence_incomplete) or dropped_count > 0 or rejected_count > 0
        effective = (
            "incomplete"
            if (target_status == "completed" and incomplete)
            else target_status
        )
        if effective not in VALID_EXPERIMENT_TRANSITIONS[current.status]:
            raise InvalidExperimentTransitionError(
                f"Cannot transition from {current.status} to {effective}"
            )
        if (
            effective in ACTIVE_EXPERIMENT_STATUSES
            and current.status not in ACTIVE_EXPERIMENT_STATUSES
        ):
            for other in self.experiments.values():
                if other.id != experiment_id and other.status in ACTIVE_EXPERIMENT_STATUSES:
                    raise ActiveExperimentConflictError("Another experiment is active.")
        now = _utc(5)
        merged_summary = dict(current.summary) if current.summary is not None else None
        if summary is not None:
            merged_summary = {**(merged_summary or {}), **summary}
        if incomplete:
            merged_summary = {
                **(merged_summary or {}),
                "evidenceIncomplete": True,
                "droppedCount": dropped_count,
                "rejectedCount": rejected_count,
                "lastError": last_error,
            }
        updated = current.model_copy(
            update={
                "status": effective,
                "runner_id": runner_id if runner_id is not None else current.runner_id,
                "started_at": now if effective == "running" and current.started_at is None else current.started_at,
                "ended_at": now if effective in TERMINAL_EXPERIMENT_STATUSES and current.ended_at is None else current.ended_at,
                "summary": merged_summary,
                "failure_reason": failure_reason if failure_reason is not None else current.failure_reason,
            }
        )
        self.experiments[experiment_id] = updated
        return updated

    async def list_experiments(
        self,
        *,
        status: Optional[str] = None,
        scenario_key: Optional[str] = None,
        policy_mode: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> List[ExperimentRecord]:
        items = list(self.experiments.values())
        if status is not None:
            items = [e for e in items if e.status == status]
        if scenario_key is not None:
            items = [e for e in items if e.scenario_key == scenario_key]
        if policy_mode is not None:
            items = [e for e in items if e.policy_mode == policy_mode]
        return items[offset : offset + limit]


class _FakeMetricRepo:
    def __init__(self, samples: Optional[List[MetricSampleRecord]] = None) -> None:
        self.samples: List[MetricSampleRecord] = list(samples or [])
        self.last_calls: List[tuple[str, Dict[str, Any]]] = []

    async def insert_batch(self, records: List[MetricSampleRecord]) -> int:
        self.samples.extend(records)
        return len(records)

    async def list_latest(
        self,
        *,
        experiment_id: Optional[UUID] = None,
        source: Optional[str] = None,
        limit: int = 500,
    ) -> List[MetricSampleRecord]:
        self.last_calls.append(
            ("list_latest", {"experiment_id": experiment_id, "source": source, "limit": limit})
        )
        items = list(self.samples)
        if experiment_id is not None:
            items = [s for s in items if s.experiment_id == experiment_id]
        if source is not None:
            items = [s for s in items if s.source == source]
        latest: Dict[tuple[Optional[UUID], str], MetricSampleRecord] = {}
        for s in sorted(items, key=lambda x: x.observed_at):
            latest[(s.service_id, s.source)] = s
        return list(latest.values())[:limit]

    async def list_by_service(
        self,
        service_id: UUID,
        from_: Optional[datetime] = None,
        to: Optional[datetime] = None,
        limit: int = 500,
        *,
        source: Optional[str] = None,
    ) -> List[MetricSampleRecord]:
        self.last_calls.append(
            ("list_by_service", {"service_id": service_id, "from_": from_, "to": to, "limit": limit, "source": source})
        )
        items = [s for s in self.samples if s.service_id == service_id]
        if source is not None:
            items = [s for s in items if s.source == source]
        if from_ is not None:
            items = [s for s in items if s.observed_at >= from_]
        if to is not None:
            items = [s for s in items if s.observed_at <= to]
        return sorted(items, key=lambda s: s.observed_at)[:limit]

    async def list_by_experiment(
        self,
        experiment_id: UUID,
        from_: Optional[datetime] = None,
        to: Optional[datetime] = None,
        limit: int = 500,
        *,
        service_id: Optional[UUID] = None,
        source: Optional[str] = None,
    ) -> List[MetricSampleRecord]:
        self.last_calls.append(
            ("list_by_experiment", {"experiment_id": experiment_id, "from_": from_, "to": to, "limit": limit, "service_id": service_id, "source": source})
        )
        items = [s for s in self.samples if s.experiment_id == experiment_id]
        if service_id is not None:
            items = [s for s in items if s.service_id == service_id]
        if source is not None:
            items = [s for s in items if s.source == source]
        if from_ is not None:
            items = [s for s in items if s.observed_at >= from_]
        if to is not None:
            items = [s for s in items if s.observed_at <= to]
        return sorted(items, key=lambda s: s.observed_at)[:limit]

    async def summarize_by_experiment(self, experiment_id: UUID) -> Dict[str, Any]:
        items = [s for s in self.samples if s.experiment_id == experiment_id]
        if not items:
            return {
                "total_samples": 0,
                "stale_samples": 0,
                "first_observed_at": None,
                "last_observed_at": None,
            }
        obs = [s.observed_at for s in items]
        return {
            "total_samples": len(items),
            "stale_samples": sum(1 for s in items if s.is_stale),
            "first_observed_at": min(obs),
            "last_observed_at": max(obs),
        }


class _FakePredictionRepo:
    def __init__(self, predictions: List[PredictionResult]) -> None:
        self.predictions = predictions
        self.last_calls: List[tuple[str, Dict[str, Any]]] = []

    async def insert_prediction(self, prediction: PredictionResult) -> bool:
        self.predictions.append(prediction)
        return True

    async def list_latest(
        self,
        *,
        experiment_id: Optional[UUID] = None,
        limit: int = 500,
        offset: int = 0,
    ) -> List[PredictionResult]:
        self.last_calls.append(
            ("list_latest", {"experiment_id": experiment_id, "limit": limit, "offset": offset})
        )
        return [
            item
            for item in self.predictions
            if experiment_id is None or item.experiment_id == experiment_id
        ][offset : offset + limit]

    async def list_by_experiment(
        self,
        experiment_id: UUID,
        *,
        from_: Optional[datetime] = None,
        to: Optional[datetime] = None,
        limit: int = 500,
        offset: int = 0,
        service_id: Optional[UUID] = None,
    ) -> List[PredictionResult]:
        self.last_calls.append(
            (
                "list_by_experiment",
                {
                    "experiment_id": experiment_id,
                    "from_": from_,
                    "to": to,
                    "service_id": service_id,
                    "limit": limit,
                    "offset": offset,
                },
            )
        )
        items = [item for item in self.predictions if item.experiment_id == experiment_id]
        if service_id is not None:
            items = [item for item in items if item.service_id == service_id]
        return items[offset : offset + limit]


class _DisabledPredictor:
    is_ready = False
    model_version = EXPECTED_PREDICTOR_MODEL_VERSION


class _ConfigurableSink:
    def __init__(self, *, incomplete: bool = False, dropped: int = 0) -> None:
        self._incomplete = incomplete
        self._dropped = dropped
        self._initial_incomplete = incomplete
        self._incomplete_experiments: set[UUID] = set()

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    def submit(self, samples: Any) -> None:
        return None

    def mark_evidence_incomplete(
        self,
        *,
        experiment_id: Optional[UUID] = None,
        reason: Optional[str] = None,
    ) -> None:
        self._incomplete = True
        if experiment_id is not None:
            self._incomplete_experiments.add(experiment_id)

    def is_experiment_incomplete(self, experiment_id: UUID) -> bool:
        return experiment_id in self._incomplete_experiments

    def status_for_experiment(self, experiment_id: UUID) -> PersistenceStatus:
        return PersistenceStatus(
            db_connected=True,
            buffer_size=0,
            buffer_capacity=2000,
            dropped_count=self._dropped if self._initial_incomplete else 0,
            rejected_count=0,
            evidence_incomplete=(
                self._initial_incomplete or self.is_experiment_incomplete(experiment_id)
            ),
            last_error=(
                "OSError: transient drop"
                if self._initial_incomplete or self.is_experiment_incomplete(experiment_id)
                else None
            ),
            last_flush_at=_utc(0),
        )

    def status(self) -> PersistenceStatus:
        return PersistenceStatus(
            db_connected=True,
            buffer_size=0,
            buffer_capacity=2000,
            dropped_count=self._dropped,
            rejected_count=0,
            evidence_incomplete=self._incomplete,
            last_error="OSError: transient drop" if self._incomplete else None,
            last_flush_at=_utc(0),
        )


def test_experiments_api_crud_validation_and_completeness():
    svc_repo = _FakeServiceRepo()
    exp_repo = _FakeExperimentRepo()
    metric_repo = _FakeMetricRepo()
    app = create_app(
        config=GatewayConfig.from_env({}),
        service_repository=svc_repo,
        experiment_repository=exp_repo,
        metric_repository=metric_repo,
        persistence_sink=_ConfigurableSink(),
    )

    with TestClient(app) as client:
        # 1. Create valid experiment.
        create_resp = client.post(
            "/api/v1/experiments",
            json={
                "name": "Burst test - adaptive",
                "scenarioKey": "burst",
                "policyMode": "adaptive",
                "trafficConfig": {"users": 50, "spawnRate": 5, "durationSeconds": 120},
                "configuration": {"notes": "smoke"},
            },
        )
        assert create_resp.status_code == 201
        created = create_resp.json()
        exp_id = UUID(created["id"])
        assert created["status"] == "queued"
        assert created["scenarioKey"] == "burst"
        assert created["trafficConfig"]["users"] == 50

        # 2. Invalid payloads return schema §5.5 error envelope with requestId.
        bad = client.post(
            "/api/v1/experiments",
            json={
                "name": "Invalid",
                "scenarioKey": "bogus",
                "policyMode": "fixed",
                "trafficConfig": {"users": 5, "spawnRate": 1, "durationSeconds": 60},
            },
        )
        assert bad.status_code == 400
        assert bad.json()["error"]["code"] == "VALIDATION_ERROR"
        assert bad.json()["error"]["requestId"] == bad.headers["X-Request-ID"]

        # 3. List & retrieve.
        listed = client.get("/api/v1/experiments?scenarioKey=burst&limit=10")
        assert listed.status_code == 200
        assert listed.json()["count"] == 1

        got = client.get(f"/api/v1/experiments/{exp_id}")
        assert got.status_code == 200 and got.json()["id"] == str(exp_id)

        bad_uuid = client.get("/api/v1/experiments/not-a-uuid")
        assert bad_uuid.status_code == 400
        assert bad_uuid.json()["error"]["code"] == "VALIDATION_ERROR"

        missing = client.get(f"/api/v1/experiments/{uuid4()}")
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "EXPERIMENT_NOT_FOUND"

        # 4. Results completeness: complete only when completed + samples > 0 + no drops.
        metric_repo.samples.append(
            MetricSampleRecord(
                experiment_id=exp_id,
                service_id=service_id_for_key("identity"),
                source="gateway",
                observed_at=_utc(5),
                rps=10.0,
                latency_ms=15.0,
                error_rate=0.0,
                queue_depth=0,
                sample_count=100,
                is_stale=False,
            )
        )
        exp_repo.experiments[exp_id] = exp_repo.experiments[exp_id].model_copy(
            update={"status": "completed", "started_at": _utc(0), "ended_at": _utc(10)}
        )
        res_ok = client.get(f"/api/v1/experiments/{exp_id}/results")
        assert res_ok.status_code == 200
        assert res_ok.json()["completeness"]["evidenceComplete"] is True
        assert res_ok.json()["metricSummary"]["totalSamples"] == 1

        # Incomplete experiment surfaces warnings and evidenceComplete=False.
        exp_repo.experiments[exp_id] = exp_repo.experiments[exp_id].model_copy(
            update={
                "status": "incomplete",
                "summary": {"evidenceIncomplete": True, "droppedCount": 3, "rejectedCount": 0},
            }
        )
        res_inc = client.get(f"/api/v1/experiments/{exp_id}/results")
        assert res_inc.status_code == 200
        comp = res_inc.json()["completeness"]
        assert comp["evidenceComplete"] is False
        assert comp["droppedCount"] == 3
        assert len(comp["warnings"]) >= 1


def test_metrics_api_latest_service_experiment_and_validation():
    svc_repo = _FakeServiceRepo()
    exp_repo = _FakeExperimentRepo()
    exp_id = uuid4()
    exp_repo.experiments[exp_id] = ExperimentRecord(
        id=exp_id,
        name="Run A",
        scenario_key="normal",
        policy_mode="fixed",
        status="running",
        traffic_config={"users": 5, "spawnRate": 1, "durationSeconds": 60},
        created_at=_utc(0),
    )

    id_svc = service_id_for_key("identity")
    samples = [
        MetricSampleRecord(
            experiment_id=exp_id,
            service_id=id_svc,
            source="service",
            observed_at=_utc(1),
            cpu=18.5,
            latency_ms=None,
            rps=0.0,
            error_rate=None,
            queue_depth=None,
            sample_count=0,
            is_stale=True,
            metadata={"cycle_at": _utc(1).isoformat()},
        ),
        MetricSampleRecord(
            experiment_id=exp_id,
            service_id=id_svc,
            source="gateway",
            observed_at=_utc(5),
            window_start=_utc(-5),
            window_end=_utc(5),
            cpu=None,
            latency_ms=22.0,
            rps=4.0,
            error_rate=0.0,
            queue_depth=2,
            sample_count=40,
            is_stale=False,
            metadata={"cycle_at": _utc(5).isoformat()},
        ),
    ]
    metric_repo = _FakeMetricRepo(samples)
    app = create_app(
        config=GatewayConfig.from_env({}),
        service_repository=svc_repo,
        experiment_repository=exp_repo,
        metric_repository=metric_repo,
        persistence_sink=_ConfigurableSink(incomplete=True, dropped=2),
    )

    with TestClient(app) as client:
        # 1. Latest metrics preserve null fields & stale flag + completeness.
        latest = client.get("/api/v1/metrics/latest")
        assert latest.status_code == 200
        body = latest.json()
        assert body["limit"] == 500
        assert body["count"] == 2
        assert body["completeness"]["evidenceComplete"] is False
        assert body["completeness"]["droppedCount"] == 2
        svc_sample = next(s for s in body["samples"] if s["source"] == "service")
        assert svc_sample["latencyMs"] is None
        assert svc_sample["errorRate"] is None
        assert svc_sample["queueDepth"] is None
        assert svc_sample["isStale"] is True

        # 2. Per-service time series with valid UTC Z range and max limit enforcement.
        from_iso = _utc(2).isoformat().replace("+00:00", "Z")
        to_iso = _utc(10).isoformat().replace("+00:00", "Z")
        svc_series = client.get(
            f"/api/v1/services/{id_svc}/metrics?from={from_iso}&to={to_iso}&limit=5000"
        )
        assert svc_series.status_code == 200
        assert svc_series.json()["count"] == 1
        assert svc_series.json()["samples"][0]["source"] == "gateway"

        # 3. Per-experiment time series.
        exp_series = client.get(f"/api/v1/experiments/{exp_id}/metrics")
        assert exp_series.status_code == 200
        assert exp_series.json()["limit"] == 500
        assert exp_series.json()["count"] == 2

        # 4. Error handling: from > to, naive timestamp, limit > 5000, missing IDs.
        assert client.get(
            f"/api/v1/services/{id_svc}/metrics?from={to_iso}&to={from_iso}"
        ).status_code == 400
        assert client.get(
            f"/api/v1/services/{id_svc}/metrics?from=2026-12-16T12:00:00"
        ).status_code == 400
        assert client.get(f"/api/v1/services/{id_svc}/metrics?limit=5001").status_code == 400
        assert client.get(f"/api/v1/services/{uuid4()}/metrics").status_code == 404
        assert client.get(f"/api/v1/experiments/{uuid4()}/metrics").status_code == 404


def test_api_returns_503_when_db_unconfigured_without_breaking_gateway(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    app = create_app(
        config=GatewayConfig.from_env({}),
        http_transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={"status": "ok"})),
    )

    with TestClient(app) as client:
        exp_resp = client.get("/api/v1/experiments")
        assert exp_resp.status_code == 503
        assert exp_resp.json()["error"]["code"] == "PERSISTENCE_UNAVAILABLE"

        metrics_resp = client.get("/api/v1/metrics/latest")
        assert metrics_resp.status_code == 503
        assert metrics_resp.json()["error"]["code"] == "PERSISTENCE_UNAVAILABLE"

        # Gateway data-plane remains operational without database.
        gw_resp = client.post("/gateway/identity/verify", json={})
        assert gw_resp.status_code == 200


def test_collector_failures_mark_experiment_completeness_false_even_after_collector_stops():
    svc_repo = _FakeServiceRepo()
    exp_repo = _FakeExperimentRepo()
    exp_failed = uuid4()
    exp_clean = uuid4()
    for eid, name in ((exp_failed, "Failed collector run"), (exp_clean, "Clean run")):
        exp_repo.experiments[eid] = ExperimentRecord(
            id=eid,
            name=name,
            scenario_key="normal",
            policy_mode="fixed",
            status="completed",
            traffic_config={"users": 5, "spawnRate": 1, "durationSeconds": 60},
            created_at=_utc(0),
            started_at=_utc(0),
            ended_at=_utc(10),
        )

    id_svc = service_id_for_key("identity")
    samples = [
        MetricSampleRecord(
            experiment_id=exp_failed,
            service_id=id_svc,
            source="gateway",
            observed_at=_utc(1),
            rps=5.0,
            latency_ms=10.0,
            error_rate=0.0,
            queue_depth=0,
            sample_count=50,
        ),
        MetricSampleRecord(
            experiment_id=exp_clean,
            service_id=id_svc,
            source="gateway",
            observed_at=_utc(2),
            rps=5.0,
            latency_ms=10.0,
            error_rate=0.0,
            queue_depth=0,
            sample_count=50,
        ),
    ]
    metric_repo = _FakeMetricRepo(samples)
    app = create_app(
        config=GatewayConfig.from_env({}),
        service_repository=svc_repo,
        experiment_repository=exp_repo,
        metric_repository=metric_repo,
        persistence_sink=_ConfigurableSink(incomplete=False, dropped=0),
    )

    with TestClient(app) as client:
        # Simulate a Gateway read failure during exp_failed while collector is stopped afterwards.
        def failing_gw_read(service_key: str, now: datetime) -> Any:
            raise RuntimeError("gateway snapshot failure")

        app.state.monitoring_collector._gateway_source.read_for_experiment = (  # type: ignore[method-assign]
            lambda service_key, now, _experiment_id: failing_gw_read(service_key, now)
        )
        client.portal.call(app.state.monitoring_collector.run_cycle, exp_failed)
        assert app.state.monitoring_collector.active_experiment_id is None
        assert app.state.monitoring_collector.is_experiment_incomplete(exp_failed) is True

        res_failed = client.get(f"/api/v1/experiments/{exp_failed}/results")
        assert res_failed.status_code == 200
        comp_failed = res_failed.json()["completeness"]
        assert comp_failed["evidenceComplete"] is False
        assert "Monitoring collector reported incomplete evidence." in comp_failed["warnings"]

        metrics_failed = client.get(f"/api/v1/experiments/{exp_failed}/metrics")
        assert metrics_failed.status_code == 200
        assert metrics_failed.json()["completeness"]["evidenceComplete"] is False

        # Unrelated clean experiment without sink/collector loss remains complete.
        res_clean = client.get(f"/api/v1/experiments/{exp_clean}/results")
        assert res_clean.status_code == 200
        assert res_clean.json()["completeness"]["evidenceComplete"] is True


def test_collector_and_sink_incompleteness_is_isolated_between_experiments():
    svc_repo = _FakeServiceRepo()
    exp_repo = _FakeExperimentRepo()
    exp_a = uuid4()
    exp_b = uuid4()
    for eid, name in ((exp_a, "Experiment A"), (exp_b, "Experiment B")):
        exp_repo.experiments[eid] = ExperimentRecord(
            id=eid,
            name=name,
            scenario_key="normal",
            policy_mode="fixed",
            # The M5 runner is not implemented yet.  These completed records let
            # the results endpoint isolate evidence completeness while the M4
            # collector is manually active for the regression scenario.
            status="completed",
            traffic_config={"users": 5, "spawnRate": 1, "durationSeconds": 60},
            created_at=_utc(0),
            started_at=_utc(0),
            ended_at=_utc(10),
        )

    identity_id = service_id_for_key("identity")
    metric_repo = _FakeMetricRepo(
        [
            MetricSampleRecord(
                experiment_id=exp_a,
                service_id=identity_id,
                source="gateway",
                observed_at=_utc(1),
                latency_ms=10.0,
                rps=5.0,
                error_rate=0.0,
                queue_depth=0,
                sample_count=50,
            ),
            MetricSampleRecord(
                experiment_id=exp_b,
                service_id=identity_id,
                source="gateway",
                observed_at=_utc(2),
                latency_ms=10.0,
                rps=5.0,
                error_rate=0.0,
                queue_depth=0,
                sample_count=50,
            ),
        ]
    )
    sink = _ConfigurableSink()
    app = create_app(
        config=GatewayConfig.from_env({}),
        service_repository=svc_repo,
        experiment_repository=exp_repo,
        metric_repository=metric_repo,
        prediction_repository=_FakePredictionRepo([]),
        persistence_sink=sink,
    )

    with TestClient(app) as client:
        collector = app.state.monitoring_collector
        original_read_for_experiment = collector._gateway_source.read_for_experiment

        async def no_service_results(_targets: Any) -> List[Any]:
            return []

        failure_seen = asyncio.Event()

        def failing_gateway_read(_service_key: str, _now: datetime) -> Any:
            failure_seen.set()
            raise RuntimeError("gateway snapshot failure")

        async def fail_a_then_start_clean_b() -> None:
            collector._service_source.fetch_all = no_service_results  # type: ignore[method-assign]
            collector._gateway_source.read_for_experiment = (  # type: ignore[method-assign]
                lambda service_key, now, _experiment_id: failing_gateway_read(
                    service_key, now
                )
            )
            await collector.start(exp_a)
            await asyncio.wait_for(failure_seen.wait(), timeout=1.0)
            await collector.stop()

            collector._gateway_source.read_for_experiment = original_read_for_experiment  # type: ignore[method-assign]
            await collector.start(exp_b)

        client.portal.call(fail_a_then_start_clean_b)
        assert collector.active_experiment_id == exp_b
        assert collector.is_experiment_incomplete(exp_a) is True
        assert collector.is_experiment_incomplete(exp_b) is False

        # B is currently active and clean: it must not inherit A's loss marker.
        results_b = client.get(f"/api/v1/experiments/{exp_b}/results")
        assert results_b.status_code == 200
        completeness_b = results_b.json()["completeness"]
        assert completeness_b["evidenceComplete"] is True
        assert "Monitoring collector reported incomplete evidence." not in completeness_b["warnings"]
        assert "Active persistence sink reported incomplete evidence." not in completeness_b["warnings"]

        metrics_b = client.get(f"/api/v1/experiments/{exp_b}/metrics")
        assert metrics_b.status_code == 200
        assert metrics_b.json()["completeness"]["evidenceComplete"] is True

        # A remains historically incomplete after B starts.
        results_a = client.get(f"/api/v1/experiments/{exp_a}/results")
        assert results_a.status_code == 200
        assert results_a.json()["completeness"]["evidenceComplete"] is False

        metrics_a = client.get(f"/api/v1/experiments/{exp_a}/metrics")
        assert metrics_a.status_code == 200
        assert metrics_a.json()["completeness"]["evidenceComplete"] is False

        client.portal.call(collector.stop)


class _FakeApiProc:
    def __init__(self, runner_id: str) -> None:
        self.runner_id = runner_id
        self.pid = 7777
        self.returncode: Optional[int] = None
        self._done = asyncio.Event()
        self.terminated = False

    def finish(self, code: int = 0) -> None:
        self.returncode = code
        self._done.set()

    async def wait(self) -> int:
        await self._done.wait()
        assert self.returncode is not None
        return self.returncode

    async def terminate(self, timeout_seconds: float = 5.0) -> int:
        self.terminated = True
        if self.returncode is None:
            self.finish(0)
        return int(self.returncode or 0)


class _FakeApiLocustRunner:
    def __init__(self, *, fail_startup: bool = False) -> None:
        self.fail_startup = fail_startup
        self.specs: List[LocustRunSpec] = []
        self.procs: List[_FakeApiProc] = []

    async def start(self, spec: LocustRunSpec) -> _FakeApiProc:
        self.specs.append(spec)
        if self.fail_startup:
            raise RunnerStartupError("simulated locust failure postgresql://secret@db/db")
        proc = _FakeApiProc(runner_id=f"locust-{2000 + len(self.procs)}")
        self.procs.append(proc)
        return proc


def test_experiment_start_stop_api_with_managed_runner():
    svc_repo = _FakeServiceRepo()
    exp_repo = _FakeExperimentRepo()
    metric_repo = _FakeMetricRepo()
    runner = _FakeApiLocustRunner()
    app = create_app(
        config=GatewayConfig.from_env({}),
        service_repository=svc_repo,
        experiment_repository=exp_repo,
        metric_repository=metric_repo,
        persistence_sink=_ConfigurableSink(),
        locust_runner=runner,
        http_transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={"status": "ok"})),
    )

    with TestClient(app) as client:
        assert app.state.experiment_lifecycle is not None

        # Create two experiments.
        exp1_resp = client.post(
            "/api/v1/experiments",
            json={
                "name": "Run 1",
                "scenarioKey": "normal",
                "policyMode": "fixed",
                "trafficConfig": {"users": 5, "spawnRate": 1, "durationSeconds": 60},
            },
        )
        exp2_resp = client.post(
            "/api/v1/experiments",
            json={
                "name": "Run 2",
                "scenarioKey": "burst",
                "policyMode": "fixed",
                "trafficConfig": {"users": 15, "spawnRate": 3, "durationSeconds": 60},
            },
        )
        assert exp1_resp.status_code == 201 and exp2_resp.status_code == 201
        exp1_id = exp1_resp.json()["id"]
        exp2_id = exp2_resp.json()["id"]

        # Start exp1 -> runner confirmed -> running with runnerId.
        started = client.post(f"/api/v1/experiments/{exp1_id}/start")
        assert started.status_code == 200
        started_body = started.json()
        assert started_body["status"] == "running"
        assert started_body["runnerId"] == "locust-2000"
        assert started_body["startedAt"] is not None
        assert app.state.monitoring_collector.active_experiment_id == UUID(exp1_id)

        # Gateway traffic during active run stamps experiment_id on LifecycleRecord.
        gw = client.post("/gateway/identity/verify", json={})
        assert gw.status_code == 200
        assert app.state.recorder.list_records()[-1].experiment_id == exp1_id

        # Concurrent start returns 409 EXPERIMENT_ALREADY_RUNNING with X-Request-ID.
        conflict = client.post(f"/api/v1/experiments/{exp2_id}/start")
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "EXPERIMENT_ALREADY_RUNNING"
        assert conflict.json()["error"]["requestId"] == conflict.headers["X-Request-ID"]

        # Operator stop -> cancelled + terminated child + idempotent repeat stop.
        stopped = client.post(f"/api/v1/experiments/{exp1_id}/stop")
        assert stopped.status_code == 200
        assert stopped.json()["status"] == "cancelled"
        assert stopped.json()["endedAt"] is not None
        assert runner.procs[0].terminated is True
        assert app.state.monitoring_collector.active_experiment_id is None

        stopped_again = client.post(f"/api/v1/experiments/{exp1_id}/stop")
        assert stopped_again.status_code == 200
        assert stopped_again.json()["status"] == "cancelled"

        # Starting a terminal experiment returns 409 INVALID_STATE_TRANSITION.
        restart = client.post(f"/api/v1/experiments/{exp1_id}/start")
        assert restart.status_code == 409
        assert restart.json()["error"]["code"] == "INVALID_STATE_TRANSITION"

        # Missing & invalid UUID errors.
        assert client.post(f"/api/v1/experiments/{uuid4()}/start").status_code == 404
        assert client.post("/api/v1/experiments/not-a-uuid/stop").status_code == 400


def test_experiment_start_failure_returns_sanitized_500_and_marks_failed():
    svc_repo = _FakeServiceRepo()
    exp_repo = _FakeExperimentRepo()
    metric_repo = _FakeMetricRepo()
    app = create_app(
        config=GatewayConfig.from_env({}),
        service_repository=svc_repo,
        experiment_repository=exp_repo,
        metric_repository=metric_repo,
        persistence_sink=_ConfigurableSink(),
        locust_runner=_FakeApiLocustRunner(fail_startup=True),
    )

    with TestClient(app) as client:
        exp_id = client.post(
            "/api/v1/experiments",
            json={
                "name": "Fail start",
                "scenarioKey": "normal",
                "policyMode": "fixed",
                "trafficConfig": {"users": 5, "spawnRate": 1, "durationSeconds": 60},
            },
        ).json()["id"]

        resp = client.post(f"/api/v1/experiments/{exp_id}/start")
        assert resp.status_code == 500
        assert resp.json()["error"]["code"] == "INTERNAL_ERROR"
        assert "postgresql://" not in resp.text

        fetched = client.get(f"/api/v1/experiments/{exp_id}")
        assert fetched.status_code == 200
        assert fetched.json()["status"] == "failed"
        assert app.state.monitoring_collector.running is False


def test_start_stop_return_503_when_persistence_unconfigured(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    app = create_app(config=GatewayConfig.from_env({}))
    exp_id = uuid4()
    with TestClient(app) as client:
        assert app.state.experiment_lifecycle is None
        for action in ("start", "stop"):
            resp = client.post(f"/api/v1/experiments/{exp_id}/{action}")
            assert resp.status_code == 503
            assert resp.json()["error"]["code"] == "PERSISTENCE_UNAVAILABLE"


def test_prediction_endpoints_serialize_public_contract_and_validate_filters():
    exp_id = uuid4()
    service_id = service_id_for_key("identity")
    experiment = ExperimentRecord(
        id=exp_id,
        name="Prediction API",
        scenario_key="normal",
        policy_mode="fixed",
        status="completed",
        traffic_config={},
        created_at=_utc(),
    )
    experiment_repo = _FakeExperimentRepo()
    experiment_repo.experiments[exp_id] = experiment
    prediction = PredictionResult(
        experiment_id=exp_id,
        service_id=service_id,
        created_at=_utc(11),
        observation_window_start=_utc(0),
        observation_window_end=_utc(10),
        model_version=EXPECTED_PREDICTOR_MODEL_VERSION,
        status="available",
        risk_score=0.62,
        risk_label="elevated",
        input_features={
            "cpu": 62.5,
            "latencyMs": 180.0,
            "rps": 24.0,
            "errorRate": 0.01,
            "queueDepth": 3,
        },
    )
    prediction_repo = _FakePredictionRepo([prediction])
    app = create_app(
        config=GatewayConfig.from_env({}),
        service_repository=_FakeServiceRepo(),
        experiment_repository=experiment_repo,
        prediction_repository=prediction_repo,
        persistence_sink=_ConfigurableSink(),
        predictor_service=_DisabledPredictor(),
    )

    with TestClient(app) as client:
        latest = client.get(
            f"/api/v1/predictions/latest?experimentId={exp_id}&limit=5&offset=0"
        )
        assert latest.status_code == 200
        latest_payload = latest.json()
        assert latest_payload["count"] == 1
        serialized = latest_payload["predictions"][0]
        assert serialized["experimentId"] == str(exp_id)
        assert serialized["riskScore"] == 0.62
        assert "inputFeatures" not in serialized
        assert prediction_repo.last_calls[-1][1]["experiment_id"] == exp_id

        history = client.get(
            f"/api/v1/experiments/{exp_id}/predictions"
            f"?from={_utc(0).isoformat().replace('+00:00', 'Z')}"
            f"&to={_utc(10).isoformat().replace('+00:00', 'Z')}"
            f"&serviceId={service_id}&limit=10"
        )
        assert history.status_code == 200
        history_payload = history.json()
        assert history_payload["experimentId"] == str(exp_id)
        assert history_payload["serviceId"] == str(service_id)
        assert history_payload["count"] == 1
        assert "inputFeatures" not in history_payload["predictions"][0]
        assert prediction_repo.last_calls[-1][1]["service_id"] == service_id

        invalid_limit = client.get("/api/v1/predictions/latest?limit=0")
        assert invalid_limit.status_code == 400
        assert invalid_limit.json()["error"]["code"] == "VALIDATION_ERROR"
        missing_experiment = client.get(
            f"/api/v1/experiments/{uuid4()}/predictions"
        )
        assert missing_experiment.status_code == 404
        assert missing_experiment.json()["error"]["code"] == "EXPERIMENT_NOT_FOUND"


def test_stopping_queued_experiment_preserves_later_start_and_controller_evaluation():
    svc_repo = _FakeServiceRepo()
    exp_repo = _FakeExperimentRepo()
    metric_repo = _FakeMetricRepo()
    runner = _FakeApiLocustRunner()
    app = create_app(
        config=GatewayConfig.from_env({}),
        service_repository=svc_repo,
        experiment_repository=exp_repo,
        metric_repository=metric_repo,
        persistence_sink=_ConfigurableSink(),
        locust_runner=runner,
    )

    with TestClient(app) as client:
        created = client.post(
            "/api/v1/experiments",
            json={
                "name": "Queued stop then start",
                "scenarioKey": "normal",
                "policyMode": "adaptive",
                "trafficConfig": {"users": 5, "spawnRate": 1, "durationSeconds": 30},
            },
        )
        assert created.status_code == 201
        exp_id = UUID(created.json()["id"])

        # Stop while still queued -> remains queued & idempotent.
        stopped = client.post(f"/api/v1/experiments/{exp_id}/stop")
        assert stopped.status_code == 200
        assert stopped.json()["status"] == "queued"

        # Now start the previously queued experiment.
        started = client.post(f"/api/v1/experiments/{exp_id}/start")
        assert started.status_code == 200
        assert started.json()["status"] == "running"
        assert app.state.adaptive_controller.is_experiment_open(exp_id) is True

        # Controller must still evaluate predictions for the started experiment.
        now = datetime.now(timezone.utc)
        pred = PredictionResult(
            experiment_id=exp_id,
            service_id=service_id_for_key("identity"),
            created_at=now,
            observation_window_start=now - timedelta(seconds=10),
            observation_window_end=now,
            model_version=EXPECTED_PREDICTOR_MODEL_VERSION,
            status="available",
            risk_score=0.80,
            input_features={
                "cpu": 60.0,
                "latencyMs": 180.0,
                "rps": 25.0,
                "errorRate": 0.01,
                "queueDepth": 2,
            },
        )
        decision = asyncio.run(
            app.state.controller_integration.apply_phase4_policy_proposal(
                pred,
                service_key="identity",
            )
        )
        assert decision.decision_state.value == "reduce"
        assert decision.proposed_rate_limit_rps == 64.0

        client.post(f"/api/v1/experiments/{exp_id}/stop")


def test_create_experiment_snapshots_five_service_profiles_and_preserves_operator_notes():
    svc_repo = _FakeServiceRepo()
    exp_repo = _FakeExperimentRepo()
    app = create_app(
        config=GatewayConfig.from_env({}),
        service_repository=svc_repo,
        experiment_repository=exp_repo,
        metric_repository=_FakeMetricRepo(),
        persistence_sink=_ConfigurableSink(),
    )

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/experiments",
            json={
                "name": "Snapshot test",
                "scenarioKey": "burst",
                "policyMode": "fixed",
                "trafficConfig": {"users": 40, "spawnRate": 10, "durationSeconds": 30},
                "configuration": {
                    "notes": "operator note",
                },
            },
        )
        assert resp.status_code == 201
        created = resp.json()
        assert created["configuration"]["notes"] == "operator note"
        profiles = created["configuration"]["serviceProfiles"]
        assert set(profiles.keys()) == {"identity", "core_api", "query", "worker", "heavy_compute"}
        assert profiles["identity"] == {
            "priority": "critical",
            "enabled": True,
            "configuredRpsLimit": 80.0,
        }
        assert profiles["heavy_compute"] == {
            "priority": "background",
            "enabled": True,
            "configuredRpsLimit": 20.0,
        }

        # Mutating service repository after creation must not alter stored snapshot
        hc_id = service_id_for_key("heavy_compute")
        svc_repo.services[hc_id] = svc_repo.services[hc_id].model_copy(
            update={"configured_rps_limit": 5.0, "enabled": False}
        )

        got = client.get(f"/api/v1/experiments/{created['id']}")
        assert got.status_code == 200
        assert got.json()["configuration"]["serviceProfiles"]["heavy_compute"] == {
            "priority": "background",
            "enabled": True,
            "configuredRpsLimit": 20.0,
        }


def test_create_experiment_rejects_missing_or_invalid_service_profiles():
    svc_repo = _FakeServiceRepo()
    del svc_repo.services[service_id_for_key("worker")]
    exp_repo = _FakeExperimentRepo()
    app = create_app(
        config=GatewayConfig.from_env({}),
        service_repository=svc_repo,
        experiment_repository=exp_repo,
        metric_repository=_FakeMetricRepo(),
        persistence_sink=_ConfigurableSink(),
    )

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/experiments",
            json={
                "name": "Missing profile",
                "scenarioKey": "normal",
                "policyMode": "fixed",
                "trafficConfig": {"users": 10, "spawnRate": 2, "durationSeconds": 20},
            },
        )
        assert resp.status_code == 503
        assert resp.json()["error"]["code"] == "SERVICE_PROFILES_UNAVAILABLE"
        assert len(exp_repo.experiments) == 0


def test_historical_experiment_without_service_profiles_remains_readable():
    svc_repo = _FakeServiceRepo()
    exp_repo = _FakeExperimentRepo()
    legacy_id = uuid4()
    exp_repo.experiments[legacy_id] = ExperimentRecord(
        id=legacy_id,
        name="Legacy run",
        scenario_key="normal",
        policy_mode="fixed",
        status="completed",
        configuration={},
        traffic_config={"users": 12, "spawnRate": 4, "durationSeconds": 30},
        created_at=_utc(0),
    )
    app = create_app(
        config=GatewayConfig.from_env({}),
        service_repository=svc_repo,
        experiment_repository=exp_repo,
        metric_repository=_FakeMetricRepo(),
        persistence_sink=_ConfigurableSink(),
    )

    with TestClient(app) as client:
        got = client.get(f"/api/v1/experiments/{legacy_id}")
        assert got.status_code == 200
        assert got.json()["configuration"] == {}
        listed = client.get("/api/v1/experiments")
        assert listed.status_code == 200
        assert listed.json()["experiments"][0]["configuration"] == {}
