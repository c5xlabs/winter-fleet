"""``GET /api/members`` and ``PUT``/``DELETE /api/members/{user_id}`` — a tenant's members, managed in the request's
tenant.

A tenant's admin lists, grants, changes and revokes its members — ``admin`` included — but never their own role, never
a user who is no member (answered exactly as a user that does not exist), and never the tenant's last admin away. A hub
administrator grants and revokes in any tenant under ``membership:grant-any`` without a membership of their own, yet
lists members only through one."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.support.reach_seeds import builtin_role, seed_member_with, seed_role
from tests.support.scaffolding import (
    HubHarness,
    build_hub,
    default_project,
    default_tenant,
    ingest,
    seed_hub_admin,
    seed_membership,
    seed_session,
    seed_user,
)
from tests.support.step_grants import ACCESS_FLAGS, ACTING
from winter_fleet.auth_core import Permission, Role
from winter_fleet.hub.api.auth_session import TENANT_HEADER
from winter_fleet.hub.auth.facts import AuthFactsService
from winter_fleet.hub.auth.internal.membership_repository import MembershipRepository
from winter_fleet.hub.auth.models import User
from winter_fleet.hub.store import schema
from winter_fleet.hub.tenancy import TenantId
from winter_fleet.wire.tenant import TENANT_NOT_FOUND


def _as(hub: HubHarness, user: User, tenant: TenantId | None = None) -> dict[str, str]:
    headers = {"Cookie": f"bz_session={seed_session(hub, user)}"}
    return headers if tenant is None else {**headers, TENANT_HEADER: tenant}


def _hub_admin(hub: HubHarness) -> User:
    """A hub administrator holding no membership anywhere."""
    root = seed_user(hub, username="root", role=Role.PENDING)
    seed_hub_admin(hub.engine, root.user_id)
    return root


def _facts(hub: HubHarness) -> int:
    with hub.engine.connect() as conn:
        return conn.execute(sa.select(sa.func.count()).select_from(schema.membership_facts)).scalar_one()


def test_only_a_tenant_manager_can_choose_who_takes_the_work(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, auth_mode="oauth")
    tenant = default_tenant(hub.engine)
    admin = seed_user(hub, username="ada", role=Role.ADMIN)
    giver = seed_user(hub, username="grace", role=Role.CONTRIBUTOR)
    guest = seed_user(hub, username="guest", role=Role.GUEST)
    root = _as(hub, _hub_admin(hub), tenant)
    headers = _as(hub, admin, tenant)
    hub.client.cookies.set("bz_session", seed_session(hub, giver))
    ingest(hub, [{"source": "default", "ref": "1"}], promote=False)
    hub.client.cookies.clear()
    path = f"/api/members/{giver.user_id}"
    before = _facts(hub)
    for caller, target in ((root, admin), (headers, guest)):
        refused = hub.client.delete(path, params={"hand_to": target.user_id}, headers=caller)
        assert refused.status_code == 403, refused.text
        assert _facts(hub) == before
    assert hub.client.delete(path, headers=root).status_code == 204
    counts = {"chunks": 1, "cadences": 0, "sentinels": 0}
    assert hub.client.get(f"{path}/work", headers=headers).json() == counts
    body = {"from_user_id": giver.user_id, "to_user_id": admin.user_id}
    assert hub.client.post("/api/handovers", json=body, headers=headers).json() == counts


@pytest.mark.parametrize("kind", ["chunk", "cadence", "mixed"])
def test_handover_checks_the_new_persons_hub_permissions(tmp_path: Path, kind: str) -> None:
    hub = build_hub(tmp_path, auth_mode="oauth", flags=ACCESS_FLAGS)
    giver = seed_user(hub, username="giver", role=Role.ADMIN)
    admin = seed_user(hub, username="admin", role=Role.ADMIN)
    root = seed_user(hub, username="root", role=Role.ADMIN)
    seed_hub_admin(hub.engine, root.user_id)
    client = hub.client
    client.cookies.set("bz_session", seed_session(hub, giver))
    assert client.post("/api/graphs", json={"definition_yaml": ACTING}).status_code == 201
    paths: list[str] = []
    if kind == "mixed":
        project = "/api/projects/" + default_project(hub.engine)
        eligible = client.post(project + "/cadences", json={"slug": "nightly", "spacing": "1d"})
        assert eligible.status_code == 201, eligible.text
        paths.append(f"/api/cadences/{eligible.json()['cadence_id']}")
    if kind != "cadence":
        created = client.post("/api/chunks", json={"tokens": ["default:1"], "run_as": {"kind": "person"}})
    else:
        project = "/api/projects/" + default_project(hub.engine)
        routine = {"slug": "sweep", "graph_name": "default", "default_scope_slug": "blizzard"}
        assert client.post(project + "/routines", json=routine).status_code == 201
        created = client.post(
            project + "/cadences",
            json={
                "slug": "nightly",
                "spacing": "1d",
                "chores": [{"key": "a", "routine": "sweep"}],
                "run_as": {"kind": "person"},
            },
        )
    assert created.status_code == 201, created.text
    client.cookies.clear()
    headers = _as(hub, admin)
    body = {"from_user_id": giver.user_id, "to_user_id": root.user_id}
    before = _facts(hub)
    path = f"/api/members/{giver.user_id}"
    removal = client.delete(path, params={"hand_to": root.user_id}, headers=headers)
    assert removal.status_code == 403, removal.text
    assert _facts(hub) == before
    refused = client.post("/api/handovers", json=body, headers=headers)
    assert refused.status_code == 403, refused.text
    if kind == "cadence":
        paths.append(f"/api/cadences/{created.json()['cadence_id']}")
    else:
        paths.append(f"/api/chunks/{created.json()['chunk_id']}")
    for detail in paths:
        assert client.get(detail, headers=headers).json()["accountable"]["user_id"] == giver.user_id
    counts = {"chunks": int(kind != "cadence"), "cadences": int(kind != "chunk"), "sentinels": 0}
    assert client.get(f"{path}/work", headers=headers).json() == counts
    body["to_user_id"] = admin.user_id
    moved = client.post("/api/handovers", json=body, headers=headers)
    assert moved.json() == counts
    assert client.get(f"/api/members/{admin.user_id}/work", headers=headers).json() == counts


def test_handover_uses_the_identity_grant_instead_of_the_takers_personal_permissions(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, auth_mode="oauth", flags=ACCESS_FLAGS)
    giver = seed_user(hub, username="giver", role=Role.ADMIN)
    admin = seed_user(hub, username="admin", role=Role.ADMIN)
    root = seed_user(hub, username="root", role=Role.ADMIN)
    seed_hub_admin(hub.engine, root.user_id)
    manager = seed_member_with(hub, "manager", {None: seed_role(hub, [Permission.USER_MANAGE])})
    client = hub.client
    client.cookies.set("bz_session", seed_session(hub, giver))
    assert client.post("/api/graphs", json={"definition_yaml": ACTING}).status_code == 201
    identity = client.post(
        "/api/identities",
        json={"name": "gardener", "role_id": builtin_role(hub, Role.ADMIN), "area": {"kind": "tenant"}},
    )
    assert identity.status_code == 201, identity.text
    run_as = {"kind": "identity", "identity_id": identity.json()["identity_id"]}
    created = client.post("/api/chunks", json={"tokens": ["default:1"], "run_as": run_as})
    assert created.status_code == 201, created.text
    client.cookies.clear()
    members = client.get("/api/members", headers=manager).json()
    manager_id = next(m["user_id"] for m in members if m["username"] == "manager")
    body = {"from_user_id": giver.user_id, "to_user_id": manager_id}
    refused = client.post("/api/handovers", json=body, headers=manager)
    assert refused.status_code == 403, refused.text
    body["to_user_id"] = root.user_id
    moved = client.post("/api/handovers", json=body, headers=_as(hub, admin))
    assert moved.json() == {"chunks": 1, "cadences": 0, "sentinels": 0}


def test_removing_to_an_admin_with_more_reach_is_refused_before_removal(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, auth_mode="oauth")
    admin = seed_user(hub, username="ada", role=Role.ADMIN)
    manager = seed_member_with(hub, "manager", {None: seed_role(hub, [Permission.USER_MANAGE])})
    seed_member_with(hub, "giver", {})
    members = hub.client.get("/api/members", headers=manager).json()
    assert {m["username"] for m in members if m["can_hand_to"]} == {"manager"}
    giver = next(m for m in members if m["username"] == "giver")
    path = f"/api/members/{giver['user_id']}"
    before = _facts(hub)
    refused = hub.client.delete(path, params={"hand_to": admin.user_id}, headers=manager)
    assert refused.status_code == 403, refused.text
    assert _facts(hub) == before
    assert hub.client.delete(path, headers=manager).status_code == 204


def test_the_listing_holds_the_request_tenants_members_alone(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, auth_mode="oauth")
    ada = seed_user(hub, username="ada", role=Role.ADMIN, email="ada@example.com")
    grace = seed_user(hub, username="grace", role=Role.GUEST)
    seed_user(hub, username="newcomer", role=Role.PENDING)
    other = hub.add_tenant("other")
    outsider = seed_user(hub, username="alan", role=Role.PENDING)
    seed_membership(hub.engine, other.tenant, outsider.user_id, Role.ADMIN)
    seed_hub_admin(hub.engine, grace.user_id)

    resp = hub.client.get("/api/members", headers=_as(hub, ada, default_tenant(hub.engine)))

    assert resp.status_code == 200, resp.text
    assert {(m["username"], m["role"], m["hub_admin"]) for m in resp.json()} == {
        ("ada", "admin", False),
        ("grace", "guest", True),
    }
    listed = {m["username"]: m for m in resp.json()}
    assert listed["ada"]["email"] == "ada@example.com"
    assert (listed["ada"]["assignable_roles"], listed["ada"]["revocable"]) == ([], False)
    assert (listed["grace"]["assignable_roles"], listed["grace"]["revocable"]) == (
        ["guest", "contributor", "admin"],
        True,
    )


def test_listing_takes_user_manage_and_a_membership(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, auth_mode="oauth")
    tenant = default_tenant(hub.engine)
    contributor = seed_user(hub, username="ada", role=Role.CONTRIBUTOR)

    assert hub.client.get("/api/members", headers=_as(hub, contributor, tenant)).status_code == 403
    assert hub.client.get("/api/members", headers=_as(hub, _hub_admin(hub), tenant)).status_code == 404


def test_a_tenant_admin_grants_admin(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, auth_mode="oauth")
    ada = seed_user(hub, username="ada", role=Role.ADMIN)
    grace = seed_user(hub, username="grace", role=Role.CONTRIBUTOR)

    resp = hub.client.put(f"/api/members/{grace.user_id}", json={"role": "admin"}, headers=_as(hub, ada))

    assert resp.status_code == 200, resp.text
    assert (resp.json()["role"], resp.json()["revocable"]) == ("admin", True)
    assert hub.resolve_hub(MembershipRepository).role_in(default_tenant(hub.engine), grace.user_id) is Role.ADMIN


def test_nobody_changes_their_own_role(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, auth_mode="oauth")
    seed_user(hub, username="alan", role=Role.ADMIN)
    ada = seed_user(hub, username="ada", role=Role.ADMIN)

    assert (
        hub.client.put(f"/api/members/{ada.user_id}", json={"role": "guest"}, headers=_as(hub, ada)).status_code == 403
    )
    assert hub.client.delete(f"/api/members/{ada.user_id}", headers=_as(hub, ada)).status_code == 403


def test_a_non_member_answers_exactly_as_a_user_that_does_not_exist(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, auth_mode="oauth")
    tenant = default_tenant(hub.engine)
    ada = seed_user(hub, username="ada", role=Role.ADMIN)
    other = hub.add_tenant("other")
    elsewhere = seed_user(hub, username="alan", role=Role.PENDING)
    seed_membership(hub.engine, other.tenant, elsewhere.user_id, Role.GUEST)
    headers = _as(hub, ada, tenant)
    before = _facts(hub)

    answers = [
        hub.client.put(f"/api/members/{user_id}", json={"role": "guest"}, headers=headers)
        for user_id in (elsewhere.user_id, "usr_01KXZZZZZZZZZZZZZZZZZZZZZZ", "alan")
    ] + [hub.client.delete(f"/api/members/{user_id}", headers=headers) for user_id in (elsewhere.user_id, "usr_none")]

    refusal = {
        "type": "urn:blizzard:problem:member-not-found",
        "title": "Member not found",
        "detail": "no such user",
        "status": 404,
    }
    assert {a.status_code for a in answers} == {404}
    assert {a.headers["content-type"] for a in answers} == {"application/problem+json"}
    assert [{**a.json(), "instance": None} for a in answers] == [{**refusal, "instance": None}] * len(answers)
    assert _facts(hub) == before


def test_a_tenant_admin_reaches_no_other_tenant(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, auth_mode="oauth")
    ada = seed_user(hub, username="ada", role=Role.ADMIN)
    guest_there = hub.add_tenant("guest-there")
    stranger_there = hub.add_tenant("stranger-there")
    seed_membership(hub.engine, guest_there.tenant, ada.user_id, Role.GUEST)
    grace = seed_user(hub, username="grace", role=Role.PENDING)
    seed_membership(hub.engine, guest_there.tenant, grace.user_id, Role.GUEST)
    seed_membership(hub.engine, stranger_there.tenant, grace.user_id, Role.GUEST)

    role = {"role": "contributor"}
    assert (
        hub.client.put(
            f"/api/members/{grace.user_id}", headers=_as(hub, ada, guest_there.tenant), json=role
        ).status_code
        == 403
    )
    assert (
        hub.client.put(
            f"/api/members/{grace.user_id}", headers=_as(hub, ada, stranger_there.tenant), json=role
        ).status_code
        == 404
    )
    assert hub.client.get("/api/members", headers=_as(hub, ada, stranger_there.tenant)).status_code == 404


def test_a_hub_administrator_grants_and_revokes_in_a_tenant_they_hold_no_membership_in(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, auth_mode="oauth")
    other = hub.add_tenant("other")
    root = _hub_admin(hub)
    grace = seed_user(hub, username="grace", role=Role.PENDING)
    headers = _as(hub, root, other.tenant)

    granted = hub.client.put(f"/api/members/{grace.user_id}", json={"role": "contributor"}, headers=headers)
    assert granted.status_code == 200, granted.text
    assert hub.resolve_hub(MembershipRepository).role_in(other.tenant, grace.user_id) is Role.CONTRIBUTOR
    assert hub.resolve_hub(MembershipRepository).role_in(default_tenant(hub.engine), grace.user_id) is None

    revoked = hub.client.delete(f"/api/members/{grace.user_id}", headers=headers)
    assert revoked.status_code == 204, revoked.text
    assert hub.resolve_hub(MembershipRepository).role_in(other.tenant, grace.user_id) is None


def test_a_hub_administrator_naming_no_open_tenant_is_answered_as_anyone(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, auth_mode="oauth")
    root = _hub_admin(hub)
    grace = seed_user(hub, username="grace", role=Role.PENDING)

    answers = {
        hub.client.put(f"/api/members/{grace.user_id}", json={"role": "guest"}, headers=_as(hub, root, tenant)).text
        for tenant in (TenantId("ten_01KXZZZZZZZZZZZZZZZZZZZZZZ"), TenantId("not-a-tenant"))
    }
    (answer,) = answers
    assert json.loads(answer) == {
        "type": TENANT_NOT_FOUND,
        "title": "Tenant not found",
        "detail": "no such tenant",
        "instance": f"/api/members/{grace.user_id}",
        "status": 404,
    }


def test_a_revoked_member_can_no_longer_enter_the_tenant(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, auth_mode="oauth")
    ada = seed_user(hub, username="ada", role=Role.ADMIN)
    grace = seed_user(hub, username="grace", role=Role.GUEST)
    grace_headers = _as(hub, grace)

    assert hub.client.delete(f"/api/members/{grace.user_id}", headers=_as(hub, ada)).status_code == 204
    assert hub.client.get("/api/chunks", headers=grace_headers).status_code == 404


def test_a_grant_of_the_role_in_force_writes_nothing(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, auth_mode="oauth")
    ada = seed_user(hub, username="ada", role=Role.ADMIN)
    grace = seed_user(hub, username="grace", role=Role.CONTRIBUTOR)
    before = _facts(hub)

    resp = hub.client.put(f"/api/members/{grace.user_id}", json={"role": "contributor"}, headers=_as(hub, ada))

    assert (resp.status_code, resp.json()["role"]) == (200, "contributor")
    assert _facts(hub) == before
    assert hub.resolve_hub(AuthFactsService).list_recent() == []


@pytest.mark.parametrize(("method", "body"), [("PUT", {"role": "guest"}), ("DELETE", None)])
def test_the_last_admin_is_kept(tmp_path: Path, method: str, body: dict[str, str] | None) -> None:
    hub = build_hub(tmp_path, auth_mode="oauth")
    ada = seed_user(hub, username="ada", role=Role.ADMIN)
    root = _hub_admin(hub)

    resp = hub.client.request(
        method, f"/api/members/{ada.user_id}", json=body, headers=_as(hub, root, default_tenant(hub.engine))
    )

    assert resp.status_code == 409, resp.text
    assert hub.resolve_hub(MembershipRepository).role_in(default_tenant(hub.engine), ada.user_id) is Role.ADMIN


@pytest.mark.parametrize("role", ["pending", "superuser", "wizard"])
def test_only_a_membership_role_is_granted(tmp_path: Path, role: str) -> None:
    hub = build_hub(tmp_path, auth_mode="oauth")
    ada = seed_user(hub, username="ada", role=Role.ADMIN)
    grace = seed_user(hub, username="grace", role=Role.GUEST)

    assert (
        hub.client.put(f"/api/members/{grace.user_id}", json={"role": role}, headers=_as(hub, ada)).status_code == 422
    )
