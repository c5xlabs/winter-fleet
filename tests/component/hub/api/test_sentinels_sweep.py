"""The sentinels sweep over the store: a conversation whose runner went quiet ends, and nothing else is touched."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event

from tests.support.sentinel_world import SentinelRunner, SentinelWorld
from winter_fleet.hub.domain.sentinels.sweep import SentinelSweep, TenantSentinels
from winter_fleet.hub.store import schema
from winter_fleet.hub.tenancy import StoreScope, TenantId


@pytest.fixture
def world(tmp_path: Path) -> SentinelWorld:
    world = SentinelWorld(tmp_path)
    world.identity()
    world.define()
    return world


def _writes(world: SentinelWorld, run: Callable[[], None]) -> list[str]:
    """The writing statements ``run`` issues."""
    written: list[str] = []

    def note(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        if statement.split(maxsplit=1)[0].upper() not in {"SELECT", "BEGIN", "PRAGMA", "WITH"}:
            written.append(statement)

    event.listen(world.hub.engine, "before_cursor_execute", note)
    try:
        run()
    finally:
        event.remove(world.hub.engine, "before_cursor_execute", note)
    return written


@pytest.mark.parametrize("started", [False, True])
def test_a_lost_runners_wake_goes_back_unless_it_started(world: SentinelWorld, started: bool) -> None:
    wake_id = world.wake_by_hand()
    runner = world.runner()
    conversation = runner.taken()
    if started:
        runner.start(conversation)
    world.hub.clock.advance(timedelta(seconds=120))
    world.sweep()
    [ended] = world.rows(schema.sentinel_conversations)
    assert (ended["end_cause"], ended["ended_at"] is not None) == ("runner-lost", True)
    [wake] = world.rows(schema.sentinel_wakes)
    assert (wake["outcome"], wake["closed_at"] is not None) == (("runner-lost", True) if started else (None, False))
    again = runner.take()["conversation"]
    assert (again and again["wake"]["wake_id"]) == (None if started else wake_id)


def test_a_pass_with_nothing_due_writes_nothing(world: SentinelWorld) -> None:
    assert _writes(world, world.sweep) == []
    world.wake_by_hand()
    world.runner().taken()
    world.hub.clock.advance(timedelta(seconds=119))
    assert _writes(world, world.sweep) == []


def test_one_tenants_fault_leaves_the_others_swept(world: SentinelWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    world.wake_by_hand()
    world.runner().taken()
    world.hub.clock.advance(timedelta(seconds=120))
    mine, broken = world.hub.tenant, TenantId("ten_0")

    class Corpus:
        def tenants_with_open_conversations(self) -> list[TenantId]:
            return [broken, mine]

    def open_tenant(tenant: TenantId) -> TenantSentinels:
        if tenant == broken:
            raise RuntimeError("the tenant's store refused")
        return world.hub.process.tenants.resolve(StoreScope(tenant), TenantSentinels)

    sweep = world.hub.process.resolver.get(SentinelSweep)
    monkeypatch.setattr(sweep, "_corpus", Corpus())
    monkeypatch.setattr(sweep, "_tenant", open_tenant)
    sweep.sweep()
    [ended] = world.rows(schema.sentinel_conversations)
    assert ended["end_cause"] == "runner-lost"


def test_a_tenant_asks_for_a_pass_by_name(world: SentinelWorld) -> None:
    world.wake_by_hand()
    runner: SentinelRunner = world.runner()
    runner.taken()
    world.hub.clock.advance(timedelta(seconds=120))
    answer = world.hub.client.post("/api/sweeps/sentinels/passes", headers=world.admin)
    assert (answer.status_code, answer.json()["outcome"]) == (200, "completed")
    [ended] = world.rows(schema.sentinel_conversations)
    assert ended["end_cause"] == "runner-lost"
