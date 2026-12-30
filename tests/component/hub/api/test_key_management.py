"""Access key management through tenant admission."""

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa

from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.reach_seeds import builtin_role, seed_member_with
from tests.support.scaffolding import (
    HubHarness,
    build_hub,
    capture_statements,
    default_project,
    hub_scoped,
    seed_session,
    seed_user,
)
from winter_fleet.auth_core import Role
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.hub.auth.key_management import KeyManagement
from winter_fleet.hub.auth.reach import Principal
from winter_fleet.hub.store import schema
from winter_fleet.hub.tenancy import TenantId


def _hub(path: Path, mode: str = "oauth") -> HubHarness:
    flags = resolve_flags(FLAG_REGISTRY, "hub", {"access-keys": True, "project-access": True}).flags
    return build_hub(path, auth_mode=mode, flags=flags)


@pytest.fixture
def hub(tmp_path: Path) -> HubHarness:
    return _hub(tmp_path)


@pytest.fixture
def admin(hub: HubHarness) -> dict[str, str]:
    return seed_member_with(hub, "ada", {None: builtin_role(hub, Role.ADMIN)})


def _request(hub: HubHarness, role: Role = Role.CONTRIBUTOR, project: str | None = None) -> dict[str, Any]:
    area = {"kind": "tenant"} if project is None else {"kind": "project", "project_id": project}
    return {"name": "build", "acts_as": {"kind": "person", "role_id": builtin_role(hub, role), "area": area}}


def test_project_member_replaces_and_ends_own_key(hub: HubHarness) -> None:
    project = default_project(hub.engine)
    headers = seed_member_with(hub, "bob", {project: builtin_role(hub, Role.CONTRIBUTOR)})
    body = _request(hub, project=project)
    response = hub.client.post("/api/keys", headers=headers, json=body)
    assert response.status_code == 201, response.text
    issued = response.json()
    key = issued["key"]
    assert key["hint"] == issued["value"][-4:]
    assert datetime.fromisoformat(key["expires_at"]) - datetime.fromisoformat(key["created_at"]) == timedelta(days=90)
    duplicate = hub.client.post("/api/keys", headers=headers, json=body)
    assert duplicate.status_code == 409
    assert duplicate.json()["type"].endswith(":key-name-taken")
    replacement = hub.client.post("/api/keys", headers=headers, json={**body, "replaces": key["key_id"]})
    assert replacement.status_code == 201
    replacement_id = replacement.json()["key"]["key_id"]
    assert replacement_id != key["key_id"]
    for credential in (issued, replacement.json()):
        bearer = {"Authorization": f"Bearer {credential['value']}"}
        current = hub.client.get("/api/keys/self", headers=bearer)
        assert current.json()["key"]["key_id"] == credential["key"]["key_id"]
        assert credential["value"] not in current.text
    listing = hub.client.get("/api/keys", headers=headers)
    assert len(listing.json()) == 2
    assert {(item["key_id"], item["name"], item["state"]) for item in listing.json()} == {
        (key["key_id"], body["name"], "live"),
        (replacement_id, body["name"], "live"),
    }
    assert issued["value"] not in listing.text and replacement.json()["value"] not in listing.text
    path = f"/api/keys/{key['key_id']}"
    for _ in range(2):
        assert hub.client.delete(path, headers=headers).status_code == 204
    assert [item["state"] for item in hub.client.get("/api/keys", headers=headers).json()] == ["live", "ended"]
    acts = schema.acts.c
    with hub.engine.connect() as conn:
        rows = conn.execute(hub_scoped(sa.select(acts.kind, acts.verb).where(acts.subject_id == key["key_id"]))).all()
    assert sorted(rows) == [("key.create", None), ("key.revoke", None)]


def test_named_revoke_rechecks_the_personal_match_after_replacement(hub: HubHarness, admin: dict[str, str]) -> None:
    name = "key_00000000000000000000000000"
    body = {**_request(hub), "name": name}
    original = hub.client.post("/api/keys", headers=admin, json=body).json()["key"]["key_id"]
    replacement = hub.client.post("/api/keys", headers=admin, json={**body, "replaces": original})
    assert replacement.status_code == 201
    path = f"/api/keys/{name}?named_key_id={original}"
    assert hub.client.delete(path, headers=admin).status_code == 404
    assert [key["state"] for key in hub.client.get("/api/keys", headers=admin).json()] == ["live", "live"]
    assert hub.client.delete(f"/api/keys/{original}", headers=admin).status_code == 204
    assert hub.client.delete(path, headers=admin).status_code == 404
    live = [key["key_id"] for key in hub.client.get("/api/keys", headers=admin).json() if key["state"] == "live"]
    assert live == [replacement.json()["key"]["key_id"]]


def test_delete_preserves_expiry(hub: HubHarness) -> None:
    user = seed_user(hub, username="worker", role=Role.CONTRIBUTOR)
    session = {"Authorization": f"Bearer {seed_session(hub, user)}"}
    body = {**_request(hub), "expires_in_days": 1}
    issued = hub.client.post("/api/keys", headers=session, json=body).json()
    key_id = issued["key"]["key_id"]
    hub.clock.advance(timedelta(days=1))
    fresh = {"Authorization": f"Bearer {seed_session(hub, user)}"}
    assert hub.client.delete(f"/api/keys/{key_id}", headers=fresh).status_code == 204
    assert hub.client.get("/api/keys", headers=fresh).json()[0]["state"] == "expired"
    refused = hub.client.get("/api/keys/self", headers={"Authorization": f"Bearer {issued['value']}"})
    assert refused.status_code == 401 and refused.json()["type"].endswith(":key-expired")
    acts = schema.acts.c
    with hub.engine.connect() as conn:
        assert conn.scalars(hub_scoped(sa.select(acts.kind).where(acts.subject_id == key_id))).all() == ["key.create"]


def test_manager_key_can_revoke_another_members_key(hub: HubHarness, admin: dict[str, str]) -> None:
    member = seed_member_with(hub, "bob", {None: builtin_role(hub, Role.CONTRIBUTOR)})
    issued = hub.client.post("/api/keys", headers=member, json=_request(hub)).json()
    manager = hub.client.post("/api/keys", headers=admin, json=_request(hub, Role.ADMIN)).json()
    target = {"Authorization": f"Bearer {issued['value']}"}
    actor = {"Authorization": f"Bearer {manager['value']}"}
    assert hub.client.get("/api/keys/self", headers=target).status_code == 200
    assert hub.client.delete(f"/api/keys/{issued['key']['key_id']}", headers=actor).status_code == 204
    refused = hub.client.get("/api/keys/self", headers=target)
    assert refused.status_code == 401 and refused.json()["type"].endswith(":key-revoked")
    assert hub.client.get("/api/keys/self", headers=actor).status_code == 200


@pytest.mark.parametrize("change", ["revoked", "narrowed"])
def test_delete_rechecks_key_after_admission(
    hub: HubHarness, admin: dict[str, str], monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    identity = {"name": "ops", "role_id": builtin_role(hub, Role.ADMIN), "area": {"kind": "tenant"}}
    identity_id = hub.client.post("/api/identities", headers=admin, json=identity).json()["identity_id"]
    body = {"name": "ops", "acts_as": {"kind": "identity", "identity_id": identity_id}}
    issued = hub.client.post("/api/keys", headers=admin, json=body).json()
    target = hub.client.post("/api/keys", headers=admin, json=_request(hub)).json()["key"]["key_id"]
    revoke = KeyManagement.revoke

    def interleave(
        service: KeyManagement, tenant: TenantId, actor: Principal, key_id: str, *, named_key_id: str | None = None
    ) -> None:
        monkeypatch.setattr(KeyManagement, "revoke", revoke)
        if change == "revoked":
            path = f"/api/keys/{issued['key']['key_id']}"
            assert hub.client.delete(path, headers=admin).status_code == 204
        else:
            update = {"role_id": builtin_role(hub, Role.CONTRIBUTOR)}
            assert hub.client.patch(f"/api/identities/{identity_id}", headers=admin, json=update).status_code == 200
        revoke(service, tenant, actor, key_id, named_key_id=named_key_id)

    monkeypatch.setattr(KeyManagement, "revoke", interleave)
    bearer = {"Authorization": f"Bearer {issued['value']}"}
    assert hub.client.delete(f"/api/keys/{target}", headers=bearer).status_code == 404
    assert KeyManagement.revoke is revoke
    listing = hub.client.get("/api/keys", headers=admin).json()
    assert next(item for item in listing if item["key_id"] == target)["state"] == "live"


def test_key_name_length(hub: HubHarness, admin: dict[str, str]) -> None:
    for length, status in ((65, 422), (64, 201)):
        body = {**_request(hub), "name": "a" * length}
        assert hub.client.post("/api/keys", headers=admin, json=body).status_code == status


def test_missing_key_actor_is_distinct_from_missing_project(hub: HubHarness, admin: dict[str, str]) -> None:
    for actor in (
        {"kind": "person", "role_id": "rol_missing", "area": {"kind": "tenant"}},
        {"kind": "identity", "identity_id": "aid_missing"},
    ):
        response = hub.client.post("/api/keys", headers=admin, json={"name": "build", "acts_as": actor})
        assert response.status_code == 404
        assert response.json()["missing_actor"] is True
    project = hub.client.post("/api/keys", headers=admin, json=_request(hub, project="proj_missing"))
    assert project.status_code == 404
    assert project.json()["missing_actor"] is False


def test_lifetime_limit(hub: HubHarness, admin: dict[str, str]) -> None:
    settings = schema.tenant_settings
    with hub.engine.begin() as conn:
        conn.execute(
            hub_scoped(settings.update().where(settings.c.tenant_id == hub.tenant).values(max_key_lifetime_days=30))
        )
    choices = hub.client.get("/api/keys/choices", headers=admin).json()
    assert choices["longest_days"] == choices["default_days"] == 30
    body = _request(hub)
    refused = hub.client.post("/api/keys", headers=admin, json={**body, "expires_in_days": 31})
    assert refused.status_code == 422
    assert refused.json()["longest_days"] == 30
    key = hub.client.post("/api/keys", headers=admin, json=body).json()["key"]
    assert datetime.fromisoformat(key["expires_at"]) - datetime.fromisoformat(key["created_at"]) == timedelta(days=30)


def test_identity_and_tenant_oversight(hub: HubHarness, admin: dict[str, str]) -> None:
    member = seed_member_with(hub, "bob", {None: builtin_role(hub, Role.CONTRIBUTOR)})
    beyond = hub.client.post("/api/keys", headers=member, json=_request(hub, Role.ADMIN))
    assert beyond.status_code == 403
    assert beyond.json()["type"].endswith(":permission-required")
    assert beyond.json()["area"] == "tenant"
    identity = hub.client.post(
        "/api/identities",
        headers=admin,
        json={
            "name": "ops",
            "role_id": builtin_role(hub, Role.ADMIN),
            "area": {"kind": "tenant"},
        },
    ).json()["identity_id"]
    assert identity not in hub.client.get("/api/keys/choices", headers=member).text
    body = {"name": "ops", "acts_as": {"kind": "identity", "identity_id": identity}}
    denied = hub.client.post("/api/keys", headers=member, json=body)
    assert denied.status_code == 403
    assert denied.json()["type"].endswith(":may-not-act-as")
    with capture_statements(hub.engine) as statements:
        issued = hub.client.post("/api/keys", headers=admin, json=body).json()
        key = issued["key"]
        assert identity in hub.client.get("/api/keys/choices", headers=admin).text
        assert hub.client.get("/api/tenant/keys", headers=admin).json() == [key]
        bearer = {"Authorization": f"Bearer {issued['value']}"}
        assert hub.client.get("/api/keys/self", headers=bearer).json()["key"]["key_id"] == key["key_id"]
    assert not any("run_as_identity_id" in sql for sql, _ in statements)
    assert hub.client.delete(f"/api/keys/{key['key_id']}", headers=member).status_code == 404
    assert hub.client.get("/api/tenant/keys", headers=member).status_code == 403
    assert hub.client.get("/api/keys", headers=member).json() == []


def test_keys_have_their_own_authority_and_revocation(hub: HubHarness, admin: dict[str, str]) -> None:
    guest = seed_user(hub, username="guest1", role=Role.GUEST)
    path = f"/api/members/{guest.user_id}"
    body = _request(hub, Role.ADMIN)
    first = hub.client.post("/api/keys", headers=admin, json=body).json()
    second = hub.client.post(
        "/api/keys",
        headers=admin,
        json={
            **_request(hub),
            "replaces": first["key"]["key_id"],
        },
    ).json()
    powerful = {"Authorization": f"Bearer {first['value']}"}
    limited = {"Authorization": f"Bearer {second['value']}"}
    assert hub.client.get("/api/keys/self", headers=admin).status_code == 401
    own = hub.client.get("/api/keys/self", headers=powerful)
    assert own.status_code == 200, own.text
    assert own.json()["tenant"] == hub.tenant
    assert own.json()["key"]["key_id"] == first["key"]["key_id"]
    assert first["value"] not in own.text
    denied = hub.client.post("/api/keys", headers=powerful, json=body)
    assert denied.status_code == 403
    assert denied.json()["type"].endswith(":people-only")
    for personal in ("/api/keys", "/api/keys/choices"):
        denied = hub.client.get(personal, headers=limited)
        assert denied.status_code == 403 and denied.json()["type"].endswith(":people-only")
    change = {"role": "contributor"}
    assert hub.client.put(path, headers=limited, json=change).status_code == 403
    assert hub.client.put(path, headers=powerful, json=change).is_success
    target = f"/api/keys/{first['key']['key_id']}"
    assert hub.client.delete(target, headers=limited).status_code == 404
    other = seed_member_with(hub, "manager", {None: builtin_role(hub, Role.ADMIN)})
    listing = hub.client.get("/api/tenant/keys", headers=other).json()
    assert len(listing) == 2 and all(item["last_used_at"] for item in listing)
    assert hub.client.delete(target, headers=other).status_code == 204
    assert hub.client.get("/api/keys/self", headers=powerful).status_code == 401
    assert hub.client.get("/api/keys/self", headers=limited).status_code == 200
    assert hub.client.get("/api/keys", headers=admin).status_code == 200


def test_disabled(tmp_path: Path) -> None:
    hub = _hub(tmp_path, "none")
    hub.add_tenant("other")
    stale = {"Cookie": "bz_session=stale", "Authorization": "Bearer wfk_unknown"}
    for path in ("/api/me", "/api/projects", "/api/admin/tenants"):
        response = hub.client.get(path, headers=stale)
        assert response.status_code == 409 and response.json()["type"].endswith(":sign-in-disabled")
    for method, path in [
        ("GET", "keys/self"),
        ("GET", "keys"),
        ("GET", "keys/choices"),
        ("POST", "keys"),
        ("DELETE", "keys/id"),
        ("GET", "tenant/keys"),
    ]:
        response = hub.client.request(method, f"/api/{path}")
        assert response.status_code == 409, response.text
        assert response.json()["type"].endswith(":sign-in-disabled")


@pytest.mark.parametrize("mode", ["none", "oauth"])
def test_flag_hides_keys_before_tenant_admission(tmp_path: Path, mode: str) -> None:
    hub = build_hub(tmp_path, auth_mode=mode)
    hub.add_tenant("other")
    for method, path in [
        ("GET", "keys"),
        ("GET", "keys/self"),
        ("GET", "keys/choices"),
        ("GET", "tenant/keys"),
        ("POST", "keys"),
        ("DELETE", "keys/id"),
    ]:
        response = hub.client.request(method, f"/api/{path}")
        assert response.status_code == 404 and response.json()["type"].endswith(":flag-off")
        assert response.json()["flag"] == "access-keys"


def test_history_uses_the_earlier_of_revocation_and_expiry(hub: HubHarness) -> None:
    user = seed_user(hub, username="worker", role=Role.CONTRIBUTOR)
    session = {"Authorization": f"Bearer {seed_session(hub, user)}"}
    body = _request(hub)
    result = hub.client.post("/api/keys", headers=session, json={**body, "expires_in_days": 365})
    key_id = result.json()["key"]["key_id"]
    assert hub.client.delete(f"/api/keys/{key_id}", headers=session).status_code == 204
    assert hub.client.post("/api/keys", headers=session, json={**body, "expires_in_days": 1}).status_code == 201
    hub.clock.advance(timedelta(days=90, hours=12))
    fresh = {"Authorization": f"Bearer {seed_session(hub, user)}"}
    assert [item["state"] for item in hub.client.get("/api/keys", headers=fresh).json()] == ["expired"]
    hub.clock.advance(timedelta(days=1))
    fresh = {"Authorization": f"Bearer {seed_session(hub, user)}"}
    assert hub.client.get("/api/keys", headers=fresh).json() == []


@pytest.mark.parametrize("end", ["revoked", "expired"])
def test_only_live_keys_pin_their_identity(hub: HubHarness, end: str) -> None:
    user = seed_user(hub, username="manager", role=Role.ADMIN)
    headers = {"Authorization": f"Bearer {seed_session(hub, user)}"}
    identity = {"name": "ops", "role_id": builtin_role(hub, Role.GUEST), "area": {"kind": "tenant"}}
    identity_id = hub.client.post("/api/identities", headers=headers, json=identity).json()["identity_id"]
    body = {"name": "nightly", "acts_as": {"kind": "identity", "identity_id": identity_id}, "expires_in_days": 1}
    key_id = hub.client.post("/api/keys", headers=headers, json=body).json()["key"]["key_id"]
    expected = [{"kind": "key", "id": key_id, "name": "nightly"}]
    [item] = hub.client.get("/api/identities", headers=headers).json()
    assert item["used_by"] == expected
    assert not item["grant"]["revocable"]
    path = f"/api/identities/{identity_id}"
    blocked = hub.client.delete(path, headers=headers)
    assert blocked.status_code == 409
    assert blocked.json()["users"] == expected
    if end == "expired":
        hub.clock.advance(timedelta(days=1))
        headers = {"Authorization": f"Bearer {seed_session(hub, user)}"}
    else:
        assert hub.client.delete(f"/api/keys/{key_id}", headers=headers).status_code == 204
    [item] = hub.client.get("/api/identities", headers=headers).json()
    assert item["used_by"] == []
    assert item["grant"]["revocable"]
    assert hub.client.delete(path, headers=headers).status_code == 204
