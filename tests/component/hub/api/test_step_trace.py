"""A step cannot attach its request to a caller-selected trace."""

from pathlib import Path

from fastapi import Request

from tests.support.hub_request_auth import bearer
from tests.support.step_grants import ready
from winter_fleet.hub.api.trace_continuation import TraceGatedFastAPI


def test_step_trace_gate_precedes_a_valid_session(tmp_path: Path) -> None:
    world, chunk = ready(tmp_path)
    hub = world.hub
    route = world.claim(chunk).json()["route_token"]
    issued = hub.client.post(f"/api/fleet/chunks/{chunk}/hub-access", json={"route_token": route})
    token = issued.json()["token"]
    assert hub.client.get("/api/me", headers=bearer(token)).status_code == 200
    app = hub.wired_app
    assert isinstance(app, TraceGatedFastAPI)
    cookie = (b"cookie", f"bz_session={hub.client.cookies['bz_session']}".encode())
    step = (b"authorization", f"Bearer {token}".encode())
    assert app.principal_check(Request({"type": "http", "app": app, "headers": [cookie]}))
    assert not app.principal_check(Request({"type": "http", "app": app, "headers": [cookie, step]}))
