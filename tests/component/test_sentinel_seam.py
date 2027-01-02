"""The runner's sentinel calls against the real hub, as the runner's own client sends them."""

from __future__ import annotations

import json
from collections.abc import Iterator
from concurrent.futures import Executor
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest

from tests.support.runner_client import UntimedTestClient
from tests.support.scaffolding import seed_runner
from tests.support.sentinel_driving import DrivingWorld, result, wait_until
from tests.support.sentinel_hub import CREDENTIAL
from tests.support.sentinel_world import SentinelWorld, definition
from winter_fleet.foundation.sentinels import ConversationEnd, ConversationStop, WakeOutcome
from winter_fleet.runner.harness.capability_snapshot import HarnessCapability
from winter_fleet.runner.hub.client import HubClientError
from winter_fleet.runner.hub.identity import IdentityVerdictHolder
from winter_fleet.runner.hub.internal.http_hub import HttpHubClient
from winter_fleet.runner.hub.sentinel_lease import (
    CloseReply,
    NotesConflict,
    SeatLost,
    SeatNotes,
    TakenConversation,
    TurnsRefused,
)
from winter_fleet.runner.hub.verified import VerifiedSentinelHub
from winter_fleet.runner.sentinels.driver import SentinelDriver

_HARNESSES = [HarnessCapability(harness_id="claude", version="1", default=True)]
_T = 2.0


@pytest.fixture
def world(tmp_path: Path) -> SentinelWorld:
    world = SentinelWorld(tmp_path)
    world.identity()
    return world


@pytest.fixture
def driving(tmp_path: Path, spawn_executor: Executor) -> Iterator[DrivingWorld]:
    with closing(DrivingWorld(tmp_path / "runner-host", spawn_executor)) as made:
        yield made


def _hub(world: SentinelWorld) -> HttpHubClient:
    runner = world.runner()
    world.hub.client.headers["Authorization"] = f"Bearer {seed_runner(world.hub, runner.runner_id)}"
    assert world.hub.app is not None
    return HttpHubClient(UntimedTestClient(world.hub.app, headers=dict(world.hub.client.headers)))


def _taken(hub: HttpHubClient) -> TakenConversation:
    taken = hub.take_sentinel(_HARNESSES, counted_free=True)
    assert taken is not None
    return taken


def test_a_conversation_is_taken_kept_started_closed_and_ended(world: SentinelWorld) -> None:
    world.define(event_time_limit="10m")
    first, second = world.wake_by_hand(), world.wake_by_hand()
    hub = _hub(world)
    taken = _taken(hub)
    assert taken.instructions == definition()["instructions"]
    assert taken.access is not None and taken.access.hub_url == "http://testserver"
    assert taken.session.session_model == ("advanced",) and taken.session.session_effort == "high"
    assert taken.event_time_limit == timedelta(minutes=10)
    assert (taken.wake.wake_id, taken.wake.queued_behind) == (first, 1)
    seat = (taken.conversation_id, taken.lease_version)
    now = world.hub.clock.now()
    assert hub.renew_seat(*seat, timeout=_T) == now + timedelta(seconds=120)
    started = hub.start_wake(seat[0], first, seat[1], session_id="s", at=now, timeout=_T)
    assert started == now + timedelta(minutes=10)
    reply = hub.close_wake(seat[0], first, seat[1], WakeOutcome.FINISHED, notes_revision=None, timeout=_T)
    assert reply.next is not None and reply.next.wake_id == second
    hub.end_conversation(*seat, reply.ends_as(), None, timeout=_T)
    assert _taken(hub).wake.wake_id == second, "the wake the close answered goes back to its place"


def test_a_session_the_runner_drives_holds_a_credential_that_works_from_its_start_to_its_close(
    world: SentinelWorld, driving: DrivingWorld
) -> None:
    world.define(session={"model": ["claude-sonnet-5"]})
    wake = world.wake_by_hand()
    hub = _hub(world)
    taken = _taken(hub)
    access = taken.access
    assert access is not None

    def reads() -> int:
        return world.get("/~/conversations", as_={"Authorization": f"Bearer {access.token}"}).status_code

    def shown() -> dict[str, Any]:
        return world.get(f"/conversations/{taken.conversation_id}").json()["conversation"]

    driving.plan(held=True)
    driver = SentinelDriver(taken, replace(driving.ports, hub=hub), counts=False)
    assert reads() == 401, "no event is open yet"
    driving.step_until(driver, lambda: shown()["wakes"][0]["started_at"] is not None)
    assert reads() == 200
    driving.release()
    driving.finish(driver)
    assert reads() == 401, "the event is over"
    after = shown()
    assert [(each["wake_id"], each["outcome"]) for each in after["wakes"]] == [(wake, "finished")]
    assert after["end_cause"] == "queue-empty"
    (run,) = driving.runs()
    assert access.token not in json.dumps([run.argv, run.prompt, run.env])


def test_a_sessions_turns_reach_the_hub_while_it_runs_and_still_after_its_end(
    world: SentinelWorld, driving: DrivingWorld
) -> None:
    world.define(session={"model": ["claude-sonnet-5"]})
    world.wake_by_hand()
    hub = _hub(world)
    taken = _taken(hub)

    def turns() -> list[dict[str, Any]]:
        return world.get(f"/conversations/{taken.conversation_id}").json()["turns"]

    driving.plan(held=True)
    driver = SentinelDriver(taken, replace(driving.ports, hub=hub), counts=False)
    driving.step_until(driver, lambda: [turn["turn"]["text"] for turn in turns()] == ["On it."])
    assert driving.alive(driving.runs()[-1].pid)
    driving.release()
    driving.finish(driver)
    wait_until(lambda: driving.stores.conversations.ids_to_send(limit=1) == [])
    (kept,) = turns()
    hub.ship_turns(
        taken.conversation_id,
        1,
        0,
        [_wire(kept | kept["turn"], "Again."), _wire(kept | kept["turn"], "Late.")],
        **_SENT,
    )
    assert [turn["turn"]["text"] for turn in turns()] == ["On it.", "Late."], "a place keeps the first turn sent for it"


def test_a_session_that_reaches_its_sentinels_limit_stops_after_its_event(
    world: SentinelWorld, driving: DrivingWorld
) -> None:
    world.define(session={"model": ["claude-sonnet-5"]}, spend_limit_usd_per_day=0.5)
    for _ in range(2):
        world.wake_by_hand()
    hub = _hub(world)
    taken = _taken(hub)
    driving.plan(result=result(0.5))
    driving.finish(SentinelDriver(taken, replace(driving.ports, hub=hub), counts=False))
    shown = world.get("/gardener").json()
    assert (shown["standing"]["cause"], shown["standing"]["spent_usd"]) == ("spend-limit", 0.5)
    assert [seat["queued"] for seat in shown["seats"]] == [1]
    ended = world.get(f"/conversations/{taken.conversation_id}").json()["conversation"]
    assert (ended["end_cause"], [wake["outcome"] for wake in ended["wakes"]]) == ("paused", ["finished"])


def test_turns_the_hub_will_never_take_are_refused_for_good(world: SentinelWorld) -> None:
    world.define()
    world.wake_by_hand()
    hub = _hub(world)
    taken = _taken(hub)
    turn = _wire({"kind": "asst", "wake_id": "wk_unknown"}, "Hello.")
    for conversation_id in (taken.conversation_id, "cv_unknown"):
        with pytest.raises(TurnsRefused):
            hub.ship_turns(conversation_id, 1, 0, [turn], **_SENT)


_SENT: dict[str, Any] = {"context_tokens": None, "timeout": _T}


def _wire(like: dict[str, Any], text: str) -> dict[str, Any]:
    return {
        "index": 0,
        "kind": like["kind"],
        "timestamp": None,
        "text": text,
        "tool": None,
        "thinking_redacted": False,
        "sidechain": None,
        "truncated": False,
        "wake_id": like["wake_id"],
        "call_ids": [],
    }


def test_nothing_queued_answers_no_conversation(world: SentinelWorld) -> None:
    world.define()
    assert _hub(world).take_sentinel(_HARNESSES, counted_free=True) is None


def test_a_last_events_close_names_the_stop(world: SentinelWorld) -> None:
    world.define()
    wake = world.wake_by_hand()
    hub = _hub(world)
    taken = _taken(hub)
    seat = (taken.conversation_id, taken.lease_version)
    hub.start_wake(seat[0], wake, seat[1], session_id="s", at=world.hub.clock.now(), timeout=_T)
    reply = hub.close_wake(seat[0], wake, seat[1], WakeOutcome.FINISHED, notes_revision=None, timeout=_T)
    assert reply == CloseReply(stop=ConversationStop.QUEUE_EMPTY)
    assert reply.ends_as() is ConversationEnd.QUEUE_EMPTY


def test_the_notes_and_the_revision_a_close_names_cross_the_wire(world: SentinelWorld) -> None:
    world.define()
    assert world.put_notes("seeded").status_code == 200
    wake = world.wake_by_hand()
    hub = _hub(world)
    taken = _taken(hub)
    assert taken.notes == SeatNotes("seeded", 1) and taken.access is not None
    seat = (taken.conversation_id, taken.lease_version)
    hub.start_wake(seat[0], wake, seat[1], session_id="s", at=world.hub.clock.now(), timeout=_T)
    itself = {"Authorization": f"Bearer {taken.access.token}"}
    assert world.put_notes("mine", as_=itself, at="~/notes").status_code == 200
    assert world.put_notes("theirs", revision=1).status_code == 200

    def close(revision: int) -> CloseReply:
        return hub.close_wake(seat[0], wake, seat[1], WakeOutcome.FINISHED, notes_revision=revision, timeout=_T)

    assert close(1) == CloseReply(notes_conflict=NotesConflict(text="theirs", revision=2, saved_text="mine"))
    assert close(2) == CloseReply(stop=ConversationStop.QUEUE_EMPTY)
    assert world.get("/gardener/notes").json() == {"text": "mine", "revision": 3}


def test_every_call_says_when_the_seat_is_lost(world: SentinelWorld) -> None:
    world.define()
    world.wake_by_hand()
    hub = _hub(world)
    taken = _taken(hub)
    world.hub.clock.advance(timedelta(seconds=121))
    world.sweep()
    conversation, wake, version = taken.conversation_id, taken.wake.wake_id, taken.lease_version
    for call in (
        lambda: hub.renew_seat(conversation, version, timeout=_T),
        lambda: hub.start_wake(conversation, wake, version, session_id="s", at=world.hub.clock.now(), timeout=_T),
        lambda: hub.close_wake(conversation, wake, version, WakeOutcome.TIME_LIMIT, notes_revision=None, timeout=_T),
        lambda: hub.renew_seat("snc_nowhere", version, timeout=_T),
    ):
        with pytest.raises(SeatLost):
            call()


def test_a_malformed_take_never_quotes_the_credential() -> None:
    answer: dict[str, Any] = {"conversation": {"hub_access": {"token": CREDENTIAL}}, "waiting": []}
    client = httpx2.Client(
        transport=httpx2.MockTransport(lambda _: httpx2.Response(200, json=answer)), base_url="http://hub"
    )
    with client, pytest.raises(HubClientError) as refused:
        HttpHubClient(client).take_sentinel(_HARNESSES, counted_free=True)
    assert CREDENTIAL not in f"{refused.value!r} {refused.value.__cause__!r}"


def test_an_unverified_runner_sends_nothing(world: SentinelWorld) -> None:
    gated = VerifiedSentinelHub(_hub(world), IdentityVerdictHolder("winter-fleet runner store reset /runner"))
    with pytest.raises(HubClientError) as refused:
        gated.renew_seat("snc_1", 1, timeout=_T)
    assert not isinstance(refused.value, SeatLost)
