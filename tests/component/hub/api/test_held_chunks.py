"""A contributor steering an administrator's chunk needs its current reach."""

from pathlib import Path

import pytest
import sqlalchemy as sa
from httpx2 import Response

from tests.support.claim_world import NEXT, ClaimWorld
from tests.support.gate_decisions import GATE_YAML
from tests.support.scaffolding import hub_scoped, report_escalation, report_lease, report_question
from tests.support.step_grants import ACCESS_FLAGS, ACTING
from winter_fleet.hub.api.held import Held
from winter_fleet.hub.domain.chunk.model import Chunk
from winter_fleet.hub.domain.graph.model import Graph
from winter_fleet.hub.store import schema as s
from winter_fleet.wire.run_as import OUTRANKED_BY_WORK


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


@pytest.mark.parametrize("kind", ["person", "builder"])
def test_answer_and_requeue(tmp_path: Path, kind: str) -> None:
    world, chunk = _chunk(tmp_path, ACTING, kind=kind)
    _claim(world, chunk)
    hub = world.hub
    assert report_question(hub, chunk, epoch=1, seq=1)["applied"] == [1]
    world.sign_in("ada")
    url = "/api/questions/q_1/answers"
    answer = hub.client.post(url, json={"answer": "yes"})
    if kind == "person":
        _refused(answer)
        world.sign_in("root")
        answer = hub.client.post(url, json={"answer": "no"})
    assert answer.status_code == 201, answer.text
    world.sign_in("root")
    assert report_escalation(hub, chunk, epoch=1, seq=2)["applied"] == [2]
    world.sign_in("ada")
    url = f"/api/chunks/{chunk}/requeues"
    requeue = hub.client.post(url, json={"note": "try again"})
    if kind == "person":
        _refused(requeue)
        requeue = hub.client.post(url, json={"note": "  "})
    assert requeue.status_code == 202, requeue.text


@pytest.mark.parametrize("kind", ["person", "builder"])
def test_decision_note(tmp_path: Path, kind: str) -> None:
    graph = GATE_YAML.replace("executor: runner", "executor: runner\n    acts_on_hub: true", 1)
    world, chunk = _chunk(tmp_path, graph, kind=kind)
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
    if kind == "person":
        _refused(resolved)
        resolved = hub.client.post(url, json={"choice": "approve"})
    assert resolved.status_code == 200, resolved.text


@pytest.mark.parametrize("operation", ["restart", "group"])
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
    response = client.post(f"{path}/{operation}", json=body)
    _refused(response)
    assert {ref["ref"] for ref in client.get(path).json()["work_refs"]} == {"1"}
    with world.hub.engine.connect() as conn:
        assert conn.execute(hub_scoped(sa.select(s.chunk_restarts))).all() == []
