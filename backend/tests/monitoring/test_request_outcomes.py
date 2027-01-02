from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.gateway.config import GatewayConfig
from app.gateway.recorder import InMemoryLifecycleRecorder, LifecycleRecord
from app.main import create_app
from app.monitoring.models import ExperimentCreateInput, ExperimentTrafficConfig
from app.monitoring.outcomes import ExperimentRequestOutcomeTracker
from tests.monitoring.test_monitoring_api import (
    _ConfigurableSink,
    _FakeExperimentRepo,
    _FakeMetricRepo,
    _FakeServiceRepo,
)


def _record(
    *,
    request_id: str,
    experiment_id: str | None,
    final_outcome: str,
    status_code: int,
    service_key: str = "identity",
) -> LifecycleRecord:
    now = datetime.now(timezone.utc)
    return LifecycleRecord(
        request_id=request_id,
        service_key=service_key,
        experiment_id=experiment_id,
        admission_outcome="immediate",
        final_outcome=final_outcome,
        status_code=status_code,
        started_at=now,
        completed_at=now,
        duration_ms=5.0,
    )


def test_outcome_tracker_classifies_deduplicates_and_isolates_experiments() -> None:
    recorder = InMemoryLifecycleRecorder()
    tracker = ExperimentRequestOutcomeTracker()
    recorder.add_consumer(tracker.on_record)

    exp_a = str(uuid4())
    exp_b = str(uuid4())

    # Intermediate queued event must never be counted as a terminal outcome
    recorder.record_queued("req-q", "identity", experiment_id=exp_a)

    # Unscoped request must not contaminate experiment totals
    recorder.record_outcome(
        _record(request_id="req-none", experiment_id=None, final_outcome="forwarded", status_code=200)
    )

    # 1. Forwarded (processed) + duplicate delivery
    fwd = _record(request_id="req-1", experiment_id=exp_a, final_outcome="forwarded", status_code=200)
    recorder.record_outcome(fwd)
    recorder.record_outcome(fwd)

    # 2. Rate-limited HTTP 429
    recorder.record_outcome(
        _record(request_id="req-2", experiment_id=exp_a, final_outcome="throttled", status_code=429)
    )

    # 3. Unavailable-service HTTP 503
    recorder.record_outcome(
        _record(request_id="req-3", experiment_id=exp_a, final_outcome="rejected", status_code=503)
    )

    # 4. Downstream failure (502/504)
    recorder.record_outcome(
        _record(request_id="req-4", experiment_id=exp_a, final_outcome="failed", status_code=504)
    )

    # 5. Gateway internal error (500) must NOT be misclassified as downstream failure
    recorder.record_outcome(
        _record(request_id="req-5", experiment_id=exp_a, final_outcome="failed", status_code=500)
    )

    # Separate experiment B
    recorder.record_outcome(
        _record(request_id="req-b1", experiment_id=exp_b, final_outcome="forwarded", status_code=200)
    )

    snap_a = tracker.snapshot(exp_a)
    assert snap_a is not None
    assert snap_a.total_requests == 5
    assert snap_a.processed_requests == 1
    assert snap_a.rejected_requests == 2
    assert snap_a.throttled_requests == 1
    assert snap_a.unavailable_service_requests == 1
    assert snap_a.downstream_failures == 1

    snap_b = tracker.snapshot(exp_b)
    assert snap_b is not None
    assert snap_b.total_requests == 1
    assert snap_b.processed_requests == 1


@pytest.mark.asyncio
async def test_results_endpoint_exposes_persisted_and_incomplete_and_legacy_outcomes() -> None:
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

    # Completed experiment with persisted requestOutcomes
    exp_done = await exp_repo.create(
        ExperimentCreateInput(
            name="Completed with outcomes",
            scenarioKey="normal",
            policyMode="fixed",
            trafficConfig=ExperimentTrafficConfig(users=10, spawnRate=5, durationSeconds=20),
        )
    )
    await exp_repo.transition_status(exp_done.id, "starting")
    await exp_repo.transition_status(exp_done.id, "running", runner_id="locust-1")
    await exp_repo.transition_status(
        exp_done.id,
        "completed",
        summary={
            "requestOutcomes": {
                "totalRequests": 42,
                "processedRequests": 38,
                "rejectedRequests": 3,
                "throttledRequests": 2,
                "unavailableServiceRequests": 1,
                "downstreamFailures": 1,
                "complete": True,
            }
        },
    )

    # Stopped/incomplete experiment retains its counts and surfaces incomplete=False
    exp_stopped = await exp_repo.create(
        ExperimentCreateInput(
            name="Stopped with outcomes",
            scenarioKey="normal",
            policyMode="fixed",
            trafficConfig=ExperimentTrafficConfig(users=10, spawnRate=5, durationSeconds=20),
        )
    )
    await exp_repo.transition_status(exp_stopped.id, "starting")
    await exp_repo.transition_status(exp_stopped.id, "running", runner_id="locust-2")
    await exp_repo.transition_status(exp_stopped.id, "stopping")
    await exp_repo.transition_status(
        exp_stopped.id,
        "incomplete",
        evidence_incomplete=True,
        summary={
            "requestOutcomes": {
                "totalRequests": 15,
                "processedRequests": 15,
                "rejectedRequests": 0,
                "throttledRequests": 0,
                "unavailableServiceRequests": 0,
                "downstreamFailures": 0,
                "complete": False,
            }
        },
    )

    # Legacy experiment without requestOutcomes returns null counts and complete=False
    exp_legacy = await exp_repo.create(
        ExperimentCreateInput(
            name="Legacy without outcomes",
            scenarioKey="normal",
            policyMode="fixed",
            trafficConfig=ExperimentTrafficConfig(users=10, spawnRate=5, durationSeconds=20),
        )
    )
    await exp_repo.transition_status(exp_legacy.id, "starting")
    await exp_repo.transition_status(exp_legacy.id, "running", runner_id="locust-3")
    await exp_repo.transition_status(exp_legacy.id, "completed")

    with TestClient(app) as client:
        r_done = client.get(f"/api/v1/experiments/{exp_done.id}/results")
        assert r_done.status_code == 200
        assert r_done.json()["requestOutcomes"] == {
            "totalRequests": 42,
            "processedRequests": 38,
            "rejectedRequests": 3,
            "throttledRequests": 2,
            "unavailableServiceRequests": 1,
            "downstreamFailures": 1,
            "complete": True,
        }

        r_stopped = client.get(f"/api/v1/experiments/{exp_stopped.id}/results")
        assert r_stopped.status_code == 200
        assert r_stopped.json()["requestOutcomes"] == {
            "totalRequests": 15,
            "processedRequests": 15,
            "rejectedRequests": 0,
            "throttledRequests": 0,
            "unavailableServiceRequests": 0,
            "downstreamFailures": 0,
            "complete": False,
        }

        r_legacy = client.get(f"/api/v1/experiments/{exp_legacy.id}/results")
        assert r_legacy.status_code == 200
        assert r_legacy.json()["requestOutcomes"] == {
            "totalRequests": None,
            "processedRequests": None,
            "rejectedRequests": None,
            "throttledRequests": None,
            "unavailableServiceRequests": None,
            "downstreamFailures": None,
            "complete": False,
        }
