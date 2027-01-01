"""An admin's step bearer cannot use the admin's session to manage keys or continue traces."""

from pathlib import Path

from fastapi import Request

from tests.support.agent_visit import agent_visit
from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.reach_seeds import builtin_role
from tests.support.scaffolding import default_project
from winter_fleet.auth_core import Role
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.hub.api.trace_continuation import TraceGatedFastAPI

_FLAGS = resolve_flags(FLAG_REGISTRY, "hub", {"project-access": True, "agent-access": True, "access-keys": True}).flags


def test_admin_step_cannot_manage_keys_or_continue_traces(tmp_path: Path) -> None:
    visit = agent_visit(tmp_path, flags=_FLAGS)
    hub = visit.hub
    client = hub.client
    body = {
        "name": "build",
        "acts_as": {"kind": "person", "role_id": builtin_role(hub, Role.ADMIN), "area": {"kind": "tenant"}},
    }
    issued = client.post("/api/keys", json=body)
    assert issued.status_code == 201, issued.text
    key_id = issued.json()["key"]["key_id"]

    me = client.get("/api/me", headers=visit.headers)
    assert me.status_code == 200, me.text
    assert me.json()["user_id"] == visit.person
    app = hub.wired_app
    assert isinstance(app, TraceGatedFastAPI)
    cookie = (b"cookie", f"bz_session={client.cookies['bz_session']}".encode())
    step = (b"authorization", visit.headers["Authorization"].encode())
    assert app.principal_check(Request({"type": "http", "app": app, "headers": [cookie]}))
    assert not app.principal_check(Request({"type": "http", "app": app, "headers": [cookie, step]}))

    for refused in (
        client.get("/api/keys", headers=visit.headers),
        client.get("/api/keys/choices", headers=visit.headers),
        client.post("/api/keys", headers=visit.headers, json={**body, "name": "second"}),
        client.delete(f"/api/keys/{key_id}", headers=visit.headers),
    ):
        assert refused.status_code == 403, refused.text
        assert refused.json()["type"] == "urn:blizzard:problem:people-only"
    narrowest = {"kind": "project", "project_id": default_project(hub.engine)}
    narrow = {"kind": "person", "role_id": builtin_role(hub, Role.GUEST), "area": narrowest}
    refused = client.post(
        "/api/keys", headers=visit.headers, json={"name": "narrow", "acts_as": narrow, "expires_in_days": 1}
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["type"] == "urn:blizzard:problem:people-only"
    listing = client.get("/api/keys").json()
    assert [(key["key_id"], key["state"]) for key in listing] == [(key_id, "live")]


def test_admin_step_cannot_approve_a_key_by_code(tmp_path: Path) -> None:
    visit = agent_visit(tmp_path, flags=_FLAGS)
    hub = visit.hub
    client = hub.client
    machine = {"client_id": "winter-cli", "machine_name": "build-box"}
    code = client.post("/api/auth/device/code", data=machine).json()
    origin = {"Origin": "http://testserver"}
    lookup = {"user_code": code["user_code"]}
    found = client.post("/api/auth/device/lookups", headers=origin, json=lookup)
    assert found.status_code == 200, found.text
    approval = f"/api/auth/device/requests/{found.json()['request_id']}/approval"
    acts_as = {"kind": "person", "role_id": builtin_role(hub, Role.GUEST), "area": {"kind": "tenant"}}
    body = {"grant": {"kind": "key", "tenant_id": hub.tenant, "key": {"name": "build", "acts_as": acts_as}}}

    for path, payload in (("/api/auth/device/lookups", lookup), (approval, body)):
        refused = client.post(path, headers={**visit.headers, **origin}, json=payload)
        assert refused.status_code == 401, refused.text
        assert refused.json()["type"] == "urn:blizzard:problem:authentication-required"
    assert client.get("/api/keys").json() == []

    # The refused request is still open, so the person can approve the same body.
    approved = client.post(approval, headers=origin, json=body)
    assert approved.status_code == 204, approved.text
