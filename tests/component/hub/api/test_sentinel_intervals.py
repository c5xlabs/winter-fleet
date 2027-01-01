"""The wakes only the clock causes: when each seat's falls due, and that no more than one waits there."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event

from tests.support.reach_seeds import seed_role
from tests.support.scaffolding import default_project, seed_project
from tests.support.sentinel_world import WAKES_ON_PROPOSAL, SentinelWorld, definition
from winter_fleet.auth_core import Permission
from winter_fleet.hub.domain.sentinels.intervals import IntervalWakes
from winter_fleet.hub.domain.sentinels.sweep import SentinelSweep, TenantSentinels
from winter_fleet.hub.store import schema
from winter_fleet.hub.tenancy import StoreScope, TenantId

HOURLY = [{"every": "1h"}]
HOUR = timedelta(hours=1)


@pytest.fixture
def world(tmp_path: Path) -> SentinelWorld:
    world = SentinelWorld(tmp_path)
    world.identity()
    return world


def _pass_after(world: SentinelWorld, wait: timedelta) -> None:
    world.hub.clock.advance(wait)
    world.sweep()


def _waiting(world: SentinelWorld) -> list[tuple[str, str | None]]:
    """Each waiting wake's kind and the project of its seat."""
    rows = [row for row in world.rows(schema.sentinel_wakes) if row["started_at"] is None]
    return sorted(((row["kind"], row["project_id"]) for row in rows), key=str)


def _handle_all(world: SentinelWorld, runner: Any) -> int:
    """Take and finish every wake waiting; how many there were."""
    handled = 0
    while (conversation := runner.take()["conversation"]) is not None:
        runner.start(conversation)
        assert runner.close(conversation).json()["stop"] == "queue-empty"
        assert runner.end(conversation).status_code == 204
        handled += 1
    return handled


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


def test_an_hourly_sentinel_is_woken_each_hour_with_nothing_else_happening(world: SentinelWorld) -> None:
    world.define(wake=HOURLY)
    runner = world.runner()
    world.sweep()
    assert _handle_all(world, runner) == 0
    for _ in range(4):
        _pass_after(world, HOUR - timedelta(seconds=1))
        assert _handle_all(world, runner) == 0
        _pass_after(world, timedelta(seconds=1))
        [wake] = world.queue("gardener")
        assert (wake["kind"], wake["project"], wake["subject"], wake["step"]) == ("interval", None, None, None)
        assert _handle_all(world, runner) == 1


def test_a_late_pass_keeps_the_hours_the_interval_was_defined_at(world: SentinelWorld) -> None:
    world.define(wake=HOURLY)
    runner = world.runner()
    _pass_after(world, HOUR + timedelta(minutes=50))
    assert _handle_all(world, runner) == 1
    _pass_after(world, timedelta(minutes=10))
    assert _handle_all(world, runner) == 1


def test_one_paused_for_a_week_has_one_wake_waiting_when_resumed(world: SentinelWorld) -> None:
    world.define(wake=HOURLY)
    assert world.post("/gardener/pause").status_code == 200
    for _ in range(7 * 24):
        _pass_after(world, HOUR)
    # The week outlasts ada's sign-in.
    assert world.post("/gardener/resume", as_=world.signed_in(world.ada)).status_code == 200
    assert _waiting(world) == [("interval", None)]
    assert _handle_all(world, world.runner()) == 1
    world.sweep()
    assert _waiting(world) == []


def test_a_hub_stopped_for_a_week_owes_one_wake(world: SentinelWorld) -> None:
    world.define(wake=HOURLY)
    _pass_after(world, timedelta(days=7, minutes=5))
    assert _handle_all(world, world.runner()) == 1
    _pass_after(world, timedelta(minutes=54))
    assert _waiting(world) == []
    _pass_after(world, timedelta(minutes=1))
    assert _waiting(world) == [("interval", None)]


def test_one_offered_and_not_started_still_waits_and_one_started_does_not(world: SentinelWorld) -> None:
    world.define(wake=HOURLY)
    runner = world.runner()
    _pass_after(world, HOUR)
    conversation = runner.taken()
    world.hub.clock.advance(HOUR)
    # By itself: a whole pass would first end the conversation, whose lease has run out.
    assert world.hub.default_adapter(IntervalWakes).queue_due() == 0
    assert len(world.rows(schema.sentinel_wakes)) == 1
    world.sweep()
    conversation = runner.taken()
    runner.start(conversation)
    _pass_after(world, HOUR)
    assert _waiting(world) == [("interval", None)]


def test_a_project_sentinels_falls_due_once_in_each_project_its_identity_sees(world: SentinelWorld) -> None:
    home, winter = default_project(world.hub.engine), seed_project(world.hub.engine, "winter")
    world.identity("winter-keeper", project=winter)
    blind = seed_role(world.hub, [Permission.CHUNK_INGEST])
    world.identity("blind-keeper", role_id=blind)
    world.define(wake=HOURLY, lifetime_scope="project")
    world.define("winterer", wake=HOURLY, lifetime_scope="project", acts_as="winter-keeper")
    world.define("blind", wake=HOURLY, lifetime_scope="project", acts_as="blind-keeper")
    world.define("blind-tenant", wake=HOURLY, acts_as="blind-keeper")
    _pass_after(world, HOUR)
    assert _waiting(world) == sorted([("interval", home), ("interval", winter), ("interval", winter)], key=str)
    assert {wake["project"]["project_id"] for wake in world.queue("gardener")} == {home, winter}

    later = seed_project(world.hub.engine, "later")
    world.sweep()
    assert {wake["project"]["project_id"] for wake in world.queue("gardener")} == {home, winter, later}
    assert len(world.queue("winterer")) == 1


def test_another_interval_counts_from_when_it_was_set_and_the_same_one_keeps_its_time(world: SentinelWorld) -> None:
    world.define(wake=HOURLY)
    world.hub.clock.advance(timedelta(minutes=40))
    assert world.put(definition(wake=HOURLY, instructions="Wait.\n")).json()["outcome"] == "updated"
    _pass_after(world, timedelta(minutes=20))
    runner = world.runner()
    assert _handle_all(world, runner) == 1

    world.hub.clock.advance(timedelta(minutes=30))
    assert world.put(definition(wake=[{"every": "2h"}])).json()["outcome"] == "updated"
    _pass_after(world, timedelta(minutes=119))
    assert _waiting(world) == []
    _pass_after(world, timedelta(minutes=1))
    assert _handle_all(world, runner) == 1

    assert world.put(definition(wake=[WAKES_ON_PROPOSAL])).json()["outcome"] == "updated"
    _pass_after(world, timedelta(days=1))
    assert _waiting(world) == []


def test_a_removed_sentinel_is_woken_no_more_and_leaves_no_interval(world: SentinelWorld) -> None:
    world.define(wake=HOURLY)
    _pass_after(world, HOUR)
    assert world.delete("gardener").status_code == 204
    _pass_after(world, HOUR)
    assert (world.rows(schema.sentinel_wakes), world.rows(schema.sentinel_intervals)) == ([], [])


def test_a_pass_with_no_interval_due_writes_nothing(world: SentinelWorld) -> None:
    world.define(wake=HOURLY)
    world.hub.clock.advance(HOUR - timedelta(seconds=1))
    assert _writes(world, world.sweep) == []
    world.hub.clock.advance(timedelta(seconds=1))
    assert _writes(world, world.sweep) != []
    assert _writes(world, world.sweep) == []


def test_one_tenants_fault_leaves_the_others_woken(world: SentinelWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    world.define(wake=HOURLY)
    world.hub.clock.advance(HOUR)
    mine, broken = world.hub.tenant, TenantId("ten_0")

    class Corpus:
        def tenants_with_work(self) -> list[TenantId]:
            return [broken, mine]

    def open_tenant(tenant: TenantId) -> TenantSentinels:
        if tenant == broken:
            raise RuntimeError("the tenant's store refused")
        return world.hub.process.tenants.resolve(StoreScope(tenant), TenantSentinels)

    sweep = world.hub.process.resolver.get(SentinelSweep)
    monkeypatch.setattr(sweep, "_corpus", Corpus())
    monkeypatch.setattr(sweep, "_tenant", open_tenant)
    sweep.sweep()
    assert _waiting(world) == [("interval", None)]


def test_with_the_flag_off_no_interval_falls_due(tmp_path: Path) -> None:
    before = SentinelWorld(tmp_path)
    before.identity()
    before.define(wake=HOURLY)
    off = SentinelWorld(tmp_path, on=False, before=before)
    off.hub.clock.advance(timedelta(days=1))
    off.sweep()
    assert off.rows(schema.sentinel_wakes) == []


def test_an_interval_shows_as_written_and_one_past_a_year_is_refused(world: SentinelWorld) -> None:
    assert world.define(wake=[{"every": "365d"}])["wake"] == ["every 525600m"]
    refused = world.put(definition("other", wake=[{"every": "366d"}]))
    assert (refused.status_code, [each["path"] for each in refused.json()["faults"]]) == (422, ["wake[0].every"])


def test_a_wake_keeps_when_it_was_queued_while_later_ones_fall_due(world: SentinelWorld) -> None:
    world.define(wake=HOURLY)
    _pass_after(world, HOUR)
    [first] = world.queue("gardener")
    _pass_after(world, HOUR)
    assert world.queue("gardener") == [first]
    queued = datetime.fromisoformat(first["queued_at"])
    assert world.hub.clock.now() - queued == HOUR
