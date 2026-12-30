"""Aggregate the runtime refusals for step access issuance and renewal."""

from pathlib import Path

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from httpx2 import Response
from pydantic import BaseModel

from tests.support.claim_world import ClaimWorld
from tests.support.credential_runners import seed_credential_runners
from tests.support.direct_auth import admission_for, machine_for
from tests.support.hub_request_auth import bearer
from tests.support.refusal_observation import RefusalObservation, coverage_mismatches, observe_refusal
from tests.support.scaffolding import close_tenant, hub_scoped
from tests.support.step_grants import ready
from tests.support.store_free_process import store_free
from winter_fleet.hub.api.auth import RunnerAuth
from winter_fleet.hub.api.auth_session import AdmittedTenant, resolve_tenant
from winter_fleet.hub.open_tenants import OpenTenants
from winter_fleet.hub.store.schema import step_starts
from winter_fleet.wire.auth import (
    AuthenticationRequiredProblem,
    AuthenticationRevokedProblem,
    AuthenticationUnresolvedProblem,
)
from winter_fleet.wire.chunk import PersonLeftProblem
from winter_fleet.wire.flags import HubFlagOffProblem
from winter_fleet.wire.hub_access import NoHubAccessProblem, RouteLostProblem
from winter_fleet.wire.problem import HubStoreUnavailableProblem
from winter_fleet.wire.runner import RunnerRetiredProblem
from winter_fleet.wire.tenant import TenantCredentialMismatchProblem, TenantNotFoundProblem


@pytest.mark.parametrize("suffix", ["", "/renewals"])
def test_step_access_problem_variants(tmp_path: Path, suffix: str) -> None:
    path = "/api/fleet/chunks/{chunk_id}/hub-access" + suffix
    observations: list[RefusalObservation] = []

    def observe(response: Response, status: int, model: type[BaseModel]) -> None:
        observe_refusal(observations, response, "post", path, status, model)

    def claim(world: ClaimWorld, chunk: str) -> tuple[str, dict[str, str]]:
        response = world.claim(chunk)
        assert response.status_code == 201, response.text
        return path.format(chunk_id=chunk), {"route_token": response.json()["route_token"]}

    for name in ("off", "builder", "acting"):
        (tmp_path / name).mkdir()
    off = ClaimWorld(tmp_path / "off", None)
    url, body = claim(off, off.chunk("off"))
    disabled = off.hub.client.post(url, json=body)
    observe(disabled, 404, HubFlagOffProblem)
    assert disabled.headers["cache-control"] == "no-store"
    builder, chunk = ready(tmp_path / "builder", run_as="builder")
    url, body = claim(builder, chunk)
    observe(builder.hub.client.post(url, json=body), 404, NoHubAccessProblem)

    world, chunk = ready(tmp_path / "acting")
    hub = world.hub
    url, body = claim(world, chunk)
    world.sign_in("root")
    other, revoked, retired = seed_credential_runners(hub)
    assert hub.app is not None
    client = TestClient(hub.app)
    holder = bearer(world.token)
    observe(client.post(url, json=body), 401, AuthenticationRequiredProblem)
    observe(client.post(url, json=body, headers=bearer("invalid")), 401, AuthenticationUnresolvedProblem)
    observe(client.post(url, json=body, headers=bearer(revoked)), 401, AuthenticationRevokedProblem)
    observe(client.post(url, json=body, headers=bearer(retired)), 403, RunnerRetiredProblem)
    observe(client.post(url, json=body, headers=bearer(other)), 409, RouteLostProblem)
    tenant = hub.add_tenant("other")
    observe(
        client.post(url, json=body, headers={**holder, "X-Winter-Tenant": tenant.tenant}),
        400,
        TenantCredentialMismatchProblem,
    )
    with store_free(hub.app):
        observe(client.post(url, json=body, headers=holder), 503, HubStoreUnavailableProblem)
    assert client.post(url.removesuffix(suffix), json=body, headers=holder).status_code == 200
    with hub.engine.begin() as conn:
        conn.execute(hub_scoped(step_starts.update().values(ended_at=hub.clock.now())))
    observe(client.post(url, json=body, headers=holder), 409, PersonLeftProblem)

    def close_before_resolution(request: Request) -> AdmittedTenant:
        principal = RunnerAuth.of(request, machine_for(hub.process)).demand()
        close_tenant(hub.engine, principal.tenant_id)
        hub.resolve_hub(OpenTenants).refresh()
        return admission_for(request, hub.process)

    hub.app.dependency_overrides[resolve_tenant] = close_before_resolution
    observe(client.post(url, json=body, headers=holder), 404, TenantNotFoundProblem)
    assert coverage_mismatches(hub.app.openapi(), {("post", path)}, observations) == []
