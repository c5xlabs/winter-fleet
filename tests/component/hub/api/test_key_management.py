"""Access key management through tenant admission."""

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa

from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.reach_seeds import builtin_role, seed_member_with
from tests.support.scaffolding import HubHarness, build_hub, default_project, hub_scoped, seed_session, seed_user
from winter_fleet.auth_core import Role
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.hub.store import schema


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
    for credential in (issued, replacement.json()):
        bearer = {"Authorization": f"Bearer {credential['value']}"}
        current = hub.client.get("/api/keys/self", headers=bearer)
        assert current.json()["key"]["key_id"] == credential["key"]["key_id"]
        assert credential["value"] not in current.text
    listing = hub.client.get("/api/keys", headers=headers)
    assert len(listing.json()) == 2
    assert issued["value"] not in listing.text and replacement.json()["value"] not in listing.text
    path = f"/api/keys/{key['key_id']}"
    for _ in range(2):
        assert hub.client.delete(path, headers=headers).status_code == 204
    assert [item["state"] for item in hub.client.get("/api/keys", headers=headers).json()] == ["live", "ended"]
    acts = schema.acts.c
    with hub.engine.connect() as conn:
        rows = conn.execute(hub_scoped(sa.select(acts.kind, acts.verb).where(acts.subject_id == key["key_id"]))).all()
    assert sorted(rows) == [("key.create", None), ("key.revoke", None)]


def test_key_name_length(hub: HubHarness, admin: dict[str, str]) -> None:
    for length, status in ((65, 422), (64, 201)):
        body = {**_request(hub), "name": "a" * length}
        assert hub.client.post("/api/keys", headers=admin, json=body).status_code == status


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
    key = hub.client.post("/api/keys", headers=admin, json=body).json()["key"]
    assert hub.client.delete(f"/api/keys/{key['key_id']}", headers=member).status_code == 404
    assert hub.client.get("/api/tenant/keys", headers=member).status_code == 403
    assert hub.client.get("/api/keys", headers=member).json() == []
    assert hub.client.get("/api/tenant/keys", headers=admin).json() == [key]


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
    for method, path in [
        ("GET", "keys"),
        ("GET", "keys/choices"),
        ("POST", "keys"),
        ("DELETE", "keys/id"),
        ("GET", "tenant/keys"),
    ]:
        response = hub.client.request(method, f"/api/{path}")
        assert response.status_code == 409, response.text
        assert response.json()["type"].endswith(":sign-in-disabled")


def test_flag_hides_keys_even_when_sign_in_is_off(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, auth_mode="none")
    for path in ("keys", "keys/self", "keys/choices", "tenant/keys"):
        assert hub.client.get(f"/api/{path}").status_code == 404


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
