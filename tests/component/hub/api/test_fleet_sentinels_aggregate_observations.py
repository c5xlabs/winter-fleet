"""Observe every declared problem variant of a runner's calls on sentinels."""

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from httpx2 import Response
from pydantic import BaseModel

from tests.support.credential_runners import seed_credential_runners
from tests.support.direct_auth import admission_for, machine_for
from tests.support.hub_request_auth import bearer
from tests.support.refusal_observation import RefusalObservation, coverage_mismatches, observe_refusal
from tests.support.scaffolding import close_tenant, seed_runner, seed_session
from tests.support.sentinel_world import HARNESSES, SentinelWorld, turn
from tests.support.store_free_process import store_free
from winter_fleet.hub.api.auth import RunnerAuth
from winter_fleet.hub.api.auth_session import AdmittedTenant, resolve_tenant
from winter_fleet.hub.domain.sentinels.spending import LATE_INVOCATIONS
from winter_fleet.hub.domain.sentinels.turns import LATE_TURNS
from winter_fleet.hub.open_tenants import OpenTenants
from winter_fleet.wire.auth import (
    AuthenticationRequiredProblem,
    AuthenticationRevokedProblem,
    AuthenticationUnresolvedProblem,
)
from winter_fleet.wire.flags import HubFlagOffProblem
from winter_fleet.wire.problem import HubStoreUnavailableProblem
from winter_fleet.wire.runner import RunnerRetiredProblem
from winter_fleet.wire.sentinel_lease import (
    ConversationNotFoundProblem,
    InvocationTooLateProblem,
    LeaseLostProblem,
    TurnsTooLateProblem,
    WakeNotInHandProblem,
)
from winter_fleet.wire.tenant import TenantCredentialMismatchProblem, TenantNotFoundProblem

_CONVERSATION = "/api/fleet/sentinels/conversations/{conversation_id}"
_BODIES: dict[str, dict[str, Any]] = {
    "/api/fleet/sentinels/take": {"harnesses": HARNESSES, "counted_free": True},
    f"{_CONVERSATION}/renewals": {},
    f"{_CONVERSATION}/end": {"cause": "rotated"},
    f"{_CONVERSATION}/turns": {"from_seq": 0},
    f"{_CONVERSATION}/invocations": {"invocation_id": "i-1", "model": "m", "input_tokens": 1, "output_tokens": 1},
    f"{_CONVERSATION}/wakes/{{wake_id}}/started": {"session_id": "s", "at": "2027-01-01T00:00:00Z"},
    f"{_CONVERSATION}/wakes/{{wake_id}}/closed": {"outcome": "finished"},
}


@pytest.mark.parametrize("path", _BODIES)
def test_fleet_sentinel_problem_variants(tmp_path: Path, path: str) -> None:
    for root in ("on", "off"):
        (tmp_path / root).mkdir()
    world = SentinelWorld(tmp_path / "on")
    turns, spent = path.endswith("/turns"), path.endswith("/invocations")
    world.identity()
    world.define()
    world.wake_by_hand()
    waiting = world.wake_by_hand()
    runner = world.runner()
    conversation = runner.taken()
    hub = world.hub
    assert hub.app is not None
    client = TestClient(hub.app)
    live = bearer(seed_runner(hub, "rn-1"))
    hub.client.cookies.set("bz_session", seed_session(hub, world.ada))
    _, revoked, retired = seed_credential_runners(hub)
    other = hub.add_tenant("other")
    held = {"conversation_id": conversation["conversation_id"], "wake_id": conversation["wake"]["wake_id"]}
    url = path.format(**held)
    version = {} if path.endswith("take") else {"version": conversation["lease"]["version"]}
    body = _BODIES[path] | version
    if turns:
        body |= {"turns": [turn("On it.", held["wake_id"])]}
    if spent:
        body |= {"wake_id": held["wake_id"]}
    observations: list[RefusalObservation] = []

    def observe(response: Response, status: int, model: type[BaseModel]) -> None:
        observe_refusal(observations, response, "post", path, status, model)

    for headers, status, model in (
        ({}, 401, AuthenticationRequiredProblem),
        (bearer("unknown"), 401, AuthenticationUnresolvedProblem),
        (bearer(revoked), 401, AuthenticationRevokedProblem),
        (bearer(retired), 403, RunnerRetiredProblem),
        ({**live, "X-Winter-Tenant": other.tenant}, 400, TenantCredentialMismatchProblem),
    ):
        observe(client.post(url, headers=headers, json=body), status, model)
    if version:
        missing = path.format(**held | {"conversation_id": "snc_missing"})
        observe(client.post(missing, headers=live, json=body), 404, ConversationNotFoundProblem)
    if version and not turns and not spent:
        stale = body | {"version": version["version"] + 1}
        observe(client.post(url, headers=live, json=stale), 409, LeaseLostProblem)
    if "{wake_id}" in path:
        not_handed = path.format(**held | {"wake_id": waiting})
        observe(client.post(not_handed, headers=live, json=body), 409, WakeNotInHandProblem)
    if turns:
        of_another = body | {"turns": [turn("On it.", waiting)]}
        observe(client.post(url, headers=live, json=of_another), 409, WakeNotInHandProblem)
        assert runner.end(conversation).status_code == 204
        hub.clock.advance(LATE_TURNS + timedelta(seconds=1))
        observe(client.post(url, headers=live, json=body), 409, TurnsTooLateProblem)
    if spent:
        assert runner.end(conversation).status_code == 204
        hub.clock.advance(LATE_INVOCATIONS + timedelta(seconds=1))
        observe(client.post(url, headers=live, json=body), 409, InvocationTooLateProblem)

    off = SentinelWorld(tmp_path / "off", on=False).hub
    headers = bearer(seed_runner(off, "rn-1"))
    observe(off.client.post(url, headers=headers, json=body), 404, HubFlagOffProblem)

    with store_free(hub.app):
        observe(client.post(url, headers=live, json=body), 503, HubStoreUnavailableProblem)

    def close_before_resolution(request: Request) -> AdmittedTenant:
        principal = RunnerAuth.of(request, machine_for(hub.process)).demand()
        close_tenant(hub.engine, principal.tenant_id)
        hub.resolve_hub(OpenTenants).refresh()
        return admission_for(request, hub.process)

    hub.app.dependency_overrides[resolve_tenant] = close_before_resolution
    observe(client.post(url, headers=live, json=body), 404, TenantNotFoundProblem)
    assert coverage_mismatches(hub.app.openapi(), {("post", path)}, observations) == []
