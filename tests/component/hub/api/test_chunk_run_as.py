"""Run-as choices are bounded by the queuing principal, including delegated calls."""

from dataclasses import replace
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.support.claim_world import ClaimWorld
from tests.support.reach_seeds import builtin_role
from tests.support.scaffolding import default_project, hub_scoped
from tests.support.step_grants import ACCESS_FLAGS, ACTING, ready
from winter_fleet.auth_core import Role
from winter_fleet.hub.auth.automation import AutomationIdentities
from winter_fleet.hub.auth.memberships import TenantMembers
from winter_fleet.hub.auth.models import ResolvedIdentity
from winter_fleet.hub.auth.reach import Principal, reach_of
from winter_fleet.hub.store import schema as s


def _identity(world: ClaimWorld, role: Role) -> str:
    world.sign_in("root")
    hub = world.hub
    area = {"kind": "project", "project_id": default_project(hub.engine)}
    response = hub.client.post(
        "/api/identities", json={"name": role.value, "role_id": builtin_role(hub, role), "area": area}
    )
    assert response.status_code == 201, response.text
    world.sign_in("ada")
    return response.json()["identity_id"]


def test_choices_and_refusal(tmp_path: Path) -> None:
    world = ClaimWorld(tmp_path, None, flags=ACCESS_FLAGS)
    hub = world.hub
    project = default_project(hub.engine)
    url = f"/api/run-as-choices?project={project}"
    powerful = _identity(world, Role.ADMIN)
    result = hub.client.get(url)
    assert result.status_code == 200, result.text
    assert [x["kind"] for x in result.json()] == ["builder", "person"]
    reader = _identity(world, Role.GUEST)
    assert [x["identity"]["identity_id"] for x in hub.client.get(url).json() if x["kind"] == "identity"] == [reader]
    request = {"kind": "identity", "identity_id": powerful}
    refused = hub.client.post("/api/chunks", json={"tokens": ["default:1"], "run_as": request})
    assert refused.status_code == 403, refused.text
    assert refused.json()["type"] == "urn:blizzard:problem:may-not-run-as"
    assert refused.json()["area"] == project
    assert refused.json()["verb"] == "cadence:edit"
    created = hub.client.post("/api/chunks", json={"tokens": ["default:1"]})
    assert created.status_code == 201, created.text
    path = "/api/chunks/" + created.json()["chunk_id"]
    detail = hub.client.get(path).json()
    assert detail["run_as"]["kind"] == "builder"
    assert detail["run_as_editable"]
    assert hub.client.patch(path, json={"run_as": request}).status_code == 403
    request["identity_id"] = reader
    edited = hub.client.patch(path, json={"run_as": request})
    assert edited.status_code == 202, edited.text
    choice = hub.client.get(path).json()["run_as"]
    assert choice["identity"]["identity_id"] == reader
    assert hub.client.get("/api/fleet" + path.removeprefix("/api")).json()["run_as"] == choice


def test_person_follows_promoter(tmp_path: Path) -> None:
    world = ClaimWorld(tmp_path, None, flags=ACCESS_FLAGS)
    hub = world.hub
    world.sign_in("root")
    assert hub.client.post("/api/graphs", json={"definition_yaml": ACTING}).status_code == 201
    world.sign_in("ada")
    response = hub.client.post("/api/chunks", json={"tokens": ["default:1"], "run_as": {"kind": "person"}})
    assert response.status_code == 201, response.text
    chunk = response.json()["chunk_id"]
    path = "/api/chunks/" + chunk
    assert hub.client.get(path).json()["accountable"]["user_id"] == world.ada.user_id
    world.sign_in("root")
    assert hub.client.post(path + "/promote").status_code < 300
    assert hub.client.get(path).json()["accountable"]["user_id"] == world.root.user_id
    runners = s.runner_registrations
    with hub.engine.begin() as conn:
        conn.execute(
            hub_scoped(sa.update(runners).where(runners.c.runner_id == "r1").values(features='["hub-access"]'))
        )
    claim = world.claim(chunk)
    assert claim.status_code == 201, claim.text
    with hub.engine.connect() as conn:
        grant = conn.execute(hub_scoped(sa.select(s.step_grants))).one()
    assert grant.user_id == world.root.user_id
    assert "user:manage" in grant.reach


def test_delegated_choice_and_promotion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = ClaimWorld(tmp_path, None, flags=ACCESS_FLAGS)
    hub = world.hub
    key = _identity(world, Role.CONTRIBUTOR)
    members = hub.resolve_hub(TenantMembers)
    service = hub.resolve_hub(AutomationIdentities)
    identity = service.identities(hub.tenant)[key]
    person = members.person(hub.tenant, world.root.user_id)
    by = replace(person, identity=identity, reach=reach_of((identity.grant,)))
    world.sign_in("root")
    body = {"tokens": ["default:1"], "run_as": {"kind": "person"}}
    queued = hub.client.post("/api/chunks", json=body)
    assert queued.status_code == 201, queued.text

    def delegated(_identity: ResolvedIdentity) -> Principal:
        return by

    monkeypatch.setattr(ResolvedIdentity, "principal", delegated)
    refused = hub.client.post(f"/api/chunks/{queued.json()['chunk_id']}/promote")
    assert refused.status_code == 403, refused.text
    assert refused.json()["type"] == "urn:blizzard:problem:may-not-run-as"
    body["tokens"] = ["default:2"]
    refused = hub.client.post("/api/chunks", json=body)
    assert refused.status_code == 403, refused.text
    assert refused.json()["type"] == "urn:blizzard:problem:may-not-run-as"
    body["run_as"] = {"kind": "identity", "identity_id": key}
    allowed = hub.client.post("/api/chunks", json=body)
    assert allowed.status_code == 201, allowed.text
    detail = hub.client.get(f"/api/chunks/{allowed.json()['chunk_id']}").json()
    assert detail["accountable"]["user_id"] == person.user_id
    assert detail["run_as"]["identity"]["identity_id"] == key


def test_work_item_and_routine_mint_with_choice(tmp_path: Path) -> None:
    world = ClaimWorld(tmp_path, None, flags=ACCESS_FLAGS)
    hub = world.hub
    key = _identity(world, Role.CONTRIBUTOR)
    choice = {"kind": "identity", "identity_id": key}
    item = hub.client.post("/api/work-sources/hub/items", json={"title": "one", "body": "do it", "run_as": choice})
    assert item.status_code == 201, item.text
    world.sign_in("root")
    routine = hub.client.post(
        "/api/routines",
        json={"slug": "gardening", "name": "gardening", "graph_name": "default", "default_scope_slug": "blizzard"},
    )
    assert routine.status_code == 201, routine.text
    run = hub.client.post(f"/api/routines/{routine.json()['routine_id']}/run", json={"run_as": choice})
    assert run.status_code == 201, run.text
    for result in (item, run):
        detail = hub.client.get(f"/api/chunks/{result.json()['chunk_id']}").json()
        assert detail["run_as"]["identity"]["identity_id"] == key


def test_disabled(tmp_path: Path) -> None:
    world = ClaimWorld(tmp_path, None)
    hub = world.hub
    response = hub.client.post("/api/chunks", json={"tokens": ["default:1"], "run_as": {"kind": "person"}})
    assert response.status_code == 201, response.text
    detail = hub.client.get("/api/chunks/" + response.json()["chunk_id"]).json()
    assert detail["run_as"]["kind"] == "builder"
    assert not detail["run_as_editable"]
    assert hub.client.get("/api/ingest-run-as-choices").status_code == 404
    assert hub.client.get("/api/run-as-choices?project=default").status_code == 404
    assert hub.client.get("/api/projects/default/run-as-default-graph").status_code == 404


def test_even_an_admin_cannot_steer_work_after_its_person_leaves(tmp_path: Path) -> None:
    world, chunk = ready(tmp_path)
    path = f"/api/chunks/{chunk}"
    world.sign_in("root")
    client = world.hub.client
    assert client.get(path).json()["run_as_editable"]
    world.ada_leaves()
    assert not client.get(path).json()["run_as_editable"]
    refused = client.patch(path, json={"run_as": {"kind": "builder"}})
    assert refused.status_code == 403, refused.text
    assert refused.json()["type"] == "urn:blizzard:problem:outranked-by-work"
    assert client.get(path).json()["run_as"]["kind"] == "person"
