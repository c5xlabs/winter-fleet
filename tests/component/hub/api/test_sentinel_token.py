"""What a sentinel's conversation token opens, when it works, and how what it does is recorded."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa

from tests.support.reach_seeds import builtin_role, seed_role
from tests.support.route_classes import HUB_LEVEL
from tests.support.scaffolding import default_project, hub_scoped, seed_grant, seed_project
from tests.support.sentinel_world import SentinelRunner, SentinelWorld, bearer, definition
from winter_fleet.auth_core import Permission, Role
from winter_fleet.hub.store import schema

_TRIAGER = (Permission.FLEET_VIEW, Permission.GARDEN_TRIAGE)
_AUTHOR = (Permission.FLEET_VIEW, Permission.ROUTINE_EDIT)


@pytest.fixture
def world(tmp_path: Path) -> SentinelWorld:
    return SentinelWorld(tmp_path)


def _serving(world: SentinelWorld) -> SentinelRunner:
    return world.runner("rn-1", {"serves": "tenant"}, {"serves": "all-projects"})


def _woken(
    world: SentinelWorld, *, project: str | None = None, **changes: Any
) -> tuple[SentinelRunner, dict[str, Any]]:
    """A sentinel defined with ``changes``, its first wake started."""
    world.define(**changes)
    world.wake_by_hand(**({} if project is None else {"project": project}))
    runner = _serving(world)
    conversation = runner.taken()
    assert runner.start(conversation).status_code == 200
    return runner, conversation


def _status(world: SentinelWorld, conversation: dict[str, Any], path: str = "/api/projects") -> int:
    return world.hub.client.get(path, headers=bearer(conversation)).status_code


def _add_scope(world: SentinelWorld, conversation: dict[str, Any], project: str, slug: str = "docs") -> Any:
    return world.hub.client.post(f"/api/projects/{project}/scopes", headers=bearer(conversation), json={"slug": slug})


def _problem(answer: Any) -> tuple[int, str]:
    return answer.status_code, answer.json()["type"].rsplit(":", 1)[-1]


@pytest.mark.parametrize("holds", [True, False], ids=["triager", "viewer"])
def test_it_accepts_a_proposal_only_with_the_verb_and_the_chunk_answers_to_its_person(
    world: SentinelWorld, holds: bool
) -> None:
    home = default_project(world.hub.engine)
    proposal = world.hub.client.post(
        f"/api/projects/{home}/garden-proposals",
        headers=world.admin,
        json={"class": "fix-the-source", "title": "tidy", "body": "the case"},
    ).json()["proposal_id"]
    verbs = _TRIAGER if holds else (Permission.FLEET_VIEW,)
    world.identity(role_id=seed_role(world.hub, verbs), project=home)
    _, conversation = _woken(world, project=home)

    answer = world.hub.client.post(
        f"/api/garden-proposals/{proposal}/accept", headers=bearer(conversation), json={"mint_work_item": True}
    )

    if not holds:
        assert (answer.status_code, answer.json()["verb"]) == (403, "garden:triage")
        return
    assert answer.status_code == 200, answer.text
    chunks = world.hub.client.get("/api/chunks", headers=world.admin).json()["chunks"]
    [chunk] = chunks
    shown = world.hub.client.get(f"/api/chunks/{chunk['chunk_id']}", headers=world.admin).json()
    assert shown["accountable"]["user_id"] == world.ada.user_id


def test_a_project_sentinel_whose_identity_reaches_the_tenant_changes_another_project(world: SentinelWorld) -> None:
    home, other = default_project(world.hub.engine), seed_project(world.hub.engine, "blizzard")
    world.identity()
    _, conversation = _woken(world, project=home, lifetime_scope="project")
    assert conversation["sentinel"]["project"]["project_id"] == home
    assert _add_scope(world, conversation, other).status_code == 201


def test_an_identity_of_one_project_sees_no_other(world: SentinelWorld) -> None:
    home, other = default_project(world.hub.engine), seed_project(world.hub.engine, "blizzard")
    world.identity(role_id=seed_role(world.hub, _AUTHOR), project=home)
    _, conversation = _woken(world, project=home)
    client, as_it = world.hub.client, bearer(conversation)

    assert [each["project_id"] for each in client.get("/api/projects", headers=as_it).json()["projects"]] == [home]
    hidden = client.get(f"/api/projects/{other}", headers=as_it)
    absent = client.get("/api/projects/prj_none", headers=as_it)
    assert _problem(hidden) == _problem(absent)
    assert hidden.status_code == 404
    assert _add_scope(world, conversation, home).status_code == 201
    assert _add_scope(world, conversation, other).status_code == 404


def _close(world: SentinelWorld, runner: SentinelRunner, conversation: dict[str, Any]) -> None:
    assert runner.close(conversation).status_code == 200


def _end(world: SentinelWorld, runner: SentinelRunner, conversation: dict[str, Any]) -> None:
    assert runner.end(conversation, "runner-stopped").status_code == 204


def _lose_the_lease(world: SentinelWorld, runner: SentinelRunner, conversation: dict[str, Any]) -> None:
    world.hub.clock.advance(timedelta(seconds=120))


def _pass_the_limit(world: SentinelWorld, runner: SentinelRunner, conversation: dict[str, Any]) -> None:
    for _ in range(11):
        world.hub.clock.advance(timedelta(seconds=60))
        assert runner.renew(conversation).status_code == 200


def _remove(world: SentinelWorld, runner: SentinelRunner, conversation: dict[str, Any]) -> None:
    assert world.delete("gardener").status_code == 204


@pytest.mark.parametrize("over", [_close, _end, _lose_the_lease, _pass_the_limit, _remove])
def test_the_token_ends_and_what_it_did_stands(
    world: SentinelWorld, over: Callable[[SentinelWorld, SentinelRunner, dict[str, Any]], None]
) -> None:
    home = default_project(world.hub.engine)
    world.identity()
    runner, conversation = _woken(world, event_time_limit="10m")
    assert _add_scope(world, conversation, home).status_code == 201

    over(world, runner, conversation)

    refused = world.hub.client.get(
        "/api/projects", headers={**bearer(conversation), "Cookie": world.admin["Authorization"]}
    )
    assert _problem(refused) == (401, "step-ended")
    scopes = world.hub.client.get(f"/api/projects/{home}/scopes", headers=world.admin).json()
    assert "docs" in [each["slug"] for each in scopes]


def test_the_token_works_only_between_the_start_and_a_minute_past_the_limit(world: SentinelWorld) -> None:
    world.identity()
    world.define(event_time_limit="10m")
    world.wake_by_hand()
    runner = _serving(world)
    conversation = runner.taken()
    assert _status(world, conversation) == 401
    runner.start(conversation)
    for _ in range(10):
        assert _status(world, conversation) == 200
        world.hub.clock.advance(timedelta(seconds=60))
        runner.renew(conversation)
    world.hub.clock.advance(timedelta(seconds=59))
    assert _status(world, conversation) == 200
    world.hub.clock.advance(timedelta(seconds=1))
    assert _status(world, conversation) == 401


def test_the_next_wake_of_a_conversation_opens_the_token_again(world: SentinelWorld) -> None:
    world.identity()
    world.define()
    world.wake_by_hand()
    world.wake_by_hand()
    runner = _serving(world)
    conversation = runner.taken()
    runner.start(conversation)
    after = runner.close(conversation).json()["next"]
    assert _status(world, conversation) == 401
    runner.start(conversation, after["wake_id"])
    assert _status(world, conversation) == 200


def test_a_later_grant_reaches_the_next_wake_and_not_the_one_offered(world: SentinelWorld) -> None:
    home = default_project(world.hub.engine)
    identity = world.identity(role_id=seed_role(world.hub, [Permission.FLEET_VIEW]))
    world.define()
    world.wake_by_hand()
    world.wake_by_hand()
    runner = _serving(world)
    conversation = runner.taken()
    wider = world.hub.client.patch(
        f"/api/identities/{identity}", headers=world.admin, json={"role_id": builtin_role(world.hub, Role.ADMIN)}
    )
    assert wider.status_code == 200, wider.text

    runner.start(conversation)
    refused = _add_scope(world, conversation, home)
    assert (refused.status_code, refused.json()["verb"]) == (403, "routine:edit")

    after = runner.close(conversation).json()["next"]
    runner.start(conversation, after["wake_id"])
    assert _add_scope(world, conversation, home).status_code == 201


def test_it_reaches_no_more_than_its_person(world: SentinelWorld) -> None:
    home = default_project(world.hub.engine)
    world.identity()
    world.define()
    world.wake_by_hand()
    seed_grant(
        world.hub.engine,
        world.hub.tenant,
        world.ada.user_id,
        None,
        builtin_role(world.hub, Role.GUEST),
        at=world.hub.clock.now(),
    )
    runner = _serving(world)
    conversation = runner.taken()
    runner.start(conversation)
    assert _status(world, conversation) == 200
    assert _add_scope(world, conversation, home).status_code == 403


def test_it_gives_neither_its_identity_nor_its_definition_more_than_it_holds(world: SentinelWorld) -> None:
    holds = [Permission.FLEET_VIEW, Permission.SENTINEL_EDIT, Permission.USER_MANAGE]
    identity = world.identity(role_id=seed_role(world.hub, holds))
    world.identity("boss")
    _, conversation = _woken(world)
    as_it = bearer(conversation)
    admin = builtin_role(world.hub, Role.ADMIN)

    widened = world.hub.client.patch(f"/api/identities/{identity}", headers=as_it, json={"role_id": admin})
    redefined = world.put(
        definition(acts_as="boss"),
        as_=as_it,
    )

    assert (widened.status_code, redefined.status_code) == (403, 403)
    assert world.get("/gardener").json()["acts_as"]["name"] == "keeper"


def test_it_opens_no_hub_level_route_and_no_other_tenant(world: SentinelWorld) -> None:
    world.identity()
    _, conversation = _woken(world)
    other = world.hub.add_tenant("acme").tenant
    as_it = bearer(conversation)
    opened: list[tuple[str, str, int]] = []
    for method, path in sorted(HUB_LEVEL):
        url = path.format_map({"user_id": "usr_x", "tenant_id": world.hub.tenant, "name": "test", "identity_id": "x"})
        answer = world.hub.client.request(method, url, headers=as_it)
        if answer.status_code not in (401, 403):
            opened.append((method, path, answer.status_code))
    assert opened == []
    elsewhere = world.hub.client.get("/api/projects", headers={**as_it, "X-Winter-Tenant": other})
    assert _problem(elsewhere) == (400, "tenant-credential-mismatch")


def test_with_sign_in_off_it_is_the_sentinel_and_not_the_operator(tmp_path: Path) -> None:
    world = SentinelWorld(tmp_path, sign_in=False)
    home = default_project(world.hub.engine)
    world.identity(role_id=seed_role(world.hub, [Permission.FLEET_VIEW]), project=home)
    runner, conversation = _woken(world, project=home)

    assert _status(world, conversation) == 200
    assert _add_scope(world, conversation, home).status_code == 403
    assert world.hub.client.get("/api/admin/tenants", headers=bearer(conversation)).status_code == 403
    runner.close(conversation)
    assert _status(world, conversation) == 401
    unknown = {"Authorization": f"Bearer wfw_{'0' * 49}"}
    assert world.hub.client.get("/api/projects", headers=unknown).status_code == 401


def test_its_act_names_the_sentinel_the_wake_the_identity_and_the_person(world: SentinelWorld) -> None:
    home = default_project(world.hub.engine)
    identity = world.identity()
    _, conversation = _woken(world)
    _add_scope(world, conversation, home)
    with world.hub.engine.connect() as conn:
        act = conn.execute(hub_scoped(sa.select(schema.acts).where(schema.acts.c.kind == "scope.create"))).one()
    assert (act.via, act.via_id, act.via_name) == ("sentinel", conversation["wake"]["wake_id"], "gardener")
    assert (act.identity_id, act.identity_name, act.user_id) == (identity, "keeper", world.ada.user_id)
    [shown] = world.get(f"/conversations/{conversation['conversation_id']}").json()["conversation"]["wakes"]
    assert [(each["kind"], each["via"], each["wake_id"]) for each in shown["acts"]] == [
        ("scope.create", "sentinel", conversation["wake"]["wake_id"])
    ]
    assert shown["acts"][0]["person"]["name"] == "ada"


def test_it_manages_no_keys(tmp_path: Path) -> None:
    world = SentinelWorld(tmp_path, keys=True)
    world.identity()
    _, conversation = _woken(world)
    answer = world.hub.client.get("/api/keys", headers=bearer(conversation))
    assert _problem(answer) == (403, "people-only")


def test_neither_the_store_nor_the_logs_hold_the_token(
    world: SentinelWorld, caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    world.identity()
    runner, conversation = _woken(world)
    token = conversation["hub_access"]["token"]
    runner.ship(conversation, 0, f"my token is {token}")
    _status(world, conversation)
    with world.hub.engine.connect() as conn:
        for table in schema.metadata.sorted_tables:
            for row in conn.execute(hub_scoped(sa.select(table))):
                assert token not in repr(tuple(row)), table.name
    out = capfd.readouterr()
    assert token not in caplog.text + out.out + out.err
    [turn] = world.get(f"/conversations/{conversation['conversation_id']}").json()["turns"]
    assert turn["turn"]["text"] == "my token is [redacted]"


def test_with_the_flag_off_a_token_still_in_hand_opens_nothing(tmp_path: Path) -> None:
    before = SentinelWorld(tmp_path)
    before.identity()
    _, conversation = _woken(before)
    world = SentinelWorld(tmp_path, on=False, before=before)
    assert _status(world, conversation) == 401
