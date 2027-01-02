"""Changing a sentinel's lifetime scope: where its waiting wakes go, and that no conversation of the new scope opens
while one of the old is unfinished."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from tests.support.scaffolding import default_project, seed_project
from tests.support.sentinel_world import WAKES_ON_PROPOSAL, SentinelRunner, SentinelWorld, definition
from winter_fleet.hub.store import schema

EVERYWHERE = ({"serves": "tenant"}, {"serves": "all-projects"})
WAKE = [WAKES_ON_PROPOSAL, {"every": "1h"}]


@pytest.fixture
def world(tmp_path: Path) -> SentinelWorld:
    world = SentinelWorld(tmp_path)
    world.identity()
    return world


@pytest.fixture
def home(world: SentinelWorld) -> str:
    return default_project(world.hub.engine)


@pytest.fixture
def winter(world: SentinelWorld) -> str:
    return seed_project(world.hub.engine, "winter")


def _rescope(world: SentinelWorld, scope: str, **changes: Any) -> None:
    changed = world.put(definition(lifetime_scope=scope, wake=WAKE, **changes))
    assert (changed.status_code, changed.json()["outcome"]) == (200, "updated"), changed.text


def _raise_in(world: SentinelWorld, project: str) -> str:
    world.hub.clock.advance(timedelta(seconds=1))
    raised = world.hub.client.post(
        f"/api/projects/{project}/garden-proposals",
        headers=world.admin,
        json={"title": "t", "class": "c", "body": "b", "findings": []},
    )
    assert raised.status_code == 201, raised.text
    return raised.json()["proposal_id"]


def _seats(world: SentinelWorld) -> dict[str | None, list[tuple[str, str | None]]]:
    """Each seat shown, by project, with its wakes in order: the kind, and the id of the subject."""
    return {
        seat["project"] and seat["project"]["project_id"]: [
            (wake["kind"], wake["subject"] and wake["subject"]["id"]) for wake in seat["queue"]
        ]
        for seat in world.get("/gardener").json()["seats"]
    }


def _interval_falls_due(world: SentinelWorld) -> None:
    world.hub.clock.advance(timedelta(hours=1))
    world.sweep()


def _proposal(subject: str) -> tuple[str, str]:
    return WAKES_ON_PROPOSAL, subject


def _runner(world: SentinelWorld, name: str = "rn-1") -> SentinelRunner:
    return world.runner(name, *EVERYWHERE)


def test_to_project_the_running_conversation_finishes_before_a_projects_seat_is_offered(
    world: SentinelWorld, home: str, winter: str
) -> None:
    world.define(wake=WAKE)
    first, second = _raise_in(world, home), _raise_in(world, home)
    runner, other = _runner(world), _runner(world, "rn-2")
    conversation = runner.taken()
    runner.start(conversation)
    _rescope(world, "project")
    third = _raise_in(world, winter)
    assert _seats(world) == {home: [_proposal(second)], winter: [_proposal(third)]}

    assert other.reasons() == [("gardener", "held")] * 2
    assert runner.renew(conversation).status_code == 200
    assert runner.close(conversation).json() == {"next": None, "notes_conflict": None, "stop": "scope-changed"}
    assert other.reasons() == [("gardener", "held")] * 2
    assert runner.end(conversation, "scope-changed").status_code == 204

    opened = [other.taken() for _ in range(2)]
    assert [each["sentinel"]["project"]["project_id"] for each in opened] == [home, winter]
    assert conversation["wake"]["subject"]["id"] == first
    ended = [row["end_cause"] for row in world.rows(schema.sentinel_conversations)]
    assert ended == ["scope-changed", None, None]


def test_to_tenant_every_projects_conversation_ends_before_the_tenants_seat_is_offered(
    world: SentinelWorld, home: str, winter: str
) -> None:
    world.define(wake=WAKE, lifetime_scope="project")
    for project in (home, winter, home):
        _raise_in(world, project)
    runner = _runner(world)
    running = [runner.taken() for _ in range(2)]
    _rescope(world, "tenant")
    for conversation in running:
        runner.start(conversation)
        assert runner.reasons() == [("gardener", "held")]
        assert runner.close(conversation).json()["stop"] == "scope-changed"
        assert runner.end(conversation, "scope-changed").status_code == 204
    assert runner.taken()["sentinel"]["project"] is None


def test_a_lost_conversation_of_the_old_scope_frees_the_new_seats_once_it_is_ended(
    world: SentinelWorld, home: str
) -> None:
    world.define(wake=WAKE)
    _raise_in(world, home)
    _raise_in(world, home)
    lost, runner = _runner(world), _runner(world, "rn-2")
    lost.start(lost.taken())
    _rescope(world, "project")
    world.hub.clock.advance(timedelta(seconds=120))
    assert runner.reasons() == [("gardener", "held")]
    world.sweep()
    assert runner.taken()["sentinel"]["project"]["project_id"] == home


def test_events_keep_their_order_in_both_directions(world: SentinelWorld, home: str, winter: str) -> None:
    world.define(wake=WAKE)
    raised = [(project, _raise_in(world, project)) for project in (home, winter, home, winter, home)]
    _rescope(world, "project")
    assert _seats(world) == {
        project: [_proposal(each) for at, each in raised if at == project] for project in (home, winter)
    }
    _rescope(world, "tenant")
    assert _seats(world) == {None: [_proposal(each) for _, each in raised]}


def test_to_project_an_interval_wake_is_dropped_and_falls_due_again_in_each(
    world: SentinelWorld, home: str, winter: str
) -> None:
    world.define(wake=WAKE)
    _interval_falls_due(world)
    assert _seats(world) == {None: [("interval", None)]}
    _rescope(world, "project")
    assert _seats(world) == {}
    world.sweep()
    assert _seats(world) == {home: [("interval", None)], winter: [("interval", None)]}


def test_to_tenant_the_oldest_interval_wake_stays_and_is_about_no_project(
    world: SentinelWorld, home: str, winter: str
) -> None:
    world.define(wake=WAKE, lifetime_scope="project")
    _interval_falls_due(world)
    later = seed_project(world.hub.engine, "later")
    world.hub.clock.advance(timedelta(seconds=1))
    world.sweep()
    waiting = world.rows(schema.sentinel_wakes)
    assert {row["project_id"] for row in waiting} == {home, winter, later}
    _rescope(world, "tenant")
    [stays] = world.rows(schema.sentinel_wakes)
    assert stays["wake_id"] == min((row["queued_at"], row["wake_id"]) for row in waiting)[1]
    assert (stays["project_id"], stays["event_project_id"]) == (None, None)
    world.sweep()
    assert _seats(world) == {None: [("interval", None)]}


def test_a_wake_by_hand_in_no_project_is_queued_for_each_the_identity_sees(
    world: SentinelWorld, home: str, winter: str
) -> None:
    world.define(wake=WAKE)
    first = _raise_in(world, winter)
    world.wake_by_hand()
    named = world.wake_by_hand(project=winter)
    _rescope(world, "project")
    by_hand = ("by-hand", None)
    assert _seats(world) == {home: [by_hand], winter: [_proposal(first), by_hand, by_hand]}
    [last] = [seat["queue"][-1] for seat in world.get("/gardener").json()["seats"] if len(seat["queue"]) == 3]
    assert last["wake_id"] == named
    assert all(wake["project"] is not None for wake in world.queue("gardener"))


def test_a_wake_by_hand_goes_only_to_the_project_a_narrower_identity_sees(
    world: SentinelWorld, home: str, winter: str
) -> None:
    world.identity("winter-keeper", project=winter)
    world.define(wake=WAKE)
    world.wake_by_hand()
    _rescope(world, "project", acts_as="winter-keeper")
    assert _seats(world) == {winter: [("by-hand", None)]}


def test_a_wake_offered_before_the_change_and_never_started_moves_when_it_comes_back(
    world: SentinelWorld, home: str, winter: str
) -> None:
    world.define(wake=WAKE)
    world.wake_by_hand()
    event = _raise_in(world, winter)
    runner = _runner(world)
    conversation = runner.taken()
    _rescope(world, "project")
    assert _seats(world) == {None: [("by-hand", None)], winter: [_proposal(event)]}
    assert runner.end(conversation, "runner-stopped").status_code == 204
    assert _seats(world) == {home: [("by-hand", None)], winter: [("by-hand", None), _proposal(event)]}


def test_an_interval_wake_in_hand_and_those_that_meet_it_leave_one(
    world: SentinelWorld, home: str, winter: str
) -> None:
    world.define(wake=WAKE)
    _interval_falls_due(world)
    runner = _runner(world)
    conversation = runner.taken()
    _rescope(world, "project")
    world.sweep()
    assert _seats(world) == {None: [("interval", None)], home: [("interval", None)], winter: [("interval", None)]}
    _rescope(world, "tenant")
    [in_hand] = world.rows(schema.sentinel_wakes)
    assert in_hand["wake_id"] == conversation["wake"]["wake_id"]
    runner.start(conversation)
    assert runner.close(conversation).json()["stop"] == "queue-empty"


def test_an_interval_wake_that_comes_back_to_a_seat_where_one_waits_leaves_the_older(
    world: SentinelWorld, home: str, winter: str
) -> None:
    world.define(wake=WAKE, lifetime_scope="project")
    _interval_falls_due(world)
    runner = _runner(world)
    conversation = runner.taken()
    _rescope(world, "tenant")
    world.sweep()
    assert _seats(world)[None] == [("interval", None)]
    oldest = min((row["queued_at"], row["wake_id"]) for row in world.rows(schema.sentinel_wakes))[1]
    assert runner.end(conversation, "runner-stopped").status_code == 204
    [stays] = world.rows(schema.sentinel_wakes)
    assert (stays["wake_id"], stays["project_id"]) == (oldest, None)


def test_a_scope_changed_back_leaves_its_conversation_running(world: SentinelWorld, home: str) -> None:
    world.define(wake=WAKE)
    _raise_in(world, home)
    second = _raise_in(world, home)
    runner = _runner(world)
    conversation = runner.taken()
    runner.start(conversation)
    _rescope(world, "project")
    _rescope(world, "tenant")
    assert runner.close(conversation).json()["next"]["subject"]["id"] == second


def test_removing_one_whose_old_conversation_still_runs_leaves_no_wake(world: SentinelWorld, home: str) -> None:
    world.define(wake=WAKE)
    world.wake_by_hand()
    conversation = _runner(world).taken()
    _rescope(world, "project")
    assert world.delete("gardener").status_code == 204
    assert conversation and world.rows(schema.sentinel_wakes) == []


def test_what_the_old_seats_conversations_did_stays_on_record(world: SentinelWorld, home: str) -> None:
    world.define(wake=WAKE)
    _raise_in(world, home)
    runner = _runner(world)
    conversation = runner.taken()
    runner.start(conversation)
    runner.close(conversation)
    runner.end(conversation)
    before = [world.rows(table) for table in (schema.sentinel_conversations, schema.sentinel_wakes)]
    _rescope(world, "project")
    assert [world.rows(table) for table in (schema.sentinel_conversations, schema.sentinel_wakes)] == before
