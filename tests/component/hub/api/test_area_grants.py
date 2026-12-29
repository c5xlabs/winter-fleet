"""A project manager can grant and use access within that project alone."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.reach_seeds import builtin_role, seed_member_with
from tests.support.scaffolding import (
    HubHarness,
    build_hub,
    ensure_fixture_credential,
    ensure_fixture_forge,
    fixture_work_source,
    seed_project,
    seed_session,
    seed_user,
)
from winter_fleet.auth_core import Role
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.wire.flags import FLAG_OFF
from winter_fleet.wire.user import MEMBER_NOT_FOUND


def _hub(tmp_path: Path, *, enabled: bool) -> HubHarness:
    flags = resolve_flags(FLAG_REGISTRY, "hub", {"project-access": enabled}).flags
    hub = build_hub(tmp_path, auth_mode="oauth", flags=flags)
    seed_project(hub.engine, "winter")
    seed_project(hub.engine, "blizzard")
    return hub


@pytest.fixture
def hub(tmp_path: Path) -> HubHarness:
    return _hub(tmp_path, enabled=True)


@pytest.fixture
def owner(hub: HubHarness) -> dict[str, str]:
    user = seed_user(hub, username="owner", role=Role.ADMIN)
    return {"Authorization": f"Bearer {seed_session(hub, user)}"}


@pytest.fixture
def manager(hub: HubHarness, owner: dict[str, str]) -> dict[str, str]:
    user = seed_user(hub, username="ada", role=Role.GUEST)
    hub.clock.advance(timedelta(seconds=1))
    response = hub.client.put(
        f"/api/members/{user.user_id}/grants/blizzard", headers=owner, json={"role_id": builtin_role(hub, Role.ADMIN)}
    )
    assert response.status_code == 200, response.text
    assert response.json()["role"] == "guest"
    return {"Authorization": f"Bearer {seed_session(hub, user)}"}


def test_project_admin_keeps_guest_access_elsewhere(hub: HubHarness, manager: dict[str, str]) -> None:
    edit = {"description": "Updated"}
    changed = hub.client.patch("/api/projects/blizzard", headers=manager, json=edit)
    assert changed.status_code == 200, changed.text
    assert changed.json()["description"] == "Updated"
    assert hub.client.get("/api/projects/winter", headers=manager).status_code == 200
    assert hub.client.patch("/api/projects/winter", headers=manager, json=edit).status_code == 403


def test_revoking_the_only_grant_keeps_the_member(hub: HubHarness, owner: dict[str, str]) -> None:
    worker = seed_member_with(hub, "grace", {})
    hub.clock.advance(timedelta(minutes=1))
    path = "/api/members/grace/grants/winter"
    granted = hub.client.put(path, headers=owner, json={"role_id": builtin_role(hub, Role.ADMIN)})
    assert granted.status_code == 200, granted.text
    assert granted.json()["role"] == "pending"
    edit = {"description": "Winter only"}
    assert hub.client.patch("/api/projects/winter", headers=worker, json=edit).status_code == 200
    assert hub.client.get("/api/projects/blizzard", headers=worker).status_code == 404

    hub.clock.advance(timedelta(seconds=1))
    assert hub.client.delete(path, headers=owner).status_code == 204
    members = hub.client.get("/api/members", headers=owner).json()
    assert [m["grants"] for m in members if m["username"] == "grace"] == [[]]
    assert hub.client.get("/api/projects/winter", headers=worker).status_code == 403


def test_exact_username_grants_only_in_the_managed_project(hub: HubHarness, manager: dict[str, str]) -> None:
    guest = seed_user(hub, username="grace", role=Role.GUEST)
    seed_user(hub, username="stranger", role=Role.PENDING)
    body = {"role_id": builtin_role(hub, Role.CONTRIBUTOR)}
    for name in ("grac", "stranger"):
        missing = hub.client.put(f"/api/members/{name}/grants/blizzard", headers=manager, json=body)
        assert missing.status_code == 404
        assert missing.json()["type"] == MEMBER_NOT_FOUND
    for area in ("tenant", "winter"):
        path = f"/api/members/grace/grants/{area}"
        assert hub.client.put(path, headers=manager, json=body).status_code == 403
        assert hub.client.delete(path, headers=manager).status_code == 403
    role = {"role": "contributor"}
    assert hub.client.put(f"/api/members/{guest.user_id}", headers=manager, json=role).status_code == 403
    assert hub.client.post(f"/api/users/{guest.user_id}/role", headers=manager, json=role).status_code == 403

    granted = hub.client.put("/api/members/grace/grants/blizzard", headers=manager, json=body)
    assert granted.status_code == 200, granted.text
    assert granted.json()["user_id"] == guest.user_id
    [grant] = granted.json()["grants"]
    assert grant["role"]["role_id"] == body["role_id"]
    assert grant["area"]["slug"] == "blizzard"


@pytest.mark.parametrize("route", ["members", "users"])
def test_listing_project_filter_distinguishes_visible_from_hidden_projects(
    hub: HubHarness, manager: dict[str, str], route: str
) -> None:
    local = seed_project(hub.engine, "local")
    limited = seed_member_with(hub, "limited", {local: builtin_role(hub, Role.ADMIN)})
    url = f"/api/{route}?project="
    assert hub.client.get(url + "local", headers=limited).status_code == 200
    assert hub.client.get(url + "winter", headers=manager).status_code == 403
    missing = hub.client.get(url + "private", headers=limited)
    seed_project(hub.engine, "private")
    hidden = hub.client.get(url + "private", headers=limited)
    assert hidden.status_code == missing.status_code == 404
    assert hidden.json() == missing.json()


def test_manager_lists_only_local_grants_and_their_holders(hub: HubHarness, manager: dict[str, str]) -> None:
    other = seed_project(hub.engine, "other")
    seed_member_with(hub, "outside", {other: builtin_role(hub, Role.ADMIN)})
    seed_member_with(hub, "grace", {other: builtin_role(hub, Role.GUEST)})
    hub.clock.advance(timedelta(minutes=1))
    contributor = builtin_role(hub, Role.CONTRIBUTOR)
    path = "/api/members/grace/grants/blizzard"
    assert hub.client.put(path, headers=manager, json={"role_id": contributor}).status_code == 200
    for url in ("/api/members", "/api/members?project=blizzard"):
        listed = hub.client.get(url, headers=manager)
        assert listed.status_code == 200, listed.text
        members = {m["username"]: m for m in listed.json()}
        assert set(members) == {"ada", "grace"}
        for member in members.values():
            [grant] = member["grants"]
            assert grant["area"]["slug"] == "blizzard"
            assert member["removable"] is False
        [local] = members["grace"]["grants"]
        assert local["role"]["role_id"] == contributor
        assert builtin_role(hub, Role.GUEST) in local["assignable_role_ids"]
        assert local["revocable"] is True
        assert members["ada"]["grants"][0]["revocable"] is False
    hub.clock.advance(timedelta(seconds=1))
    assert hub.client.delete(path, headers=manager).status_code == 204
    assert [m["username"] for m in hub.client.get("/api/members", headers=manager).json()] == ["ada"]


def test_tenant_slug_requires_the_project_id(hub: HubHarness) -> None:
    project = seed_project(hub.engine, "tenant")
    manager = seed_member_with(hub, "ada", {project: builtin_role(hub, Role.ADMIN)})
    seed_user(hub, username="grace", role=Role.GUEST)
    body = {"role_id": builtin_role(hub, Role.CONTRIBUTOR)}
    path = "/api/members/grace/grants"
    assert hub.client.put(f"{path}/tenant", headers=manager, json=body).status_code == 403
    assert hub.client.delete(f"{path}/tenant", headers=manager).status_code == 403
    granted = hub.client.put(f"{path}/{project}", headers=manager, json=body)
    assert granted.status_code == 200, granted.text
    [grant] = granted.json()["grants"]
    assert grant["area"]["project_id"] == project


def test_member_put_accepts_a_tenant_role_id(hub: HubHarness, owner: dict[str, str]) -> None:
    guest = seed_user(hub, username="grace", role=Role.GUEST)
    hub.clock.advance(timedelta(seconds=1))
    role = builtin_role(hub, Role.CONTRIBUTOR)
    changed = hub.client.put(f"/api/members/{guest.user_id}", headers=owner, json={"role": role})
    assert changed.status_code == 200, changed.text
    assert changed.json()["role"] == "contributor"
    [grant] = changed.json()["grants"]
    assert grant["area"]["kind"] == "tenant"
    assert grant["role"]["role_id"] == role


def test_revoking_tenant_access_preserves_project_access_and_membership(hub: HubHarness, owner: dict[str, str]) -> None:
    project = seed_project(hub.engine, "local")
    worker = seed_member_with(hub, "ada", {project: builtin_role(hub, Role.ADMIN)})
    hub.clock.advance(timedelta(minutes=1))
    path = "/api/members/ada/grants/tenant"
    role = builtin_role(hub, Role.GUEST)
    assert hub.client.put(path, headers=owner, json={"role_id": role}).status_code == 200
    assert hub.client.get("/api/projects/winter", headers=worker).status_code == 200
    assert hub.client.delete(path, headers=owner).status_code == 204
    assert hub.client.get("/api/projects/winter", headers=worker).status_code == 404
    assert hub.client.get("/api/projects/local", headers=worker).status_code == 200
    listed = hub.client.get("/api/users", headers=worker)
    assert [m["username"] for m in listed.json()] == ["ada"]
    restored = hub.client.post("/api/users/ada/role", headers=owner, json={"role": role})
    assert restored.status_code == 200, restored.text
    assert restored.json()["role"] == "guest"


def test_flag_off_hides_mutations_but_honours_existing_grants(tmp_path: Path) -> None:
    enabled = _hub(tmp_path, enabled=True)
    owner = seed_member_with(enabled, "owner", {None: builtin_role(enabled, Role.ADMIN)})
    seed_project(enabled.engine, "local")
    manager = seed_member_with(enabled, "ada", {})
    path = "/api/members/ada/grants/local"
    role = builtin_role(enabled, Role.ADMIN)
    enabled.clock.advance(timedelta(minutes=1))
    granted = enabled.client.put(path, headers=owner, json={"role_id": role})
    assert granted.status_code == 200, granted.text
    hub = build_hub(tmp_path, auth_mode="oauth")
    for route in ("members", "users"):
        for headers, names in ((owner, {"owner", "ada"}), (manager, {"ada"})):
            response = hub.client.get(f"/api/{route}?project=missing", headers=headers)
            assert response.status_code == 200, response.text
            assert {member["username"] for member in response.json()} == names
    assert hub.client.post("/api/users/ada/role", headers=owner, json={"role": role}).status_code == 404
    listed = hub.client.get("/api/members", headers=owner).json()
    assert all(not member["grants"] and not member["removable"] for member in listed)
    issued = hub.client.post("/api/invitations", headers=owner, json={"email": "ivy@example.com", "role": "guest"})
    assert issued.status_code == 201, issued.text
    assert issued.json()["invitation"]["role_id"] is None
    for response in (
        hub.client.put(path, headers=owner, json={"role_id": builtin_role(hub, Role.GUEST)}),
        hub.client.delete(path, headers=owner),
        hub.client.patch("/api/invitations/unknown", headers=owner, json={"role_id": role}),
    ):
        assert response.status_code == 404, response.text
        assert (response.json()["type"], response.json()["flag"]) == (FLAG_OFF, "project-access")
    changed = hub.client.patch("/api/projects/local", headers=manager, json={"description": "Still allowed"})
    assert changed.status_code == 200, changed.text


def test_manager_edits_a_link_but_cannot_add_one_or_change_tenant_records(
    hub: HubHarness, manager: dict[str, str], owner: dict[str, str]
) -> None:
    client = hub.client
    client.headers.update(owner)
    forge = ensure_fixture_forge(client, "https://api.github.com")
    credential = ensure_fixture_credential(client, forge)
    for slug in ("linked", "unlinked"):
        repo = {"slug": slug, "forge": forge, "owner": "acme", "repo": slug, "credential": credential}
        created = client.post("/api/repositories", json={**repo, "base_branch": "main"})
        assert created.status_code == 201, created.text
    links = "/api/projects/blizzard/repository-links"
    assert client.put(f"{links}/linked").status_code == 200
    del client.headers["Authorization"]

    branch = {"base_branch": "stable"}
    edited = client.patch(f"{links}/linked", headers=manager, json=branch)
    assert edited.status_code == 200, edited.text
    assert edited.json()["effective_base_branch"] == "stable"
    refused = client.put(f"{links}/unlinked", headers=manager)
    absent = client.put(f"{links}/missing", headers=manager)
    assert refused.status_code == absent.status_code == 403
    assert refused.json() | {"instance": ""} == absent.json() | {"instance": ""}
    assert client.patch("/api/repositories/linked", headers=manager, json=branch).status_code == 403
    source = fixture_work_source("acme", "acme/widgets", forge)
    assert client.post("/api/work-sources", headers=manager, json=source).status_code == 403
