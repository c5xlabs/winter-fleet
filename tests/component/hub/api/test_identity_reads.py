"""A project manager's identity reads need no fleet view and stop at the managed projects."""

from pathlib import Path

from sqlalchemy import event

from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.reach_seeds import builtin_role, seed_member_with, seed_role
from tests.support.scaffolding import build_hub, seed_project, seed_session, seed_user
from winter_fleet.auth_core import Permission, Role
from winter_fleet.foundation.flags import resolve_flags


def test_identity_reads_follow_management_not_view(tmp_path: Path) -> None:
    flags = resolve_flags(FLAG_REGISTRY, "hub", {"project-access": True}).flags
    hub = build_hub(tmp_path, auth_mode="oauth", flags=flags)
    managed = seed_project(hub.engine, "managed")
    viewed = seed_project(hub.engine, "viewed")
    hidden = seed_project(hub.engine, "hidden")
    manager = seed_member_with(
        hub,
        "manager",
        {managed: seed_role(hub, [Permission.USER_MANAGE]), viewed: seed_role(hub, [Permission.FLEET_VIEW])},
    )
    for key in ("managed", managed):
        response = hub.client.get(f"/api/identity-projects/{key}", headers=manager)
        assert response.status_code == 200, response.text
        assert response.json() == {"project_id": managed}
    for key, status in (("viewed", 403), (hidden, 404), ("missing", 404)):
        response = hub.client.get(f"/api/identity-projects/{key}", headers=manager)
        assert response.status_code == status
        if status == 404:
            assert response.json()["type"] == "urn:blizzard:problem:project-not-found"

    admin = seed_user(hub, username="admin", role=Role.ADMIN)
    headers = {"Authorization": f"Bearer {seed_session(hub, admin)}"}
    guest = builtin_role(hub, Role.GUEST)
    for project in (managed, viewed, hidden, None):
        area = {"kind": "tenant"} if project is None else {"kind": "project", "project_id": project}
        created = hub.client.post(
            "/api/identities", headers=headers, json={"name": project or "wide", "role_id": guest, "area": area}
        )
        assert created.status_code == 201, created.text

    statements: list[str] = []

    def watch(conn: object, cursor: object, statement: str, *args: object) -> None:
        statements.append(statement)

    event.listen(hub.engine, "before_cursor_execute", watch)
    try:
        response = hub.client.get("/api/identities", headers=manager)
    finally:
        event.remove(hub.engine, "before_cursor_execute", watch)
    assert response.status_code == 200, response.text
    assert [item["name"] for item in response.json()] == [managed]
    assert any(
        "automation_identities.project_id IN" in sql and "grant_facts.project_id IN" in sql for sql in statements
    )
    assert any("projects.project_id IN" in sql for sql in statements)
