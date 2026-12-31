"""Roles and automation identities through a signed-in hub, including the reach a change invalidates."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError

from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.reach_seeds import builtin_role, seed_member_with, seed_role
from tests.support.scaffolding import (
    HubHarness,
    build_hub,
    default_project,
    hub_scoped,
    ingest,
    seed_defined_role,
    seed_grant,
    seed_membership,
    seed_project,
    seed_session,
    seed_user,
)
from winter_fleet.auth_core import Permission, Role
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.hub.api.auth_session import TENANT_HEADER
from winter_fleet.hub.auth.automation import IdentityUse, IdentityUses
from winter_fleet.hub.auth.models import User
from winter_fleet.hub.auth.reach import Principal
from winter_fleet.hub.auth.roles import TenantRoles
from winter_fleet.hub.domain.cadence.ports import IReadCadenceRepository
from winter_fleet.hub.domain.chunk.ports.record import IReadChunkRecordRepository
from winter_fleet.hub.store import schema
from winter_fleet.hub.tenancy import TenantId
from winter_fleet.wire.access import ROLE_IN_USE, ROLE_MOVE_REFUSED, ROLE_NOT_FOUND
from winter_fleet.wire.flags import FLAG_OFF

_ROLES = "/api/roles"
_IDENTITIES = "/api/identities"
_VIEW = Permission.FLEET_VIEW
_EDIT = Permission.GRAPH_EDIT
_MANAGE = Permission.USER_MANAGE


@pytest.fixture
def hub(tmp_path: Path) -> HubHarness:
    flags = resolve_flags(FLAG_REGISTRY, "hub", {"project-access": True, "access-keys": True}).flags
    return build_hub(tmp_path, auth_mode="oauth", flags=flags)


@pytest.fixture
def ada(hub: HubHarness) -> User:
    return seed_user(hub, username="ada", role=Role.ADMIN)


def _session(hub: HubHarness, user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {seed_session(hub, user)}"}


@pytest.fixture
def admin(hub: HubHarness, ada: User) -> dict[str, str]:
    return _session(hub, ada)


def _list(hub: HubHarness, path: str, headers: dict[str, str]) -> list[dict[str, Any]]:
    response = hub.client.get(path, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_grant_options_follow_management_not_fleet_visibility(hub: HubHarness) -> None:
    winter = seed_project(hub.engine, "winter")
    other = seed_project(hub.engine, "other")
    manage = seed_role(hub, [_MANAGE])
    view = seed_role(hub, [_VIEW])
    manager = seed_member_with(hub, "manager", {winter: manage})
    mixed = seed_member_with(hub, "mixed", {winter: manage, other: view})
    viewer = seed_member_with(hub, "viewer", {other: view})

    for headers in (manager, mixed):
        [choice] = _list(hub, f"{_ROLES}/projects", headers)
        assert choice["project_id"] == winter
        assert set(choice) == {"project_id", "slug", "name"}
        assert _list(hub, f"{_ROLES}/verbs", headers) == _list(hub, "/api/verbs", viewer)
    for resource in ("projects", "verbs"):
        assert hub.client.get(f"{_ROLES}/{resource}", headers=viewer).status_code == 403
        assert hub.client.get(f"/api/{resource}", headers=manager).status_code == 403
    assert [p["project_id"] for p in hub.client.get("/api/projects", headers=mixed).json()["projects"]] == [other]


def _acts(hub: HubHarness, subject: str, user: User) -> list[str]:
    acts = schema.acts.c
    with hub.engine.connect() as conn:
        rows = conn.execute(
            hub_scoped(
                sa.select(acts.subject_name, acts.user_id, acts.verb, acts.via)
                .where(acts.tenant_id == hub.tenant, acts.subject_id == subject)
                .order_by(acts.at, acts.act_id)
            )
        ).all()
    assert all((row.user_id, row.verb, row.via) == (user.user_id, _MANAGE, "session") for row in rows)
    return [row.subject_name for row in rows]


def _identity(hub: HubHarness, headers: dict[str, str], name: str, role: str, project: str | None) -> dict[str, Any]:
    area = {"kind": "tenant"} if project is None else {"kind": "project", "project_id": project}
    response = hub.client.post(_IDENTITIES, headers=headers, json={"name": name, "role_id": role, "area": area})
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["grant"]["role"]["role_id"] == role
    assert body["grant"]["area"].items() >= area.items()
    return body


@pytest.mark.parametrize("path", [_ROLES, _IDENTITIES])
def test_failed_act_rolls_back_creation(hub: HubHarness, admin: dict[str, str], path: str) -> None:
    def act_count() -> int:
        with hub.engine.connect() as conn:
            return conn.scalar(hub_scoped(sa.select(sa.func.count()).where(schema.acts.c.tenant_id == hub.tenant))) or 0

    acts_before = act_count()
    before = _list(hub, path, admin)
    role = _list(hub, _ROLES, admin)[0]
    payload = (
        {"name": "gardener", "verbs": [_VIEW]}
        if path == _ROLES
        else {"name": "bot", "role_id": role["role_id"], "area": {"kind": "tenant"}}
    )

    def fail_after_act(conn: Any, clauseelement: Any, *args: Any) -> None:
        if isinstance(clauseelement, sa.Insert) and clauseelement.table.name == schema.acts.name:
            raise RuntimeError("act failed")

    event.listen(hub.engine, "after_execute", fail_after_act)
    try:
        with pytest.raises(RuntimeError, match="act failed"):
            hub.client.post(path, headers=admin, json=payload)
    finally:
        event.remove(hub.engine, "after_execute", fail_after_act)
    assert _list(hub, path, admin) == before
    assert act_count() == acts_before


def test_only_role_listing_is_available_by_default(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, auth_mode="oauth")
    admin = _session(hub, seed_user(hub, username="ada", role=Role.ADMIN))
    roles = _list(hub, _ROLES, admin)
    assert {role["builtin"] for role in roles} == {"admin", "guest", "contributor"}
    role = roles[0]
    for response in (
        hub.client.get(f"{_ROLES}/projects", headers=admin),
        hub.client.get(f"{_ROLES}/verbs", headers=admin),
        hub.client.post(_ROLES, headers=admin, json={"name": "gardener", "verbs": [_VIEW]}),
        hub.client.post(f"{_ROLES}/{role['role_id']}/moves", headers=admin, json={"to_role_id": roles[1]["role_id"]}),
        hub.client.delete(f"{_ROLES}/{role['role_id']}", headers=admin),
        hub.client.patch(
            f"{_ROLES}/{role['role_id']}", headers={**admin, "If-Match": str(role["revision"])}, json={"name": "new"}
        ),
        hub.client.get(_IDENTITIES, headers=admin),
        hub.client.get("/api/identity-projects/missing", headers=admin),
        hub.client.post(
            _IDENTITIES, headers=admin, json={"name": "bot", "role_id": role["role_id"], "area": {"kind": "tenant"}}
        ),
        hub.client.patch(f"{_IDENTITIES}/missing", headers=admin, json={"name": "new"}),
        hub.client.delete(f"{_IDENTITIES}/missing", headers=admin),
    ):
        assert response.status_code == 404, response.text
        assert (response.json()["type"], response.json()["flag"]) == (FLAG_OFF, "project-access")
    assert _list(hub, _ROLES, admin) == roles


def test_role_revisions_and_names_at_the_time_of_each_act(hub: HubHarness, ada: User, admin: dict[str, str]) -> None:
    created = hub.client.post(_ROLES, headers=admin, json={"name": "gardener", "verbs": [_VIEW, _EDIT]})
    assert created.status_code == 201, created.text
    role = created.json()
    assert set(role["verbs"]) == {_VIEW, _EDIT}
    path = f"{_ROLES}/{role['role_id']}"
    match = {**admin, "If-Match": str(role["revision"])}
    hub.clock.advance(timedelta(seconds=1))
    changed = hub.client.patch(path, headers=match, json={"name": "keeper", "add": [_MANAGE], "remove": [_EDIT]})
    assert changed.status_code == 200, changed.text
    assert changed.json()["revision"] > role["revision"]
    stale = hub.client.patch(path, headers=match, json={"name": "stale"})
    assert stale.status_code == 409
    assert stale.json()["type"].endswith(":revision-conflict")
    saved = next(r for r in _list(hub, _ROLES, admin) if r["role_id"] == role["role_id"])
    assert (saved["name"], set(saved["verbs"])) == ("keeper", {_VIEW, _MANAGE})
    assert _acts(hub, role["role_id"], ada) == ["gardener", "keeper"]


def test_a_role_change_reaches_only_its_holders_in_this_tenant(hub: HubHarness, admin: dict[str, str]) -> None:
    other = hub.add_tenant("other").tenant
    holder = seed_user(hub, username="lee", role=Role.GUEST)
    seed_membership(hub.engine, other, holder.user_id, Role.GUEST, at=hub.clock.now())
    role = seed_defined_role(hub.engine, hub.tenant, "gardener", [_VIEW, _EDIT])
    twin = seed_defined_role(hub.engine, other, "gardener", [_VIEW, _EDIT])
    for tenant, grant in ((hub.tenant, role), (other, twin)):
        seed_grant(hub.engine, tenant, holder.user_id, None, grant, at=hub.clock.now() + timedelta(seconds=1))
    signed = _session(hub, holder)
    admin = {**admin, TENANT_HEADER: hub.tenant}

    def permissions(tenant: str) -> set[str]:
        response = hub.client.get("/api/me", headers={**signed, TENANT_HEADER: tenant})
        assert response.status_code == 200, response.text
        return set(response.json()["permissions"])

    assert permissions(hub.tenant) == permissions(other) == {_VIEW, _EDIT}
    changed = hub.client.patch(f"{_ROLES}/{role}", headers={**admin, "If-Match": "1"}, json={"remove": [_EDIT]})
    assert changed.status_code == 200, changed.text
    assert permissions(hub.tenant) == {_VIEW}
    assert permissions(other) == {_VIEW, _EDIT}


def _key(hub: HubHarness, headers: dict[str, str], role: str, name: str, project: str | None = None) -> str:
    area = {"kind": "tenant"} if project is None else {"kind": "project", "project_id": project}
    body = {"name": name, "expires_in_days": 1, "acts_as": {"kind": "person", "role_id": role, "area": area}}
    response = hub.client.post("/api/keys", headers=headers, json=body)
    assert response.status_code == 201, response.text
    return response.json()["key"]["key_id"]


def test_live_keys_block_removal_and_move_with_their_areas(hub: HubHarness, admin: dict[str, str]) -> None:
    source = seed_role(hub, [_VIEW])
    target = seed_role(hub, [])
    project = default_project(hub.engine)
    wide = _key(hub, admin, source, "wide")
    local = _key(hub, admin, source, "local", project)
    path = f"{_ROLES}/{source}"
    blocked = hub.client.delete(path, headers=admin)
    assert blocked.status_code == 409
    assert {(h["kind"], h["id"], h["name"]) for h in blocked.json()["holders"]} == {
        ("keys", wide, "wide"),
        ("keys", local, "local"),
    }
    moved = hub.client.post(f"{path}/moves", headers=admin, json={"to_role_id": target})
    assert moved.status_code == 200, moved.text
    assert moved.json()["moved"]["keys"] == 2
    role = next(r for r in _list(hub, _ROLES, admin) if r["role_id"] == target)
    assert {k["id"]: k["area"].get("project_id") for k in role["holders"]["keys"]} == {wide: None, local: project}
    assert hub.client.delete(path, headers=admin).status_code == 204


@pytest.mark.parametrize("change", ["moved", "revoked", "expired"])
def test_move_rechecks_key_after_admission(
    hub: HubHarness, admin: dict[str, str], ada: User, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    manager = seed_role(hub, [_MANAGE, _VIEW])
    source = seed_role(hub, [_VIEW])
    target = seed_role(hub, [])
    holder = _identity(hub, admin, "worker", source, None)
    grant = {"kind": "person", "role_id": manager, "area": {"kind": "tenant"}}
    body = {"name": "manager", "expires_in_days": 1, "acts_as": grant}
    issued = hub.client.post("/api/keys", headers=admin, json=body).json()
    move = TenantRoles.move

    def interleave(
        service: TenantRoles, tenant: TenantId, actor: Principal, role_id: str, to_role_id: str
    ) -> dict[str, int]:
        monkeypatch.setattr(TenantRoles, "move", move)
        if change == "moved":
            path = f"{_ROLES}/{manager}/moves"
            assert hub.client.post(path, headers=admin, json={"to_role_id": target}).status_code == 200
        elif change == "revoked":
            assert hub.client.delete(f"/api/keys/{issued['key']['key_id']}", headers=admin).status_code == 204
        else:
            hub.clock.advance(timedelta(days=1))
        return move(service, tenant, actor, role_id, to_role_id)

    monkeypatch.setattr(TenantRoles, "move", interleave)
    bearer = {"Authorization": f"Bearer {issued['value']}"}
    response = hub.client.post(f"{_ROLES}/{source}/moves", headers=bearer, json={"to_role_id": target})
    assert TenantRoles.move is move
    assert response.status_code == 403, response.text
    role = next(r for r in _list(hub, _ROLES, _session(hub, ada)) if r["role_id"] == source)
    assert [h["id"] for h in role["holders"]["identities"]] == [holder["identity_id"]]


def test_ended_and_expired_keys_release_role(hub: HubHarness, admin: dict[str, str], ada: User) -> None:
    role = seed_role(hub, [_VIEW])
    _key(hub, admin, role, "expired")
    hub.clock.advance(timedelta(days=1))
    fresh = _session(hub, ada)
    ended = _key(hub, fresh, role, "ended")
    assert hub.client.delete(f"/api/keys/{ended}", headers=fresh).status_code == 204
    assert hub.client.delete(f"{_ROLES}/{role}", headers=fresh).status_code == 204


def test_move_preserves_areas_and_frees_the_role(hub: HubHarness, admin: dict[str, str]) -> None:
    winter = seed_project(hub.engine, "winter")
    source = seed_defined_role(hub.engine, hub.tenant, "gardener", [_VIEW])
    target = builtin_role(hub, Role.CONTRIBUTOR)
    member = seed_user(hub, username="lee", role=Role.GUEST)
    seed_grant(hub.engine, hub.tenant, member.user_id, winter, source)
    bot = _identity(hub, admin, "bot", source, None)
    path = f"{_ROLES}/{source}"
    blocked = hub.client.delete(path, headers=admin)
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["type"] == ROLE_IN_USE
    holders = blocked.json()["holders"]
    assert [m["id"] for m in holders if m["kind"] == "members"] == [member.user_id]
    assert [i["id"] for i in holders if i["kind"] == "identities"] == [bot["identity_id"]]

    hub.clock.advance(timedelta(seconds=1))
    moved = hub.client.post(f"{path}/moves", headers=admin, json={"to_role_id": target})
    assert moved.status_code == 200, moved.text
    assert moved.json()["moved"] == {"members": 1, "identities": 1, "invitations": 0, "keys": 0}
    lee = next(m for m in _list(hub, "/api/members", admin) if m["user_id"] == member.user_id)
    assert lee["role"] == "guest"
    [project] = [g for g in lee["grants"] if g["area"]["kind"] == "project"]
    assert (project["area"]["project_id"], project["role"]["role_id"]) == (winter, target)
    [identity] = _list(hub, _IDENTITIES, admin)
    assert identity["grant"]["area"]["kind"] == "tenant"
    assert identity["grant"]["role"]["role_id"] == target
    assert hub.client.delete(path, headers=admin).status_code == 204
    assert source not in {r["role_id"] for r in _list(hub, _ROLES, admin)}


def test_move_reports_every_refusal_without_moving_eligible_holders(hub: HubHarness, admin: dict[str, str]) -> None:
    winter = seed_project(hub.engine, "winter")
    source = seed_role(hub, [_VIEW])
    manager = seed_member_with(hub, "manager", {None: seed_role(hub, [_VIEW, _MANAGE]), winter: source})
    seed_member_with(hub, "senior", {None: builtin_role(hub, Role.ADMIN), winter: source})
    seed_member_with(hub, "junior", {winter: source})
    _identity(hub, admin, "bot", source, winter)
    _key(hub, admin, source, "eligible", winter)
    target = seed_role(hub, [])
    before = _list(hub, _ROLES, admin)
    response = hub.client.post(f"{_ROLES}/{source}/moves", headers=manager, json={"to_role_id": target})
    assert response.status_code == 409, response.text
    assert response.json()["type"] == ROLE_MOVE_REFUSED
    reasons = {h["name"]: h["reason"] for h in response.json()["holders"]}
    assert set(reasons) == {"manager", "senior"}
    assert reasons["manager"] and reasons["senior"] and reasons["manager"] != reasons["senior"]
    assert _list(hub, _ROLES, admin) == before


def test_removed_builtin_stays_reserved_for_released_clients(hub: HubHarness, admin: dict[str, str]) -> None:
    guest = seed_user(hub, username="lee", role=Role.GUEST)
    assert hub.client.delete(f"{_ROLES}/{builtin_role(hub, Role.ADMIN)}", headers=admin).status_code == 403
    assert hub.client.delete(f"{_ROLES}/{builtin_role(hub, Role.CONTRIBUTOR)}", headers=admin).status_code == 204
    refused = hub.client.put(f"/api/members/{guest.user_id}", headers=admin, json={"role": "contributor"})
    assert refused.status_code == 422, refused.text
    assert refused.json()["type"] == ROLE_NOT_FOUND
    taken = hub.client.post(_ROLES, headers=admin, json={"name": "contributor", "verbs": [_VIEW]})
    assert taken.status_code == 422, taken.text


@pytest.mark.parametrize("operation", ["edit", "move"])
def test_role_change_ends_member_identity_and_key_streams(
    hub: HubHarness, admin: dict[str, str], operation: str
) -> None:
    role = seed_defined_role(hub.engine, hub.tenant, "gardener", [_VIEW, _EDIT])
    holder = seed_user(hub, username="lee", role=Role.GUEST)
    seed_grant(hub.engine, hub.tenant, holder.user_id, default_project(hub.engine), role)
    identity = _identity(hub, admin, "bot", role, None)
    hub.clock.advance(timedelta(seconds=1))

    key_id = _key(hub, admin, role, "build")

    async def edit() -> None:
        key = hub.events.subscribe(owner="someone-else", key_id=key_id)
        member = hub.events.subscribe(owner=holder.user_id)
        bot = hub.events.subscribe(owner="someone-else", identity=identity["identity_id"])
        unaffected = hub.events.subscribe(owner="someone-else")
        try:
            if operation == "move":
                target = builtin_role(hub, Role.GUEST)
                response = hub.client.post(f"{_ROLES}/{role}/moves", headers=admin, json={"to_role_id": target})
            else:
                response = hub.client.patch(
                    f"{_ROLES}/{role}", headers={**admin, "If-Match": "1"}, json={"remove": [_EDIT]}
                )
            assert response.status_code == 200, response.text
            await asyncio.sleep(0)  # Run the broker's end callbacks queued by the commit.
            assert key.ended.is_set()
            assert member.ended.is_set()
            assert bot.ended.is_set()
            assert not unaffected.ended.is_set()
        finally:
            for stream in (member, bot, key, unaffected):
                hub.events.unsubscribe(stream)

    asyncio.run(edit())


def test_renaming_a_builtin_does_not_release_its_name(hub: HubHarness, admin: dict[str, str]) -> None:
    guest = next(r for r in _list(hub, _ROLES, admin) if r["builtin"] == "guest")
    response = hub.client.patch(
        f"{_ROLES}/{guest['role_id']}", headers={**admin, "If-Match": str(guest["revision"])}, json={"name": "reader"}
    )
    assert response.status_code == 200, response.text
    refused = hub.client.post(_ROLES, headers=admin, json={"name": "guest", "verbs": [_MANAGE]})
    assert refused.status_code == 422, refused.text
    assert all(role["name"] != "guest" for role in _list(hub, _ROLES, admin))


def test_admin_is_fixed_and_a_manager_cannot_add_or_remove_a_missing_verb(
    hub: HubHarness, admin: dict[str, str]
) -> None:
    manager = seed_member_with(hub, "manager", {None: seed_role(hub, [_MANAGE, _VIEW])})
    roles = {r["builtin"]: r for r in _list(hub, _ROLES, admin)}
    fixed = roles["admin"]
    assert fixed["editable"] == []
    response = hub.client.patch(
        f"{_ROLES}/{fixed['role_id']}", headers={**admin, "If-Match": str(fixed["revision"])}, json={"name": "chief"}
    )
    assert response.status_code == 403
    for field, verbs in (("add", [_VIEW]), ("remove", [_VIEW, _EDIT])):
        role = seed_role(hub, verbs)
        response = hub.client.patch(f"{_ROLES}/{role}", headers={**manager, "If-Match": "1"}, json={field: [_EDIT]})
        assert response.status_code == 403, response.text
        saved = next(r for r in _list(hub, _ROLES, manager) if r["role_id"] == role)
        assert _EDIT not in saved["editable"]
        assert set(saved["verbs"]) == set(verbs)


def test_identity_lifecycle_records_the_person_and_each_name(hub: HubHarness, ada: User, admin: dict[str, str]) -> None:
    project = default_project(hub.engine)
    bot = _identity(hub, admin, "blizzard-gardener", builtin_role(hub, Role.CONTRIBUTOR), project)
    path = f"{_IDENTITIES}/{bot['identity_id']}"
    guest = builtin_role(hub, Role.GUEST)
    hub.clock.advance(timedelta(seconds=1))
    changed = hub.client.patch(path, headers=admin, json={"name": "reader", "role_id": guest})
    assert changed.status_code == 200, changed.text
    assert changed.json()["grant"]["role"]["role_id"] == guest
    assert _list(hub, _IDENTITIES, admin) == [changed.json()]
    role = next(r for r in _list(hub, _ROLES, admin) if r["role_id"] == guest)
    assert [i["id"] for i in role["holders"]["identities"]] == [bot["identity_id"]]
    hub.clock.advance(timedelta(seconds=1))
    assert hub.client.delete(path, headers=admin).status_code == 204
    assert not _list(hub, _IDENTITIES, admin)
    assert _acts(hub, bot["identity_id"], ada) == ["blizzard-gardener", "reader", "reader"]


@pytest.mark.parametrize("operation", ["regrant", "remove"])
def test_identity_change_ends_only_its_streams(hub: HubHarness, admin: dict[str, str], operation: str) -> None:
    role = builtin_role(hub, Role.CONTRIBUTOR)
    bot = _identity(hub, admin, "bot", role, None)
    other = _identity(hub, admin, "other", role, None)
    path = f"{_IDENTITIES}/{bot['identity_id']}"

    async def change() -> None:
        target = hub.events.subscribe(owner="lee", identity=bot["identity_id"])
        unrelated = hub.events.subscribe(owner="lee", identity=other["identity_id"])
        personal = hub.events.subscribe(owner="lee")
        try:
            if operation == "regrant":
                response = hub.client.patch(path, headers=admin, json={"role_id": builtin_role(hub, Role.GUEST)})
                assert response.status_code == 200, response.text
            else:
                response = hub.client.delete(path, headers=admin)
                assert response.status_code == 204, response.text
            await asyncio.sleep(0)  # Run the broker's end callbacks queued by the commit.
            assert target.ended.is_set()
            assert not unrelated.ended.is_set()
            assert not personal.ended.is_set()
        finally:
            for stream in (target, unrelated, personal):
                hub.events.unsubscribe(stream)

    asyncio.run(change())


def test_project_management_is_checked_on_both_grants_and_lists_only_that_project(
    hub: HubHarness, admin: dict[str, str]
) -> None:
    project = default_project(hub.engine)
    other = seed_project(hub.engine, "beta")
    manager = seed_member_with(hub, "manager", {project: seed_role(hub, [_MANAGE, _VIEW])})
    guest = builtin_role(hub, Role.GUEST)
    powerful = builtin_role(hub, Role.ADMIN)
    own = _identity(hub, manager, "reader", guest, project)
    strong = _identity(hub, admin, "strong", powerful, project)
    foreign = _identity(hub, admin, "foreign", guest, other)
    _identity(hub, admin, "wide", guest, None)
    assert {i["name"]: i["usable"] for i in _list(hub, _IDENTITIES, manager)} == {"reader": True, "strong": False}
    assert all(r["holders"] is None for r in _list(hub, _ROLES, manager))
    own_path = f"{_IDENTITIES}/{own['identity_id']}"
    strong_path = f"{_IDENTITIES}/{strong['identity_id']}"
    move = {"area": {"kind": "project", "project_id": other}}
    assert hub.client.patch(own_path, headers=manager, json=move).status_code == 404
    for path, body in ((own_path, {"role_id": powerful}), (strong_path, {"role_id": guest})):
        assert hub.client.patch(path, headers=manager, json=body).status_code == 403
    assert hub.client.delete(strong_path, headers=manager).status_code == 403
    into = {"area": {"kind": "project", "project_id": project}}
    assert hub.client.patch(f"{_IDENTITIES}/{foreign['identity_id']}", headers=manager, json=into).status_code == 404
    contributor = _session(hub, seed_user(hub, username="contributor", role=Role.CONTRIBUTOR))
    assert (
        hub.client.post(
            _IDENTITIES, headers=contributor, json={**into, "role_id": powerful, "name": "another"}
        ).status_code
        == 403
    )
    assert hub.client.patch(strong_path, headers=contributor, json={"name": "another"}).status_code == 403
    moved = hub.client.patch(own_path, headers=admin, json=move)
    assert moved.status_code == 200, moved.text
    assert moved.json()["grant"]["area"]["project_id"] == other
    assert [i["name"] for i in _list(hub, _IDENTITIES, manager)] == ["strong"]


def test_run_as_survives_grouping_and_pins_identity_until_work_ends(hub: HubHarness, admin: dict[str, str]) -> None:
    key = _identity(hub, admin, "reader", builtin_role(hub, Role.GUEST), None)["identity_id"]
    hub.client.headers.update(admin)
    survivor = ingest(hub, [{"source": "default", "ref": "1"}])
    folded = ingest(hub, [{"source": "default", "ref": "2"}])
    records = hub.default_adapter(IReadChunkRecordRepository)
    cadences = hub.default_adapter(IReadCadenceRepository)
    chunks = schema.chunks
    rhythms = schema.cadences
    project = default_project(hub.engine)
    with hub.engine.begin() as conn:
        conn.execute(
            hub_scoped(
                sa.insert(rhythms).values(
                    cadence_id="cad_test",
                    slug="daily",
                    name="Daily",
                    tenant_id=hub.tenant,
                    project_id=project,
                    spacing_minutes=1440,
                    created_at=hub.clock.now(),
                )
            )
        )
    chunk = records.get(survivor)
    cadence = cadences.get("cad_test")
    assert chunk and (chunk.run_as, chunk.run_as_identity_id) == ("builder", None)
    assert cadence and (cadence.run_as, cadence.run_as_identity_id) == ("builder", None)
    for table in (chunks, rhythms):
        with pytest.raises(IntegrityError), hub.engine.begin() as conn:
            conn.execute(hub_scoped(table.update().where(table.c.tenant_id == hub.tenant).values(run_as="identity")))
    with hub.engine.begin() as conn:
        for table, predicate in (
            (chunks, chunks.c.chunk_id.in_([survivor, folded])),
            (rhythms, rhythms.c.cadence_id == "cad_test"),
        ):
            conn.execute(hub_scoped(table.update().where(predicate).values(run_as="identity", run_as_identity_id=key)))
    grouped = hub.client.post(f"/api/chunks/{survivor}/group", json={"merge_chunk_ids": [folded]})
    assert grouped.status_code == 200, grouped.text
    chunk = records.get(survivor)
    cadence = cadences.get("cad_test")
    assert chunk and (chunk.run_as, chunk.run_as_identity_id) == ("identity", key)
    assert cadence and (cadence.run_as, cadence.run_as_identity_id) == ("identity", key)
    path = f"{_IDENTITIES}/{key}"
    blocked = hub.client.delete(path)
    assert blocked.status_code == 409, blocked.text
    assert {u["name"] for u in blocked.json()["users"]} == {survivor, "daily"}
    assert hub.client.post(f"/api/chunks/{survivor}/stop", json={}).status_code == 202
    assert [u["name"] for u in hub.client.delete(path).json()["users"]] == ["daily"]


def test_registered_users_are_named_and_prevent_removal(hub: HubHarness, admin: dict[str, str], ada: User) -> None:
    bot = _identity(hub, admin, "reader", builtin_role(hub, Role.GUEST), None)
    key = bot["identity_id"]
    tenant = hub.tenant
    uses = hub.resolve_hub(IdentityUses)
    first = IdentityUse("key", "key_1", "nightly")
    second = IdentityUse("agent", "agent_1", "gardener")
    uses.register(lambda scope, subjects: {key: [first]} if scope == tenant and key in subjects else {})
    uses.register(lambda scope, subjects: {key: [second]} if scope == tenant and key in subjects else {})
    response = hub.client.delete(f"{_IDENTITIES}/{key}", headers=admin)
    assert response.status_code == 409, response.text
    assert response.json()["type"] == "urn:blizzard:problem:identity-in-use"
    users = response.json()["users"]
    assert {(u["kind"], u["id"], u["name"]) for u in users} == {
        ("key", "key_1", "nightly"),
        ("agent", "agent_1", "gardener"),
    }
    [saved] = _list(hub, _IDENTITIES, admin)
    assert saved["used_by"] == users
    assert not saved["grant"]["revocable"]
    assert _acts(hub, key, ada) == ["reader"]
