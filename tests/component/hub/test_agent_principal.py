"""A runner-issued step bearer acts as the visit's person, within the visit's grant."""

from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.support.egress_world import egress_store
from tests.support.hub_request_auth import bearer
from tests.support.reach_seeds import builtin_role, seed_role
from tests.support.scaffolding import (
    HubHarness,
    build_hub,
    capture_statements,
    default_project,
    hub_scoped,
    ingest,
    report_lease,
    seed_grant,
    seed_project,
    seed_runner,
    seed_session,
    seed_user,
)
from tests.support.step_grants import ACCESS_FLAGS, ACTING
from tests.support.tenant_sweeps import close_events, landed_hub_ref
from winter_fleet.auth_core import Permission, Role
from winter_fleet.foundation.instants import iso_utc
from winter_fleet.hub.api.auth_session import TENANT_HEADER
from winter_fleet.hub.auth.permissions import expand
from winter_fleet.hub.domain.observability.egress.config import EgressConfig
from winter_fleet.hub.store import schema as s
from winter_fleet.wire.garden_sweeps import SWEEP_SERVES_NO_TENANT
from winter_fleet.wire.tenant import TENANT_CREDENTIAL_MISMATCH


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


def _visit(
    tmp_path: Path,
    *,
    as_role: Role | None = None,
    project_only: bool = False,
    manager: bool = False,
    superuser: bool = False,
    sign_in: bool = True,
    egress: EgressConfig | None = None,
) -> Visit:
    hub = build_hub(tmp_path, auth_mode="oauth" if sign_in else "none", flags=ACCESS_FLAGS, egress=egress)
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


def test_project_admin_adds_a_scope(tmp_path: Path) -> None:
    visit = _visit(tmp_path, project_only=True)
    visit.hub.client.cookies.clear()
    body = {"slug": "build", "description": "Build"}
    response = visit.hub.client.post("/api/projects/blizzard/scopes", headers=visit.headers, json=body)
    assert response.status_code == 201, response.text
    denied = visit.hub.client.post("/api/projects/default/scopes", headers=visit.headers, json=body)
    assert denied.status_code == 403, denied.text


@pytest.mark.parametrize("sign_in", [True, False], ids=["admin-cookie", "implicit-operator"])
def test_project_identity_beats_ambient_authority_and_owns_queued_work(tmp_path: Path, sign_in: bool) -> None:
    visit = _visit(tmp_path, as_role=Role.CONTRIBUTOR, project_only=True, sign_in=sign_in)
    hub = visit.hub
    seed_project(hub.engine, "winter")
    refused = hub.client.post("/api/urgencies", headers=visit.headers, json={"slug": "soon"})
    assert refused.status_code == 403, refused.text
    assert refused.json()["verb"] == "config:edit"
    for slug in ("winter", "missing"):
        assert hub.client.get(f"/api/projects/{slug}", headers=visit.headers).status_code == 404
    queued = hub.client.post("/api/chunks", headers=visit.headers, json={"tokens": ["default:2"], "project": "default"})
    assert queued.status_code == 201, queued.text
    facts = s.accountable_facts
    with hub.engine.connect() as conn:
        owner = conn.scalar(
            hub_scoped(sa.select(facts.c.user_id).where(facts.c.subject_id == queued.json()["chunk_id"]))
        )
    assert owner == visit.person


def test_tenant_admin_identity_creates_project(tmp_path: Path) -> None:
    visit = _visit(tmp_path, as_role=Role.ADMIN)
    response = visit.hub.client.post("/api/projects", headers=visit.headers, json={"slug": "winter", "name": "Winter"})
    assert response.status_code == 201, response.text


def test_manager_act_names_the_visit_identity_and_person(tmp_path: Path) -> None:
    visit = _visit(tmp_path, manager=True)
    member = seed_user(visit.hub, username="lee", role=Role.GUEST)
    response = visit.hub.client.put(
        f"/api/members/{member.user_id}", headers=visit.headers, json={"role": "contributor"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["role"] == "contributor"
    with visit.hub.engine.connect() as conn:
        act = conn.execute(hub_scoped(sa.select(s.acts).where(s.acts.c.subject_id == member.user_id))).one()
    assert (act.verb, act.via, act.via_id, act.via_name) == ("user:manage", "agent", visit.chunk, "build")
    assert (act.identity_id, act.user_id) == (visit.identity, visit.person)


def test_manager_cannot_change_its_identity_grant_or_role(tmp_path: Path) -> None:
    visit = _visit(tmp_path, manager=True)
    for path, body in (
        (f"/api/identities/{visit.identity}", {"role_id": builtin_role(visit.hub, Role.GUEST)}),
        (f"/api/roles/{visit.role}", {"remove": ["user:manage"]}),
    ):
        response = visit.hub.client.patch(path, headers={**visit.headers, "If-Match": "1"}, json=body)
        assert response.status_code == 403, response.text
        assert "cannot change your own role" in response.text


@pytest.mark.parametrize("superuser", [True, False])
def test_hub_authority_does_not_admit_a_visit_in_another_tenant(tmp_path: Path, superuser: bool) -> None:
    visit = _visit(tmp_path, superuser=superuser)
    client = visit.hub.client
    client.cookies.clear()
    created = client.post("/api/admin/tenants", headers=visit.headers, json={"name": "acme"})
    assert created.status_code == (201 if superuser else 403), created.text
    other = created.json()["tenant_id"] if superuser else visit.hub.add_tenant("acme").tenant
    headers = {**visit.headers, TENANT_HEADER: other}
    projects = client.get("/api/projects", headers=headers)
    target = seed_user(visit.hub, username="lee", role=Role.GUEST)
    grant = client.put(f"/api/members/{target.user_id}", headers=headers, json={"role": "contributor"})
    for denied in (projects, grant):
        assert denied.status_code == 400, denied.text
        assert denied.json()["type"] == TENANT_CREDENTIAL_MISMATCH
    if superuser:
        assert client.get("/api/admin/invariants", headers=visit.headers).status_code == 403
        assert client.post("/api/egress/backfill", headers=visit.headers, json={}).status_code == 403
        listed = client.get("/api/admin/tenants", headers=visit.headers)
        assert [t["tenant_id"] for t in listed.json()] == [visit.hub.tenant]
        synced = client.post("/api/admin/graphs/sync", headers=visit.headers)
        assert [t["tenant_id"] for t in synced.json()["tenants"]] == [visit.hub.tenant]
        landed_hub_ref(visit.hub, visit.hub.tenant, "ch_here")
        landed_hub_ref(visit.hub, other, "ch_elsewhere")
        swept = client.post("/api/admin/sweeps/close_drain/passes", headers=visit.headers)
        assert swept.status_code == 200, swept.text
        assert close_events(visit.hub, visit.hub.tenant) == ["ch_here"]
        assert close_events(visit.hub, other) == []
        global_only = client.post("/api/admin/sweeps/tenant_teardown/passes", headers=visit.headers)
        assert global_only.status_code == 422
        assert global_only.json()["type"] == SWEEP_SERVES_NO_TENANT
        renamed = client.patch(f"/api/admin/tenants/{other}", headers=visit.headers, json={"name": "new"})
        assert renamed.status_code == 404, renamed.text


@pytest.mark.parametrize("end", ["transition", "detach", "expiry"])
def test_ended_bearer_never_falls_back_to_the_cookie(tmp_path: Path, end: str) -> None:
    visit = _visit(tmp_path)
    hub = visit.hub
    assert hub.client.get("/api/projects", headers=visit.headers).status_code == 200
    if end == "expiry":
        hub.clock.advance(timedelta(minutes=15))
    elif end == "detach":
        detached = hub.client.post(f"/api/chunks/{visit.chunk}/detach")
        assert detached.is_success, detached.text
    else:
        report_lease(hub, visit.chunk, epoch=1, seq=1, route_token=visit.route_token)
        completed = hub.client.post(
            f"/api/fleet/chunks/{visit.chunk}/completions",
            json={
                "choice": "pass",
                "epoch": 1,
                "runner_id": "r1",
                "from_node_id": visit.node,
                "route_token": visit.route_token,
                "artifacts": [],
            },
        )
        assert completed.status_code == 200, completed.text
    refused = hub.client.get("/api/projects", headers=visit.headers)
    assert refused.status_code == 401, refused.text
    assert refused.json()["type"] == "urn:blizzard:problem:step-ended"
    me = hub.client.get("/api/me", headers=visit.headers)
    assert me.status_code == 401
    assert me.json()["type"] == refused.json()["type"]


def test_visit_cannot_reset_shared_export_cursor(tmp_path: Path) -> None:
    visit = _visit(tmp_path, superuser=True, egress=EgressConfig(directory=tmp_path / "out"))
    hub = visit.hub
    hub.add_tenant("acme")
    hub.client.cookies.clear()
    store = egress_store(hub)
    before = store.newest_cursor("invocations")
    response = hub.client.post(
        "/api/egress/reset", headers=visit.headers, json={"dataset": "invocations", "to": iso_utc(hub.clock.now())}
    )
    assert response.status_code == 403, response.text
    assert store.newest_cursor("invocations") == before


def test_visit_carry_over_records_agent_on_transferred_work(tmp_path: Path) -> None:
    visit = _visit(tmp_path, superuser=True)
    hub = visit.hub
    member = seed_user(hub, username="sam", role=Role.GUEST)
    facts = s.accountable_facts
    with hub.engine.begin() as conn:
        conn.execute(
            facts.insert().values(
                tenant_id=hub.tenant,
                subject_kind="chunk",
                subject_id=visit.chunk,
                user_id="operator",
                cause="carried-over",
                set_at=hub.clock.now(),
            )
        )
    hub.client.cookies.clear()
    path = f"/api/admin/tenants/{hub.tenant}/carry-over"
    response = hub.client.post(path, headers=visit.headers, json={"user_id": member.user_id})
    assert response.status_code == 204, response.text
    assert hub.client.post(path, headers=visit.headers, json={"user_id": member.user_id}).status_code == 204
    with hub.engine.connect() as conn:
        newest = (
            sa.select(facts.c.user_id, facts.c.act_id)
            .where(facts.c.tenant_id == hub.tenant, facts.c.subject_id == visit.chunk)
            .order_by(facts.c.id.desc())
            .limit(1)
        )
        act = conn.execute(hub_scoped(sa.select(s.acts).where(s.acts.c.via_id == visit.chunk))).one()
        assert conn.execute(newest).one() == (member.user_id, act.act_id)
    assert (act.kind, act.tenant_id, act.subject_id) == ("tenant.carry-over", hub.tenant, visit.chunk)
    assert (act.via, act.via_name, act.identity_id, act.user_id) == ("agent", "build", visit.identity, visit.person)


def test_visit_rename_records_agent(tmp_path: Path) -> None:
    visit = _visit(tmp_path, superuser=True)
    hub = visit.hub
    hub.client.cookies.clear()
    response = hub.client.patch(f"/api/admin/tenants/{hub.tenant}", headers=visit.headers, json={"name": "renamed"})
    assert response.status_code == 200, response.text
    assert hub.client.get("/api/admin/tenants", headers=visit.headers).json()[0]["name"] == "renamed"
    with hub.engine.connect() as conn:
        act = conn.execute(hub_scoped(sa.select(s.acts).where(s.acts.c.via_id == visit.chunk))).one()
    assert (act.kind, act.tenant_id, act.subject_id) == ("tenant.rename", hub.tenant, hub.tenant)
    assert (act.via, act.via_name, act.identity_id, act.user_id) == ("agent", "build", visit.identity, visit.person)


def test_visit_creates_tenant_and_mints_packaged_graphs(tmp_path: Path) -> None:
    visit = _visit(tmp_path, superuser=True)
    client = visit.hub.client
    created = client.post("/api/admin/tenants", headers=visit.headers, json={"name": "acme"})
    assert created.status_code == 201, created.text
    synced = client.post("/api/admin/graphs/sync", headers=visit.headers)
    assert synced.status_code == 200, synced.text
    entries = synced.json()["tenants"][0]["entries"]
    minted = {entry["graph_id"] for entry in entries if entry["status"] == "minted"}
    assert minted
    with visit.hub.engine.connect() as conn:
        acts = conn.execute(hub_scoped(sa.select(s.acts).where(s.acts.c.via_id == visit.chunk))).all()
    assert {(act.kind, act.subject_id) for act in acts} == {
        ("tenant.create", created.json()["tenant_id"]),
        *(("graph.mint", graph) for graph in minted),
    }
    for act in acts:
        assert (act.tenant_id, act.via, act.via_name) == (visit.hub.tenant, "agent", "build")
        assert (act.user_id, act.identity_id) == (visit.person, visit.identity)


def test_step_identity_read_is_scoped(tmp_path: Path) -> None:
    visit = _visit(tmp_path, as_role=Role.CONTRIBUTOR, project_only=True)
    hub = visit.hub
    with capture_statements(hub.engine) as statements:
        response = hub.client.get("/api/me", headers=visit.headers)
    assert response.status_code == 200, response.text
    reads = [params for sql, params in statements if "FROM automation_identities" in sql]
    assert reads
    assert all(visit.identity in params and hub.tenant in params for params in reads)
    assert not any("run_as_identity_id IN" in sql for sql, _ in statements)
