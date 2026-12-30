"""Graph edits are bounded by the work reaching the name, including through another graph."""

from pathlib import Path

import pytest

from tests.support.claim_world import NEXT, ClaimWorld
from tests.support.reach_seeds import seed_member_with, seed_role
from tests.support.scaffolding import default_project
from tests.support.step_grants import ACCESS_FLAGS, ACTING
from winter_fleet.auth_core import Permission
from winter_fleet.hub.api.held_graphs import HeldGraphs
from winter_fleet.hub.domain.graph.model import Graph, IReadGraphRepository
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction


@pytest.mark.parametrize("work", ["cadence", "chunk"])
def test_graph_editor_is_held_to_reaching_work(tmp_path: Path, work: str) -> None:
    world = ClaimWorld(tmp_path, None, flags=ACCESS_FLAGS)
    world.sign_in("root")
    hub = world.hub
    client = hub.client
    editor = seed_member_with(hub, "editor", {None: seed_role(hub, [Permission.GRAPH_EDIT, Permission.CONFIG_EDIT])})

    def mint(body: str) -> str:
        response = client.post("/api/graphs", json={"definition_yaml": body})
        assert response.status_code == 201, response.text
        return "/api/graphs/" + response.json()["graph_id"]

    target = mint(ACTING.replace("default", "target"))
    other = mint(ACTING.replace("default", "other"))
    mint(NEXT.replace("to: done", "to: graph:target"))
    if work == "cadence":
        project = "/api/projects/" + default_project(hub.engine)
        routine = {"slug": "sweep", "graph_name": "default", "default_scope_slug": "blizzard"}
        created = client.post(project + "/routines", json=routine)
        assert created.status_code == 201, created.text
        created = client.post(
            project + "/cadences",
            json={
                "slug": "nightly",
                "spacing": "1d",
                "chores": [{"key": "a", "routine": "sweep"}],
                "run_as": {"kind": "person"},
            },
        )
    else:
        created = client.post("/api/chunks", json={"tokens": ["default:1"], "run_as": {"kind": "person"}})
    assert created.status_code == 201, created.text
    client.cookies.clear()
    synced = client.post("/api/graphs/sync", headers=editor)
    assert synced.status_code == 403, synced.text
    assert synced.json()["type"] == "urn:blizzard:problem:outranked-by-work"
    world.sign_in("root")
    assert client.patch("/api/settings", json={"default_graph": "baseline"}).is_success
    client.cookies.clear()
    before = hub.default_adapter(IReadGraphRepository).list_summaries()
    for path, name, allowed in [(target, "target", False), (other, "other", True)]:
        for response in (
            client.patch(path, json={"follow_latest": True}, headers=editor),
            client.post(path + "/follow-latest", json={"follow_latest": False}, headers=editor),
            client.post(path + "/retire", headers=editor),
            client.post(path + "/enable", headers=editor),
            client.patch("/api/settings", json={"default_graph": name}, headers=editor),
            client.post("/api/graphs", json={"definition_yaml": NEXT.replace("default", name)}, headers=editor),
        ):
            if allowed:
                assert response.is_success, response.text
            else:
                assert response.status_code == 403, response.text
                assert response.json()["type"] == "urn:blizzard:problem:outranked-by-work"
        if not allowed:
            assert hub.default_adapter(IReadGraphRepository).list_summaries() == before


def test_mint_rechecks_newly_reaching_work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = ClaimWorld(tmp_path, None, flags=ACCESS_FLAGS)
    world.sign_in("root")
    hub = world.hub
    client = hub.client
    editor = seed_member_with(hub, "editor", {None: seed_role(hub, [Permission.GRAPH_EDIT])})
    for definition in (ACTING.replace("default", "leaf"), NEXT.replace("to: done", "to: graph:leaf")):
        minted = client.post("/api/graphs", json={"definition_yaml": definition})
        assert minted.status_code == 201, minted.text
    graphs = hub.default_adapter(IReadGraphRepository)
    before = graphs.list_summaries()
    body = {"definition_yaml": NEXT.replace("default", "leaf")}
    original = HeldGraphs.check

    def add_work_after_check(held: HeldGraphs, graph: Graph, *, transaction: LockedTransaction | None) -> None:
        original(held, graph, transaction=transaction)
        monkeypatch.setattr(HeldGraphs, "check", original)
        world.sign_in("root")
        created = client.post("/api/chunks", json={"tokens": ["default:1"], "run_as": {"kind": "person"}})
        assert created.status_code == 201, created.text
        path = "/api/chunks/" + created.json()["chunk_id"]
        assert client.post(path + "/promote").status_code == 202
        assert client.get(path).json()["graph_id"] == minted.json()["graph_id"]
        client.cookies.clear()
        assert client.post("/api/graphs", json=body, headers=editor).status_code == 403

    client.cookies.clear()
    monkeypatch.setattr(HeldGraphs, "check", add_work_after_check)
    response = client.post("/api/graphs", json=body, headers=editor)
    assert (response.status_code, len(graphs.list_summaries()) - len(before)) == (403, 0)
    assert response.json()["type"] == "urn:blizzard:problem:outranked-by-work"


@pytest.mark.parametrize("action", ["retire", "enable", "patch", "follow-latest", "settings"])
def test_graph_edits_recheck_reach_after_preflight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    world = ClaimWorld(tmp_path, None, flags=ACCESS_FLAGS)
    world.sign_in("root")
    hub = world.hub
    client = hub.client
    editor = seed_member_with(hub, "editor", {None: seed_role(hub, [Permission.GRAPH_EDIT, Permission.CONFIG_EDIT])})
    minted = client.post("/api/graphs", json={"definition_yaml": ACTING.replace("default", "leaf")})
    assert minted.status_code == 201, minted.text
    graph_id = minted.json()["graph_id"]
    path = "/api/graphs/" + graph_id
    if action == "enable":
        assert client.post(path + "/retire").is_success
    assert client.post("/api/graphs", json={"definition_yaml": NEXT.replace("to: done", "to: graph:leaf")}).is_success
    original = HeldGraphs.check

    def add_work_after_check(
        held: HeldGraphs, graph: Graph, *, transaction: LockedTransaction | None, retiring: bool = False
    ) -> None:
        original(held, graph, transaction=transaction, retiring=retiring)
        monkeypatch.setattr(HeldGraphs, "check", original)
        world.sign_in("root")
        created = client.post("/api/chunks", json={"tokens": ["default:1"], "run_as": {"kind": "person"}})
        assert created.status_code == 201, created.text
        if action == "settings":
            assert client.patch("/api/settings", json={"default_graph": "leaf"}).is_success
        client.cookies.clear()

    client.cookies.clear()
    monkeypatch.setattr(HeldGraphs, "check", add_work_after_check)
    if action == "settings":
        response = client.patch("/api/settings", json={"default_graph": "baseline"}, headers=editor)
    elif action == "patch":
        response = client.patch(path, json={"follow_latest": True}, headers=editor)
    elif action == "follow-latest":
        response = client.post(path + "/follow-latest", json={"follow_latest": True}, headers=editor)
    else:
        response = client.post(path + "/" + action, headers=editor)
    assert response.status_code == 403, response.text
    assert response.json()["type"] == "urn:blizzard:problem:outranked-by-work"
    graphs = hub.default_adapter(IReadGraphRepository)
    assert graphs.is_retired(graph_id) == (action == "enable")
    assert graphs.follow_latest(graph_id) is None
    if action == "settings":
        world.sign_in("root")
        assert client.get("/api/settings").json()["default_graph"] == "leaf"
