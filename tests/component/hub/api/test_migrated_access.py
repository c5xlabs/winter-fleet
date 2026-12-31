"""People with memberships before project grants keep their tenant-wide access after upgrade."""

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import text

from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.scaffolding import build_hub, migrate_to, pointer_token, seed_session
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.hub.auth.models import User

# Independent of today's role expansion: the capabilities of the legacy memberships. An admin holds every verb, so
# one added since is theirs too.
_GUEST = {"fleet:view"}
_CONTRIBUTOR = _GUEST | {
    "chunk:ingest",
    "chunk:control",
    "question:answer",
    "gate:resolve",
    "queue:reorder",
    "transcript:read",
    "garden:triage",
}
_ADMIN = _CONTRIBUTOR | {
    "runner:pause",
    "runner:retire",
    "runner:add",
    "graph:edit",
    "user:manage",
    "analytics:admin",
    "config:edit",
    "routine:edit",
    "cadence:edit",
    "link:edit",
    "project:edit",
    "sentinel:edit",
}
_ACCESS = {"admin": _ADMIN, "contributor": _CONTRIBUTOR, "guest": _GUEST}


def test_legacy_members_keep_their_reach_and_all_can_read_the_backlog(tmp_path: Path) -> None:
    runner, engine = migrate_to(tmp_path, "20261224_0900_marks")
    at = datetime(2026, 12, 1, tzinfo=UTC)
    users = {
        role: User(user_id=f"usr_{role}", username=role, display_name=role, email=None, created_at=at)
        for role in _ACCESS
    }
    with engine.begin() as conn:
        for role, user in users.items():
            params = {"id": user.user_id, "role": role, "at": at}
            conn.execute(
                text("INSERT INTO users (id, username, display_name, created_at) VALUES (:id, :role, :role, :at)"),
                params,
            )
            conn.execute(
                text(
                    "INSERT INTO membership_facts (tenant_id, user_id, role, set_at, set_by)"
                    " SELECT tenant_id, :id, :role, :at, 'bootstrap' FROM tenants"
                ),
                params,
            )
    runner.upgrade("head")
    flags = resolve_flags(FLAG_REGISTRY, "hub", {"project-access": True}).flags
    hub = build_hub(tmp_path, migrated_engine=engine, auth_mode="oauth", flags=flags)
    sessions = {role: {"Authorization": f"Bearer {seed_session(hub, user)}"} for role, user in users.items()}
    created = hub.client.post(
        "/api/chunks",
        headers=sessions["contributor"],
        json={"tokens": [pointer_token({"source": "default", "ref": "1"})]},
    )
    assert created.status_code == 201, created.text
    chunk = created.json()["chunk_id"]
    for role, headers in sessions.items():
        me = hub.client.get("/api/me", headers=headers).json()
        assert me["role"] == role
        assert me["reach"] == {"tenant": sorted(_ACCESS[role]), "projects": {}}
        backlog = hub.client.get("/api/backlog", headers=headers)
        assert backlog.status_code == 200, backlog.text
        assert [entry["chunk_id"] for entry in backlog.json()["entries"]] == [chunk]
    assert hub.client.post(f"/api/chunks/{chunk}/promote", headers=sessions["guest"]).status_code == 403
    assert hub.client.post(f"/api/chunks/{chunk}/promote", headers=sessions["admin"]).status_code == 202
