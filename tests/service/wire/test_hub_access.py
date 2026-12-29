"""The runner understands a hub-access mismatch without declaring support."""

import pytest

from tests.support.mock_fleet import http_hub_client, mock_hub, require_mock_fleet, service_gate
from tests.support.scaffolding import url_of
from winter_fleet.foundation.queue_policy import QueueMatchPolicy
from winter_fleet.runner.harness.capability_snapshot import HarnessCapability
from winter_fleet.runner.hub.client import ClaimRequest

pytestmark = [pytest.mark.service, service_gate]


def test_real_runner_treats_a_missing_feature_as_a_capability_mismatch() -> None:
    with mock_hub(require_mock_fleet()) as hub, http_hub_client(url_of(hub)) as client:
        graph = {
            "entry": "prepare",
            "nodes": {
                "prepare": {"executor": "runner", "choices": [{"name": "next", "to": "review"}]},
                "review": {"executor": "runner", "acts_on_hub": True},
            },
        }
        acting = hub.post("/_seed/chunk", json={**graph, "run_as": "person"}).json()["chunk_id"]
        builder = hub.post("/_seed/chunk", json=graph).json()["chunk_id"]
        snapshot = (HarnessCapability(harness_id="claude", default=True),)
        client.register_runner("runner-parity", "ws", capabilities=snapshot)
        (offered,) = client.peek_queue(snapshot, policy=QueueMatchPolicy.PASS_OVER)
        assert offered.chunk_id == builder
        assert client.claim_route(ClaimRequest(acting, "ws", ["e1"])).denied_incompatible
