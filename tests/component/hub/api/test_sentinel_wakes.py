"""The wakes a raised garden proposal queues: for whom, about what, and in the transaction that raises it."""

from __future__ import annotations

import json
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy import event

from tests.support.acts import person
from tests.support.garden_delivery_world import (
    SCOPE,
    Delivered,
    deliver,
    garden_delta,
    record_artifact,
    seed_chunk,
    seed_scope,
)
from tests.support.reach_seeds import builtin_role, seed_member_with, seed_role
from tests.support.scaffolding import default_project, hub_scoped, seed_project
from tests.support.sentinel_world import WAKES_ON_PROPOSAL, SentinelWorld, definition
from winter_fleet.auth_core import Permission, Role
from winter_fleet.hub.domain.garden.proposals.model import GardenProposalAuthoring
from winter_fleet.hub.domain.projects.model import IReadProjectRepository
from winter_fleet.hub.store import schema


@pytest.fixture
def world(tmp_path: Path) -> SentinelWorld:
    world = SentinelWorld(tmp_path)
    world.identity()
    return world


def _raise_one(world: SentinelWorld, project: str) -> str:
    """A proposal a person raises in ``project``; its id."""
    raised = world.hub.client.post(
        f"/api/projects/{project}/garden-proposals",
        headers=world.admin,
        json={"title": "t", "class": "c", "body": "b", "findings": []},
    )
    assert raised.status_code == 201, raised.text
    return raised.json()["proposal_id"]


def _chunk_proposing(world: SentinelWorld, *titles: str) -> str:
    """A chunk standing at its delivery with a docket of one proposal per title."""
    seed_scope(world.hub, SCOPE)
    chunk_id = seed_chunk(world.hub)
    docket: list[dict[str, object]] = [
        {"ref": f"p{index}", "class": "c", "title": title, "body": "b", "findings": []}
        for index, title in enumerate(titles)
    ]
    record_artifact(world.hub, chunk_id, name="delta", content=garden_delta())
    record_artifact(world.hub, chunk_id, name="docket", content=json.dumps(docket))
    return chunk_id


def _deliver(world: SentinelWorld, chunk_id: str) -> Delivered:
    return deliver(world.hub, chunk_id, delta=["delta"], proposals=["docket"])


def _count(world: SentinelWorld, table: sa.Table) -> int:
    with world.hub.engine.connect() as conn:
        return conn.scalar(hub_scoped(sa.select(sa.func.count()).select_from(table))) or 0


def _proposal_ids(world: SentinelWorld) -> set[str]:
    with world.hub.engine.connect() as conn:
        return set(conn.scalars(hub_scoped(sa.select(schema.garden_proposals.c.proposal_id))))


@contextmanager
def _failing_after(world: SentinelWorld, table: sa.Table) -> Generator[None]:
    """Every insert into ``table`` runs, then raises, so its unit rolls back."""

    def fail(conn: Any, clauseelement: Any, *args: Any) -> None:
        if isinstance(clauseelement, sa.Insert) and clauseelement.table.name == table.name:
            raise RuntimeError("stopped after the insert")

    event.listen(world.hub.engine, "after_execute", fail)
    try:
        yield
    finally:
        event.remove(world.hub.engine, "after_execute", fail)


def test_a_proposal_a_person_raises_queues_one_wake_about_it(world: SentinelWorld) -> None:
    home = default_project(world.hub.engine)
    world.define()
    proposal_id = _raise_one(world, home)
    [wake] = world.queue("gardener")
    assert (wake["kind"], wake["project"]["project_id"], wake["step"]) == (WAKES_ON_PROPOSAL, home, None)
    assert wake["subject"] == {"kind": "proposal", "id": proposal_id, "name": proposal_id}


def test_a_delivered_proposal_names_the_step_that_caused_it(world: SentinelWorld) -> None:
    world.define()
    chunk_id = _chunk_proposing(world, "one", "two")
    assert _deliver(world, chunk_id) == Delivered("recorded")
    wakes = world.queue("gardener")
    assert {wake["subject"]["id"] for wake in wakes} == _proposal_ids(world)
    assert [wake["step"] for wake in wakes] == [{"chunk_id": chunk_id, "epoch": 1}] * 2


def test_a_delivery_that_rolls_back_leaves_no_wake_and_a_replay_queues_none_again(world: SentinelWorld) -> None:
    world.define()
    chunk_id = _chunk_proposing(world, "one")
    with _failing_after(world, schema.sentinel_wakes), pytest.raises(RuntimeError, match="stopped"):
        _deliver(world, chunk_id)
    assert (_count(world, schema.garden_proposals), _count(world, schema.sentinel_wakes)) == (0, 0)

    for _ in range(2):
        assert _deliver(world, chunk_id) == Delivered("recorded")
        assert (_count(world, schema.garden_proposals), _count(world, schema.sentinel_wakes)) == (1, 1)


def test_a_person_raising_one_that_rolls_back_leaves_no_proposal_and_no_wake(world: SentinelWorld) -> None:
    world.define()
    with _failing_after(world, schema.sentinel_wakes), pytest.raises(RuntimeError, match="stopped"):
        _raise_one(world, default_project(world.hub.engine))
    assert (_count(world, schema.garden_proposals), _count(world, schema.sentinel_wakes)) == (0, 0)


def test_only_a_live_sentinel_that_lists_the_event_is_woken(world: SentinelWorld) -> None:
    """One that no longer lists it is stood in for by its stored kinds, since every served definition lists it."""
    home = default_project(world.hub.engine)
    for name in ("paused", "deaf", "removed"):
        world.define(name)
    world.post("/paused/pause")
    world.delete("removed")
    deaf = world.get("/deaf").json()["sentinel_id"]
    kinds = schema.sentinel_wake_kinds
    with world.hub.engine.begin() as conn:
        conn.execute(hub_scoped(sa.delete(kinds).where(kinds.c.sentinel_id == deaf)))

    _raise_one(world, home)

    assert _count(world, schema.sentinel_wakes) == 1
    assert len(world.queue("paused")) == 1


def test_an_event_wakes_only_those_whose_identity_views_its_project(world: SentinelWorld) -> None:
    home, winter = default_project(world.hub.engine), seed_project(world.hub.engine, "winter")
    world.identity("winter-keeper", project=winter)
    world.identity("blind", role_id=seed_role(world.hub, [Permission.GRAPH_EDIT]))
    world.identity("viewer", role_id=seed_role(world.hub, [Permission.FLEET_VIEW]))
    for name, identity in (("everywhere", "keeper"), ("winterer", "winter-keeper"), ("blind", "blind")):
        world.define(name, acts_as=identity)
    world.define("watcher", acts_as="viewer")

    def queued() -> dict[str, int]:
        return {each["name"]: sum(seat["queued"] for seat in each["seats"]) for each in world.get().json()}

    _raise_one(world, home)
    assert queued() == {"everywhere": 1, "winterer": 0, "blind": 0, "watcher": 1}
    _raise_one(world, winter)
    assert queued() == {"everywhere": 2, "winterer": 1, "blind": 0, "watcher": 2}


def test_an_identitys_newest_grant_decides(world: SentinelWorld) -> None:
    home = default_project(world.hub.engine)
    identity = world.identity("shifting", role_id=seed_role(world.hub, [Permission.FLEET_VIEW]))
    world.define(acts_as="shifting")
    blind = seed_role(world.hub, [Permission.GRAPH_EDIT])
    changed = world.hub.client.patch(f"/api/identities/{identity}", headers=world.admin, json={"role_id": blind})
    assert changed.status_code == 200, changed.text
    _raise_one(world, home)
    assert world.queue("gardener") == []


def test_a_sentinel_defined_again_is_woken_once(world: SentinelWorld) -> None:
    world.define()
    assert world.put(definition(instructions="Tend less.\n")).json()["outcome"] == "updated"
    _raise_one(world, default_project(world.hub.engine))
    assert len(world.queue("gardener")) == 1


def test_a_member_sees_no_wake_from_before_the_identity_was_narrowed_to_their_project(world: SentinelWorld) -> None:
    home, winter = default_project(world.hub.engine), seed_project(world.hub.engine, "winter")
    identity = world.identity("shifting")
    world.define(acts_as="shifting")
    for project in (home, winter):
        _raise_one(world, project)
    area = {"kind": "project", "project_id": winter}
    narrowed = world.hub.client.patch(f"/api/identities/{identity}", headers=world.admin, json={"area": area})
    assert narrowed.status_code == 200, narrowed.text

    member = seed_member_with(world.hub, "wim", {winter: builtin_role(world.hub, Role.ADMIN)})
    [seat] = world.get("/gardener", as_=member).json()["seats"]
    assert [wake["project"]["project_id"] for wake in seat["queue"]] == [winter]
    assert seat["queued"] == 1
    assert len(world.queue("gardener")) == 2


def test_a_wake_joins_the_seat_its_lifetime_scope_names(world: SentinelWorld) -> None:
    home, winter = default_project(world.hub.engine), seed_project(world.hub.engine, "winter")
    world.define("one-seat")
    world.define("per-project", lifetime_scope="project")
    for project in (home, winter, winter):
        _raise_one(world, project)

    [seat] = world.get("/one-seat").json()["seats"]
    assert (seat["project"], seat["queued"]) == (None, 3)
    seats = world.get("/per-project").json()["seats"]
    assert {each["project"]["project_id"]: each["queued"] for each in seats} == {home: 1, winter: 2}


def test_looking_again_carries_the_earlier_wakes_subject_and_waits_behind(world: SentinelWorld) -> None:
    world.define(lifetime_scope="project")
    proposal_id = _raise_one(world, default_project(world.hub.engine))
    [earlier] = world.queue("gardener")
    again = world.post("/gardener/wakes", again=earlier["wake_id"]).json()
    assert (again["kind"], again["subject"], again["step"]) == ("by-hand", earlier["subject"], None)
    assert again["subject"]["id"] == proposal_id
    assert [wake["wake_id"] for wake in world.queue("gardener")] == [earlier["wake_id"], again["wake_id"]]


def test_another_tenants_proposal_wakes_nothing_here(world: SentinelWorld) -> None:
    world.define()
    other = world.hub.add_tenant("other")
    [project] = other.default_adapter(IReadProjectRepository).list_all()
    other.default_adapter(GardenProposalAuthoring).create_operator(
        project=project, by=person(), routine=None, class_="c", title="t", body="b", findings=[]
    )
    assert _count(world, schema.garden_proposals) == 1
    assert world.queue("gardener") == []


def test_nothing_is_queued_while_the_flag_is_off(tmp_path: Path) -> None:
    on = SentinelWorld(tmp_path)
    on.identity()
    on.define()
    off = SentinelWorld(tmp_path, on=False, before=on)
    _raise_one(off, default_project(off.hub.engine))
    assert _count(off, schema.sentinels) == 1
    assert _count(off, schema.sentinel_wakes) == 0
