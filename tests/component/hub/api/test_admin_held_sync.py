"""Hub administration alone does not confer the permissions of a tenant's work."""

from pathlib import Path

from tests.support.claim_world import ClaimWorld
from tests.support.scaffolding import seed_hub_admin
from tests.support.step_grants import ACCESS_FLAGS, ACTING
from winter_fleet.hub.domain.graph.model import IReadGraphRepository


def test_hub_graph_sync_checks_the_editors_reach_in_the_target_tenant(tmp_path: Path) -> None:
    world = ClaimWorld(tmp_path, None, flags=ACCESS_FLAGS)
    world.sign_in("root")
    hub = world.hub
    client = hub.client
    assert client.post("/api/graphs", json={"definition_yaml": ACTING}).status_code == 201
    created = client.post("/api/chunks", json={"tokens": ["default:1"], "run_as": {"kind": "person"}})
    assert created.status_code == 201, created.text
    graphs = hub.default_adapter(IReadGraphRepository)

    def versions() -> set[str]:
        return {mint.graph_id for mint in graphs.list_summaries() if mint.name == "default"}

    before = versions()
    seed_hub_admin(hub.engine, world.ada.user_id)
    world.sign_in("ada")
    denied = client.post("/api/admin/graphs/sync")
    assert denied.status_code == 403, denied.text
    assert denied.json()["type"] == "urn:blizzard:problem:outranked-by-work"
    assert versions() == before
    seed_hub_admin(hub.engine, world.root.user_id)
    world.sign_in("root")
    allowed = client.post("/api/admin/graphs/sync")
    assert allowed.status_code == 200, allowed.text
    assert len(versions() - before) == 1
