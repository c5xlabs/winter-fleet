"""A signed-in hub for exercising runner starts across membership changes."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import sqlalchemy as sa

from tests.support.hub_request_auth import bearer
from tests.support.reach_seeds import seed_role
from tests.support.registry_overrides import owned_ref
from tests.support.scaffolding import (
    build_hub,
    default_tenant,
    hub_scoped,
    ingest,
    seed_runner,
    seed_session,
    seed_user,
    stamp,
)
from winter_fleet.auth_core import Role
from winter_fleet.foundation.flags import Flags
from winter_fleet.hub.api.auth_session import in_tenant
from winter_fleet.hub.auth.grants import IReadTenantGrants
from winter_fleet.hub.auth.memberships import TenantMembers
from winter_fleet.hub.auth.service import principal
from winter_fleet.hub.config import AUTH_MODE_OAUTH
from winter_fleet.hub.domain.accountability.start_check import StartEnforcement
from winter_fleet.hub.store import schema as s

_CAPABILITIES = [{"harness_id": "claude", "default": True}]


class ClaimWorld:
    """A hub built to log or to enforce the check, an administrator, and ``ada``, whose chunks these are."""

    def __init__(self, tmp_path: Path, enforcement: StartEnforcement | None, *, flags: Flags | None = None) -> None:
        self.hub = hub = build_hub(
            tmp_path,
            auth_mode=AUTH_MODE_OAUTH,
            flags=flags,
            overrides=None
            if enforcement is None
            else lambda registry, overrides: overrides.replace_value(
                owned_ref(registry, StartEnforcement), enforcement
            ),
        )
        self.root = seed_user(hub, username="root", role=Role.ADMIN)
        self.ada = seed_user(hub, username="ada", role=Role.CONTRIBUTOR)
        self.token = seed_runner(hub, "r1")
        self.sign_in("ada")

    def sign_in(self, name: str) -> None:
        user = self.ada if name == "ada" else self.root
        self.hub.client.cookies.set("bz_session", seed_session(self.hub, user))

    def ada_leaves(self) -> None:
        tenant, members = default_tenant(self.hub.engine), self.hub.resolve_hub(TenantMembers)
        held = self.hub.resolve_hub(IReadTenantGrants).grants_of(tenant, self.root.user_id)
        acting = in_tenant(principal(self.root, tenant=None, role=None, hub_admin=False), tenant, held)
        members.change(actor=acting, subject=members.member(self.ada, tenant=tenant), to_role=None)
        self.sign_in("root")

    def ada_loses_every_verb(self) -> None:
        """Every grant of ``ada``'s replaced by a role holding none, her membership standing."""
        role = seed_role(self.hub, [])
        fact = {"holder_kind": "user", "holder_id": self.ada.user_id, "project_id": None, "role_id": role}
        with self.hub.engine.begin() as conn:
            row = stamp(s.grant_facts, **fact, set_at=self.hub.clock.now(), set_by="test")
            conn.execute(hub_scoped(sa.insert(s.grant_facts).values(row)))
        self.sign_in("root")

    def chunk(self, ref: str) -> str:
        return ingest(self.hub, [{"source": "default", "ref": ref}])

    def claim(self, chunk_id: str) -> Any:
        body = {"chunk_id": chunk_id, "runner_id": "r1", "workspace_id": "w1", "environment_ids": ["e"]}
        return self.hub.client.post("/api/fleet/routes", json=body)

    def release(self, chunk_id: str) -> None:
        response = self.hub.client.post(f"/api/chunks/{chunk_id}/detach")
        assert response.status_code < 300, response.text

    def warnings(self) -> list[tuple[str, str]]:
        """The chunk and severity of every ``start-unattributed`` row, oldest first."""
        t = s.event_log
        with self.hub.engine.connect() as conn:
            rows = conn.execute(hub_scoped(sa.select(t).where(t.c.kind == "start-unattributed").order_by(t.c.id))).all()
        assert all(self.ada.user_id not in row.message for row in rows)
        return [(row.chunk_id, row.severity) for row in rows]

    def matched(self, **request: Any) -> list[str]:
        response = self.hub.client.post(
            "/api/fleet/queue/peek", json={"capabilities": _CAPABILITIES, **request}, headers=bearer(self.token)
        )
        assert response.status_code == 200, response.text
        return [entry["chunk_id"] for entry in response.json()["entries"]]

    def legacy(self) -> list[str]:
        return [entry["chunk_id"] for entry in self.hub.client.get("/api/fleet/queue/peek").json()["entries"]]

    def next_claim(self) -> dict[str, Any]:
        response = self.hub.client.get("/api/runners/r1/next-claim")
        assert response.status_code == 200, response.text
        return response.json()


NEXT = """
name: default
entry: build
nodes:
  build:
    executor: runner
    prompt: Build it.
    judgement:
      prompt: Check the build.
      choices:
        pass: {description: Built, to: review}
  review:
    executor: runner
    prompt: Review it.
    judgement:
      prompt: Check the review.
      choices:
        pass: {description: Reviewed, to: done}
"""
SHELL_NEXT = (
    NEXT.split("    prompt: Review it.")[0]
    + """
    mode: shell
    checks: []
    judgement:
      choices:
        pass: {description: Checked, to: done}
        fail: {description: Failed, to: escalate}
"""
)


def running_claim(
    world: ClaimWorld, *, shell: bool, graph: str | None = None, as_person: bool = False, hub_access: bool = False
) -> tuple[str, dict[str, Any]]:
    hub = world.hub
    world.sign_in("root")
    minted = hub.client.post("/api/graphs", json={"definition_yaml": graph or (SHELL_NEXT if shell else NEXT)})
    assert minted.status_code == 201, minted.text
    world.sign_in("ada")
    chunk = world.chunk("1")
    if as_person:
        edited = hub.client.patch(f"/api/chunks/{chunk}", json={"run_as": {"kind": "person"}})
        assert edited.status_code == 202, edited.text
    body = {"runner_id": "r1", "workspace_id": "w1", "shell_checks": True}
    registered = hub.client.post(
        "/api/fleet/runners",
        json={**body, "capabilities": _CAPABILITIES, "features": ["hub-access"] if hub_access else []},
        headers=bearer(world.token),
    )
    assert registered.status_code == 201, registered.text
    response = hub.client.post(
        "/api/fleet/routes", json={**body, "chunk_id": chunk, "environment_ids": ["e"]}, headers=bearer(world.token)
    )
    assert response.status_code == 201, response.text
    claim = response.json()
    payload = {"chunk_id": chunk, "epoch": 1, "lease_id": "lease-1", "route_token": claim["route_token"]}
    ack = hub.client.post(
        "/api/fleet/events",
        json={"runner_id": "r1", "facts": [{"seq": 1, "kind": "lease.minted", "payload": payload}]},
        headers=bearer(world.token),
    )
    assert ack.json()["applied"] == [1], ack.text
    hub.clock.advance(timedelta(seconds=1))
    return chunk, {
        "runner_id": "r1",
        "epoch": 1,
        "lease_id": "lease-1",
        "choice": "pass",
        "from_node_id": claim["envelope"]["node"]["node_id"],
        "artifacts": [],
        "route_token": claim["route_token"],
    }
