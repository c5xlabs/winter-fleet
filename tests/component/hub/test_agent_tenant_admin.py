"""Hub administration acts stay with the visit that authorized them."""

from pathlib import Path

import sqlalchemy as sa

from tests.component.hub.test_agent_principal import agent_visit
from tests.support.scaffolding import hub_scoped
from winter_fleet.hub.store import schema as s


def test_visit_creates_tenant_and_mints_packaged_graphs(tmp_path: Path) -> None:
    visit = agent_visit(tmp_path, superuser=True)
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
