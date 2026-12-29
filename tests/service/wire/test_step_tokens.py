"""The real step-access wire models against the mock hub subprocess."""

import pytest

from tests.support.mock_fleet import mock_hub, require_mock_fleet, service_gate
from tests.support.runner_join import add_runner
from tests.support.scaffolding import url_of
from winter_fleet.wire.chunk import PersonLeftProblem
from winter_fleet.wire.flags import HubFlagOffProblem
from winter_fleet.wire.hub_access import (
    HubAccessRenewal,
    HubAccessRequest,
    HubAccessResponse,
    NoHubAccessProblem,
    RouteLostProblem,
)

pytestmark = [pytest.mark.service, service_gate]


def test_mock_step_access_answers_match_hub_models() -> None:
    with mock_hub(require_mock_fleet()) as hub:
        _, token = add_runner(hub, "holder")
        hub.headers["Authorization"] = f"Bearer {token}"
        registration = hub.post(
            "/api/fleet/runners",
            json={"workspace_id": "w", "capabilities": [{"harness_id": "claude_code", "default": True}]},
        )
        registration.raise_for_status()
        graph = {"entry": "work", "nodes": {"work": {"executor": "runner"}}}
        chunk = hub.post("/_seed/chunk", json=graph).json()["chunk_id"]
        claim = hub.post("/api/fleet/routes", json={"chunk_id": chunk, "workspace_id": "w", "environment_ids": ["e"]})
        claim.raise_for_status()
        body = HubAccessRequest(route_token=claim.json()["route_token"]).model_dump(mode="json")
        path = f"/api/fleet/chunks/{chunk}/hub-access"
        for endpoint in (path, f"{path}/renewals"):
            disabled = hub.post(endpoint, json=body)
            assert disabled.status_code == 404
            assert HubFlagOffProblem.model_validate(disabled.json()).flag == "agent-access"
            for answer, status, model in (
                ("no-hub-access", 404, NoHubAccessProblem),
                ("person-left", 409, PersonLeftProblem),
                ("route-lost", 409, RouteLostProblem),
            ):
                script = {"chunk_id": chunk, "remaining": 1, "payload": {"answer": answer}}
                hub.post("/_levers/hub_access", json=script).raise_for_status()
                refused = hub.post(endpoint, json=body)
                assert refused.status_code == status
                assert model.model_validate(refused.json()).status == status

        hub.post("/_levers/hub_access", json={"chunk_id": chunk, "payload": {"answer": "granted"}}).raise_for_status()
        premature = hub.post(f"{path}/renewals", json=body)
        assert premature.status_code == 404
        assert NoHubAccessProblem.model_validate(premature.json()).status == 404
        issued = HubAccessResponse.model_validate(hub.post(path, json=body).json())
        assert issued.hub_url == url_of(hub)
        assert issued.tenant_id == registration.json()["tenant_id"]
        renewed = hub.post(f"{path}/renewals", json=body).json()
        assert set(renewed) == {"expires_at"}
        assert HubAccessRenewal.model_validate(renewed).expires_at >= issued.expires_at
