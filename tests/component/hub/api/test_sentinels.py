"""Defining, changing, pausing, waking, and removing sentinels through a signed-in hub, and who may see one."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from httpx2 import Response

from tests.support.acts import person
from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.reach_seeds import builtin_role, seed_member_with, seed_role
from tests.support.scaffolding import build_hub, default_project, hub_scoped, seed_project, seed_user
from tests.support.sentinel_world import SENTINELS, WAKES_ON_PROPOSAL, SentinelWorld, definition
from winter_fleet.auth_core import Permission, Role
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.hub.auth.grants import VerbLacked
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.domain.sentinels.service import SentinelAuthoring
from winter_fleet.hub.domain.sentinels.wakes import IReadWakeRepository
from winter_fleet.hub.store import schema
from winter_fleet.wire.flags import FLAG_OFF
from winter_fleet.wire.sentinel import DEFINITION_FAULTS, SENTINEL_NOT_FOUND, WAKE_NOT_FOUND, WAKE_REFUSED

_TABLES = (
    schema.sentinels,
    schema.sentinel_definitions,
    schema.sentinel_wake_kinds,
    schema.sentinel_standing_facts,
    schema.sentinel_wakes,
)


@pytest.fixture
def world(tmp_path: Path) -> SentinelWorld:
    world = SentinelWorld(tmp_path)
    world.identity()
    return world


def _rows(world: SentinelWorld) -> dict[str, int]:
    with world.hub.engine.connect() as conn:
        return {
            table.name: conn.scalar(hub_scoped(sa.select(sa.func.count()).select_from(table))) or 0 for table in _TABLES
        }


def _faults(answer: Any) -> dict[str, str]:
    assert answer.status_code == 422, answer.text
    assert answer.json()["type"] == DEFINITION_FAULTS
    return {fault["path"]: fault["message"] for fault in answer.json()["faults"]}


# --- defining ------------------------------------------------------------------


def test_a_new_tenant_lists_none(world: SentinelWorld) -> None:
    answer = world.get()
    assert (answer.status_code, answer.json()) == (200, [])


def test_a_definition_is_created_then_unchanged_and_so_is_its_yaml_read_back(world: SentinelWorld) -> None:
    created = world.put(definition())
    assert created.json()["outcome"] == "created", created.text
    view = created.json()["sentinel"]
    assert view["name"] == "gardener"
    assert view["lifetime_scope"] == "tenant"
    assert view["acts_as"]["name"] == "keeper"
    assert view["person"] == {"user_id": world.ada.user_id, "name": "ada"}
    assert view["wake"] == [WAKES_ON_PROPOSAL]
    assert view["standing"]["paused"] is False
    assert view["editable"] is True
    assert view["seats"] == [{"project": None, "queue": [], "queued": 0}]

    assert world.put(definition()).json()["outcome"] == "unchanged"
    read = world.get("/gardener/definition")
    assert (read.headers["etag"], read.headers["content-type"].split(";")[0]) == ('"1"', "application/yaml")
    assert world.put(read.text).json() == {"outcome": "unchanged", "sentinel": view}
    assert world.get().json() == [view]
    assert world.get(f"/{view['sentinel_id']}").json() == view


def test_a_file_read_back_stays_unchanged_after_its_identity_is_renamed(world: SentinelWorld) -> None:
    identity = world.define()["acts_as"]["identity_id"]
    renamed = world.hub.client.patch(f"/api/identities/{identity}", headers=world.admin, json={"name": "warden"})
    assert renamed.status_code == 200, renamed.text

    read = world.get("/gardener/definition").text
    assert "acts_as: warden" in read
    assert world.put(read).json()["outcome"] == "unchanged"


def test_giving_the_same_name_again_updates_it_and_raises_its_version(world: SentinelWorld) -> None:
    first = world.define()
    changed = world.put(definition(instructions="Wait.\n"))
    assert changed.json()["outcome"] == "updated"
    assert changed.json()["sentinel"]["sentinel_id"] == first["sentinel_id"]
    read = world.get("/gardener/definition")
    assert (read.headers["etag"], "Wait." in read.text) == ('"2"', True)


def test_a_dry_run_answers_the_outcome_and_writes_nothing(world: SentinelWorld) -> None:
    before = _rows(world)
    assert world.put(definition(), dry_run=True).json() == {"outcome": "created", "sentinel": None}
    assert _rows(world) == before

    view = world.define()
    assert world.put(definition(), dry_run=True).json() == {"outcome": "unchanged", "sentinel": view}
    dry = world.put(definition(instructions="Wait.\n"), dry_run=True).json()
    assert dry == {"outcome": "updated", "sentinel": view}
    assert world.get("/gardener/definition").headers["etag"] == '"1"'


@pytest.mark.parametrize("dry_run", [False, True])
def test_a_mistake_names_every_fault_and_leaves_the_stored_version(world: SentinelWorld, dry_run: bool) -> None:
    world.define()
    before = _rows(world)
    wrong = definition(lifetime_scope="galaxy", instructions=None, colour="red")
    assert set(_faults(world.put(wrong, dry_run=dry_run))) == {"lifetime_scope", "instructions", "colour"}
    assert _faults(world.put(definition(acts_as="nobody"), dry_run=dry_run)).keys() == {"acts_as"}
    assert _faults(world.put(json.dumps(definition(instructions="\ud800")), dry_run=dry_run)).keys() == {"instructions"}
    assert _faults(world.put("name: [", dry_run=dry_run)).keys() == {""}
    assert _rows(world) == before


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize(
    ("changes", "path"),
    [
        ({"wake": [WAKES_ON_PROPOSAL, {"every": "1h"}]}, "wake[1].every"),
        ({"spend_limit_usd_per_day": 5}, "spend_limit_usd_per_day"),
    ],
)
def test_what_is_not_served_yet_is_refused_at_its_own_key(
    world: SentinelWorld, changes: dict[str, Any], path: str, dry_run: bool
) -> None:
    before = _rows(world)
    faults = _faults(world.put(definition(**changes), dry_run=dry_run))
    assert faults.keys() == {path}
    assert "not available yet" in faults[path]
    assert _rows(world) == before


@pytest.mark.parametrize("dry_run", [False, True])
def test_a_changed_lifetime_scope_is_refused(world: SentinelWorld, dry_run: bool) -> None:
    world.define()
    before = _rows(world)
    assert _faults(world.put(definition(lifetime_scope="project"), dry_run=dry_run)).keys() == {"lifetime_scope"}
    assert _rows(world) == before


def test_only_yaml_and_json_are_read(world: SentinelWorld) -> None:
    answer = world.hub.client.put(
        SENTINELS, headers={**world.admin, "Content-Type": "application/toml"}, content='name = "x"'
    )
    assert answer.status_code == 415


def test_a_save_renames_and_an_old_version_conflicts(world: SentinelWorld) -> None:
    sentinel_id = world.define()["sentinel_id"]
    saved = world.save("gardener", definition("tender"), '"1"')
    assert saved.json()["outcome"] == "updated", saved.text
    assert (saved.json()["sentinel"]["sentinel_id"], saved.json()["sentinel"]["name"]) == (sentinel_id, "tender")
    assert world.get("/gardener").status_code == 404

    stale = world.save("tender", definition("tender", instructions="Wait.\n"), '"1"')
    assert (stale.status_code, stale.json()["type"]) == (409, "urn:blizzard:problem:revision-conflict")
    assert world.get("/tender/definition").headers["etag"] == '"2"'
    assert world.save("tender", definition("tender", instructions="Wait.\n"), "2").status_code == 200


def test_a_save_may_not_take_another_sentinels_name(world: SentinelWorld) -> None:
    world.define()
    world.define("tender")
    assert _faults(world.save("tender", definition("gardener"), "1")).keys() == {"name"}
    assert world.get("/tender/definition").headers["etag"] == '"1"'


# --- who may -------------------------------------------------------------------


def _changes(world: SentinelWorld, sentinel: str, as_: dict[str, str]) -> list[Any]:
    """Every change to the one named ``sentinel``, each answer."""
    path = f"{SENTINELS}/{sentinel}"
    client = world.hub.client
    return [
        client.put(f"{path}/definition", headers={**as_, "If-Match": "1"}, json=definition(instructions="Mine.\n")),
        client.post(f"{path}/pause", headers=as_),
        client.post(f"{path}/resume", headers=as_),
        client.post(f"{path}/wakes", headers=as_, json={}),
        client.delete(path, headers=as_),
    ]


def _writes(world: SentinelWorld, sentinel: str, as_: dict[str, str]) -> list[Any]:
    """Defining one, for real and as a dry run, and :func:`_changes`."""
    doc = definition(instructions="Mine.\n")
    return [world.put(doc, as_=as_), world.put(doc, as_=as_, dry_run=True), *_changes(world, sentinel, as_)]


def test_a_contributor_sees_one_and_is_refused_every_write(world: SentinelWorld) -> None:
    view = world.define()
    contributor = seed_member_with(world.hub, "cy", {None: builtin_role(world.hub, Role.CONTRIBUTOR)})
    before = _rows(world)

    assert world.get("/gardener", as_=contributor).json() == {**view, "editable": False}
    for answer in _writes(world, "gardener", contributor):
        assert answer.status_code == 403, answer.text
        assert Permission.SENTINEL_EDIT in answer.json()["detail"]
    assert _rows(world) == before


def test_a_member_of_one_project_sees_only_sentinels_whose_whole_area_they_view(world: SentinelWorld) -> None:
    winter, blizzard = seed_project(world.hub.engine, "winter"), seed_project(world.hub.engine, "blizzard-two")
    world.identity("winter-keeper", project=winter)
    world.identity("other-keeper", project=blizzard)
    tenant = world.define()
    world.define("winterer", acts_as="winter-keeper")
    world.define("other", acts_as="other-keeper")
    member = seed_member_with(world.hub, "wim", {winter: builtin_role(world.hub, Role.ADMIN)})

    assert [each["name"] for each in world.get(as_=member).json()] == ["winterer"]
    assert world.get("/winterer", as_=member).json()["editable"] is False
    for hidden in ("gardener", tenant["sentinel_id"], "other", "missing"):
        for path in (f"/{hidden}", f"/{hidden}/definition"):
            answer = world.get(path, as_=member)
            assert (answer.status_code, answer.json()["type"]) == (404, SENTINEL_NOT_FOUND)
    for answer in _writes(world, "winterer", member):
        assert answer.status_code == 403, answer.text


def test_an_identity_reaching_further_than_the_caller_is_refused(world: SentinelWorld) -> None:
    """Both the identity a definition names and the one it had must be ones the caller may act as."""
    verbs = [Permission.FLEET_VIEW, Permission.SENTINEL_EDIT]
    limited = seed_member_with(world.hub, "lim", {None: seed_role(world.hub, verbs)})
    world.identity("viewer", role_id=seed_role(world.hub, [Permission.FLEET_VIEW]))
    before = _rows(world)
    for dry_run in (False, True):
        refused = world.put(definition(), as_=limited, dry_run=dry_run)
        assert refused.status_code == 403, refused.text
    assert _rows(world) == before

    own = world.put(definition("watcher", acts_as="viewer"), as_=limited)
    assert own.json()["outcome"] == "created", own.text
    raised = world.put(definition("watcher"), as_=limited)
    assert raised.status_code == 403
    assert world.define()["acts_as"]["name"] == "keeper"
    taken = world.put(definition(acts_as="viewer"), as_=limited)
    assert taken.status_code == 403
    assert world.get("/gardener").json()["acts_as"]["name"] == "keeper"
    assert world.get("/gardener", as_=limited).json()["editable"] is False


def test_the_callers_grants_are_read_again_when_the_change_is_made(world: SentinelWorld) -> None:
    """The principal claims every verb, as one read before its grants were taken away does."""
    unheld = person(seed_user(world.hub, username="gone", role=Role.GUEST).user_id)
    with pytest.raises(VerbLacked):
        world.hub.default_adapter(SentinelAuthoring).define(definition(), by=unheld)
    assert world.get().json() == []


def test_with_the_flag_off_every_route_names_it(tmp_path: Path) -> None:
    world = SentinelWorld(tmp_path, on=False)
    reads = [world.get(path) for path in ("", "/gardener", "/gardener/definition")]
    for answer in [*reads, *_writes(world, "gardener", world.admin)]:
        assert (answer.status_code, answer.json()["type"], answer.json()["flag"]) == (404, FLAG_OFF, "sentinels")


# --- pausing and removing ------------------------------------------------------


def test_a_pause_shows_who_and_when_and_a_resume_clears_it(world: SentinelWorld) -> None:
    world.define()
    paused = world.post("/gardener/pause").json()["standing"]
    assert (paused["paused"], paused["cause"], paused["by"]["name"]) == (True, "operator", "ada")
    assert paused["at"]
    assert world.post("/gardener/pause").json()["standing"] == paused
    assert world.get("/gardener").json()["standing"] == paused

    resumed = world.post("/gardener/resume").json()["standing"]
    assert resumed == {"paused": False, "cause": None, "by": None, "at": None}


def test_a_removed_sentinel_frees_its_name_and_identity_and_reads_by_id(world: SentinelWorld) -> None:
    first = world.define()
    identity = first["acts_as"]["identity_id"]
    assert world.post("/gardener/wakes").status_code == 200
    in_use = world.hub.client.delete(f"/api/identities/{identity}", headers=world.admin)
    assert (in_use.status_code, in_use.json()["users"]) == (
        409,
        [{"kind": "sentinel", "id": first["sentinel_id"], "name": "gardener"}],
    )

    assert world.delete("gardener").status_code == 204
    assert world.get().json() == []
    assert world.get("/gardener").status_code == 404
    kept = world.get(f"/{first['sentinel_id']}").json()
    assert (kept["name"], kept["editable"], kept["removed_at"] is None) == ("gardener", False, False)
    assert sum(seat["queued"] for seat in kept["seats"]) == 0
    for answer in _changes(world, first["sentinel_id"], world.admin):
        assert (answer.status_code, answer.json()["type"]) == (404, SENTINEL_NOT_FOUND)

    assert world.define()["sentinel_id"] != first["sentinel_id"]
    assert world.delete("gardener").status_code == 204
    assert world.hub.client.delete(f"/api/identities/{identity}", headers=world.admin).status_code == 204


def test_each_change_is_recorded_as_an_act_of_the_person(world: SentinelWorld) -> None:
    sentinel_id = world.define()["sentinel_id"]
    world.put(definition())
    world.put(definition(instructions="Wait.\n"))
    world.post("/gardener/pause")
    world.post("/gardener/resume")
    world.post("/gardener/wakes")
    world.delete("gardener")
    acts = schema.acts.c
    with world.hub.engine.connect() as conn:
        rows = conn.execute(
            hub_scoped(
                sa.select(acts.kind, acts.user_id, acts.verb)
                .where(acts.subject_id == sentinel_id)
                .order_by(acts.at, acts.act_id)
            )
        ).all()
    assert sorted(row.kind for row in rows) == sorted(
        f"sentinel.{act}" for act in ("create", "edit", "pause", "resume", "wake", "delete")
    )
    assert {(row.user_id, row.verb) for row in rows} == {(world.ada.user_id, "sentinel:edit")}


# --- waking by hand ------------------------------------------------------------


def test_a_wake_by_hand_joins_behind_those_waiting_twenty_shown_and_all_counted(world: SentinelWorld) -> None:
    world.define()
    wakes = [world.post("/gardener/wakes").json() for _ in range(22)]
    assert {(wake["kind"], wake["project"], wake["subject"]) for wake in wakes} == {("by-hand", None, None)}
    [seat] = world.get("/gardener").json()["seats"]
    assert [wake["wake_id"] for wake in seat["queue"]] == [wake["wake_id"] for wake in wakes[:20]]
    assert seat["queued"] == 22


def test_a_member_of_the_identitys_project_sees_a_wake_by_hand_in_no_project(world: SentinelWorld) -> None:
    winter = seed_project(world.hub.engine, "winter")
    world.identity("winter-keeper", project=winter)
    world.define(acts_as="winter-keeper")
    wake = world.post("/gardener/wakes").json()
    member = seed_member_with(world.hub, "wim", {winter: builtin_role(world.hub, Role.CONTRIBUTOR)})

    [seat] = world.get("/gardener", as_=member).json()["seats"]
    assert (seat["queued"], [each["wake_id"] for each in seat["queue"]]) == (1, [wake["wake_id"]])
    frozen = frozenset({ProjectId(winter)})
    assert world.hub.default_adapter(IReadWakeRepository).get(wake["wake_id"], projects=frozen) is not None


def test_a_project_sentinel_is_woken_in_a_project_and_waits_at_its_seat(world: SentinelWorld) -> None:
    home, winter = default_project(world.hub.engine), seed_project(world.hub.engine, "winter")
    assert world.define(lifetime_scope="project")["seats"] == []
    refused = world.post("/gardener/wakes")
    assert (refused.status_code, refused.json()["type"]) == (422, WAKE_REFUSED)
    assert world.post("/gardener/wakes", project="nowhere").status_code == 422

    in_winter = world.post("/gardener/wakes", project="winter").json()
    assert in_winter["project"]["project_id"] == winter
    at_home = world.post("/gardener/wakes", project=home).json()
    seats = world.get("/gardener").json()["seats"]
    assert {seat["project"]["project_id"]: [wake["wake_id"] for wake in seat["queue"]] for seat in seats} == {
        winter: [in_winter["wake_id"]],
        home: [at_home["wake_id"]],
    }
    again = world.post("/gardener/wakes", again=in_winter["wake_id"])
    assert again.json()["project"]["project_id"] == winter
    elsewhere = world.post("/gardener/wakes", project=home, again=in_winter["wake_id"])
    assert (elsewhere.status_code, elsewhere.json()["type"]) == (422, WAKE_REFUSED)


def test_a_wake_outside_the_identitys_project_or_of_another_sentinel_is_refused(world: SentinelWorld) -> None:
    home, winter = default_project(world.hub.engine), seed_project(world.hub.engine, "winter")
    world.identity("winter-keeper", project=winter)
    world.define("winterer", acts_as="winter-keeper")
    world.define()
    other = world.post("/gardener/wakes").json()["wake_id"]

    outside = world.post("/winterer/wakes", project=home)
    assert (outside.status_code, outside.json()["type"]) == (422, WAKE_REFUSED)
    foreign = world.post("/winterer/wakes", again=other)
    assert (foreign.status_code, foreign.json()["type"]) == (404, WAKE_NOT_FOUND)
    assert world.queue("winterer") == []


def test_a_hub_without_sign_in_serves_them_to_its_operator(tmp_path: Path) -> None:
    flags = resolve_flags(FLAG_REGISTRY, "hub", {"project-access": True, "sentinels": True}).flags
    hub = build_hub(tmp_path, flags=flags)
    grant = {"role_id": builtin_role(hub, Role.ADMIN), "area": {"kind": "tenant"}}
    assert hub.client.post("/api/identities", json={"name": "keeper", **grant}).status_code == 201
    created = hub.client.put(SENTINELS, json=definition())
    assert created.json()["outcome"] == "created", created.text
    assert created.json()["sentinel"]["person"]["name"] == "operator"
    assert hub.client.post(f"{SENTINELS}/gardener/wakes", json={}).status_code == 200


@pytest.mark.parametrize(
    "event",
    ["chunk.awaiting-promotion", "chunk.escalated", "chunk.delivered", "question.asked", "gate.opened"],
)
def test_every_event_may_be_listed(tmp_path: Path, event: str) -> None:
    world = SentinelWorld(tmp_path)
    world.identity()
    assert world.define(wake=[event])["name"] == "gardener"


def _hand_over(world: SentinelWorld, giver: str, taker: str, *, as_: dict[str, str]) -> Response:
    body = {"from_user_id": giver, "to_user_id": taker}
    return world.hub.client.post("/api/handovers", headers=as_, json=body)


def test_a_handover_moves_every_sentinel_that_is_not_removed(tmp_path: Path) -> None:
    world = SentinelWorld(tmp_path)
    world.identity()
    for name in ("awake", "paused", "removed"):
        world.define(name)
    world.post("/paused/pause")
    world.delete("removed")
    # Defined again as another identity: the newest definition is the one it runs as.
    world.identity("second")
    assert world.put(definition("awake", acts_as="second")).json()["outcome"] == "updated"
    bob = seed_user(world.hub, username="bob", role=Role.ADMIN)

    counts = {"chunks": 0, "cadences": 0, "sentinels": 2}
    path = f"/api/members/{world.ada.user_id}/work"
    assert world.hub.client.get(path, headers=world.admin).json() == counts
    moved = _hand_over(world, world.ada.user_id, bob.user_id, as_=world.signed_in(bob))
    assert (moved.status_code, moved.json()) == (200, counts)
    for name in ("awake", "paused"):
        assert world.get(f"/{name}").json()["person"]["user_id"] == bob.user_id
    assert world.hub.client.get(path, headers=world.admin).json() == {"chunks": 0, "cadences": 0, "sentinels": 0}


def test_a_handover_to_someone_who_does_not_cover_the_identitys_grant_moves_nothing(tmp_path: Path) -> None:
    world = SentinelWorld(tmp_path)
    world.identity()
    world.define()
    manager = seed_member_with(world.hub, "manager", {None: seed_role(world.hub, [Permission.USER_MANAGE])})
    members = world.hub.client.get("/api/members", headers=world.admin).json()
    manager_id = next(each["user_id"] for each in members if each["username"] == "manager")

    refused = _hand_over(world, world.ada.user_id, manager_id, as_=manager)

    assert refused.status_code == 403, refused.text
    assert world.get("/gardener").json()["person"]["user_id"] == world.ada.user_id


def test_a_handover_neither_checks_nor_moves_sentinels_while_the_flag_is_off(tmp_path: Path) -> None:
    """Not even to someone who does not cover the sentinel's identity, whom it refuses with the flag on."""
    on = SentinelWorld(tmp_path)
    on.identity()
    on.define()
    manager = seed_member_with(on.hub, "manager", {None: seed_role(on.hub, [Permission.USER_MANAGE])})
    members = on.hub.client.get("/api/members", headers=on.admin).json()
    manager_id = next(each["user_id"] for each in members if each["username"] == "manager")
    acts = schema.acts.c

    off = SentinelWorld(tmp_path, on=False, before=on)
    none = {"chunks": 0, "cadences": 0, "sentinels": 0}
    work = off.hub.client.get(f"/api/members/{off.ada.user_id}/work", headers=off.admin)
    assert work.json() == none
    moved = _hand_over(off, off.ada.user_id, manager_id, as_=manager)
    assert (moved.status_code, moved.json()) == (200, none)
    with off.hub.engine.connect() as conn:
        assert conn.execute(hub_scoped(sa.select(acts.kind).where(acts.kind == "sentinel.handover"))).all() == []

    again = SentinelWorld(tmp_path, before=on)
    assert again.get("/gardener").json()["person"]["user_id"] == on.ada.user_id
    assert _hand_over(again, on.ada.user_id, manager_id, as_=manager).status_code == 403
