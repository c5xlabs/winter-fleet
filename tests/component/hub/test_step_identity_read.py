"""Resolving a step bearer reads only its automation holder."""

from pathlib import Path

from tests.component.hub.test_agent_principal import agent_visit
from tests.support.scaffolding import capture_statements
from winter_fleet.auth_core import Role


def test_step_identity_read_is_scoped(tmp_path: Path) -> None:
    visit = agent_visit(tmp_path, as_role=Role.CONTRIBUTOR, project_only=True)
    hub = visit.hub
    with capture_statements(hub.engine) as statements:
        response = hub.client.get("/api/me", headers=visit.headers)
    assert response.status_code == 200, response.text
    reads = [params for sql, params in statements if "FROM automation_identities" in sql]
    assert reads
    assert all(visit.identity in params and hub.tenant in params for params in reads)
    assert not any("run_as_identity_id IN" in sql for sql, _ in statements)
