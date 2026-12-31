"""Observe the shared dependency refusals of every operation the operator CLI and the board call."""

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from pydantic import BaseModel

from tests.support.hub_request_auth import bearer
from tests.support.operator_dependency_discovery import gate_permissions, made_by, operator_dependencies
from tests.support.reach_seeds import seed_member_with
from tests.support.refusal_observation import RefusalObservation, observe_refusal, refusal_mismatches
from tests.support.scaffolding import (
    HubHarness,
    build_hub,
    link_project,
    seed_membership,
    seed_project,
    seed_runner,
    seed_session,
    seed_user,
)
from tests.support.store_free_process import store_free
from winter_fleet.auth_core import Permission, Role
from winter_fleet.cli.config_inputs import packaged_flag_registry
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.hub.api.access import gate, project_path
from winter_fleet.hub.api.auth_session import require_hub
from winter_fleet.hub.api.problem_declarations import (
    OPERATOR_DEPENDENCY_DECLARATIONS,
    UNDECLARED_PERMISSION_REFUSALS,
)
from winter_fleet.hub.app import create_app_for_export
from winter_fleet.wire.auth import (
    AuthenticationRequiredProblem,
    PermissionRequiredProblem,
    RunnerCredentialForbiddenProblem,
)
from winter_fleet.wire.flags import HubFlagOffProblem
from winter_fleet.wire.problem import HubStoreUnavailableProblem
from winter_fleet.wire.project import ProjectRequiredProblem, UnknownProjectProblem
from winter_fleet.wire.tenant import TenantCredentialMismatchProblem, TenantNotFoundProblem, TenantRequiredProblem

Operation = tuple[str, str]
_KEYS_ON = resolve_flags(packaged_flag_registry(), "hub", {"access-keys": True}).flags
_PARAMETER = re.compile(r"\{([^}:]+)(?::[^}]+)?\}")


def _declaring(status: int, model: type[BaseModel]) -> set[Operation]:
    return {
        (declaration.method, declaration.path)
        for declaration in OPERATOR_DEPENDENCY_DECLARATIONS
        if (declaration.status_code, declaration.model) == (status, model)
    }


def _url(path: str, **values: str) -> str:
    return _PARAMETER.sub(lambda match: values.get(match.group(1), "missing"), path)


def _schema_path(path: str) -> str:
    return path.replace("{name:path}", "{name}")


def _observe_each(
    hub: HubHarness,
    operations: set[Operation],
    status: int,
    model: type[BaseModel],
    send: Callable[[TestClient, str, str], Response],
    detail: Any = None,
    *,
    problem_type: str | None = None,
) -> list[str]:
    """Send each operation's refused request and return every mismatch with its declaration."""
    assert hub.app is not None
    client = TestClient(hub.app)
    spec = hub.app.openapi()
    mismatches: list[str] = []
    for method, path in sorted(operations):
        response = send(client, method, path)
        if (response.status_code, response.headers["content-type"]) != (status, "application/problem+json"):
            mismatches.append(f"{method} {path}: answered {response.status_code} {response.text}")
            continue
        observations: list[RefusalObservation] = []
        observe_refusal(observations, response, method, _schema_path(path), status, model)
        if detail is not None:
            assert response.json()["detail"] == detail, (method, path, response.text)
        if problem_type is not None:
            assert response.json()["type"] == problem_type, (method, path, response.text)
        mismatches.extend(f"{method} {path}: {failure}" for failure in refusal_mismatches(spec, observations[0]))
    return mismatches


def test_each_dependency_declares_exactly_the_operations_reaching_it() -> None:
    reached = operator_dependencies(create_app_for_export(packaged_flag_registry()))
    assert _declaring(401, AuthenticationRequiredProblem) == reached.authentication
    assert _declaring(403, PermissionRequiredProblem) == reached.permission - UNDECLARED_PERMISSION_REFUSALS
    assert _declaring(400, TenantCredentialMismatchProblem) == reached.tenant
    assert _declaring(404, TenantNotFoundProblem) == reached.tenant
    assert _declaring(409, TenantRequiredProblem) == reached.tenant
    assert _declaring(422, ProjectRequiredProblem) == reached.project
    # The deprecated route has a released closed 404 union. Its flag refusal keeps the legacy envelope.
    assert _declaring(404, HubFlagOffProblem) == reached.flag - {("POST", "/api/users/{user_id}/role")}
    assert _declaring(503, HubStoreUnavailableProblem) == reached.store


def test_gate_discovery_reads_the_injected_hub_gate_and_its_permission() -> None:
    permission = Permission.USER_MANAGE
    alternative = Permission.MEMBERSHIP_GRANT_ANY
    hub_gate = require_hub(permission)
    assert made_by(hub_gate, require_hub)
    assert gate_permissions(hub_gate) == {permission}
    assert gate_permissions(gate(permission)) == {permission}
    assert gate_permissions(gate(permission, or_hub=alternative)) == {permission, alternative}
    writers = (Permission.CADENCE_EDIT, Permission.CHUNK_INGEST)
    assert gate_permissions(gate(Permission.FLEET_VIEW, at=project_path, or_project=writers)) == {
        Permission.FLEET_VIEW,
        *writers,
    }
    assert gate_permissions(lambda: None) is None


def test_authentication_refusals_match_each_operation(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, auth_mode="oauth", flags=_KEYS_ON)
    mismatches = _observe_each(
        hub,
        _declaring(401, AuthenticationRequiredProblem),
        401,
        AuthenticationRequiredProblem,
        lambda client, method, path: client.request(method, _url(path), json={}),
        "authentication required",
        problem_type="urn:blizzard:problem:authentication-required",
    )
    assert mismatches == []


def test_ended_step_refusals_match_each_operation(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, auth_mode="oauth", flags=_KEYS_ON)
    assert (
        _observe_each(
            hub,
            _declaring(401, AuthenticationRequiredProblem),
            401,
            AuthenticationRequiredProblem,
            lambda client, method, path: client.request(
                method, _url(path), headers={"Authorization": "Bearer wfw_ended"}, json={}
            ),
            "step-ended",
            problem_type="urn:blizzard:problem:step-ended",
        )
        == []
    )


def test_permission_refusals_match_each_operation(tmp_path: Path) -> None:
    flags = resolve_flags(
        packaged_flag_registry(),
        "hub",
        {"project-access": True, "access-keys": True, "agent-access": True, "sentinels": True},
    ).flags
    hub = build_hub(tmp_path, auth_mode="oauth", flags=flags)
    holds_nothing = seed_member_with(hub, "holds-nothing", {})
    mismatches = _observe_each(
        hub,
        _declaring(403, PermissionRequiredProblem),
        403,
        PermissionRequiredProblem,
        lambda client, method, path: client.request(
            method, _url(path, project="default"), headers=holds_nothing, json={}
        ),
    )
    assert mismatches == []


def test_tenant_refusals_match_each_operation(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, auth_mode="oauth", flags=_KEYS_ON)
    user = seed_user(hub, username="admin", role=Role.ADMIN)
    session = bearer(seed_session(hub, user))
    created = hub.client.post("/api/hosts", json={"name": "box"}, headers=session)
    assert created.status_code == 201, created.text
    host = bearer(created.json()["token"])
    operations = _declaring(404, TenantNotFoundProblem)
    unknown = _observe_each(
        hub,
        operations,
        404,
        TenantNotFoundProblem,
        lambda client, method, path: client.request(
            method, _url(path), headers={**session, "X-Winter-Tenant": "tn_missing"}, json={}
        ),
        "no such tenant",
    )
    other = hub.add_tenant("other")
    seed_membership(hub.engine, other.tenant, user.user_id, Role.ADMIN)
    mismatched = _observe_each(
        hub,
        operations,
        400,
        TenantCredentialMismatchProblem,
        lambda client, method, path: client.request(
            method, _url(path), headers={**host, "X-Winter-Tenant": other.tenant}, json={}
        ),
    )
    required = _observe_each(
        hub,
        operations,
        409,
        TenantRequiredProblem,
        lambda client, method, path: client.request(method, _url(path), headers=session, json={}),
        "name the tenant to act in with X-Winter-Tenant",
    )
    assert unknown + mismatched + required == []


_SPAN = {"since": "2026-01-01T00:00:00Z", "until": "2026-02-01T00:00:00Z"}
#: A body each hub-level operation validates before it resolves its service, so the store's absence is reached.
_STORE_REQUESTS: dict[Operation, dict[str, Any]] = {
    ("POST", "/api/egress/backfill"): {"json": _SPAN},
    ("POST", "/api/egress/reset"): {"json": {"dataset": "steps", "to": _SPAN["since"]}},
    ("POST", "/api/traces/replay"): {"json": _SPAN},
    ("POST", "/api/admin/tenants"): {"json": {"name": "acme"}},
    ("POST", "/api/admin/tenants/{tenant_id}/carry-over"): {"json": {"user_id": "usr_missing"}},
    ("PATCH", "/api/admin/tenants/{tenant_id}"): {"json": {"name": "acme"}},
}


@pytest.mark.parametrize("mode", ["none", "oauth"])
def test_store_unavailable_refusals_match_each_operation(tmp_path: Path, mode: str) -> None:
    # Key routes require sign-in before admission; hub-admin routes need the implicit operator without a store.
    operations = _declaring(503, HubStoreUnavailableProblem)
    keys = {op for op in operations if op[1].startswith(("/api/keys", "/api/tenant/keys"))}
    hub = build_hub(tmp_path, auth_mode=mode, flags=_KEYS_ON)
    assert hub.app is not None
    with store_free(hub.app, flags={"access-keys": True}):
        mismatches = _observe_each(
            hub,
            keys if mode == "oauth" else operations - keys,
            503,
            HubStoreUnavailableProblem,
            lambda client, method, path: client.request(
                method, _url(path), **_STORE_REQUESTS.get((method, path), {"json": {}})
            ),
        )
    assert mismatches == []


#: A request reaching the project requirement, for each operation that needs more than its path to reach it.
_PROJECT_REQUESTS: dict[Operation, dict[str, Any]] = {
    ("GET", "/api/findings"): {"params": {"routine": "r"}},
    ("GET", "/api/findings/classes"): {"params": {"routine": "r"}},
    ("GET", "/api/routines/proposal-counts"): {"params": {**_SPAN, "routine": "r"}},
    ("GET", "/api/routines/trend"): {"params": {**_SPAN, "routine": "r", "introduced_boundary": _SPAN["since"]}},
    ("POST", "/api/chunks"): {"json": {"tokens": ["default:1"]}},
    ("POST", "/api/garden-proposals"): {"json": {"class": "c", "title": "t", "body": "b"}},
    ("POST", "/api/work-sources/{source}/items"): {"json": {"title": "t", "body": "b"}},
}


def test_project_required_refusals_match_each_operation(tmp_path: Path) -> None:
    hub = build_hub(tmp_path)
    link_project(hub.engine, project=seed_project(hub.engine, "second"), source="default")
    mismatches = _observe_each(
        hub,
        _declaring(422, ProjectRequiredProblem),
        422,
        ProjectRequiredProblem,
        lambda client, method, path: client.request(
            method, _url(path, source="hub"), **_PROJECT_REQUESTS.get((method, path), {"json": {}})
        ),
    )
    assert mismatches == []


def test_event_actor_dependency_refusals_match_the_wire(tmp_path: Path) -> None:
    hub = build_hub(tmp_path)
    assert hub.app is not None
    path = "/api/events/actors"
    runner = seed_runner(hub, "r1")
    spec = hub.app.openapi()
    observations: list[RefusalObservation] = []
    observe_refusal(
        observations, hub.client.get(path, headers=bearer(runner)), "get", path, 403, RunnerCredentialForbiddenProblem
    )
    observe_refusal(
        observations,
        hub.client.get(path, params={"project": "no-such-project"}),
        "get",
        path,
        422,
        UnknownProjectProblem,
    )
    for observation in observations:
        assert refusal_mismatches(spec, observation) == []
    assert set(spec["paths"][path]["get"]["responses"]["422"]["content"]) == {
        "application/json",
        "application/problem+json",
    }
