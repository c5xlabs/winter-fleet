"""An admin's step bearer cannot use the admin's session to manage keys or continue traces."""

from pathlib import Path

from fastapi import Request

from tests.support.agent_visit import agent_visit
from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.reach_seeds import builtin_role
from winter_fleet.auth_core import Role
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.hub.api.trace_continuation import TraceGatedFastAPI


def test_admin_step_cannot_manage_keys_or_continue_traces(tmp_path: Path) -> None:
    flags = resolve_flags(
        FLAG_REGISTRY, "hub", {"project-access": True, "agent-access": True, "access-keys": True}
    ).flags
    visit = agent_visit(tmp_path, flags=flags)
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
    listing = client.get("/api/keys").json()
    assert [(key["key_id"], key["state"]) for key in listing] == [(key_id, "live")]
