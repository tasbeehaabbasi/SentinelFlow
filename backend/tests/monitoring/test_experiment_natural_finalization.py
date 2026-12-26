"""Natural completion must drain evidence before publishing a complete result."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from app.monitoring.collector import MonitoringCollector
from app.monitoring.lifecycle import ExperimentLifecycle
from app.monitoring.models import PersistenceStatus


def test_collector_stops_sampling_before_waiting_for_prediction_evidence():
    async def scenario():
        exp = uuid4()
        order = []

        class Observer:
            async def finish_experiment(self, eid):
                assert eid == exp
                assert not collector.running
                order.append("prediction_drain")

            def stop_experiment(self, eid):
                order.append("abort")

        collector = MonitoringCollector(
            service_source=SimpleNamespace(fetch_all=AsyncMock()),
            gateway_source=SimpleNamespace(
                read=lambda *args: None,
                end_experiment=lambda eid: order.append("window_closed"),
            ),
            sink=SimpleNamespace(submit=lambda rows: None),
            targets_provider=lambda: (),
            cycle_observer=Observer(),
        )
        await collector.start(exp)
        await collector.finish_experiment()
        assert collector.active_experiment_id is None
        assert order == ["window_closed", "prediction_drain"]

        await collector.start(uuid4())
        await collector.stop()
        assert order[-2:] == ["window_closed", "abort"]

    asyncio.run(scenario())


def test_natural_runner_finalization_order_and_failure_preservation():
    async def scenario(fail):
        exp = uuid4()
        order = []

        class Controller:
            def begin_finalization(self, eid):
                assert eid == exp
                order.append("enforcement_closed")

            async def finish_experiment(self, eid):
                assert eid == exp
                order.append("controller_drained")

            def close_experiment(self, eid):
                order.append("controller_closed")

        class Collector:
            async def finish_experiment(self):
                order.append("prediction_drained")
                if fail:
                    raise RuntimeError("test failure")

            async def stop(self):
                order.append("collector_aborted")

        async def get_by_id(eid):
            assert order == ["enforcement_closed"]
            return SimpleNamespace(status="running")

        async def transition(eid, status, **kwargs):
            assert order[-1] == "controller_closed"
            assert status == ("incomplete" if fail else "completed")
            assert kwargs["evidence_incomplete"] is fail
            if fail:
                assert kwargs["last_error"] == "collector_finalization_failed: RuntimeError"
            order.append("terminal_saved")

        count = 0

        def sink_status(eid):
            nonlocal count
            count += 1
            assert "controller_drained" in order
            return PersistenceStatus(
                db_connected=True,
                buffer_size=10 if count == 1 else 0,
                buffer_capacity=2000,
                dropped_count=0,
                rejected_count=0,
                evidence_incomplete=False,
            )

        proc = SimpleNamespace(wait=AsyncMock(return_value=0), runner_id="test-runner")
        lifecycle = ExperimentLifecycle(
            repository=SimpleNamespace(get_by_id=get_by_id, transition_status=transition),
            collector=Collector(),
            persistence_sink=SimpleNamespace(status_for_experiment=sink_status),
            runner=SimpleNamespace(start=AsyncMock()),
            controller_integration=Controller(),
        )
        lifecycle._active_experiment_id = exp
        lifecycle._active_process = proc
        await lifecycle._supervise_process(exp, proc)
        assert order == (
            ["enforcement_closed", "prediction_drained"]
            + (["collector_aborted"] if fail else [])
            + ["controller_drained", "controller_closed", "terminal_saved"]
        )
        assert count >= 3
        assert lifecycle.active_experiment_id is None

    asyncio.run(scenario(False))
    asyncio.run(scenario(True))
