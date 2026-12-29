"""Access belongs to one visit, including every attempt at it."""

import json
from datetime import timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.support.claim_world import NEXT, ClaimWorld
from tests.support.hub_command_graphs import ALWAYS_PENDING_GRAPH_YAML
from tests.support.hub_request_auth import bearer
from tests.support.reach_seeds import builtin_role
from tests.support.scaffolding import default_project, hub_scoped, report_escalation, report_lease
from tests.support.step_grants import ACTING, ready
from tests.support.step_start_rows import starts
from winter_fleet.auth_core import Role
from winter_fleet.hub.store import schema as s
from winter_fleet.wire.route import CLAIM_DEPENDENCY


def _grants(world: ClaimWorld) -> list[tuple[str, str, bool]]:
    visits, grants = s.step_starts, s.step_grants
    query = (
        sa.select(grants, visits.c.ended_at)
        .join(visits, visits.c.start_id == grants.c.start_id)
        .order_by(visits.c.started_at)
    )
    with world.hub.engine.connect() as conn:
        rows = conn.execute(hub_scoped(query)).all()
    for row in rows:
        assert (row.user_id, row.run_as, row.run_as_identity_id) == (world.ada.user_id, "person", None)
    return [(row.start_id, row.reach, row.ended_at is None) for row in rows]


def _claim(world: ClaimWorld, chunk: str) -> str:
    response = world.claim(chunk)
    assert response.status_code == 201, response.text
    report_lease(world.hub, chunk, epoch=1, seq=1)
    return response.json()["envelope"]["node"]["node_id"]


def _pass(world: ClaimWorld, chunk: str, node: str, *, epoch: int = 1) -> None:
    world.hub.clock.advance(timedelta(seconds=1))
    response = world.hub.client.post(
        f"/api/fleet/chunks/{chunk}/completions",
        json={"choice": "pass", "epoch": epoch, "runner_id": "r1", "from_node_id": node, "artifacts": []},
    )
    assert response.status_code == 200, response.text


@pytest.mark.parametrize(("graph", "run_as"), [(NEXT, "person"), (ACTING, "builder")], ids=["ordinary", "builder"])
def test_builder_work_still_starts_without_a_grant_after_departure(tmp_path: Path, graph: str, run_as: str) -> None:
    world, chunk = ready(tmp_path, graph=graph, run_as=run_as)
    world.ada_leaves()
    _claim(world, chunk)
    assert starts(world.hub, chunk)[0].live
    assert _grants(world) == []


def test_logging_cannot_start_an_acting_visit_after_departure(tmp_path: Path) -> None:
    world, chunk = ready(tmp_path)
    assert world.matched() == [chunk]
    world.ada_leaves()
    assert world.matched() == []
    refused = world.claim(chunk)
    assert refused.status_code == 409, refused.text
    assert refused.json()["type"] == CLAIM_DEPENDENCY
    assert starts(world.hub, chunk) == []
    assert _grants(world) == []


def test_identity_start_uses_the_project_grant_inside_the_claim(tmp_path: Path) -> None:
    world, chunk = ready(tmp_path)
    world.sign_in("root")
    hub = world.hub
    project = default_project(hub.engine)
    area = {"kind": "project", "project_id": project}
    body = {"name": "reader", "role_id": builtin_role(hub, Role.GUEST), "area": area}
    response = hub.client.post("/api/identities", json=body)
    assert response.status_code == 201, response.text
    identity = response.json()["identity_id"]
    with hub.engine.begin() as conn:
        conn.execute(
            hub_scoped(
                s.chunks.update()
                .where(s.chunks.c.chunk_id == chunk)
                .values(run_as="identity", run_as_identity_id=identity)
            )
        )
    _claim(world, chunk)
    with hub.engine.connect() as conn:
        row = conn.execute(hub_scoped(sa.select(s.step_grants))).one()
    assert (row.run_as, row.run_as_identity_id, row.user_id) == ("identity", identity, world.ada.user_id)
    reach = json.loads(row.reach)
    assert reach["tenant"] == [] and list(reach["projects"]) == [project]
    assert reach["projects"][project] and json.loads(row.hub_permissions) == []


def test_logging_cannot_transition_to_an_acting_visit_after_departure(tmp_path: Path) -> None:
    world, chunk = ready(tmp_path)
    node = _claim(world, chunk)
    (first,) = _grants(world)
    world.ada_leaves()
    _pass(world, chunk, node)
    assert [row.live for row in starts(world.hub, chunk)] == [False]
    assert _grants(world) == [(*first[:2], False)]


def test_runner_retry_keeps_reach_until_the_next_visit(tmp_path: Path) -> None:
    world, chunk = ready(tmp_path)
    hub = world.hub
    node = _claim(world, chunk)
    (original,) = _grants(world)
    assert original[2] and json.loads(original[1])["tenant"]
    world.ada_loses_every_verb()
    assert report_escalation(hub, chunk, epoch=1, seq=2)["applied"] == [2]
    payload = {"chunk_id": chunk, "note": "retry", "at": hub.clock.now().isoformat()}
    fact = {"seq": 3, "kind": "requeue.noted", "payload": payload}
    noted = hub.client.post("/api/fleet/events", json={"runner_id": "r1", "facts": [fact]})
    assert noted.json()["applied"] == [3], noted.text
    report_lease(hub, chunk, epoch=2, seq=4)
    assert _grants(world) == [original]

    _pass(world, chunk, node, epoch=2)
    first, second = _grants(world)
    assert first == (*original[:2], False)
    assert second[2] and json.loads(second[1]) == {"tenant": [], "projects": {}}
    _pass(world, chunk, starts(hub, chunk)[-1].node_id, epoch=2)
    assert _grants(world) == [first, (*second[:2], False)]


@pytest.mark.parametrize("action", ["detach", "stop", "complete", "requeues", "restart"])
def test_operator_move_ends_the_grant_and_only_restart_opens_another(tmp_path: Path, action: str) -> None:
    world, chunk = ready(tmp_path)
    _claim(world, chunk)
    (first,) = _grants(world)
    world.sign_in("root")
    world.hub.clock.advance(timedelta(seconds=1))
    if action == "requeues":
        assert report_escalation(world.hub, chunk, epoch=1, seq=2)["applied"] == [2]
    body = {"restart": {"node": "review"}, "stop": {"by": "root"}, "complete": {"by": "root"}}.get(action)
    response = world.hub.client.post(f"/api/chunks/{chunk}/{action}", json=body)
    assert response.is_success, response.text
    ended, *later = _grants(world)
    assert ended == (*first[:2], False)
    assert [live for _, _, live in later] == ([True] if action == "restart" else [])


def test_recovery_envelope_starts_once(tmp_path: Path) -> None:
    world, chunk = ready(tmp_path)
    assert world.claim(chunk).status_code == 201
    with world.hub.engine.begin() as conn:
        conn.execute(hub_scoped(sa.delete(s.step_grants)))
        conn.execute(hub_scoped(sa.delete(s.step_starts)))
    path = f"/api/fleet/chunks/{chunk}/envelope"
    assert world.hub.client.get(path, headers=bearer(world.token)).status_code == 200
    (first,) = _grants(world)
    assert first[2]
    assert world.hub.client.get(path, headers=bearer(world.token)).status_code == 200
    assert _grants(world) == [first]


def test_hub_turn_only_grants_the_runner_landing(tmp_path: Path) -> None:
    merge = ALWAYS_PENDING_GRAPH_YAML.split("  merge:\n")[1].replace("[pending]", "[pending, success]")
    merge = merge.replace("to: done", "to: review").replace("to: build", "to: review")
    graph = ACTING.replace("to: review", "to: merge") + "  merge:\n" + merge
    world, chunk = ready(tmp_path, graph=graph)
    node = _claim(world, chunk)
    _pass(world, chunk, node)
    world.hub.take_turns()
    (first,) = _grants(world)
    assert not first[2]
    world.hub.clock.advance(timedelta(seconds=31))
    world.hub.take_turns()
    ended, landed = _grants(world)
    assert ended == first
    assert landed[2]
