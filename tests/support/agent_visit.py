"""A runner-issued step bearer acts as the visit's person, within the visit's grant."""

from dataclasses import dataclass
from pathlib import Path

from tests.support.hub_request_auth import bearer
from tests.support.reach_seeds import builtin_role, seed_role
from tests.support.scaffolding import (
    HubHarness,
    build_hub,
    default_project,
    hub_scoped,
    ingest,
    seed_grant,
    seed_project,
    seed_runner,
    seed_session,
    seed_user,
)
from tests.support.step_grants import ACCESS_FLAGS, ACTING
from winter_fleet.auth_core import Permission, Role
from winter_fleet.foundation.flags import Flags
from winter_fleet.foundation.platform_tracing.handle import IPlatformTracing
from winter_fleet.hub.auth.permissions import expand
from winter_fleet.hub.domain.observability.egress.config import EgressConfig
from winter_fleet.hub.store import schema as s


@dataclass(frozen=True)
class Visit:
    hub: HubHarness
    chunk: str
    person: str
    identity: str | None
    role: str | None
    headers: dict[str, str]
    node: str
    route_token: str


def agent_visit(
    tmp_path: Path,
    *,
    as_role: Role | None = None,
    project_only: bool = False,
    manager: bool = False,
    superuser: bool = False,
    sign_in: bool = True,
    with_settings: bool = False,
    egress: EgressConfig | None = None,
    platform_tracing: IPlatformTracing | None = None,
    flags: Flags = ACCESS_FLAGS,
) -> Visit:
    hub = build_hub(
        tmp_path,
        auth_mode="oauth" if sign_in else "none",
        flags=flags,
        egress=egress,
        platform_tracing=platform_tracing,
        with_settings=with_settings,
    )
    client = hub.client
    person = "operator"
    if sign_in:
        user = seed_user(hub, username="ada", role=Role.SUPERUSER if superuser else Role.ADMIN)
        person = user.user_id
        client.cookies.set("bz_session", seed_session(hub, user))
    graph = client.post("/api/graphs", json={"definition_yaml": ACTING})
    assert graph.status_code == 201, graph.text
    runner = seed_runner(hub, "r1")
    chunk = ingest(hub, [{"source": "default", "ref": "1"}])
    identity = role = None
    if project_only and as_role is None:
        project = seed_project(hub.engine, "blizzard")
        seed_grant(hub.engine, hub.tenant, person, None, builtin_role(hub, Role.CONTRIBUTOR))
        seed_grant(hub.engine, hub.tenant, person, project, builtin_role(hub, Role.ADMIN))
    elif as_role or manager:
        # A manager can grant contributor because it holds those verbs too.
        role = (
            seed_role(hub, expand(Role.CONTRIBUTOR) | {Permission.USER_MANAGE})
            if manager
            else builtin_role(hub, as_role or Role.GUEST)
        )
        area = {"kind": "project", "project_id": default_project(hub.engine)} if project_only else {"kind": "tenant"}
        created = client.post("/api/identities", json={"name": "builder", "role_id": role, "area": area})
        assert created.status_code == 201, created.text
        identity = created.json()["identity_id"]

    # Run-as and runner feature advertisement do not yet have public write paths.
    with hub.engine.begin() as conn:
        conn.execute(
            hub_scoped(
                s.chunks.update()
                .where(s.chunks.c.chunk_id == chunk)
                .values(run_as="identity" if identity else "person", run_as_identity_id=identity)
            )
        )
        runners = s.runner_registrations
        conn.execute(hub_scoped(runners.update().where(runners.c.runner_id == "r1").values(features='["hub-access"]')))
    claim = client.post(
        "/api/fleet/routes",
        headers=bearer(runner),
        json={"chunk_id": chunk, "runner_id": "r1", "workspace_id": "w1", "environment_ids": ["e"]},
    )
    assert claim.status_code == 201, claim.text
    route = claim.json()["route_token"]
    issued = client.post(f"/api/fleet/chunks/{chunk}/hub-access", headers=bearer(runner), json={"route_token": route})
    assert issued.status_code == 200, issued.text
    headers = bearer(issued.json()["token"])
    return Visit(hub, chunk, person, identity, role, headers, claim.json()["envelope"]["node"]["node_id"], route)
