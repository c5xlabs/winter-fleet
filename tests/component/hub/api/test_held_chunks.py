"""A contributor steering an administrator's chunk needs its current reach."""

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from httpx2 import Response

from tests.support.claim_world import NEXT, ClaimWorld
from tests.support.gate_decisions import GATE_YAML
from tests.support.reach_seeds import builtin_role
from tests.support.scaffolding import (
    build_hub,
    capture_statements,
    connection_checkouts,
    hub_scoped,
    migrated_hub_at,
    report_escalation,
    report_lease,
    report_question,
    seed_session,
    seed_user,
)
from tests.support.step_grants import ACCESS_FLAGS, ACTING
from winter_fleet.auth_core import Role
from winter_fleet.hub.api.held import Held
from winter_fleet.hub.api.run_as import RunAsAccess
from winter_fleet.hub.domain.chunk.model import Chunk, ChunkFacts
from winter_fleet.hub.domain.graph.model import Graph
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction
from winter_fleet.hub.domain.operations.edit import ChunkEdit, EditPlan, EditService
from winter_fleet.hub.store import schema as s
from winter_fleet.wire.run_as import MAY_NOT_RUN_AS, OUTRANKED_BY_WORK, RunAsRequest


def _chunk(tmp_path: Path, graph: str, *, kind: str = "person", promoted: bool = True) -> tuple[ClaimWorld, str]:
    world = ClaimWorld(tmp_path, None, flags=ACCESS_FLAGS)
    world.sign_in("root")
    client = world.hub.client
    minted = client.post("/api/graphs", json={"definition_yaml": graph})
    assert minted.status_code == 201, minted.text
    created = client.post("/api/chunks", json={"tokens": ["default:1"], "run_as": {"kind": kind}})
    assert created.status_code == 201, created.text
    chunk = created.json()["chunk_id"]
    if promoted:
        assert client.post(f"/api/chunks/{chunk}/promote").status_code == 202
    world.sign_in("ada")
    return world, chunk


def _refused(response: Response) -> None:
    assert response.status_code == 403, response.text
    body = response.json()
    assert body["type"] == OUTRANKED_BY_WORK
    assert body["run_as"] == "person"
    assert body["verb"] and body["area"]


def test_hub_grant_changes_lock_the_same_tenant_as_steering(tmp_path: Path) -> None:
    world, chunk = _chunk(tmp_path, ACTING)
    hub = world.hub
    editor = seed_session(hub, seed_user(hub, username="editor", role=Role.ADMIN))
    admin = seed_session(hub, seed_user(hub, username="super", role=Role.SUPERUSER))
    path = f"/api/admin/hub-admins/{world.root.user_id}"

    def edit() -> Response:
        hub.client.cookies.set("bz_session", editor)
        return hub.client.patch(f"/api/chunks/{chunk}", json={"run_as": {"kind": "person"}})

    with capture_statements(hub.engine) as steering:
        assert edit().status_code == 202
    hub.client.cookies.set("bz_session", admin)
    with capture_statements(hub.engine) as grant:
        assert hub.client.put(path).status_code == 200
    denied = edit()
    _refused(denied)
    assert denied.json()["area"] == "hub"
    hub.client.cookies.set("bz_session", admin)
    with capture_statements(hub.engine) as revoke:
        assert hub.client.delete(path).is_success
    assert edit().status_code == 202
    assert any(sql.startswith("UPDATE tenants ") for sql, _ in steering)
    for change in (grant, revoke):
        before = [sql for sql, _ in change]
        insert = next(i for i, sql in enumerate(before) if sql.startswith("INSERT INTO hub_admin_facts"))
        assert any(sql.startswith("UPDATE tenants ") for sql in before[:insert])


@pytest.mark.parametrize(
    ("graph", "kind", "promoted", "held"),
    [
        (ACTING, "person", True, True),
        (ACTING, "builder", True, False),
        (ACTING, "person", False, False),
        (NEXT, "person", True, False),
    ],
    ids=["held", "builder", "backlog", "no-hub-actions"],
)
def test_steering(tmp_path: Path, graph: str, kind: str, promoted: bool, held: bool) -> None:
    world, chunk = _chunk(tmp_path, graph, kind=kind, promoted=promoted)
    client = world.hub.client
    path = f"/api/chunks/{chunk}"
    assert client.get(path).json()["run_as_editable"] is not held
    world.sign_in("root")
    target = client.post("/api/graphs", json={"definition_yaml": NEXT.replace("name: default", "name: other")})
    graph_id = target.json()["graph_id"]
    other = client.post("/api/chunks", json={"tokens": ["default:2"]}).json()["chunk_id"]
    world.sign_in("ada")
    group = client.post(path + "/group", json={"merge_chunk_ids": [other]})
    edit = client.patch(path, json={"graph_id": graph_id})
    restart = client.post(path + "/restart", json={})
    if held:
        for response in (group, edit, restart):
            _refused(response)
        _refused(client.patch(path, json={"run_as": {"kind": "builder"}}))
        _refused(client.patch(path, json={"intended_migration": None}))
        assert client.patch(path, json={"default_model": ["small"]}).is_success
        assert client.post(path + "/pause", json={}).is_success
    else:
        for response in (group, edit, restart):
            assert response.is_success, response.text


def test_acting_destination(tmp_path: Path) -> None:
    world, chunk = _chunk(tmp_path, NEXT)
    client = world.hub.client
    path = f"/api/chunks/{chunk}"
    world.sign_in("root")
    target = client.post("/api/graphs", json={"definition_yaml": ACTING.replace("name: default", "name: other")})
    world.sign_in("ada")
    _refused(client.patch(path, json={"graph_id": target.json()["graph_id"]}))
    _refused(client.patch(path, json={"intended_migration": {"to_graph": "other"}}))
    _refused(client.post(path + "/restart", json={"to_graph": "other"}))

    world.sign_in("root")
    newer = client.post("/api/graphs", json={"definition_yaml": NEXT.replace("name: default", "name: other")})
    assert newer.status_code == 201, newer.text
    world.sign_in("ada")
    _refused(client.patch(path, json={"graph_id": target.json()["graph_id"]}))


def _claim(world: ClaimWorld, chunk: str) -> None:
    runners = s.runner_registrations
    with world.hub.engine.begin() as conn:
        conn.execute(
            hub_scoped(sa.update(runners).where(runners.c.runner_id == "r1").values(features='["hub-access"]'))
        )
    world.sign_in("root")
    claim = world.claim(chunk)
    assert claim.status_code == 201, claim.text


def _stale_preflight(monkeypatch: pytest.MonkeyPatch) -> None:
    original = Held.chunk

    def stale(held: Held, chunk: Chunk, destination: Graph | None = None) -> None:
        original(held, replace(chunk, run_as="builder"), destination)

    monkeypatch.setattr(Held, "chunk", stale)


def test_edit_rechecks_destinations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world, chunk = _chunk(tmp_path, NEXT)
    client = world.hub.client
    world.sign_in("root")
    target = client.post("/api/graphs", json={"definition_yaml": ACTING.replace("name: default", "name: other")})
    world.sign_in("ada")
    _stale_preflight(monkeypatch)
    path = f"/api/chunks/{chunk}"
    _refused(client.patch(path, json={"graph_id": target.json()["graph_id"]}))
    _refused(client.patch(path, json={"intended_migration": {"to_graph": "other"}}))


@pytest.mark.parametrize("kind", ["person", "builder", "stale"])
def test_answer_and_requeue(tmp_path: Path, kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    world, chunk = _chunk(tmp_path, ACTING, kind="person" if kind == "stale" else kind)
    if kind == "stale":
        _stale_preflight(monkeypatch)
    _claim(world, chunk)
    hub = world.hub
    assert report_question(hub, chunk, epoch=1, seq=1)["applied"] == [1]
    world.sign_in("ada")
    url = "/api/questions/q_1/answers"
    answer = hub.client.post(url, json={"answer": "yes"})
    if kind != "builder":
        _refused(answer)
        world.sign_in("root")
        answer = hub.client.post(url, json={"answer": "no"})
    assert answer.status_code == 201, answer.text
    world.sign_in("root")
    assert report_escalation(hub, chunk, epoch=1, seq=2)["applied"] == [2]
    world.sign_in("ada")
    url = f"/api/chunks/{chunk}/requeues"
    requeue = hub.client.post(url, json={"note": "try again"})
    if kind != "builder":
        _refused(requeue)
        requeue = hub.client.post(url, json={"note": "  "})
    assert requeue.status_code == 202, requeue.text


@pytest.mark.parametrize("kind", ["person", "builder", "stale"])
def test_decision_note(tmp_path: Path, kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    graph = GATE_YAML.replace("executor: runner", "executor: runner\n    acts_on_hub: true", 1)
    world, chunk = _chunk(tmp_path, graph, kind="person" if kind == "stale" else kind)
    if kind == "stale":
        _stale_preflight(monkeypatch)
    _claim(world, chunk)
    hub = world.hub
    report_lease(hub, chunk, epoch=1, seq=1)
    path = f"/api/chunks/{chunk}"
    node = hub.client.get(path).json()["current_node_id"]
    completed = hub.client.post(
        f"/api/fleet/chunks/{chunk}/completions",
        json={"choice": "pass", "epoch": 1, "runner_id": "r1", "from_node_id": node, "artifacts": []},
    )
    assert completed.json()["outcome"] == "parked_at_gate", completed.text
    decision = hub.client.get(path).json()["decision"]["decision_id"]
    world.sign_in("ada")
    url = f"/api/decisions/{decision}/resolutions"
    resolved = hub.client.post(url, json={"choice": "approve", "note": "ship"})
    if kind != "builder":
        _refused(resolved)
        resolved = hub.client.post(url, json={"choice": "approve"})
    assert resolved.status_code == 200, resolved.text


@pytest.mark.parametrize("operation", ["restart", "group", "run_as", "clear_migration"])
def test_steering_rechecks_the_locked_run_as(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str) -> None:
    world, chunk_id = _chunk(tmp_path, ACTING, kind="builder")
    client = world.hub.client
    path = f"/api/chunks/{chunk_id}"
    body: dict[str, list[str]] = {}
    if operation == "group":
        other = client.post("/api/chunks", json={"tokens": ["default:2"]})
        assert other.status_code == 201, other.text
        body = {"merge_chunk_ids": [other.json()["chunk_id"]]}
    original = Held.chunk

    def change_after_check(held: Held, chunk: Chunk, destination: Graph | None = None) -> None:
        original(held, chunk, destination)
        monkeypatch.setattr(Held, "chunk", original)
        world.sign_in("root")
        changed = client.patch(path, json={"run_as": {"kind": "person"}})
        assert changed.status_code == 202, changed.text
        assert client.get(path).json()["run_as"]["kind"] == "person"
        world.sign_in("ada")

    monkeypatch.setattr(Held, "chunk", change_after_check)
    if operation == "run_as":
        response = client.patch(path, json={"run_as": {"kind": "builder"}})
    elif operation == "clear_migration":
        response = client.patch(path, json={"intended_migration": None})
    else:
        response = client.post(f"{path}/{operation}", json=body)
    _refused(response)
    assert {ref["ref"] for ref in client.get(path).json()["work_refs"]} == {"1"}
    with world.hub.engine.connect() as conn:
        assert conn.execute(hub_scoped(sa.select(s.chunk_restarts))).all() == []


def test_run_as_edit_judges_the_person_the_locked_chunk_answers_to(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = ClaimWorld(tmp_path, None, flags=ACCESS_FLAGS)
    client = world.hub.client
    created = client.post("/api/chunks", json={"tokens": ["default:1"]})
    assert created.status_code == 201, created.text
    chunk_id = created.json()["chunk_id"]
    path = f"/api/chunks/{chunk_id}"
    original = EditService.edit

    def promote_before_lock(self: EditService, chunk: Chunk, edit: ChunkEdit, **kwargs: Any) -> EditPlan:
        monkeypatch.setattr(EditService, "edit", original)
        world.sign_in("root")
        assert client.post(f"{path}/promote").status_code == 202
        world.sign_in("ada")
        return original(self, chunk, edit, **kwargs)

    assert client.get(path).json()["accountable"]["user_id"] == world.ada.user_id
    monkeypatch.setattr(EditService, "edit", promote_before_lock)
    refused = client.patch(path, json={"run_as": {"kind": "person"}})
    assert refused.status_code == 403, refused.text
    assert refused.json()["type"] == MAY_NOT_RUN_AS
    detail = client.get(path).json()
    assert detail["accountable"]["user_id"] == world.root.user_id
    assert detail["run_as"]["kind"] == "builder"


def test_run_as_edit_rechecks_the_callers_reach(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world, chunk = _chunk(tmp_path, ACTING, promoted=False)
    client = world.hub.client
    path = f"/api/chunks/{chunk}"
    owner = seed_user(world.hub, username="owner", role=Role.CONTRIBUTOR)
    client.cookies.set("bz_session", seed_session(world.hub, owner))
    assert client.post(path + "/promote").status_code == 202
    world.sign_in("ada")
    original = Held.chunk

    def demote_after_check(held: Held, chunk: Chunk, destination: Graph | None = None) -> None:
        original(held, chunk, destination)
        monkeypatch.setattr(Held, "chunk", original)
        world.ada_loses_every_verb()

    monkeypatch.setattr(Held, "chunk", demote_after_check)
    _refused(client.patch(path, json={"run_as": {"kind": "builder"}}))
    assert client.get(path).json()["run_as"]["kind"] == "person"


@pytest.mark.parametrize("migration", [False, True], ids=["pin", "migration"])
def test_held_destination_edit_needs_only_one_connection(tmp_path: Path, migration: bool) -> None:
    url = f"sqlite:///{tmp_path / 'single.db'}"
    migrated_hub_at(url)
    engine = sa.create_engine(url, pool_size=1, max_overflow=0, pool_timeout=1)
    hub = build_hub(tmp_path, migrated_engine=engine, auth_mode="oauth", flags=ACCESS_FLAGS)
    client = hub.client
    client.cookies.set("bz_session", seed_session(hub, seed_user(hub, username="owner", role=Role.ADMIN)))
    assert client.post("/api/graphs", json={"definition_yaml": ACTING}).status_code == 201
    other = client.post("/api/graphs", json={"definition_yaml": NEXT.replace("name: default", "name: other")})
    assert other.status_code == 201, other.text
    target = other.json()["graph_id"]
    created = client.post("/api/chunks", json={"tokens": ["default:1"], "run_as": {"kind": "person"}})
    assert created.status_code == 201, created.text
    path = f"/api/chunks/{created.json()['chunk_id']}"
    assert client.post(path + "/promote").status_code == 202
    body = {"intended_migration": {"to_graph": "other"}} if migration else {"graph_id": target}
    response = client.patch(path, json=body)
    assert response.status_code == 202, response.text
    detail = client.get(path).json()
    assert (detail["intended_migration"] if migration else detail)["graph_id"] == target


@pytest.mark.parametrize("kind", ["person", "identity"])
def test_locked_steering_borrows_no_second_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    world, chunk = _chunk(tmp_path, ACTING, promoted=False)
    client = world.hub.client
    # Ada's promotion makes it her chunk, so root's "person" choice reads her authority too.
    assert client.post(f"/api/chunks/{chunk}/promote").status_code == 202
    world.sign_in("root")
    choice = {"kind": kind}
    if kind == "identity":
        role = {"role_id": builtin_role(world.hub, Role.GUEST), "area": {"kind": "tenant"}}
        identity = client.post("/api/identities", json={"name": "reader", **role})
        assert identity.status_code == 201, identity.text
        choice["identity_id"] = identity.json()["identity_id"]
    held_check, authorize = Held.locked_chunk, RunAsAccess.authorize
    checks: list[int] = []

    def check(
        held: Held, destination: Graph | None, current: Chunk, facts: ChunkFacts, transaction: LockedTransaction
    ) -> None:
        with connection_checkouts(world.hub.engine) as borrowed:
            held_check(held, destination, current, facts, transaction)
        checks.append(len(borrowed))

    def check_choice(
        choices: RunAsAccess,
        request: RunAsRequest | None,
        answers_to: str | None = None,
        *,
        transaction: LockedTransaction | None = None,
    ) -> tuple[str, str | None]:
        with connection_checkouts(world.hub.engine) as borrowed:
            allowed = authorize(choices, request, answers_to, transaction=transaction)
        checks.append(len(borrowed))
        return allowed

    monkeypatch.setattr(Held, "locked_chunk", check)
    monkeypatch.setattr(RunAsAccess, "authorize", check_choice)
    response = client.patch(f"/api/chunks/{chunk}", json={"run_as": choice})
    assert response.status_code == 202, response.text
    assert checks == [0, 0]
