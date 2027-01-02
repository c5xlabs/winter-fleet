"""How a runner takes a sentinel's seat, is handed its wakes, and gives it up or loses it."""

from __future__ import annotations

import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from tests.support.reach_seeds import builtin_role
from tests.support.scaffolding import count_queries, default_project, seed_project, seed_user
from tests.support.sentinel_world import SentinelRunner, SentinelWorld, definition
from winter_fleet.auth_core import Role
from winter_fleet.hub.store import schema


@pytest.fixture
def world(tmp_path: Path) -> SentinelWorld:
    world = SentinelWorld(tmp_path)
    world.identity()
    return world


def _problem(answer: Any) -> tuple[int, str]:
    return answer.status_code, answer.json()["type"].rsplit(":", 1)[-1]


_LOST = (409, "lease-lost")


def test_a_take_opens_a_conversation_with_all_a_runner_needs(world: SentinelWorld) -> None:
    sentinel = world.define(event_time_limit="10m")
    wake_id = world.wake_by_hand()
    conversation = world.runner().taken()
    assert conversation["conversation_id"].startswith("snc_")
    assert conversation["sentinel"] == {"id": sentinel["sentinel_id"], "name": "gardener", "project": None}
    assert conversation["instructions"] == definition()["instructions"]
    assert conversation["event_time_limit_seconds"] == 600
    access = conversation["hub_access"]
    assert re.fullmatch("wfw_[A-Za-z0-9]{49}", access["token"])
    assert (access["tenant_id"], access["hub_url"]) == (world.hub.tenant, "http://testserver")
    assert conversation["session"]["session_model"] == ["advanced"]
    assert conversation["session"]["session_rotate"]["max_context_tokens"] == 250_000
    expires = datetime.fromisoformat(conversation["lease"]["expires_at"])
    assert expires - world.hub.clock.now() == timedelta(seconds=120)
    wake = conversation["wake"]
    assert (wake["wake_id"], wake["kind"], wake["queued_behind"]) == (wake_id, "by-hand", 0)
    assert wake["summary"] == "A person woke the sentinel"


def test_five_wakes_are_handed_over_in_order_one_at_a_time_in_one_conversation(world: SentinelWorld) -> None:
    world.define()
    wakes = [world.wake_by_hand() for _ in range(5)]
    runner = world.runner()
    conversation = runner.taken()
    handed: list[tuple[str, int]] = []
    closed: dict[str, Any] = {"next": conversation["wake"]}
    while (wake := closed["next"]) is not None:
        handed.append((wake["wake_id"], wake["queued_behind"]))
        assert runner.start(conversation, wake["wake_id"]).status_code == 200
        [in_hand] = [r for r in world.rows(schema.sentinel_wakes) if r["conversation_id"] and not r["closed_at"]]
        assert in_hand["wake_id"] == wake["wake_id"]
        closed = runner.close(conversation, wake["wake_id"]).json()
    assert handed == [(each, 4 - index) for index, each in enumerate(wakes)]
    assert closed["stop"] == "queue-empty"
    assert runner.end(conversation).status_code == 204
    [stored] = world.rows(schema.sentinel_conversations)
    assert stored["end_cause"] == "queue-empty"
    assert {row["outcome"] for row in world.rows(schema.sentinel_wakes)} == {"finished"}


def test_runners_taking_at_once_open_one_conversation(world: SentinelWorld) -> None:
    world.define()
    world.wake_by_hand()
    world.wake_by_hand()
    runners = [world.runner(f"rn-{index}") for index in range(6)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        answers = list(pool.map(SentinelRunner.take, runners))
    assert sum(answer["conversation"] is not None for answer in answers) == 1
    reasons = {each["reason"] for answer in answers for each in answer["waiting"]}
    assert reasons <= {"held"}
    assert len(world.rows(schema.sentinel_conversations)) == 1


def test_a_project_sentinel_is_served_where_the_entry_says(world: SentinelWorld) -> None:
    fleet, winter = seed_project(world.hub.engine, "fleet"), seed_project(world.hub.engine, "winter")
    world.define("walker", lifetime_scope="project")
    world.define("warden")
    world.wake_by_hand("warden")
    world.wake_by_hand("walker", project=fleet)
    world.wake_by_hand("walker", project=winter)
    runner = world.runner("rn-1", {"serves": "project", "project": "winter"})
    answer = runner.take()
    assert answer["conversation"]["sentinel"]["project"]["project_id"] == winter
    waiting = [(e["sentinel"], e["project"] and e["project"]["project_id"], e["serves"]) for e in answer["waiting"]]
    assert waiting == [("warden", None, False), ("walker", fleet, False)]
    assert {e["reason"] for e in answer["waiting"]} == {"not-served"}


def test_every_project_includes_one_created_later_and_an_own_entry_wins(world: SentinelWorld) -> None:
    world.define("walker", lifetime_scope="project")
    everywhere = {"serves": "all-projects"}
    runner = world.runner("rn-1", everywhere)
    later = seed_project(world.hub.engine, "later")
    world.wake_by_hand("walker", project=later)
    counted = world.runner("rn-2", everywhere, {"serves": "project", "project": "later", "counts": True})
    assert counted.reasons(counted_free=False) == [("walker", "agents-busy")]
    assert runner.taken()["sentinel"]["project"]["project_id"] == later


def test_a_tenant_sentinel_has_one_seat_and_a_project_sentinel_one_in_each_project(world: SentinelWorld) -> None:
    projects = [seed_project(world.hub.engine, slug) for slug in ("one", "two")]
    for name, scope in (("warden", "tenant"), ("walker", "project")):
        world.define(name, lifetime_scope=scope)
        for project in projects:
            world.wake_by_hand(name, project=project)
    runner = world.runner("rn-1", {"serves": "tenant"}, {"serves": "all-projects"})
    opened = [runner.taken()["sentinel"] for _ in range(3)]
    assert sorted((each["name"], each["project"] and each["project"]["project_id"]) for each in opened[1:]) == sorted(
        ("walker", project) for project in projects
    )
    assert (opened[0]["name"], opened[0]["project"]) == ("warden", None)
    assert runner.reasons() == [("warden", "held")]


def _pause(world: SentinelWorld, _: SentinelRunner) -> None:
    assert world.post("/gardener/pause").status_code == 200


def _nothing(world: SentinelWorld, _: SentinelRunner) -> None:
    """The seat stands ready."""


def _failed_start(world: SentinelWorld, runner: SentinelRunner) -> None:
    assert runner.end(runner.taken(), "start-failed", detail="no such model").status_code == 204


def _pause_runner(world: SentinelWorld, runner: SentinelRunner) -> None:
    paused = world.hub.client.post(f"/api/runners/{runner.runner_id}/pause", headers=world.admin, json={})
    assert paused.status_code < 300, paused.text


@pytest.mark.parametrize(
    ("arrange", "ask", "reason"),
    [
        (_pause, {}, "paused"),
        (_failed_start, {}, "start-failed"),
        (_pause_runner, {}, "runner-barred"),
        (_nothing, {"harnesses": []}, "cannot-run"),
        (_nothing, {"harnesses": [{"harness_id": "claude", "default": True, "available": False}]}, "cannot-run"),
    ],
)
def test_a_seat_is_passed_over_with_its_reason(
    world: SentinelWorld, arrange: Callable[[SentinelWorld, SentinelRunner], None], ask: dict[str, Any], reason: str
) -> None:
    world.define()
    world.wake_by_hand()
    runner = world.runner()
    arrange(world, runner)
    assert runner.reasons(**ask) == [("gardener", reason)]


def _defined_by_someone_who_leaves(world: SentinelWorld) -> Callable[[], None]:
    ben = seed_user(world.hub, username="ben", role=Role.ADMIN)
    assert world.put(definition(), as_=world.signed_in(ben)).status_code == 200

    def leave() -> None:
        left = world.hub.client.delete(f"/api/members/{ben.user_id}", headers=world.admin)
        assert left.status_code < 300, left.text

    return leave


def test_a_person_who_left_starts_nothing_whatever_the_hub_does_for_chunks(world: SentinelWorld) -> None:
    leave = _defined_by_someone_who_leaves(world)
    world.wake_by_hand()
    leave()
    assert world.runner().reasons() == [("gardener", "person-left")]


@pytest.mark.parametrize("stopped_by", ["paused", "person-left"])
def test_a_pause_or_a_departure_lets_the_wake_in_hand_close_then_stops(world: SentinelWorld, stopped_by: str) -> None:
    leave = _defined_by_someone_who_leaves(world)
    world.wake_by_hand()
    world.wake_by_hand()
    runner = world.runner()
    conversation = runner.taken()
    runner.start(conversation)
    if stopped_by == "paused":
        _pause(world, runner)
    else:
        leave()
    assert runner.renew(conversation).status_code == 200
    assert runner.close(conversation).json() == {"next": None, "notes_conflict": None, "stop": stopped_by}


def test_a_failed_start_keeps_its_runner_off_longer_each_time_until_one_starts(world: SentinelWorld) -> None:
    world.define()
    wake_id = world.wake_by_hand()
    runner, other = world.runner("rn-1"), world.runner("rn-2")
    for minutes in (1, 2, 4, 8, 16, 30, 30):
        _failed_start(world, runner)
        world.hub.clock.advance(timedelta(minutes=minutes, seconds=-1))
        assert runner.reasons() == [("gardener", "start-failed")]
        world.hub.clock.advance(timedelta(seconds=1))
    _failed_start(world, runner)
    assert other.end(other.taken(), "runner-stopped").status_code == 204
    world.hub.clock.advance(timedelta(minutes=30))
    conversation = runner.taken()
    assert conversation["wake"]["wake_id"] == wake_id
    runner.start(conversation)
    assert world.rows(schema.sentinel_start_failures) == []


def test_a_seat_not_renewed_for_120_seconds_goes_to_another_runner(world: SentinelWorld) -> None:
    world.define()
    first, second = world.wake_by_hand(), world.wake_by_hand()
    lost, runner = world.runner("rn-1"), world.runner("rn-2")
    conversation = lost.taken()
    world.hub.clock.advance(timedelta(seconds=100))
    assert lost.renew(conversation).status_code == 200
    lost.start(conversation)
    world.hub.clock.advance(timedelta(seconds=119))
    assert runner.reasons() == [("gardener", "held")]
    world.hub.clock.advance(timedelta(seconds=1))
    assert _problem(lost.renew(conversation)) == _LOST
    taken = runner.taken()
    assert (taken["wake"]["wake_id"], taken["lease"]["version"]) == (second, 2)
    assert _problem(lost.start(conversation)) == _LOST
    assert _problem(lost.close(conversation)) == _LOST
    assert _problem(lost.end(conversation, "runner-stopped")) == _LOST
    assert _problem(lost.on(conversation, "renewals", version=2)) == _LOST
    [closed] = [row for row in world.rows(schema.sentinel_wakes) if row["wake_id"] == first]
    assert closed["outcome"] == "runner-lost"


def test_a_wake_offered_and_never_started_comes_back_to_its_place(world: SentinelWorld) -> None:
    world.define()
    first = world.wake_by_hand()
    world.wake_by_hand()
    lost, runner = world.runner("rn-1"), world.runner("rn-2")
    assert lost.taken()["wake"]["wake_id"] == first
    world.hub.clock.advance(timedelta(seconds=120))
    again = runner.taken()["wake"]
    assert (again["wake_id"], again["queued_behind"]) == (first, 1)


def test_started_and_closed_sent_again_answer_the_same_and_change_nothing(world: SentinelWorld) -> None:
    world.define(event_time_limit="10m")
    world.wake_by_hand()
    second = world.wake_by_hand()
    runner = world.runner()
    conversation = runner.taken()
    started = runner.start(conversation).json()
    assert datetime.fromisoformat(started["limit_at"]) - world.hub.clock.now() == timedelta(minutes=10)
    world.hub.clock.advance(timedelta(seconds=5))
    assert runner.start(conversation).json() == started
    closed = runner.close(conversation).json()
    assert closed["next"]["wake_id"] == second
    before = world.rows(schema.sentinel_wakes)
    world.wake_by_hand()
    assert runner.close(conversation).json() == closed
    assert runner.start(conversation).json() == started
    assert world.rows(schema.sentinel_wakes)[:2] == before


def test_an_end_sent_again_changes_nothing_and_another_cause_is_refused(world: SentinelWorld) -> None:
    world.define()
    world.wake_by_hand()
    runner = world.runner()
    conversation = runner.taken()
    assert [runner.end(conversation, "rotated").status_code for _ in range(2)] == [204, 204]
    assert _problem(runner.end(conversation, "paused")) == _LOST
    assert runner.taken()["wake"]["wake_id"] == conversation["wake"]["wake_id"]


@pytest.mark.parametrize(
    ("cause", "outcome"),
    [("time-limit", "time-limit"), ("usage-limit", "usage-limit"), ("runner-stopped", "runner-lost")],
)
def test_a_started_wake_closes_by_why_its_conversation_ended(world: SentinelWorld, cause: str, outcome: str) -> None:
    world.define()
    world.wake_by_hand()
    runner = world.runner()
    conversation = runner.taken()
    runner.start(conversation)
    assert runner.end(conversation, cause).status_code == 204
    [wake] = world.rows(schema.sentinel_wakes)
    assert (wake["outcome"], wake["closed_at"] is not None) == (outcome, True)
    assert runner.take() == {"conversation": None, "waiting": []}


def test_only_the_runner_that_took_it_may_call_on_a_conversation_and_its_wake(world: SentinelWorld) -> None:
    world.define()
    world.wake_by_hand()
    other_wake = world.wake_by_hand()
    runner, other = world.runner("rn-1"), world.runner("rn-2")
    conversation = runner.taken()
    missing = (404, "conversation-not-found")
    calls = (other.renew, other.start, other.close, other.end)
    assert [_problem(call(conversation)) for call in calls] == [missing] * 4
    in_hand = (409, "wake-not-in-hand")
    assert _problem(runner.start(conversation, other_wake)) == in_hand
    assert _problem(runner.close(conversation)) == in_hand
    assert _problem(runner.renew({**conversation, "conversation_id": "snc_none"})) == missing


def test_removing_a_sentinel_ends_its_conversations_at_once_and_drops_its_queue(world: SentinelWorld) -> None:
    projects = [seed_project(world.hub.engine, slug) for slug in ("one", "two")]
    world.define("walker", lifetime_scope="project")
    for project in projects * 2:
        world.wake_by_hand("walker", project=project)
    runner = world.runner("rn-1", {"serves": "all-projects"})
    started, offered = runner.taken(), runner.taken()
    runner.start(started)
    assert world.delete("walker").status_code == 204
    assert [_problem(runner.renew(each)) for each in (started, offered)] == [_LOST] * 2
    assert _problem(runner.close(started)) == _LOST
    assert {row["end_cause"] for row in world.rows(schema.sentinel_conversations)} == {"removed"}
    [wake] = world.rows(schema.sentinel_wakes)
    assert (wake["wake_id"], wake["outcome"]) == (started["wake"]["wake_id"], "removed")


def test_a_conversation_keeps_its_definition_and_the_next_has_the_new_one(world: SentinelWorld) -> None:
    world.define(event_time_limit="10m")
    world.wake_by_hand()
    world.wake_by_hand()
    runner = world.runner()
    conversation = runner.taken()
    changed = world.put(definition(event_time_limit="20m", instructions="New."))
    assert changed.json()["outcome"] == "updated"
    limit = datetime.fromisoformat(runner.start(conversation).json()["limit_at"])
    assert limit - world.hub.clock.now() == timedelta(minutes=10)
    assert runner.end(conversation, "rotated").status_code == 204
    after = runner.taken()
    assert (after["instructions"], after["event_time_limit_seconds"]) == ("New.", 1200)


def test_an_idle_take_reads_as_much_however_many_sentinels_wait(world: SentinelWorld) -> None:
    runner = world.runner("rn-1", {"serves": "project", "project": default_project(world.hub.engine)})
    world.define("first")
    world.wake_by_hand("first")
    few = count_queries(world.hub.engine, runner.take)
    for index in range(12):
        world.define(f"more-{index}")
        world.wake_by_hand(f"more-{index}")
    assert len(runner.take()["waiting"]) == 13
    assert count_queries(world.hub.engine, runner.take) == few


def test_nothing_is_served_with_the_flag_off(tmp_path: Path) -> None:
    before = SentinelWorld(tmp_path)
    before.identity()
    before.define()
    before.wake_by_hand()
    conversation = before.runner().taken()
    before.hub.clock.advance(timedelta(hours=1))
    world = SentinelWorld(tmp_path, on=False, before=before)
    runner = SentinelRunner(world.hub, "rn-1")
    calls = [
        runner.renew(conversation),
        runner.start(conversation),
        runner.close(conversation),
        runner.end(conversation),
        runner.ship(conversation, 0, "hello"),
    ]
    assert [_problem(answer) for answer in calls] == [(404, "flag-off")] * 5
    world.sweep()
    [stored] = world.rows(schema.sentinel_conversations)
    assert stored["ended_at"] is None


def test_an_identity_of_one_project_bounds_the_conversations_area(world: SentinelWorld) -> None:
    home = default_project(world.hub.engine)
    world.identity("local", role_id=builtin_role(world.hub, Role.ADMIN), project=home)
    world.define(acts_as="local")
    world.wake_by_hand(project=home)
    world.runner().taken()
    [stored] = world.rows(schema.sentinel_conversations)
    assert (stored["area_project_id"], stored["project_id"]) == (home, None)
