"""The one gate over the garden: a role holding only ``garden:triage`` triages and is refused a cadence edit, naming
the verb and the area; a cadence write leaving a chore promoting also needs ``chunk:control`` in its project; a
settling batch naming one finding the caller cannot see changes none and answers as an unknown finding; a member of
one project gets another project's records as missing and lists narrowed to theirs; and a built-in role answers a
missing record as it did before."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy import insert

from tests.support.reach_seeds import builtin_role, seed_member_with, seed_role
from tests.support.scaffolding import (
    HubHarness,
    build_hub,
    default_project,
    hub_scoped,
    hub_store_connections,
    seed_project,
    seed_session,
    seed_user,
    stamp,
)
from winter_fleet.auth_core import Permission, Role
from winter_fleet.hub.config import AUTH_MODE_OAUTH
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.internal.finding_store import FindingStore
from winter_fleet.wire.auth import PERMISSION_REQUIRED


@pytest.fixture
def hub(tmp_path: Path) -> HubHarness:
    return build_hub(tmp_path, auth_mode=AUTH_MODE_OAUTH)


@pytest.fixture
def admin(hub: HubHarness) -> dict[str, str]:
    return _signed_in(hub, "root", Role.SUPERUSER)


def _signed_in(hub: HubHarness, username: str, role: Role) -> dict[str, str]:
    return {"Cookie": f"bz_session={seed_session(hub, seed_user(hub, username=username, role=role))}"}


def _ok(response: httpx2.Response, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return response.json()


def _refused(response: httpx2.Response, verb: Permission, area: str) -> None:
    body = _ok(response, 403)
    assert body["type"] == PERMISSION_REQUIRED
    assert (body["verb"], body["area"]) == (str(verb), area)


def _seed_finding(hub: HubHarness, finding_id: str, project_id: str) -> None:
    with hub.engine.begin() as conn:
        held = s.scopes.select().where(s.scopes.c.slug == "blizzard", s.scopes.c.project_id == project_id)
        if conn.execute(hub_scoped(held)).first() is None:
            row = stamp(s.scopes, slug="blizzard", description="blizzard", created_at=hub.clock.now())
            conn.execute(insert(s.scopes).values({**row, "project_id": project_id}))
    FindingStore(hub_store_connections(hub.engine)).add(
        finding_id,
        project_id=project_id,
        routine_name="nightly",
        scope_slug="blizzard",
        class_="c",
        locus="a.py:1",
        summary="s",
        introduced=None,
        at=hub.clock.now() - timedelta(hours=2),
    )


def _proposal(hub: HubHarness, admin: dict[str, str], project: str) -> str:
    body: dict[str, Any] = {"title": "t", "class": "c", "body": "b", "findings": []}
    return _ok(hub.client.post(f"/api/projects/{project}/garden-proposals", json=body, headers=admin), 201)[
        "proposal_id"
    ]


def _cadence(hub: HubHarness, admin: dict[str, str], project: str, *, promote: bool = False) -> str:
    body = {"slug": "nightly", "spacing": "1d", "chores": [{"key": "arch", "routine": "arch", "promote": promote}]}
    return _ok(hub.client.post(f"/api/projects/{project}/cadences", json=body, headers=admin), 201)["cadence_id"]


def _state(hub: HubHarness, admin: dict[str, str], finding_id: str) -> str:
    return _ok(hub.client.get(f"/api/findings/{finding_id}", headers=admin))["state"]


@pytest.mark.parametrize("in_project", [True, False], ids=["in-project", "across-tenant"])
def test_a_triager_triages_the_garden_and_cannot_change_a_cadence(
    hub: HubHarness, admin: dict[str, str], in_project: bool
) -> None:
    project = default_project(hub.engine)
    triager = seed_member_with(
        hub, "triager", {project if in_project else None: seed_role(hub, [Permission.GARDEN_TRIAGE])}
    )
    _seed_finding(hub, "fin_1", project)
    proposal = _proposal(hub, admin, project)
    cadence = _cadence(hub, admin, project)

    _ok(hub.client.post("/api/findings/resolve", json={"finding_ids": ["fin_1"], "note": "n"}, headers=triager))
    _ok(hub.client.post(f"/api/garden-proposals/{proposal}/pass", json={"reason": "r"}, headers=triager))
    _refused(
        hub.client.patch(f"/api/cadences/{cadence}", json={"name": "x"}, headers=triager),
        Permission.CADENCE_EDIT,
        "project",
    )


def test_a_promoting_cadence_write_also_needs_chunk_control_in_its_project(
    hub: HubHarness, admin: dict[str, str]
) -> None:
    project = default_project(hub.engine)
    editor = seed_member_with(hub, "editor", {project: seed_role(hub, [Permission.CADENCE_EDIT])})
    promoter = seed_member_with(
        hub, "promoter", {project: seed_role(hub, [Permission.CADENCE_EDIT, Permission.CHUNK_CONTROL])}
    )
    promoting = {"chores": [{"key": "arch", "routine": "arch", "promote": True}]}
    cadence = _cadence(hub, admin, project)

    assert hub.client.patch(f"/api/cadences/{cadence}", json=promoting, headers=editor).status_code == 403
    _ok(hub.client.patch(f"/api/cadences/{cadence}", json={"name": "renamed"}, headers=editor))
    _ok(hub.client.patch(f"/api/cadences/{cadence}", json=promoting, headers=promoter))
    created = {"slug": "other", "spacing": "1d", **promoting}
    assert hub.client.post(f"/api/projects/{project}/cadences", json=created, headers=editor).status_code == 403
    _ok(hub.client.post(f"/api/projects/{project}/cadences", json=created, headers=promoter), 201)


def test_a_batch_naming_a_hidden_finding_changes_none_and_answers_as_unknown(
    hub: HubHarness, admin: dict[str, str]
) -> None:
    project = default_project(hub.engine)
    beta = seed_project(hub.engine, "beta")
    triager = seed_member_with(hub, "triager", {project: seed_role(hub, [Permission.GARDEN_TRIAGE])})
    _seed_finding(hub, "fin_mine", project)
    _seed_finding(hub, "fin_hidden", beta)
    unknown = hub.client.post(
        "/api/findings/resolve", json={"finding_ids": ["fin_mine", "fin_nowhere"], "note": "n"}, headers=admin
    )

    hidden = hub.client.post(
        "/api/findings/resolve", json={"finding_ids": ["fin_mine", "fin_hidden"], "note": "n"}, headers=triager
    )

    assert hidden.status_code == unknown.status_code == 404
    assert {k: v for k, v in hidden.json().items() if k != "detail"} == {
        k: v for k, v in unknown.json().items() if k != "detail"
    }
    assert hidden.json()["detail"] == "unknown finding fin_hidden"
    assert (_state(hub, admin, "fin_mine"), _state(hub, admin, "fin_hidden")) == ("live", "live")


def test_a_batch_tells_no_hidden_finding_from_an_unknown_one_whatever_else_would_refuse_it(
    hub: HubHarness, admin: dict[str, str]
) -> None:
    project = default_project(hub.engine)
    seen, other = seed_project(hub.engine, "seen"), seed_project(hub.engine, "other")
    triage = seed_role(hub, [Permission.GARDEN_TRIAGE])
    triager = seed_member_with(hub, "triager", {project: triage, seen: seed_role(hub, [Permission.FLEET_VIEW])})
    for finding_id, owner in (("fin_mine", project), ("fin_denied", seen), ("fin_hidden", other)):
        _seed_finding(hub, finding_id, owner)
    proposal = _proposal(hub, admin, project)
    linked = {"title": "t", "class": "c", "body": "b"}

    def answers(path: str, body: dict[str, Any], third: str, headers: dict[str, str]) -> list[tuple[int, str]]:
        """The refusals of a batch that names ``third`` last and first, with its id left out."""
        orders = (["fin_mine", "fin_denied", third], [third, "fin_denied", "fin_mine"])
        key = "findings" if "proposals" in path else "finding_ids"
        sent = [hub.client.post(path, json={**body, key: order}, headers=headers) for order in orders]
        return [(answer.status_code, answer.text.replace(third, "<third>")) for answer in sent]

    for path, body, status in (
        ("/api/findings/resolve", {"note": "n"}, 404),
        ("/api/findings/supersede", {"note": "n", "superseded_by": "fin_mine"}, 404),
        (f"/api/projects/{project}/garden-proposals", linked, 422),
        (f"/api/garden-proposals/{proposal}/attach", {}, 422),
    ):
        hidden = answers(path, body, "fin_hidden", triager)
        assert hidden == answers(path, body, "fin_nowhere", triager)
        assert [code for code, _ in hidden] == [status, status], (path, hidden)

    both = hub.client.post(
        f"/api/projects/{project}/garden-proposals",
        json={**linked, "findings": ["fin_nowhere", "fin_hidden"]},
        headers=triager,
    )
    assert _ok(both, 422)["detail"] == "unknown finding id(s): fin_hidden, fin_nowhere"


def test_a_project_member_sees_another_projects_records_as_missing_and_lists_narrowed(
    hub: HubHarness, admin: dict[str, str]
) -> None:
    project = default_project(hub.engine)
    beta = seed_project(hub.engine, "beta")
    member = seed_member_with(hub, "dev", {project: builtin_role(hub, Role.CONTRIBUTOR)})
    _seed_finding(hub, "fin_mine", project)
    _seed_finding(hub, "fin_theirs", beta)
    mine, theirs = _proposal(hub, admin, project), _proposal(hub, admin, beta)

    missing_finding = _ok(hub.client.get("/api/findings/fin_nowhere", headers=admin), 404)
    assert _ok(hub.client.get("/api/findings/fin_theirs", headers=member), 404)["type"] == missing_finding["type"]
    assert (
        _ok(hub.client.get(f"/api/garden-proposals/{theirs}", headers=member), 404)["type"]
        == _ok(hub.client.get("/api/garden-proposals/gp_nowhere", headers=admin), 404)["type"]
    )
    assert [f["finding_id"] for f in _ok(hub.client.get("/api/findings", headers=member))["findings"]] == ["fin_mine"]
    assert [p["proposal_id"] for p in _ok(hub.client.get("/api/garden-proposals", headers=member))["proposals"]] == [
        mine
    ]
    assert hub.client.get("/api/projects/beta/findings", headers=member).status_code == 404
    assert hub.client.get("/api/findings", params={"project": "beta"}, headers=member).status_code == 422
    assert len(_ok(hub.client.get("/api/findings", headers=admin))["findings"]) == 2


def test_a_builtin_role_answers_as_before(hub: HubHarness, admin: dict[str, str]) -> None:
    guest = _signed_in(hub, "visitor", Role.GUEST)
    project = default_project(hub.engine)
    _seed_finding(hub, "fin_1", project)
    cadence = _cadence(hub, admin, project)

    _refused(
        hub.client.post("/api/findings/resolve", json={"finding_ids": ["fin_1"], "note": "n"}, headers=guest),
        Permission.GARDEN_TRIAGE,
        "project",
    )
    _refused(
        hub.client.patch(f"/api/cadences/{cadence}", json={"name": "x"}, headers=guest),
        Permission.CADENCE_EDIT,
        "project",
    )
    assert hub.client.get("/api/findings/fin_nowhere", headers=admin).status_code == 404
    assert hub.client.patch("/api/cadences/cad_nowhere", json={"name": "x"}, headers=admin).status_code == 404
    assert hub.client.get("/api/routines/rtn_nowhere", headers=admin).status_code == 404
    assert (
        hub.client.post("/api/garden-proposals/gp_nowhere/pass", json={"reason": "r"}, headers=admin).status_code == 404
    )
