"""Hub authority exercised by a visit is attributed in its issuing tenant."""

from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.support.agent_visit import agent_visit
from tests.support.scaffolding import hub_scoped, seed_user
from winter_fleet.auth_core import Role
from winter_fleet.hub.auth.signing import SigningKeyService
from winter_fleet.hub.store import schema as s


def test_visit_records_only_effective_hub_admin_changes_and_rotation(tmp_path: Path) -> None:
    visit = agent_visit(tmp_path, superuser=True)
    hub = visit.hub
    target = seed_user(hub, username="lee", role=Role.GUEST)
    hub.client.cookies.clear()
    path = f"/api/admin/hub-admins/{target.user_id}"
    for method, status in (("PUT", 200), ("DELETE", 204)):
        for _ in range(2):
            response = hub.client.request(method, path, headers=visit.headers)
            assert response.status_code == status, response.text
    assert hub.client.delete(f"/api/admin/hub-admins/{visit.person}", headers=visit.headers).status_code == 409
    response = hub.client.post("/api/auth/rotate-signing-key", headers=visit.headers)
    assert response.status_code == 204, response.text
    kid = hub.client.get("/api/auth/jwks.json").json()["keys"][0]["kid"]
    with hub.engine.connect() as conn:
        acts = conn.execute(hub_scoped(sa.select(s.acts).where(s.acts.c.verb == "hub-admin:grant"))).all()
    assert sorted((a.kind, a.subject_id) for a in acts) == [
        ("hub-admin.grant", target.user_id),
        ("hub-admin.revoke", target.user_id),
        ("signing-key.rotate", kid),
    ]
    for act in acts:
        assert (act.tenant_id, act.user_id) == (hub.tenant, visit.person)
        assert (act.via, act.via_id, act.via_name) == ("agent", visit.chunk, "build")


def test_failed_act_commit_restores_both_signing_generations(tmp_path: Path) -> None:
    signing = SigningKeyService(tmp_path)
    signing.rotate()
    before = signing.public_jwks()
    keys = set(tmp_path.glob("*.pem"))

    @contextmanager
    def failed_commit(kid: str) -> Generator[None]:
        yield
        raise RuntimeError(f"commit failed for {kid}")

    with pytest.raises(RuntimeError, match="commit failed"):
        signing.rotate(failed_commit)
    assert signing.public_jwks() == before
    assert SigningKeyService(tmp_path).public_jwks() == before
    assert set(tmp_path.glob("*.pem")) == keys
