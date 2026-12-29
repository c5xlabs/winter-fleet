"""Present repository-seeded keys through real request admission."""

from datetime import timedelta
from pathlib import Path

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import event
from sqlalchemy.engine import ExecutionContext
from sqlalchemy.engine.interfaces import DBAPICursor

from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.reach_seeds import builtin_role
from tests.support.route_classes import HUB_LEVEL
from tests.support.scaffolding import (
    HubHarness,
    build_hub,
    capture_statements,
    default_tenant,
    hub_level_connections,
    hub_store_connections,
    seed_grant,
    seed_membership,
    seed_project,
    seed_session,
    seed_user,
)
from winter_fleet.auth_core import Role
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.foundation.instants import iso_utc
from winter_fleet.foundation.platform_tracing.handle import build_platform_tracing
from winter_fleet.foundation.tenants import TENANT_HEADER
from winter_fleet.foundation.trace_export.config import TracingConfig
from winter_fleet.hub.auth.internal.key_standing import KeyStanding
from winter_fleet.hub.auth.keys import AccessKey, AsIdentity, AsPerson, Ended, KeyToken
from winter_fleet.hub.auth.models import User
from winter_fleet.hub.auth.reach import Project
from winter_fleet.hub.store.internal.access_key_store import AccessKeyStore

_FLAGS = resolve_flags(FLAG_REGISTRY, "hub", {"access-keys": True, "project-access": True}).flags
_WINTER = "/api/projects/winter"


@pytest.fixture
def hub(tmp_path: Path) -> HubHarness:
    hub = build_hub(tmp_path, auth_mode="oauth", flags=_FLAGS)
    seed_project(hub.engine, "blizzard")
    return hub


@pytest.fixture
def owner(hub: HubHarness) -> User:
    return seed_user(hub, username="owner", role=Role.SUPERUSER)


def _key(
    hub: HubHarness, owner: User, *, identity: str | None = None, state: str = "live", role: Role = Role.GUEST
) -> dict[str, str]:
    token = KeyToken.mint()
    now = hub.clock.now()
    grant = (
        AsIdentity(identity)
        if identity
        else AsPerson(builtin_role(hub, role), Project(seed_project(hub.engine, "winter")))
    )
    key = AccessKey(
        "key_test",
        owner.user_id,
        "builder",
        token.plaintext[-4:],
        grant,
        now - timedelta(days=1),
        now if state == "expired" else now + timedelta(days=1),
        Ended("revoked", owner.user_id, now) if state == "revoked" else None,
    )
    AccessKeyStore(hub_store_connections(hub.engine)).add(key, token.hash)
    return {"Authorization": f"Bearer {token.plaintext}"}


def test_key_is_limited_to_one_tenant_project_and_role(hub: HubHarness, owner: User) -> None:
    headers = _key(hub, owner)
    assert hub.client.get(_WINTER, headers=headers).status_code == 200
    assert hub.client.patch(_WINTER, headers=headers, json={"description": "no"}).status_code == 403
    assert hub.client.get("/api/projects/blizzard", headers=headers).status_code == 404
    me = hub.client.get("/api/me", headers=headers).json()
    assert not me["hub_admin"] and not me["permissions"]
    assert [item["tenant_id"] for item in me["tenants"]] == [default_tenant(hub.engine)]
    assert list(me["reach"]["projects"]) == [hub.client.get(_WINTER, headers=headers).json()["project_id"]]
    assert hub.client.get("/api/keys/self", headers=headers).json()["key"]["name"] == "builder"
    hub.client.cookies.set("bz_session", seed_session(hub, owner))
    assert hub.client.get("/api/projects/blizzard", headers=headers).status_code == 200
    assert hub.client.get("/api/keys/self", headers=headers).status_code == 401


def test_identity_is_rechecked_and_capped_by_its_person(hub: HubHarness, owner: User) -> None:
    admin = {"Authorization": f"Bearer {seed_session(hub, owner)}"}
    guest = seed_user(hub, username="reader", role=Role.GUEST)
    body = {
        "name": "bot",
        "area": {"kind": "project", "project_id": seed_project(hub.engine, "winter")},
        "role_id": builtin_role(hub, Role.GUEST),
    }
    created = hub.client.post("/api/identities", json=body, headers=admin)
    assert created.status_code == 201, created.text
    identity = created.json()["identity_id"]
    headers = _key(hub, guest, identity=identity)
    assert hub.client.get(_WINTER, headers=headers).status_code == 200
    assert hub.client.get("/api/projects/blizzard", headers=headers).status_code == 404
    update = {"role_id": builtin_role(hub, Role.ADMIN)}
    changed = hub.client.patch(f"/api/identities/{identity}", json=update, headers=admin)
    assert changed.status_code == 200, changed.text
    assert hub.client.patch(_WINTER, headers=headers, json={"description": "no"}).status_code == 403
    assert hub.client.get(_WINTER, headers=headers).status_code == 200


def test_person_narrowing_takes_effect_next_call(hub: HubHarness) -> None:
    person = seed_user(hub, username="editor", role=Role.ADMIN)
    headers = _key(hub, person, role=Role.ADMIN)
    edit = {"description": "updated"}
    assert hub.client.patch(_WINTER, headers=headers, json=edit).status_code == 200
    seed_grant(
        hub.engine, default_tenant(hub.engine), person.user_id, None, builtin_role(hub, Role.GUEST), at=hub.clock.now()
    )
    assert hub.client.patch(_WINTER, headers=headers, json=edit).status_code == 403
    assert hub.client.get(_WINTER, headers=headers).status_code == 200


def test_identity_narrowing_takes_effect_next_call(hub: HubHarness, owner: User) -> None:
    seed_project(hub.engine, "winter")
    admin = {"Authorization": f"Bearer {seed_session(hub, owner)}"}
    body = {"name": "bot", "area": {"kind": "tenant"}, "role_id": builtin_role(hub, Role.ADMIN)}
    identity = hub.client.post("/api/identities", json=body, headers=admin).json()["identity_id"]
    headers = _key(hub, owner, identity=identity)
    edit = {"description": "updated"}
    assert hub.client.patch(_WINTER, headers=headers, json=edit).status_code == 200
    update = {"role_id": builtin_role(hub, Role.GUEST)}
    assert hub.client.patch(f"/api/identities/{identity}", json=update, headers=admin).status_code == 200
    assert hub.client.patch(_WINTER, headers=headers, json=edit).status_code == 403


@pytest.mark.parametrize("state", ["expired", "revoked"])
def test_inactive_key(hub: HubHarness, owner: User, state: str) -> None:
    headers = _key(hub, owner, state=state)
    response = hub.client.get(_WINTER, headers=headers)
    assert response.status_code == 401
    problem = response.json()
    assert problem["type"].endswith(f":key-{state}")
    assert (problem["name"], problem["at"]) == ("builder", iso_utc(hub.clock.now()))
    for path in ("/api/events", "/api/events/actors"):
        refused = hub.client.get(path, headers=headers)
        assert refused.status_code == 401
        assert refused.json()["type"] == problem["type"]
        assert refused.headers["content-type"] == 'application/problem+json; profile="urn:blizzard:access-key"'


def test_unknown_and_wrong_tenant(hub: HubHarness, owner: User) -> None:
    response = hub.client.get(_WINTER, headers={"Authorization": "Bearer wfk_unknown"})
    assert response.status_code == 401 and response.json()["type"].endswith(":authentication-unresolved")
    headers = _key(hub, owner)
    other = hub.add_tenant("other")
    seed_membership(hub.engine, other.tenant, owner.user_id, Role.ADMIN)
    assert len(hub.client.get("/api/me", headers=headers).json()["tenants"]) == 1
    headers[TENANT_HEADER] = other.tenant
    for path in (_WINTER, "/api/me"):
        response = hub.client.get(path, headers=headers)
        assert response.status_code == 404 and response.json()["type"].endswith(":tenant-not-found")


def test_no_session_exchange_or_hub_permissions(hub: HubHarness, owner: User) -> None:
    headers = _key(hub, owner)
    params = {
        "client": "cli",
        "state": "test",
        "redirect_uri": "http://127.0.0.1:54321/callback",
        "code_challenge": "a" * 43,
    }
    response = hub.client.get("/api/auth/authorize", params=params, headers=headers, follow_redirects=False)
    assert response.status_code == 401, response.text
    for method, path in sorted(HUB_LEVEL):
        url = path.format(user_id=owner.user_id, tenant_id=default_tenant(hub.engine), name="test")
        response = hub.client.request(method, url, headers=headers)
        assert response.status_code == 401, (path, response.text)


def test_last_used_changes_only_after_one_minute(hub: HubHarness, owner: User) -> None:
    headers = _key(hub, owner)
    start = hub.clock.now()
    for seconds, expected in [(0, 0), (59, 0), (1, 60)]:
        hub.clock.advance(timedelta(seconds=seconds))
        assert hub.client.get(_WINTER, headers=headers).status_code == 200
        [(_, last)] = AccessKeyStore(hub_store_connections(hub.engine)).recent(start, owner.user_id)
        assert last == start + timedelta(seconds=expected)


def test_stale_last_used_observations_only_write_once(hub: HubHarness, owner: User) -> None:
    _key(hub, owner)
    standing = KeyStanding(hub_level_connections(hub.engine))
    tenant = default_tenant(hub.engine)
    now = hub.clock.now()
    affected: list[int] = []

    def record_update(
        conn: object,
        cursor: DBAPICursor,
        statement: str,
        parameters: object,
        context: ExecutionContext,
        executemany: bool,
    ) -> None:
        if context.isupdate and "last_used_at" in statement:
            affected.append(cursor.rowcount)

    event.listen(hub.engine, "after_cursor_execute", record_update)
    try:
        # Both admissions observed an unused key before either wrote.
        for _ in range(2):
            standing.touch(tenant, "key_test", now, now - timedelta(minutes=1))
    finally:
        event.remove(hub.engine, "after_cursor_execute", record_update)
    assert affected == [1, 0]


def test_sign_in_disabled(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, flags=_FLAGS)
    for path in ("/api/projects", "/api/me", "/api/admin/tenants"):
        response = hub.client.get(path, headers={"Authorization": "Bearer wfk_unknown"})
        assert response.status_code == 409 and response.json()["type"].endswith(":sign-in-disabled")


def test_dark_key_is_an_unrecognized_session(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, auth_mode="oauth")
    headers = _key(hub, seed_user(hub, username="owner", role=Role.ADMIN))
    response = hub.client.get("/api/projects", headers=headers)
    assert response.status_code == 401 and response.json()["type"].endswith(":authentication-required")


def test_trace_check_does_not_repeat_grant_reads(hub: HubHarness, owner: User) -> None:
    headers = _key(hub, owner)
    assert hub.client.get("/api/me", headers=headers).status_code == 200
    with capture_statements(hub.engine) as plain:
        assert hub.client.get("/api/me", headers=headers).status_code == 200
    headers["traceparent"] = f"00-{'a' * 32}-{'b' * 16}-01"
    with capture_statements(hub.engine) as traced:
        assert hub.client.get("/api/me", headers=headers).status_code == 200
    grants = [sql for sql, _ in plain if "grant_facts" in sql]
    assert grants and [sql for sql, _ in traced if "grant_facts" in sql] == grants


def test_trace_continues_only_while_live(tmp_path: Path) -> None:
    exporter = InMemorySpanExporter()
    tracing = build_platform_tracing(
        TracingConfig(platform=True, platform_sample_ratio=1.0),
        {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:4318"},
        resource={"service.name": "hub-test"},
        scope="blizzard.hub.platform",
        scope_version="1",
        exporter=exporter,
    )
    hub = build_hub(tmp_path, auth_mode="oauth", flags=_FLAGS, platform_tracing=tracing)
    headers = _key(hub, seed_user(hub, username="owner", role=Role.ADMIN))
    headers["traceparent"] = f"00-{'a' * 32}-{'b' * 16}-01"
    assert hub.client.get("/api/health", headers=headers).status_code == 200
    [(_, last)] = AccessKeyStore(hub_store_connections(hub.engine)).recent(hub.clock.now(), None)
    assert last is None
    assert hub.client.get("/api/me", headers=headers).status_code == 200
    hub.clock.advance(timedelta(days=1))
    assert hub.client.get("/api/me", headers=headers).status_code == 401
    tracing.shutdown(5.0)
    [probe] = [s for s in exporter.get_finished_spans() if s.name == "GET /api/health"]
    assert probe.parent and probe.parent.trace_id == int("a" * 32, 16)
    live, expired = [s for s in exporter.get_finished_spans() if s.kind.name == "SERVER" and s.name == "GET /api/me"]
    assert live.parent and live.parent.trace_id == int("a" * 32, 16)
    assert expired.parent is None
