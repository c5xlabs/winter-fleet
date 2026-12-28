"""The rules of granting through the member, invitation and deprecated user routes, for reaches no built-in role gives:
nobody removes, changes or invites past the verbs they hold, and the choices a view offers say so."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx2
import pytest
import sqlalchemy as sa

from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.reach_seeds import builtin_role, seed_member_with, seed_role
from tests.support.scaffolding import (
    HubHarness,
    build_hub,
    default_project,
    default_tenant,
    seed_hub_admin,
    seed_invitation,
    seed_project,
    seed_session,
    seed_user,
)
from winter_fleet.auth_core import Permission, Role
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.hub.api.auth_session import TENANT_HEADER
from winter_fleet.hub.auth.internal.grant_repository import TenantGrants
from winter_fleet.hub.auth.internal.membership_repository import MembershipRepository
from winter_fleet.hub.auth.models import User
from winter_fleet.hub.auth.reach import TENANT_VERBS
from winter_fleet.hub.store import schema
from winter_fleet.wire.flags import FLAG_OFF


@pytest.fixture
def hub(tmp_path: Path) -> HubHarness:
    return build_hub(tmp_path, auth_mode="oauth")


@pytest.fixture
def ada(hub: HubHarness) -> User:
    seed_user(hub, username="alan", role=Role.ADMIN)
    return seed_user(hub, username="ada", role=Role.ADMIN)


@pytest.fixture
def manager(hub: HubHarness) -> dict[str, str]:
    """Holds ``user:manage`` across the tenant, and of the rest of an admin's verbs only ``fleet:view``."""
    role = seed_role(hub, [Permission.USER_MANAGE, Permission.FLEET_VIEW])
    return seed_member_with(hub, "manager", {None: role})


def _facts(hub: HubHarness) -> tuple[int, ...]:
    tables = (schema.membership_facts, schema.grant_facts, schema.invitations, schema.invitation_facts)
    with hub.engine.connect() as conn:
        return tuple(
            conn.execute(sa.text(f"SELECT count(*) FROM {table.name}")).scalar_one()  # A census across tenants.
            for table in tables
        )


def _lacks(resp: Any, verb: Permission, area: str = "tenant") -> None:
    assert resp.status_code == 403, resp.text
    body = resp.json()
    assert (body["type"], body["verb"], body["area"]) == ("urn:blizzard:problem:permission-required", verb, area)


def test_a_manager_without_graph_edit_changes_and_removes_no_admin(
    hub: HubHarness, ada: User, manager: dict[str, str]
) -> None:
    before = _facts(hub)

    # The first verb by name an admin holds and the manager does not.
    for resp in (
        hub.client.delete(f"/api/members/{ada.user_id}", headers=manager),
        hub.client.put(f"/api/members/{ada.user_id}", json={"role": "guest"}, headers=manager),
        hub.client.post(f"/api/users/{ada.user_id}/role", json={"role": "pending"}, headers=manager),
    ):
        _lacks(resp, Permission.ANALYTICS_ADMIN)

    assert _facts(hub) == before


def test_lacking_graph_edit_alone_is_enough_to_be_refused_an_admins_removal(hub: HubHarness, ada: User) -> None:
    almost = seed_member_with(hub, "almost", {None: seed_role(hub, TENANT_VERBS - {Permission.GRAPH_EDIT})})

    _lacks(hub.client.delete(f"/api/members/{ada.user_id}", headers=almost), Permission.GRAPH_EDIT)


def test_a_manager_grants_removes_and_invites_within_their_reach_alone(
    hub: HubHarness, manager: dict[str, str]
) -> None:
    grace = seed_user(hub, username="grace", role=Role.GUEST)
    admin_invitation, _ = seed_invitation(hub.engine, default_tenant(hub.engine), "a@example.com", Role.ADMIN)
    before = _facts(hub)

    invite = {"email": "new@example.com", "role": "contributor"}
    _lacks(hub.client.post("/api/invitations", json=invite, headers=manager), Permission.CHUNK_CONTROL)
    _lacks(
        hub.client.post(f"/api/invitations/{admin_invitation}/revocations", headers=manager),
        Permission.ANALYTICS_ADMIN,
    )
    put = hub.client.put(f"/api/members/{grace.user_id}", json={"role": "contributor"}, headers=manager)
    _lacks(put, Permission.CHUNK_CONTROL)
    assert _facts(hub) == before

    issued = hub.client.post("/api/invitations", json={**invite, "role": "guest"}, headers=manager)
    assert issued.status_code == 201, issued.text
    revocations = f"/api/invitations/{issued.json()['invitation']['invitation_id']}/revocations"
    assert hub.client.post(revocations, headers=manager).status_code == 201
    assert hub.client.delete(f"/api/members/{grace.user_id}", headers=manager).status_code == 204


def test_a_member_holding_more_in_one_project_is_removed_by_nobody_lacking_it(
    hub: HubHarness, manager: dict[str, str]
) -> None:
    seed_member_with(
        hub, "worker", {None: builtin_role(hub, Role.GUEST), default_project(hub.engine): builtin_role(hub, Role.ADMIN)}
    )
    listed = {m["username"]: m for m in hub.client.get("/api/members", headers=manager).json()}

    removed = hub.client.delete(f"/api/members/{listed['worker']['user_id']}", headers=manager)

    _lacks(removed, Permission.CADENCE_EDIT, "default")
    # Their tenant-wide grant is within the manager's reach, and changing it touches no project's.
    assert (listed["worker"]["assignable_roles"], listed["worker"]["revocable"]) == (["guest"], False)


def test_both_listings_offer_a_manager_only_what_the_routes_allow(
    hub: HubHarness, ada: User, manager: dict[str, str]
) -> None:
    seed_user(hub, username="grace", role=Role.GUEST)

    members = {m["username"]: m for m in hub.client.get("/api/members", headers=manager).json()}
    users = {u["username"]: u for u in hub.client.get("/api/users", headers=manager).json()}

    assert {n: (m["assignable_roles"], m["revocable"]) for n, m in members.items()} == {
        "ada": ([], False),
        "alan": ([], False),
        "grace": (["guest"], True),
        "manager": ([], False),
    }
    assert {n: u["assignable_roles"] for n, u in users.items()} == {
        "ada": [],
        "alan": [],
        "grace": ["pending", "guest"],
        "manager": [],
    }


def test_an_admin_of_every_project_invites_and_removes_nobody(hub: HubHarness) -> None:
    admin = builtin_role(hub, Role.ADMIN)
    projects = (default_project(hub.engine), seed_project(hub.engine, "beta"))
    headers = seed_member_with(hub, "projects-admin", dict.fromkeys(projects, admin))
    grace = seed_user(hub, username="grace", role=Role.GUEST)
    before = _facts(hub)

    invite = {"email": "new@example.com", "role": "guest"}
    _lacks(hub.client.post("/api/invitations", json=invite, headers=headers), Permission.USER_MANAGE)
    _lacks(hub.client.delete(f"/api/members/{grace.user_id}", headers=headers), Permission.USER_MANAGE)
    assert _facts(hub) == before


@pytest.mark.parametrize("role", [Role.GUEST, Role.CONTRIBUTOR, Role.ADMIN])
def test_a_hub_administrator_grants_and_invites_into_any_role_of_a_tenant_with_no_admin(
    hub: HubHarness, role: Role
) -> None:
    other = hub.add_tenant("other")
    root = seed_user(hub, username="root", role=Role.PENDING)
    seed_hub_admin(hub.engine, root.user_id)
    grace = seed_user(hub, username="grace", role=Role.PENDING)
    headers = {"Cookie": f"bz_session={seed_session(hub, root)}", TENANT_HEADER: other.tenant}

    granted = hub.client.put(f"/api/members/{grace.user_id}", json={"role": role.value}, headers=headers)
    invited = hub.client.post("/api/invitations", json={"email": "a@example.com", "role": role.value}, headers=headers)

    assert granted.status_code == 200, granted.text
    assert invited.status_code == 201, invited.text
    assert hub.resolve_hub(MembershipRepository).role_in(other.tenant, grace.user_id) is role


def _access_hub(tmp_path: Path, *, on: bool) -> tuple[HubHarness, dict[str, str], User]:
    flags = resolve_flags(FLAG_REGISTRY, "hub", {"project-access": on}).flags
    hub = build_hub(tmp_path, auth_mode="oauth", flags=flags)
    admin = seed_user(hub, username="admin", role=Role.ADMIN)
    guest = seed_user(hub, username="guest", role=Role.GUEST)
    return hub, {"Cookie": f"bz_session={seed_session(hub, admin)}"}, guest


@pytest.mark.parametrize("on", [False, True])
def test_scoped_requests_never_grant_tenant_wide_access(tmp_path: Path, *, on: bool) -> None:
    hub, headers, guest = _access_hub(tmp_path, on=on)
    role_id = builtin_role(hub, Role.ADMIN)
    before = _facts(hub)
    for grant in (
        {"role": "admin", "project_id": default_project(hub.engine)},
        {"role": "admin", "role_id": role_id},
        {"role": "admin", "role_id": None},
        {"role": "admin", "project_id": None},
        {"role_id": role_id},
        {"role": role_id},
    ):
        responses: list[httpx2.Response] = []
        if not on:
            responses.append(
                hub.client.post("/api/invitations", json={"email": "new@example.com", **grant}, headers=headers)
            )
        if not on or grant != {"role": role_id}:
            responses.append(hub.client.put(f"/api/members/{guest.user_id}", json=grant, headers=headers))
        for response in responses:
            assert response.status_code == (422 if on else 404), response.text
            if on:
                assert response.json()["type"] == "urn:blizzard:problem:grant-refused"
            else:
                assert (response.json()["type"], response.json()["flag"]) == (FLAG_OFF, "project-access")
    assert _facts(hub) == before


def test_invitation_requires_exactly_one_role(tmp_path: Path) -> None:
    hub, headers, _ = _access_hub(tmp_path, on=True)
    before = _facts(hub)
    for fields in ({}, {"role": "guest", "role_id": builtin_role(hub, Role.ADMIN)}):
        response = hub.client.post("/api/invitations", json={"email": "new@example.com", **fields}, headers=headers)
        assert response.status_code == 422, response.text
    assert _facts(hub) == before


def test_a_manager_cannot_issue_edit_or_revoke_beyond_their_project_reach(tmp_path: Path) -> None:
    hub, admin, _ = _access_hub(tmp_path, on=True)
    limited = seed_role(hub, [Permission.USER_MANAGE, Permission.FLEET_VIEW])
    manager = seed_member_with(hub, "manager", {None: limited})
    area = {"email": "new@example.com", "project_id": default_project(hub.engine)}
    stronger = {"role_id": seed_role(hub, [Permission.FLEET_VIEW, Permission.CHUNK_CONTROL])}
    live = hub.client.post("/api/invitations", json={**area, "role": "guest"}, headers=manager)
    assert live.status_code == 201, live.text
    path = f"/api/invitations/{live.json()['invitation']['invitation_id']}"
    before = _facts(hub)
    issued = hub.client.post("/api/invitations", json={**area, **stronger}, headers=manager)
    _lacks(issued, Permission.CHUNK_CONTROL, "default")
    _lacks(hub.client.patch(path, json=stronger, headers=manager), Permission.CHUNK_CONTROL, "default")
    assert _facts(hub) == before
    assert hub.client.get("/api/invitations", headers=admin).json()["invitations"] == [live.json()["invitation"]]
    assert hub.client.patch(path, json=stronger, headers=admin).status_code == 200
    before = _facts(hub)
    invitations = hub.client.get("/api/invitations", headers=admin).json()["invitations"]
    weaker = {"role_id": builtin_role(hub, Role.GUEST)}
    _lacks(hub.client.patch(path, json=weaker, headers=manager), Permission.CHUNK_CONTROL, "default")
    _lacks(hub.client.post(f"{path}/revocations", headers=manager), Permission.CHUNK_CONTROL, "default")
    assert _facts(hub) == before
    assert hub.client.get("/api/invitations", headers=admin).json()["invitations"] == invitations


def test_released_contributor_spelling_still_grants_the_renamed_role(tmp_path: Path) -> None:
    hub, headers, guest = _access_hub(tmp_path, on=True)
    role_id = builtin_role(hub, Role.CONTRIBUTOR)
    renamed = hub.client.patch(f"/api/roles/{role_id}", json={"name": "gardener"}, headers={**headers, "If-Match": "1"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "gardener"

    granted = hub.client.put(f"/api/members/{guest.user_id}", json={"role": "contributor"}, headers=headers)
    invited = hub.client.post(
        "/api/invitations", json={"email": "new@example.com", "role": "contributor"}, headers=headers
    )
    assert granted.status_code == 200, granted.text
    assert granted.json()["role"] == "contributor"
    assert invited.status_code == 201, invited.text
    assert invited.json()["invitation"]["role"] == "contributor"
    held = hub.resolve_hub(TenantGrants).grants_of(default_tenant(hub.engine), guest.user_id)
    assert [(g.role.role_id, g.role.name) for g in held] == [(role_id, "gardener")]
