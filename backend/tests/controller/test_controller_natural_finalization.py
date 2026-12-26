"""Late callbacks cannot enforce, but applied outcome writes must settle."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from app.controller.authorization import AutomaticEnforcementGate
from app.controller.integration import ControllerIntegration, _EnforcementResult
from app.controller.models import ControllerDecisionState


def test_natural_finalization_keeps_applied_evidence_and_rejects_late_callbacks():
    async def scenario(block_before_apply):
        exp = uuid4()
        entered = asyncio.Event()
        release = asyncio.Event()
        closed = []
        ctrl = MagicMock()
        ctrl.get_service_lock.return_value = asyncio.Lock()
        ctrl.is_experiment_open.return_value = True
        ctrl.close_experiment.side_effect = closed.append
        decision = SimpleNamespace(
            id=uuid4(),
            experiment_id=exp,
            service_id=uuid4(),
            service_key="identity",
            decision_state=ControllerDecisionState.REDUCE,
            proposed_rate_limit_rps=64.0,
            proposed_policy_version=1,
            reason="test",
            skipped=False,
        )
        ctrl.evaluate_prediction_locked = AsyncMock(return_value=(decision, None, None))
        enforcer = MagicMock()
        enforcer.apply.return_value = _EnforcementResult(
            status="applied", applied_rate_rps=64.0, applied_version=1, reason="test"
        )

        async def update_applied_policy(*args, **kwargs):
            if not block_before_apply:
                entered.set()
                await release.wait()
            return True

        async def insert_proposal(*args, **kwargs):
            if block_before_apply:
                entered.set()
                await release.wait()
            return True

        policy_repo = SimpleNamespace(
            insert_runtime_proposal=AsyncMock(side_effect=insert_proposal),
            activate_runtime_policy=AsyncMock(return_value=True),
        )
        integration = ControllerIntegration(
            ctrl, lambda sid: "identity",
            enforcer=enforcer,
            authorization_gate=AutomaticEnforcementGate(enabled=True),
            control_event_repository=SimpleNamespace(update_applied_policy=update_applied_policy),
            policy_state_repository=policy_repo,
            registry=SimpleNamespace(get=lambda key: SimpleNamespace(priority="critical")),
            traffic_manager=SimpleNamespace(),
        )
        prediction = SimpleNamespace(id=uuid4(), experiment_id=exp, service_id=decision.service_id)
        integration.on_prediction_available(prediction)
        try:
            await asyncio.wait_for(entered.wait(), timeout=5.0)
            assert integration.stats()["enforcementApplied"] == (0 if block_before_apply else 1)
            integration.begin_finalization(exp)
            integration.on_prediction_available(
                SimpleNamespace(id=uuid4(), experiment_id=exp, service_id=decision.service_id)
            )
            task = asyncio.create_task(integration.finish_experiment(exp))
            await asyncio.sleep(0)
            assert not task.done()
            assert closed == []
            release.set()
            await asyncio.wait_for(task, timeout=5.0)
            if block_before_apply:
                enforcer.apply.assert_not_called()
                policy_repo.activate_runtime_policy.assert_not_awaited()
            else:
                enforcer.apply.assert_called_once()
                policy_repo.activate_runtime_policy.assert_awaited_once()
            assert closed == [exp]
            integration.close_experiment(exp)
            assert closed == [exp]
            assert integration.stats()["pendingCallbackTasks"] == 0
        finally:
            release.set()
            await integration.shutdown()

    asyncio.run(scenario(False))
    asyncio.run(scenario(True))
