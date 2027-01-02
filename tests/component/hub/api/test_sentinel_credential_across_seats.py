"""A conversation's token, area and record when an interval woke it, and when its sentinel's lifetime scope changes
while it runs."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from tests.support.reach_seeds import builtin_role, seed_member_with, seed_role
from tests.support.scaffolding import default_project, seed_project
from tests.support.sentinel_world import WAKES_ON_PROPOSAL, SentinelRunner, SentinelWorld, bearer, definition
from winter_fleet.auth_core import Permission, Role
from winter_fleet.hub.store import schema

WAKE = [WAKES_ON_PROPOSAL, {"every": "1h"}]


@pytest.fixture
def world(tmp_path: Path) -> SentinelWorld:
    return SentinelWorld(tmp_path)


@pytest.fixture
def home(world: SentinelWorld) -> str:
    return default_project(world.hub.engine)


@pytest.fixture
def winter(world: SentinelWorld) -> str:
    return seed_project(world.hub.engine, "winter")


def _runner(world: SentinelWorld) -> SentinelRunner:
    return world.runner("rn-1", {"serves": "tenant"}, {"serves": "all-projects"})


def _started(runner: SentinelRunner) -> dict[str, Any]:
    conversation = runner.taken()
    assert runner.start(conversation).status_code == 200
    return conversation


def _rescope(world: SentinelWorld, scope: str, **changes: Any) -> None:
    changed = world.put(definition(lifetime_scope=scope, wake=WAKE, **changes))
    assert (changed.status_code, changed.json()["outcome"]) == (200, "updated"), changed.text


def _interval_falls_due(world: SentinelWorld) -> None:
    world.hub.clock.advance(timedelta(hours=1))
    world.sweep()


def _status(world: SentinelWorld, conversation: dict[str, Any]) -> int:
    return world.hub.client.get("/api/projects", headers=bearer(conversation)).status_code


def _add_scope(world: SentinelWorld, conversation: dict[str, Any], project: str, slug: str) -> int:
    path = f"/api/projects/{project}/scopes"
    return world.hub.client.post(path, headers=bearer(conversation), json={"slug": slug}).status_code


def _finish(runner: SentinelRunner, conversation: dict[str, Any], *said: str) -> str:
    """Ship ``said``, close the wake in hand and end the conversation; its id."""
    assert runner.ship(conversation, 0, *said).status_code == 200
    stop = runner.close(conversation).json()["stop"]
    assert runner.end(conversation, stop).status_code == 204
    return conversation["conversation_id"]


def _listed(world: SentinelWorld, as_: dict[str, str] | None = None, query: str = "") -> set[str]:
    answer = world.get(f"/gardener/conversations{query}", as_=as_)
    assert answer.status_code == 200, answer.text
    return {each["conversation_id"] for each in answer.json()}


def test_an_interval_wake_opens_the_token_and_its_act_names_it(world: SentinelWorld, home: str) -> None:
    world.identity()
    world.define(wake=WAKE)
    _interval_falls_due(world)
    runner = _runner(world)
    conversation = runner.taken()
    assert conversation["wake"]["kind"] == "interval"
    assert _status(world, conversation) == 401
    assert runner.start(conversation).status_code == 200
    assert _add_scope(world, conversation, home, "docs") == 201
    path = f"/conversations/{_finish(runner, conversation, 'nothing to do')}"
    assert _status(world, conversation) == 401

    [wake] = world.get(path).json()["conversation"]["wakes"]
    assert (wake["kind"], wake["subject"], wake["outcome"]) == ("interval", None, "finished")
    assert [(act["via"], act["wake_id"]) for act in wake["acts"]] == [("sentinel", wake["wake_id"])]


def test_an_interval_wake_holds_what_its_identity_did_when_it_was_offered(world: SentinelWorld, home: str) -> None:
    identity = world.identity(role_id=seed_role(world.hub, [Permission.FLEET_VIEW]))
    world.define(wake=WAKE)
    _interval_falls_due(world)
    runner = _runner(world)
    author = seed_role(world.hub, [Permission.FLEET_VIEW, Permission.ROUTINE_EDIT])

    def regrant(role_id: str) -> None:
        path = f"/api/identities/{identity}"
        changed = world.hub.client.patch(path, headers=world.admin, json={"role_id": role_id})
        assert changed.status_code == 200, changed.text

    regrant(author)
    conversation = runner.taken()
    regrant(seed_role(world.hub, [Permission.FLEET_VIEW]))
    assert runner.start(conversation).status_code == 200
    assert _add_scope(world, conversation, home, "docs") == 201


@pytest.mark.parametrize("to", ["project", "tenant"])
def test_a_token_outlives_a_change_of_scope_until_its_event_closes(
    world: SentinelWorld, home: str, winter: str, to: str
) -> None:
    world.identity()
    world.define(wake=WAKE, lifetime_scope="tenant" if to == "project" else "project")
    for _ in range(2):
        world.wake_by_hand(project=home)
    runner = _runner(world)
    conversation = _started(runner)
    _rescope(world, to)
    assert _add_scope(world, conversation, home, "docs") == 201
    assert runner.close(conversation).json() == {"next": None, "notes_conflict": None, "stop": "scope-changed"}
    assert _status(world, conversation) == 401
    assert runner.end(conversation, "scope-changed").status_code == 204

    after = _started(runner)
    place = after["sentinel"]["project"]
    assert (place and place["project_id"]) == (home if to == "project" else None)
    assert (_status(world, after), _status(world, conversation)) == (200, 401)
    assert runner.ship(conversation, 0, "a last word").json() == {"next_seq": 1}


def test_a_wake_that_moves_back_keeps_no_grant_and_the_token_it_was_offered_with_stays_shut(
    world: SentinelWorld, home: str, winter: str
) -> None:
    world.identity()
    world.define(wake=WAKE)
    world.wake_by_hand()
    runner = _runner(world)
    offered = runner.taken()
    _rescope(world, "project")
    assert runner.end(offered, "runner-stopped").status_code == 204

    waiting = world.rows(schema.sentinel_wakes)
    assert {row["project_id"] for row in waiting} == {home, winter}
    kept = ("conversation_id", "reach", "grant_user_id", "grant_identity_id")
    assert all(row[name] is None for row in waiting for name in kept)
    first, second = _started(runner), _started(runner)
    assert [_status(world, each) for each in (offered, first, second)] == [401, 200, 200]


def test_every_seats_conversations_stay_listed_and_a_sentinel_reads_its_present_seats_alone(
    world: SentinelWorld, home: str, winter: str
) -> None:
    # Its role holds no ``transcript:read``, so only being the sentinel opens any.
    world.identity(role_id=seed_role(world.hub, [Permission.FLEET_VIEW]))
    world.define(wake=WAKE)
    runner = _runner(world)
    _interval_falls_due(world)
    at_tenant = _finish(runner, _started(runner), "walrus at the tenant")
    _rescope(world, "project")
    world.wake_by_hand(project=home)
    at_home = _finish(runner, _started(runner), "walrus at home")
    world.wake_by_hand(project=winter)
    running = _started(runner)
    now = running["conversation_id"]

    assert _listed(world) == {at_tenant, at_home, now}
    assert _listed(world, query="?q=walrus") == {at_tenant, at_home}
    assert _listed(world, query=f"?project={home}") == {at_home}
    assert _listed(world, bearer(running)) == {now}
    for other in (at_tenant, at_home):
        assert world.get(f"/conversations/{other}", as_=bearer(running)).status_code == 404


def test_a_scope_and_identity_changed_together_open_no_wider_past(world: SentinelWorld, home: str, winter: str) -> None:
    local = seed_member_with(world.hub, "hana", {winter: builtin_role(world.hub, Role.CONTRIBUTOR)})
    world.identity()
    world.identity("winter-keeper", project=winter)
    world.define(wake=WAKE)
    world.wake_by_hand(project=winter)
    runner = _runner(world)
    running = _started(runner)
    _rescope(world, "project", acts_as="winter-keeper")
    assert _add_scope(world, running, home, "docs") == 201
    wide = _finish(runner, running, "from everywhere")
    world.sweep()
    _interval_falls_due(world)
    conversation = _started(runner)
    assert conversation["sentinel"]["project"]["project_id"] == winter
    assert _add_scope(world, conversation, home, "more") == 404
    narrow = _finish(runner, conversation, "from winter")

    assert _listed(world, local) == {narrow}
    assert world.get(f"/conversations/{wide}", as_=local).status_code == 404
    assert _listed(world) == {wide, narrow}


def test_a_scope_changed_back_under_a_conversation_widens_its_area_with_its_next_event(
    world: SentinelWorld, home: str, winter: str
) -> None:
    local = seed_member_with(world.hub, "hana", {winter: builtin_role(world.hub, Role.CONTRIBUTOR)})
    world.identity()
    world.identity("winter-keeper", project=winter)
    world.define(wake=WAKE, acts_as="winter-keeper")
    for _ in range(2):
        world.wake_by_hand(project=winter)
    runner = _runner(world)
    conversation = _started(runner)
    path = f"/conversations/{conversation['conversation_id']}"
    _rescope(world, "project", acts_as="winter-keeper")
    _rescope(world, "tenant")
    assert world.get(path, as_=local).status_code == 200
    following = runner.close(conversation).json()["next"]
    assert runner.start(conversation, following["wake_id"]).status_code == 200
    assert world.get(path, as_=local).status_code == 404
    assert _add_scope(world, conversation, home, "docs") == 201
