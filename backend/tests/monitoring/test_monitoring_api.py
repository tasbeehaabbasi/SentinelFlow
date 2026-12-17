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
    ExperimentCreateInput,
    ExperimentRecord,
    MetricSampleRecord,
    PersistedService,
    PersistenceStatus,
    service_id_for_key,
)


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

        app.state.monitoring_collector._gateway_source.read = failing_gw_read  # type: ignore[method-assign]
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
        persistence_sink=sink,
    )

    with TestClient(app) as client:
        collector = app.state.monitoring_collector
        original_read = collector._gateway_source.read

        async def no_service_results(_targets: Any) -> List[Any]:
            return []

        failure_seen = asyncio.Event()

        def failing_gateway_read(_service_key: str, _now: datetime) -> Any:
            failure_seen.set()
            raise RuntimeError("gateway snapshot failure")

        async def fail_a_then_start_clean_b() -> None:
            collector._service_source.fetch_all = no_service_results  # type: ignore[method-assign]
            collector._gateway_source.read = failing_gateway_read  # type: ignore[method-assign]
            await collector.start(exp_a)
            await asyncio.wait_for(failure_seen.wait(), timeout=1.0)
            await collector.stop()

            collector._gateway_source.read = original_read  # type: ignore[method-assign]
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
