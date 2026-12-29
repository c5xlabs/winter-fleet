"""A step's stream loses delivery rights independently of broker invalidations."""

from datetime import timedelta
from pathlib import Path

import pytest

from tests.support.hub_request_auth import bearer
from tests.support.scaffolding import default_tenant, parse_sse_frames
from tests.support.step_grants import ready
from winter_fleet.foundation.events.broker import Event
from winter_fleet.hub.events.broker import EventBroker


@pytest.mark.parametrize("expired", [False, True])
@pytest.mark.parametrize("latest", [False, True])
def test_step_stream_checks_delivery_after_subscription(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, expired: bool, latest: bool
) -> None:
    world, chunk = ready(tmp_path)
    hub = world.hub
    route = world.claim(chunk).json()["route_token"]
    issued = hub.client.post(f"/api/fleet/chunks/{chunk}/hub-access", json={"route_token": route})
    broker = hub.resolve(default_tenant(hub.engine), EventBroker)
    replay = broker.replay_since
    broker.publish_runner_changed("replayed", kind="added")

    def after_subscription(last_event_id: int) -> list[Event]:
        tail = replay(last_event_id)
        if expired:
            hub.clock.advance(timedelta(minutes=16))
        broker.publish_runner_changed("live", kind="added")
        broker.close()
        return tail

    monkeypatch.setattr(broker, "replay_since", after_subscription)
    path = "/api/events/stream?from=latest" if latest else "/api/events/stream"
    response = hub.client.get(path, headers=bearer(issued.json()["token"]))
    assert response.status_code == 200
    assert broker.subscriber_count() == 0
    if expired:
        assert not parse_sse_frames(response.text)
    else:
        assert ('"replayed"' in response.text) == (not latest)
        assert '"live"' in response.text
