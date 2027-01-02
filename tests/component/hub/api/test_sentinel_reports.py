"""What sentinels tell their operators: sent by a conversation alone, and read in the feed and on what it is about."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from tests.support.reach_seeds import seed_member_with, seed_role
from tests.support.scaffolding import default_project, seed_project
from tests.support.sentinel_world import SentinelRunner, SentinelWorld, bearer
from winter_fleet.auth_core import Permission
from winter_fleet.hub.store import schema

_LIMIT = 8 * 1024
#: No proposal wakes these sentinels, so a test raises one without queuing another event.
_HOURLY = [{"every": "1h"}]


@pytest.fixture
def world(tmp_path: Path) -> SentinelWorld:
    world = SentinelWorld(tmp_path)
    world.identity()
    world.define(wake=_HOURLY)
    return world


def _problem(answer: Any) -> tuple[int, str]:
    return answer.status_code, answer.json()["type"].rsplit(":", 1)[-1]


def _runner(world: SentinelWorld) -> SentinelRunner:
    return world.runner("rn-1", {"serves": "tenant"}, {"serves": "all-projects"})


def _open(world: SentinelWorld, sentinel: str = "gardener", **wake: Any) -> tuple[SentinelRunner, dict[str, Any]]:
    """A conversation of ``sentinel`` with its first wake started."""
    runner = _runner(world)
    world.wake_by_hand(sentinel, **wake)
    conversation = runner.taken()
    assert runner.start(conversation).status_code == 200
    return runner, conversation


def _send(world: SentinelWorld, conversation: dict[str, Any], text: str, about: tuple[str, str] | None = None) -> Any:
    world.hub.clock.advance(timedelta(seconds=1))
    named = {} if about is None else {"about": {"kind": about[0], "id": about[1]}}
    return world.post("/reports", as_=bearer(conversation), text=text, **named)


def _proposal(world: SentinelWorld, project: str) -> str:
    raised = world.hub.client.post(
        f"/api/projects/{project}/garden-proposals",
        headers=world.admin,
        json={"title": "t", "class": "c", "body": "b", "findings": []},
    )
    assert raised.status_code == 201, raised.text
    return raised.json()["proposal_id"]


def _accepted(world: SentinelWorld, proposal: str) -> str:
    """The chunk that accepting ``proposal`` mints."""
    answer = world.hub.client.post(
        f"/api/garden-proposals/{proposal}/accept", headers=world.admin, json={"mint_work_item": True}
    )
    assert answer.status_code == 200, answer.text
    [chunk] = world.hub.client.get("/api/chunks", headers=world.admin).json()["chunks"]
    return chunk["chunk_id"]


def _texts(world: SentinelWorld, query: str = "", as_: dict[str, str] | None = None) -> list[str]:
    answer = world.get(f"/reports{query}", as_=as_)
    assert answer.status_code == 200, answer.text
    return [each["text"] for each in answer.json()]


def _detail(world: SentinelWorld, path: str, as_: dict[str, str] | None = None) -> list[dict[str, Any]]:
    answer = world.hub.client.get(f"/api/{path}", headers=as_ or world.admin)
    assert answer.status_code == 200, answer.text
    return answer.json()["reports"]


def _viewer(world: SentinelWorld, project: str | None) -> dict[str, str]:
    role = seed_role(world.hub, (Permission.FLEET_VIEW,))
    return seed_member_with(world.hub, "viewer", {project: role})


def test_a_report_is_in_the_feed_and_on_what_it_is_about_and_names_its_conversation(world: SentinelWorld) -> None:
    home = default_project(world.hub.engine)
    proposal = _proposal(world, home)
    chunk = _accepted(world, proposal)
    _, conversation = _open(world)

    sent = _send(world, conversation, "look at this", ("proposal", proposal))

    assert sent.status_code == 201, sent.text
    report = sent.json()
    assert report["conversation_id"] == conversation["conversation_id"]
    assert report["wake_id"] == conversation["wake"]["wake_id"]
    assert report["sentinel_name"] == "gardener"
    assert report["project"]["project_id"] == home
    assert report["about"] == {"kind": "proposal", "id": proposal}
    assert world.get("/reports").json() == [report]
    assert _detail(world, f"garden-proposals/{proposal}") == [report]
    assert _detail(world, f"chunks/{chunk}") == []

    of_chunk = _send(world, conversation, "and this", ("chunk", chunk)).json()
    assert _detail(world, f"chunks/{chunk}") == [of_chunk]
    assert _detail(world, f"garden-proposals/{proposal}") == [report]
    assert _texts(world, f"?about=chunk:{chunk}") == ["and this"]


def test_nothing_but_a_report_is_in_the_feed(world: SentinelWorld) -> None:
    runner, conversation = _open(world)
    assert runner.ship(conversation, 0, "said aloud").status_code == 200
    assert world.put_notes("remembered", as_=bearer(conversation), at="~/notes").status_code == 200
    _proposal(world, default_project(world.hub.engine))
    assert runner.close(conversation).status_code == 200
    assert _texts(world) == []


def test_the_feed_narrows_to_a_sentinel_and_to_a_project(world: SentinelWorld) -> None:
    home = default_project(world.hub.engine)
    winter = seed_project(world.hub.engine, "winter")
    world.define("watcher", wake=_HOURLY, lifetime_scope="project")
    _, gardener = _open(world)
    _send(world, gardener, "of nothing")
    _send(world, gardener, "of home", ("proposal", _proposal(world, home)))
    _, watcher = _open(world, "watcher", project=winter)
    _send(world, watcher, "of winter")

    assert _texts(world) == ["of winter", "of home", "of nothing"]
    assert _texts(world, "?sentinel=watcher") == ["of winter"]
    assert _texts(world, f"?sentinel={gardener['sentinel']['id']}") == ["of home", "of nothing"]
    assert _texts(world, "?project=winter") == ["of winter"]
    assert _texts(world, f"?project={home}") == ["of home"]
    assert _problem(world.get("/reports?sentinel=nobody")) == (404, "sentinel-not-found")
    assert world.get("/reports?about=run:1").status_code == 422


def test_a_member_of_one_project_sees_no_report_drawn_from_another(world: SentinelWorld) -> None:
    home = default_project(world.hub.engine)
    winter = seed_project(world.hub.engine, "winter")
    for name, project in (("at-home", home), ("at-winter", winter)):
        world.identity(name, project=project)
        world.define(name, wake=_HOURLY, acts_as=name, lifetime_scope="project")
    proposal = _proposal(world, winter)
    _, wide = _open(world)
    _send(world, wide, "drawn from everywhere", ("proposal", proposal))
    _, there = _open(world, "at-home", project=home)
    _send(world, there, "of home")
    _, here = _open(world, "at-winter", project=winter)
    _send(world, here, "of winter", ("proposal", proposal))

    viewer = _viewer(world, winter)

    assert _texts(world, as_=viewer) == ["of winter"]
    assert [each["text"] for each in _detail(world, f"garden-proposals/{proposal}", viewer)] == ["of winter"]
    assert len(_detail(world, f"garden-proposals/{proposal}")) == 2
    assert _problem(world.get("/reports?sentinel=at-home", as_=viewer)) == (404, "sentinel-not-found")


def test_the_feed_is_read_in_pages(world: SentinelWorld) -> None:
    _, conversation = _open(world)
    for at in range(53):
        assert _send(world, conversation, f"{at}").status_code == 201
    first = world.get("/reports").json()
    assert [each["text"] for each in first] == [str(at) for at in range(52, 2, -1)]
    assert _texts(world, f"?cursor={first[-1]['report_id']}") == ["2", "1", "0"]
    assert world.get("/reports?cursor=rpt_nowhere").status_code == 422


def test_a_person_sends_none(world: SentinelWorld) -> None:
    assert world.post("/reports", as_=world.admin, text="hello").status_code == 401
    assert world.rows(schema.sentinel_reports) == []


def test_a_report_over_the_limit_is_refused_with_its_size(world: SentinelWorld) -> None:
    _, conversation = _open(world)
    assert _send(world, conversation, "x" * _LIMIT).status_code == 201
    refused = _send(world, conversation, "x" * (_LIMIT + 1))
    assert _problem(refused) == (422, "sentinel-text-too-long")
    assert (refused.json()["size"], refused.json()["limit"]) == (_LIMIT + 1, _LIMIT)
    assert _send(world, conversation, "").status_code == 422
    assert len(world.rows(schema.sentinel_reports)) == 1


def test_a_report_is_about_a_record_the_sentinel_sees(world: SentinelWorld) -> None:
    home = default_project(world.hub.engine)
    winter = seed_project(world.hub.engine, "winter")
    world.identity("narrow", project=winter)
    world.define("small", wake=_HOURLY, acts_as="narrow", lifetime_scope="project")
    hidden = _proposal(world, home)
    _, conversation = _open(world, "small", project=winter)
    for named in (("proposal", hidden), ("proposal", "gp_nowhere"), ("chunk", "ch_nowhere")):
        assert _send(world, conversation, "x", named).status_code == 404
    assert world.rows(schema.sentinel_reports) == []


def test_a_report_sent_after_the_event_closed_is_refused(world: SentinelWorld) -> None:
    runner, conversation = _open(world)
    assert runner.close(conversation).status_code == 200
    assert _send(world, conversation, "late").status_code in (401, 409)
    assert world.rows(schema.sentinel_reports) == []


def test_reports_are_not_there_while_the_flag_is_off(tmp_path: Path) -> None:
    world = SentinelWorld(tmp_path, on=False)
    assert _problem(world.get("/reports")) == (404, "flag-off")
    proposal = _proposal(world, default_project(world.hub.engine))
    assert _detail(world, f"garden-proposals/{proposal}") == []
