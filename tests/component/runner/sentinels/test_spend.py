"""What a conversation spent holds back the runner that spent it."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from tests.support.runner_fakes import (
    FIXTURE_RUNNER_ID,
    FakeHarness,
    FakeHub,
    FakeProbe,
    FakeProvider,
    make_context,
    make_store,
    serving,
)
from winter_fleet.foundation.clock import FixedClock
from winter_fleet.foundation.fact_kinds import RUNNER_LOCALLY_PAUSED
from winter_fleet.runner.harness.adapter import WorkerHandle
from winter_fleet.runner.harness.usage import UsageSample
from winter_fleet.runner.loop.context import LoopConfig
from winter_fleet.runner.loop.steps import SpendCeiling
from winter_fleet.runner.throttle.gate import ThrottleGate
from winter_fleet.runner.throttle.settings import BudgetSettings, ThrottleSettings
from winter_fleet.runner.usage.repository import InvocationCost

_NOW = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)


def test_a_conversations_cost_meets_the_budget_and_the_spend_ceiling(tmp_path: Path) -> None:
    store = make_store(f"sqlite:///{tmp_path / 'runner.db'}")
    ctx = make_context(
        store,
        hub=FakeHub(),
        provider=FakeProvider({}),
        harness=FakeHarness(handle=WorkerHandle("s", 100, "start-100", 100), verdict=None),
        probe=FakeProbe(),
        clock=FixedClock(_NOW),
        config=LoopConfig(
            runner_name="r1",
            runner_id=FIXTURE_RUNNER_ID,
            bindings=serving(),
            agents=1,
            runner_ceiling_usd=5.0,
            throttle=ThrottleSettings(budget=BudgetSettings(usd=5.0, window_hours=24)),
        ),
    )
    assert ThrottleGate(ctx).verdict().admits_claim
    SpendCeiling(ctx).run()
    assert store.pending_outbound() == []

    sample = UsageSample("sentinel", "m", 1, 1, 0, 0, 7.0)
    assert store.record_conversation_usage(
        conversation_id="cv_1", generation=1, sample=sample, cost=InvocationCost(7.0, None), recorded_at=_NOW
    )
    assert not ThrottleGate(ctx).verdict().admits_claim
    SpendCeiling(ctx).run()
    assert [fact.kind for fact in store.pending_outbound()] == [RUNNER_LOCALLY_PAUSED]
