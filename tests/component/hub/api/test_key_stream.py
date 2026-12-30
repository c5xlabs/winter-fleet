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
from winter_fleet.hub.auth.memberships import TenantMembers, WorkCounts
from winter_fleet.hub.auth.models import ResolvedIdentity
from winter_fleet.hub.events.broker import EventBroker
from winter_fleet.hub.tenancy import TenantId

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


def test_member_removal_ends_key_stream_before_handover(
    hub: HubHarness, session: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    member = seed_member_with(hub, "lee", {None: builtin_role(hub, Role.CONTRIBUTOR)})
    _, key = _issue(hub, member, "build")
    users = {m["username"]: m["user_id"] for m in hub.client.get("/api/members", headers=session).json()}
    broker = hub.resolve(default_tenant(hub.engine), EventBroker)
    replay = broker.replay_since
    opened = Event()
    handing_over = Event()
    resume = Event()
    hand_over = TenantMembers.hand_over

    def started(last_id: int) -> list[BrokerEvent]:
        tail = replay(last_id)
        opened.set()
        return tail

    def paused(
        service: TenantMembers, actor: ResolvedIdentity, tenant: TenantId, source: str, target: str
    ) -> WorkCounts:
        handing_over.set()
        assert resume.wait(10)
        return hand_over(service, actor, tenant, source, target)

    monkeypatch.setattr(broker, "replay_since", started)
    monkeypatch.setattr(TenantMembers, "hand_over", paused)
    with ThreadPoolExecutor(max_workers=2) as pool:
        stream = pool.submit(hub.client.get, _STREAM, headers=key)
        try:
            assert opened.wait(5)
            removal = pool.submit(
                hub.client.delete, f"/api/members/{users['lee']}", params={"hand_to": users["ada"]}, headers=session
            )
            assert handing_over.wait(5)
            assert hub.client.get("/api/me", headers=key).status_code == 401
            broker.publish_queue_changed([])
            response = stream.result(timeout=2)
            assert "blizzard hub event stream" in response.text
            assert "queue-changed" not in response.text
        finally:
            resume.set()
            broker.close()
        assert removal.result(timeout=5).status_code == 204
