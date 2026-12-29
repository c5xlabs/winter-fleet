"""Hub settings revisions and the issuing visit's acts commit together."""

from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.support.agent_visit import agent_visit
from tests.support.scaffolding import hub_scoped
from winter_fleet.hub.store import schema as s

PATH = "/api/admin/settings"


@pytest.mark.parametrize("document", [False, True], ids=["patch", "apply"])
def test_agent_settings_revision(tmp_path: Path, document: bool) -> None:
    visit = agent_visit(tmp_path, superuser=True, with_settings=True)
    hub = visit.hub
    client = hub.client
    values = {"annotation_interval_seconds": 7}
    headers = visit.headers
    if document:
        preview = client.post(PATH + "/apply?dry_run=true", headers=headers, json=values)
        assert preview.status_code == 200, preview.text
        assert client.get(PATH, headers=headers).json()["revision"] == 0
        response = client.post(PATH + "/apply", headers=headers, json=values)
    else:
        response = client.patch(PATH, headers={**headers, "If-Match": "0"}, json={"set": values})
    assert response.status_code == 200, response.text
    unchanged = client.post(PATH + "/apply", headers=headers, json=values)
    assert unchanged.status_code == 200, unchanged.text
    (change,) = client.get(PATH + "/changes", headers=headers).json()["changes"]
    assert (change["revision"], change["actor"]) == (1, visit.person)
    with hub.engine.connect() as conn:
        act = conn.execute(hub_scoped(sa.select(s.acts).where(s.acts.c.verb == "settings:admin"))).one()
    assert (act.subject_kind, act.subject_id) == ("hub-settings", "1")
    assert (act.via, act.via_id, act.via_name, act.user_id) == ("agent", visit.chunk, "build", visit.person)
