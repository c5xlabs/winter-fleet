"""A key stream registers before its final admission read and ends with its credential."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from threading import Event

import httpx2
import pytest

from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.reach_seeds import builtin_role, seed_member_with
from tests.support.scaffolding import HubHarness, build_hub, default_tenant
from winter_fleet.auth_core import Role
from winter_fleet.foundation.events.broker import Event as BrokerEvent
from winter_fleet.foundation.events.broker import Subscriber
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.hub.events.broker import EventBroker

_STREAM = "/api/events/stream"


@pytest.fixture
def hub(tmp_path: Path) -> HubHarness:
    flags = resolve_flags(FLAG_REGISTRY, "hub", {"access-keys": True, "project-access": True}).flags
    return build_hub(tmp_path, auth_mode="oauth", flags=flags)


@pytest.fixture
def session(hub: HubHarness) -> dict[str, str]:
    return seed_member_with(hub, "ada", {None: builtin_role(hub, Role.ADMIN)})


def _issue(hub: HubHarness, session: dict[str, str], name: str) -> tuple[str, dict[str, str]]:
    grant = {"kind": "person", "role_id": builtin_role(hub, Role.CONTRIBUTOR), "area": {"kind": "tenant"}}
    response = hub.client.post("/api/keys", headers=session, json={"name": name, "acts_as": grant})
    assert response.status_code == 201, response.text
    issued = response.json()
    return f"/api/keys/{issued['key']['key_id']}", {"Authorization": f"Bearer {issued['value']}"}


async def test_revoke_ends_only_that_keys_streams(
    hub: HubHarness, session: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    path, key = _issue(hub, session, "one")
    _, other = _issue(hub, session, "two")
    broker = hub.resolve(default_tenant(hub.engine), EventBroker)
    registered = asyncio.Event()
    subscribe = broker.subscribe

    def opened(
        owner: str | None = None, session: str | None = None, *, identity: str | None = None, key_id: str | None = None
    ) -> Subscriber:
        sub = subscribe(owner, session, identity=identity, key_id=key_id)
        if broker.subscriber_count() == 4:
            registered.set()
        return sub

    monkeypatch.setattr(broker, "subscribe", opened)
    assert hub.app is not None
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=hub.app), base_url="http://testserver") as client:
        streams = [asyncio.create_task(client.get(_STREAM, headers=headers)) for headers in (key, key, other, session)]
        try:
            await asyncio.wait_for(registered.wait(), timeout=5)
            assert (await client.delete(path, headers=session)).status_code == 204
            for stream in streams[:2]:
                assert (await asyncio.wait_for(stream, timeout=2)).status_code == 200
            assert broker.subscriber_count() == 2
            broker.publish_queue_changed([])
        finally:
            broker.close()
            await asyncio.gather(*streams)
    for stream in streams[2:]:
        assert "queue-changed" in stream.result().text


def test_idle_stream_expires(hub: HubHarness, session: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    _, key = _issue(hub, session, "one")
    broker = hub.resolve(default_tenant(hub.engine), EventBroker)
    subscribe = broker.subscribe
    waiting = Event()

    def opened(
        owner: str | None = None, session: str | None = None, *, identity: str | None = None, key_id: str | None = None
    ) -> Subscriber:
        sub = subscribe(owner, session, identity=identity, key_id=key_id)
        get = sub.queue.get

        async def receive() -> BrokerEvent:
            waiting.set()
            return await get()

        monkeypatch.setattr(sub.queue, "get", receive)
        return sub

    monkeypatch.setattr(broker, "subscribe", opened)
    with ThreadPoolExecutor(max_workers=1) as pool:
        stream = pool.submit(hub.client.get, _STREAM, headers=key)
        try:
            assert waiting.wait(5)
            hub.clock.advance(timedelta(days=90))
            assert "blizzard hub event stream" in stream.result(timeout=2).text
            assert broker.subscriber_count() == 0
        finally:
            broker.close()


@pytest.mark.parametrize("buffer", ["replay", "queue"])
def test_revocation_discards_buffered_frames(
    hub: HubHarness, session: dict[str, str], monkeypatch: pytest.MonkeyPatch, buffer: str
) -> None:
    path, key = _issue(hub, session, "one")
    broker = hub.resolve(default_tenant(hub.engine), EventBroker)
    replay = broker.replay_since
    if buffer == "replay":
        broker.publish_queue_changed([])

    def revoke(last_id: int) -> list[BrokerEvent]:
        tail = replay(last_id)
        if buffer == "queue":
            broker.publish_queue_changed([])
        assert hub.client.delete(path, headers=session).status_code == 204
        return tail

    monkeypatch.setattr(broker, "replay_since", revoke)
    with ThreadPoolExecutor(max_workers=1) as pool:
        stream = pool.submit(hub.client.get, _STREAM, headers=key)
        try:
            response = stream.result(timeout=5)
        finally:
            broker.close()
    assert "blizzard hub event stream" in response.text
    assert "queue-changed" not in response.text
    assert broker.subscriber_count() == 0


def test_revoke_before_registration_sends_nothing(
    hub: HubHarness, session: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    path, key = _issue(hub, session, "one")
    broker = hub.resolve(default_tenant(hub.engine), EventBroker)
    broker.publish_queue_changed([])
    subscribe = broker.subscribe
    headers = session

    def revoke(
        owner: str | None = None, session: str | None = None, *, identity: str | None = None, key_id: str | None = None
    ) -> Subscriber:
        assert hub.client.delete(path, headers=headers).status_code == 204
        return subscribe(owner, session, identity=identity, key_id=key_id)

    monkeypatch.setattr(broker, "subscribe", revoke)
    with ThreadPoolExecutor(max_workers=1) as pool:
        stream = pool.submit(hub.client.get, _STREAM, headers=key)
        try:
            response = stream.result(timeout=5)
            assert response.status_code == 200 and not response.content
            assert broker.subscriber_count() == 0
        finally:
            broker.close()
