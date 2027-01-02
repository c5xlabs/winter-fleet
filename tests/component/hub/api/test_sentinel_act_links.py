"""From what a sentinel did to the turn that did it, and back; and its acts in the events feed."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.support.reach_seeds import builtin_role, seed_member_with, seed_role
from tests.support.scaffolding import default_project, seed_project
from tests.support.sentinel_world import SentinelRunner, SentinelWorld, bearer, turn
from winter_fleet.auth_core import Permission, Role
from winter_fleet.hub.store import schema

_CALL = "call_01ABC"


@pytest.fixture
def world(tmp_path: Path) -> SentinelWorld:
    world = SentinelWorld(tmp_path, keys=True)
    world.identity()
    world.define()
    return world


def _open(world: SentinelWorld, sentinel: str = "gardener") -> tuple[SentinelRunner, dict[str, Any]]:
    runner = world.runner("rn-1", {"serves": "tenant"}, {"serves": "all-projects"})
    world.wake_by_hand(sentinel)
    conversation = runner.taken()
    assert runner.start(conversation).status_code == 200
    return runner, conversation


def _raise(world: SentinelWorld, headers: dict[str, str]) -> str:
    """Raise a proposal as whoever ``headers`` are; the act it records."""
    before = {row["act_id"] for row in world.rows(schema.acts)}
    raised = world.hub.client.post(
        f"/api/projects/{default_project(world.hub.engine)}/garden-proposals",
        headers=headers,
        json={"title": "t", "class": "c", "body": "b", "findings": []},
    )
    assert raised.status_code == 201, raised.text
    [act] = [row["act_id"] for row in world.rows(schema.acts) if row["act_id"] not in before]
    return act


def _stored_call(world: SentinelWorld, act_id: str) -> str | None:
    [row] = [row for row in world.rows(schema.acts) if row["act_id"] == act_id]
    return row["call_id"]


def _conversation(world: SentinelWorld, conversation: dict[str, Any], as_: dict[str, str] | None = None) -> Any:
    answer = world.get(f"/conversations/{conversation['conversation_id']}", as_=as_)
    assert answer.status_code == 200, answer.text
    return answer.json()


def _acts(world: SentinelWorld, conversation: dict[str, Any]) -> dict[str, dict[str, Any]]:
    wakes = _conversation(world, conversation)["conversation"]["wakes"]
    return {act["act_id"]: act for wake in wakes for act in wake["acts"]}


def _listed(world: SentinelWorld, actor: str, as_: dict[str, str] | None = None) -> list[str]:
    answer = world.hub.client.get("/api/events", headers=as_ or world.admin, params={"actor": actor})
    assert answer.status_code == 200, answer.text
    return [event["act"]["act_id"] for event in answer.json()["events"]]


def test_an_act_is_found_from_its_turn_and_the_turn_from_the_act(world: SentinelWorld) -> None:
    runner, conversation = _open(world)
    act_id = _raise(world, bearer(conversation, _CALL))
    wake_id = conversation["wake"]["wake_id"]
    turns = [turn("thinking", wake_id), turn("doing", wake_id, call_ids=["call_other", _CALL])]
    assert runner.on(conversation, "turns", from_seq=0, turns=turns).status_code == 200

    act = _acts(world, conversation)[act_id]
    assert (act["conversation_id"], act["call_id"], act["turn_seq"]) == (conversation["conversation_id"], _CALL, 1)
    [of_turn] = [each for each in _conversation(world, conversation)["turns"] if act["call_id"] in each["call_ids"]]
    assert of_turn["seq"] == act["turn_seq"]


def test_an_act_whose_turn_never_arrived_names_its_conversation(world: SentinelWorld) -> None:
    _, conversation = _open(world)
    in_a_call, in_none = _raise(world, bearer(conversation, _CALL)), _raise(world, bearer(conversation))
    acts = _acts(world, conversation)
    for act_id, call in ((in_a_call, _CALL), (in_none, None)):
        act = acts[act_id]
        named = (act["conversation_id"], act["call_id"], act["turn_seq"])
        assert named == (conversation["conversation_id"], call, None)


def test_the_call_of_another_conversations_turn_is_not_taken_for_the_acts(world: SentinelWorld) -> None:
    runner, first = _open(world)
    assert runner.ship(first, 0, "elsewhere", calls=(_CALL,)).status_code == 200
    world.define("other")
    _, second = _open(world, "other")
    act_id = _raise(world, bearer(second, _CALL))
    assert _acts(world, second)[act_id]["turn_seq"] is None


def test_a_call_named_by_a_person_or_a_key_is_not_stored(world: SentinelWorld) -> None:
    person = _raise(world, {**world.admin, "X-Winter-Call": _CALL})
    assert _stored_call(world, person) is None
    grant = {"kind": "person", "role_id": builtin_role(world.hub, Role.ADMIN), "area": {"kind": "tenant"}}
    key = world.hub.client.post("/api/keys", headers=world.admin, json={"name": "build", "acts_as": grant})
    assert key.status_code == 201, key.text
    with_key = _raise(world, {"Authorization": f"Bearer {key.json()['value']}", "X-Winter-Call": _CALL})
    [stored] = [row for row in world.rows(schema.acts) if row["act_id"] == with_key]
    assert (stored["via"], stored["call_id"]) == ("key", None)


@pytest.mark.parametrize("named", ["", "call_", "call_a b", "toolu_01", "call_" + "a" * 65])
def test_a_header_that_is_no_calls_id_is_not_stored(world: SentinelWorld, named: str) -> None:
    _, conversation = _open(world)
    act_id = _raise(world, bearer(conversation, named))
    assert _stored_call(world, act_id) is None


def test_the_events_filter_lists_one_sentinels_acts_and_agents_includes_them(world: SentinelWorld) -> None:
    world.define("other")
    _, conversation = _open(world)
    _, others = _open(world, "other")
    mine, theirs, person = (_raise(world, each) for each in (bearer(conversation), bearer(others), world.admin))

    assert _listed(world, f"sentinel:{conversation['sentinel']['id']}") == [mine]
    assert _listed(world, f"sentinel:{others['sentinel']['id']}") == [theirs]
    assert _listed(world, "sentinel:sen_nobody") == []
    agents = _listed(world, "agents")
    assert {mine, theirs} <= set(agents) and person not in agents


def test_the_actors_offered_name_the_sentinels_that_acted(world: SentinelWorld) -> None:
    def offered() -> list[tuple[str, str]]:
        answer = world.hub.client.get("/api/events/actors", headers=world.admin)
        return [(each["actor"], each["name"]) for each in answer.json() if each["kind"] == "sentinel"]

    _, conversation = _open(world)
    _raise(world, bearer(conversation))
    assert offered() == [(f"sentinel:{conversation['sentinel']['id']}", "gardener")]


def test_a_member_of_another_project_sees_none_of_its_acts(world: SentinelWorld) -> None:
    _, conversation = _open(world)
    _raise(world, bearer(conversation, _CALL))
    winter = seed_project(world.hub.engine, "winter")
    viewer = seed_member_with(world.hub, "viewer", {winter: seed_role(world.hub, (Permission.FLEET_VIEW,))})
    assert _listed(world, f"sentinel:{conversation['sentinel']['id']}", viewer) == []
