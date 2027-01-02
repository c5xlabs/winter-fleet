"""The turns a runner ships of a sentinel's conversation, and who reads them back."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa

from tests.support.reach_seeds import builtin_role, seed_member_with, seed_role
from tests.support.scaffolding import count_queries, default_project, hub_scoped, seed_project
from tests.support.sentinel_world import SentinelRunner, SentinelWorld, bearer, definition, turn
from winter_fleet.auth_core import Permission, Role
from winter_fleet.hub.domain.sentinels.turns import SentinelTurns, Turn, TurnCaps
from winter_fleet.hub.store import schema


@pytest.fixture
def world(tmp_path: Path) -> SentinelWorld:
    return SentinelWorld(tmp_path)


def _problem(answer: Any) -> tuple[int, str]:
    return answer.status_code, answer.json()["type"].rsplit(":", 1)[-1]


def _open(
    world: SentinelWorld, runner: SentinelRunner, *, project: str | None = None, sentinel: str = "gardener"
) -> dict[str, Any]:
    """A conversation at the sentinel's seat, its first wake started."""
    world.wake_by_hand(sentinel, **({} if project is None else {"project": project}))
    conversation = runner.taken()
    assert runner.start(conversation).status_code == 200
    return conversation


def _over(runner: SentinelRunner, conversation: dict[str, Any], *said: str) -> str:
    """Ship ``said`` and end the conversation; its id."""
    assert runner.ship(conversation, 0, *said).status_code == 200
    assert runner.end(conversation, "runner-stopped").status_code == 204
    return conversation["conversation_id"]


def _said(answer: Any) -> list[tuple[int, str]]:
    assert answer.status_code == 200, answer.text
    return [(each["seq"], each["turn"]["text"]) for each in answer.json()["turns"]]


def _runner(world: SentinelWorld) -> SentinelRunner:
    return world.runner("rn-1", {"serves": "tenant"}, {"serves": "all-projects"})


def test_turns_sent_twice_or_out_of_order_are_kept_once_and_read_in_order(world: SentinelWorld) -> None:
    world.identity()
    world.define()
    runner = _runner(world)
    conversation = _open(world, runner)
    path = f"/conversations/{conversation['conversation_id']}"

    assert runner.ship(conversation, 2, "three", "four", context_tokens=900).json() == {"next_seq": 0}
    assert runner.ship(conversation, 0, "one", calls=("call_1",), context_tokens=100).json() == {"next_seq": 1}
    assert runner.ship(conversation, 0, "changed", "two").json() == {"next_seq": 4}
    assert runner.ship(conversation, 0, "one", "two", "three", "four").json() == {"next_seq": 4}

    assert _said(world.get(path)) == [(0, "one"), (1, "two"), (2, "three"), (3, "four")]
    assert _said(world.get(f"{path}?from_seq=2")) == [(2, "three"), (3, "four")]
    read = world.get(path).json()
    assert read["next_seq"] is None
    assert read["turns"][0]["call_ids"] == ["call_1"]
    shown = read["conversation"]
    assert (shown["turns"], shown["context_tokens"]) == (4, 900)
    assert (shown["ended_at"], shown["maybe_incomplete"]) == (None, False)


def test_turns_are_taken_for_a_day_after_the_end_then_refused(world: SentinelWorld) -> None:
    world.identity()
    world.define()
    runner = _runner(world)
    conversation = _open(world, runner)
    world.hub.clock.advance(timedelta(seconds=121))
    world.sweep()
    assert _problem(runner.renew(conversation)) == (409, "lease-lost")

    world.hub.clock.advance(timedelta(hours=23, minutes=59))
    assert runner.ship(conversation, 0, "late").json() == {"next_seq": 1}
    world.hub.clock.advance(timedelta(minutes=1))
    assert _problem(runner.ship(conversation, 1, "later")) == (409, "turns-too-late")

    again = world.signed_in(world.ada)
    shown = world.get(f"/conversations/{conversation['conversation_id']}", as_=again).json()
    assert [each["turn"]["text"] for each in shown["turns"]] == ["late"]
    assert (shown["conversation"]["end_cause"], shown["conversation"]["maybe_incomplete"]) == ("runner-lost", True)


def test_half_a_surrogate_pair_is_replaced_and_the_turns_are_kept(world: SentinelWorld) -> None:
    world.identity()
    world.define()
    runner = _runner(world)
    conversation = _open(world, runner)
    wake_id = conversation["wake"]["wake_id"]
    tool = {
        "name": "Bash",
        "input": {"cut \ud83d": ["half \udc00"]},
        "input_unparsed": None,
        "input_shape": "object",
        "tool_use_id": "t1",
        "output": "whole \U0001f600",
        "output_truncated": False,
    }
    shipped = turn("bad \ud800", wake_id, call_ids=["call_\udfff"], tool=tool)
    assert runner.on(conversation, "turns", from_seq=0, turns=[shipped, turn("next", wake_id)]).json() == {
        "next_seq": 2
    }
    [kept, after] = world.get(f"/conversations/{conversation['conversation_id']}").json()["turns"]
    assert (kept["turn"]["text"], kept["call_ids"]) == ("bad \ufffd", ["call_\ufffd"])
    assert kept["turn"]["tool"]["input"] == {"cut \ufffd": ["half \ufffd"]}
    assert kept["turn"]["tool"]["output"] == "whole \U0001f600"
    assert after["turn"]["text"] == "next"


def test_search_finds_what_a_subagent_said(world: SentinelWorld) -> None:
    world.identity()
    world.define()
    runner = _runner(world)
    conversation = _open(world, runner)
    wake_id = conversation["wake"]["wake_id"]

    def under(text: str, *inner: dict[str, Any]) -> dict[str, Any]:
        sidechain = {"agent_id": None, "agent_type": None, "link": "resolved", "turns": list(inner)}
        return turn(text, wake_id, sidechain=sidechain if inner else None)

    nested = under("top", under("a Pelican", under("an Otter")))
    assert runner.on(conversation, "turns", from_seq=0, turns=[nested]).status_code == 200
    for word, found in {"pelican": 1, "otter": 1, "top": 1, "walrus": 0}.items():
        assert len(world.get(f"/gardener/conversations?q={word}").json()) == found, word


def test_turns_of_a_wake_the_conversation_does_not_have_are_refused_together(world: SentinelWorld) -> None:
    world.identity()
    world.define()
    runner = _runner(world)
    earlier = _open(world, runner)
    _over(runner, earlier, "done")
    conversation = _open(world, runner)
    mine, other = conversation["wake"]["wake_id"], earlier["wake"]["wake_id"]
    for wrong in (other, "wk_none"):
        both = [turn("mine", mine), turn("not mine", wrong)]
        assert _problem(runner.on(conversation, "turns", from_seq=0, turns=both)) == (409, "wake-not-in-hand")
    path = f"/conversations/{conversation['conversation_id']}"
    assert world.get(path).json()["turns"] == []
    assert runner.ship(conversation, 0, "mine").json() == {"next_seq": 1}
    assert runner.on(conversation, "turns", from_seq=0, turns=[turn("again", other)]).json() == {"next_seq": 1}


def test_a_sentinel_names_itself_and_learns_of_no_hidden_project(world: SentinelWorld) -> None:
    home = default_project(world.hub.engine)
    seed_project(world.hub.engine, "elsewhere")
    world.identity(role_id=seed_role(world.hub, [Permission.FLEET_VIEW]), project=home)
    world.define()
    conversation = _open(world, _runner(world), project=home)
    as_it = bearer(conversation)
    own = world.get("/~/conversations", as_=as_it).json()
    assert [each["conversation_id"] for each in own] == [conversation["conversation_id"]]
    assert len(world.get(f"/~/conversations?project={home}", as_=as_it).json()) == 1
    hidden, unknown = (world.get(f"/~/conversations?project={name}", as_=as_it) for name in ("elsewhere", "nowhere"))
    assert (hidden.status_code, unknown.status_code) == (422, 422)
    assert hidden.text.replace("elsewhere", "nowhere") == unknown.text
    assert _problem(world.get("/~/conversations")) == (404, "sentinel-not-found")


def test_only_the_runner_that_held_it_ships_its_turns(world: SentinelWorld) -> None:
    world.identity()
    world.define()
    conversation = _open(world, _runner(world))
    other = world.runner("rn-2")
    assert _problem(other.ship(conversation, 0, "hello")) == (404, "conversation-not-found")


def test_a_turn_over_a_cap_keeps_its_place_without_its_content(world: SentinelWorld) -> None:
    world.identity()
    world.define()
    runner = _runner(world)
    conversation = _open(world, runner)
    service = world.hub.default_adapter(SentinelTurns)
    wake_id, conversation_id = conversation["wake"]["wake_id"], conversation["conversation_id"]
    stored = {key: value for key, value in turn("x" * 50, wake_id).items() if key != "wake_id"}

    def ship(seq: int, size: int, caps: TurnCaps) -> int:
        content = json.dumps({**stored, "text": "x" * size})
        return service.ship(
            conversation_id,
            seq,
            [Turn(wake_id, content, "x" * size, ())],
            context_tokens=None,
            runner_id="rn-1",
            caps=caps,
        )

    assert ship(0, 10, TurnCaps(1000, 1500)) == 1
    assert ship(1, 2000, TurnCaps(1000, 100_000)) == 2
    assert ship(2, 10, TurnCaps(1000, 1500)) == 3
    world.hub.clock.advance(timedelta(hours=24, seconds=1))
    assert ship(3, 10, TurnCaps(1000, 1500)) == 4

    turns = world.get(f"/conversations/{conversation_id}", as_=world.signed_in(world.ada)).json()["turns"]
    assert [each["turn"] is None for each in turns] == [False, True, True, False]


def test_a_conversation_is_read_by_the_area_it_had(world: SentinelWorld) -> None:
    home, other = default_project(world.hub.engine), seed_project(world.hub.engine, "blizzard")
    contributor = builtin_role(world.hub, Role.CONTRIBUTOR)
    everyone = seed_member_with(world.hub, "cleo", {None: contributor})
    at_home = seed_member_with(world.hub, "hana", {home: contributor})
    elsewhere = seed_member_with(world.hub, "emil", {other: contributor})
    viewer = seed_member_with(world.hub, "vera", {None: seed_role(world.hub, [Permission.FLEET_VIEW])})
    world.identity("local", project=home)
    world.identity("wide")
    runner = _runner(world)
    world.define(acts_as="local")
    narrow = _over(runner, _open(world, runner, project=home), "here")
    stored = world.get("/gardener/definition").headers["ETag"]
    assert world.save("gardener", definition(acts_as="wide"), stored).status_code == 200
    wide = _over(runner, _open(world, runner), "everywhere")
    stored = world.get("/gardener/definition").headers["ETag"]
    assert world.save("gardener", definition(acts_as="local"), stored).status_code == 200

    def reads(who: dict[str, str]) -> list[int]:
        return [world.get(f"/conversations/{each}", as_=who).status_code for each in (narrow, wide)]

    def lists(who: dict[str, str]) -> list[str]:
        return [each["conversation_id"] for each in world.get("/gardener/conversations", as_=who).json()]

    assert (reads(everyone), lists(everyone)) == ([200, 200], [wide, narrow])
    assert (reads(at_home), lists(at_home)) == ([200, 404], [narrow])
    assert reads(elsewhere) == [404, 404]
    assert _problem(world.get("/gardener/conversations", as_=elsewhere)) == (404, "sentinel-not-found")
    assert reads(viewer) == [403, 403]
    hidden = world.get(f"/conversations/{wide}", as_=at_home)
    assert _problem(hidden) == _problem(world.get("/conversations/snc_none", as_=at_home))


def test_a_runner_is_named_to_whoever_views_the_tenant_though_they_read_conversations_in_one_project(
    world: SentinelWorld,
) -> None:
    other = seed_project(world.hub.engine, "blizzard")
    guest, contributor = (builtin_role(world.hub, role) for role in (Role.GUEST, Role.CONTRIBUTOR))
    viewer = seed_member_with(world.hub, "vera", {None: guest, other: contributor})
    local = seed_member_with(world.hub, "emil", {other: contributor})
    world.identity("local", project=other)
    world.define(acts_as="local")
    runner = _runner(world)
    path = f"/conversations/{_over(runner, _open(world, runner, project=other), 'here')}"

    def told(who: dict[str, str]) -> list[Any]:
        listed = world.get("/gardener/conversations", as_=who).json()
        return [world.get(path, as_=who).json()["conversation"]["runner"], *(each["runner"] for each in listed)]

    assert told(viewer) == [{"runner_id": "rn-1", "name": "rn-1"}] * 2
    assert told(local) == [None, None]


def test_a_past_conversation_is_listed_though_its_sentinel_now_reaches_further(world: SentinelWorld) -> None:
    home = default_project(world.hub.engine)
    at_home = seed_member_with(world.hub, "hana", {home: builtin_role(world.hub, Role.CONTRIBUTOR)})
    world.identity("local", project=home)
    world.identity("wide")
    runner = _runner(world)
    world.define(acts_as="local")
    narrow = _over(runner, _open(world, runner, project=home), "here")
    world.save("gardener", definition(acts_as="wide"), world.get("/gardener/definition").headers["ETag"])
    assert world.get("/gardener", as_=at_home).status_code == 404
    shown = world.get("/gardener/conversations", as_=at_home)
    assert [each["conversation_id"] for each in shown.json()] == [narrow]


def test_an_area_changed_under_a_running_conversation_closes_it_to_the_first(world: SentinelWorld) -> None:
    home = default_project(world.hub.engine)
    at_home = seed_member_with(world.hub, "hana", {home: builtin_role(world.hub, Role.CONTRIBUTOR)})
    world.identity("local", project=home)
    world.identity("wide")
    world.define(acts_as="local")
    runner = _runner(world)
    conversation = _open(world, runner, project=home)
    path = f"/conversations/{conversation['conversation_id']}"
    world.wake_by_hand()
    world.save("gardener", definition(acts_as="wide"), world.get("/gardener/definition").headers["ETag"])
    assert world.get(path, as_=at_home).status_code == 200
    assert runner.close(conversation).json()["next"] is not None
    assert world.get(path, as_=at_home).status_code == 404


def test_a_sentinel_finds_its_own_by_a_word_said_and_none_outside_its_present_area(world: SentinelWorld) -> None:
    """Its role holds no ``transcript:read``, so only being the sentinel opens them."""
    home = default_project(world.hub.engine)
    role = seed_role(world.hub, [Permission.FLEET_VIEW])
    world.identity("local", role_id=role, project=home)
    world.identity("wide", role_id=role)
    world.identity("keeper")
    world.define(acts_as="wide")
    world.define("other")
    runner = _runner(world)
    tenant_wide = _over(runner, _open(world, runner), "The Pelican landed")
    others = _over(runner, _open(world, runner, sentinel="other"), "a pelican too")
    world.save("gardener", definition(acts_as="local"), world.get("/gardener/definition").headers["ETag"])
    earlier = _over(runner, _open(world, runner, project=home), "one PELICAN, 100% sure", "ok")
    plain = _over(runner, _open(world, runner, project=home), "nothing much")
    now = _open(world, runner, project=home)
    as_it = bearer(now)

    def found(words: str | None = None) -> list[str]:
        query = "" if words is None else f"?q={words}"
        answer = world.get(f"/gardener/conversations{query}", as_=as_it)
        assert answer.status_code == 200, answer.text
        return [each["conversation_id"] for each in answer.json()]

    assert found("pelican") == [earlier]
    assert found("100%25") == [earlier]
    assert found("1__%25") == []
    assert found() == [now["conversation_id"], plain, earlier]
    assert _said(world.get(f"/conversations/{earlier}", as_=as_it))[0] == (0, "one PELICAN, 100% sure")
    for hidden in (tenant_wide, others):
        assert _problem(world.get(f"/conversations/{hidden}", as_=as_it)) == (404, "sentinel-conversation-not-found")
    assert _problem(world.get("/other/conversations", as_=as_it)) == (404, "sentinel-not-found")


def test_a_project_sentinel_reads_its_own_seats_alone(world: SentinelWorld) -> None:
    home, other = default_project(world.hub.engine), seed_project(world.hub.engine, "blizzard")
    world.identity(role_id=seed_role(world.hub, [Permission.FLEET_VIEW]))
    world.define(lifetime_scope="project")
    runner = _runner(world)
    elsewhere = _over(runner, _open(world, runner, project=other), "there")
    now = _open(world, runner, project=home)
    listed = world.get("/gardener/conversations", as_=bearer(now)).json()
    assert [each["conversation_id"] for each in listed] == [now["conversation_id"]]
    assert world.get(f"/conversations/{elsewhere}", as_=bearer(now)).status_code == 404


def test_the_list_pages_narrows_by_project_and_reads_as_much_however_long(
    world: SentinelWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    home, other = default_project(world.hub.engine), seed_project(world.hub.engine, "blizzard")
    world.identity()
    world.define()
    runner = _runner(world)
    ids = [_over(runner, _open(world, runner, project=each), "hi") for each in (home, other, home)]
    few = count_queries(world.hub.engine, lambda: world.get("/gardener/conversations"))
    ids.append(_over(runner, _open(world, runner, project=home), "hi"))
    assert count_queries(world.hub.engine, lambda: world.get("/gardener/conversations")) == few
    monkeypatch.setattr("winter_fleet.hub.domain.sentinels.record.CONVERSATIONS_SHOWN", 3)

    def page(query: str) -> list[str]:
        return [each["conversation_id"] for each in world.get(f"/gardener/conversations?{query}").json()]

    assert page("") == ids[:0:-1]
    assert page(f"cursor={ids[1]}") == [ids[0]]
    assert page("project=blizzard") == [ids[1]]
    assert _problem(world.get("/gardener/conversations?cursor=snc_none")) == (422, "malformed-cursor")
    assert world.get("/gardener/conversations?project=nope").status_code == 422


def test_a_long_conversation_is_read_a_part_at_a_time(world: SentinelWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    world.identity()
    world.define()
    runner = _runner(world)
    conversation = _open(world, runner)
    runner.ship(conversation, 0, *(str(index) for index in range(5)))
    path = f"/conversations/{conversation['conversation_id']}"
    monkeypatch.setattr("winter_fleet.hub.domain.sentinels.record.TURNS_SHOWN", 2)
    seen: list[str] = []
    from_seq: int | None = 0
    while from_seq is not None:
        answer = world.get(f"{path}?from_seq={from_seq}").json()
        seen += [each["turn"]["text"] for each in answer["turns"]]
        from_seq = answer["next_seq"]
    assert seen == ["0", "1", "2", "3", "4"]
    monkeypatch.setattr("winter_fleet.hub.domain.sentinels.record.TURN_BYTES_SHOWN", 1)
    answer = world.get(path).json()
    assert (len(answer["turns"]), answer["next_seq"]) == (1, 1)


def test_a_requeued_wake_loses_its_grant(world: SentinelWorld) -> None:
    world.identity()
    world.define()
    world.wake_by_hand()
    runner = _runner(world)
    conversation = runner.taken()
    assert runner.end(conversation, "start-failed").status_code == 204
    with world.hub.engine.connect() as conn:
        row = conn.execute(hub_scoped(sa.select(schema.sentinel_wakes))).one()
    assert (row.conversation_id, row.reach, row.grant_user_id, row.grant_identity_id) == (None, None, None, None)


def test_a_turn_holding_a_compactions_summary_dates_it(world: SentinelWorld) -> None:
    world.identity()
    world.define()
    runner = _runner(world)
    conversation = _open(world, runner)
    wake_id, path = conversation["wake"]["wake_id"], f"/conversations/{conversation['conversation_id']}"
    said_at = "2027-01-01T10:00:00+00:00"
    turns = [
        turn("one", wake_id),
        turn("The story so far.", wake_id, kind="env", compaction=True, timestamp=said_at),
        turn("Again.", wake_id, kind="env", compaction=True),
    ]
    assert runner.on(conversation, "turns", from_seq=0, turns=turns).json() == {"next_seq": 3}
    read = world.get(path).json()
    assert read["conversation"]["compacted_at"] == [said_at, world.hub.clock.now().isoformat()]
    assert [each["compaction"] for each in read["turns"]] == [False, True, True]
    assert all("compaction" not in each["turn"] for each in read["turns"]), "a chunk's transcript has no such field"
    assert world.get("/gardener/conversations").json()[0]["compacted_at"] == read["conversation"]["compacted_at"]
