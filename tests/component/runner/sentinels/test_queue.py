"""One conversation works through its seat's queue, and gives it up by the runner's brakes and the session's bounds
only between events."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import Executor
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from tests.support.conversations import kept_turn, open_conversation
from tests.support.sentinel_driving import NOW, DrivingWorld, provider_error, reply, wait_until
from tests.support.sentinel_hub import offered, taken
from winter_fleet.foundation.sentinels import ConversationStop
from winter_fleet.runner.hub.sentinel_lease import CloseReply, NotesConflict, SeatNotes, SentinelSession, TurnsRefused
from winter_fleet.runner.node_steps.envelope import RotateBounds
from winter_fleet.runner.sentinels.conversations import HeldConversation
from winter_fleet.runner.sentinels.driver import SentinelDriver
from winter_fleet.runner.sentinels.turns import ConversationSender

_SECOND, _THIRD = (CloseReply(next=offered(wake)) for wake in ("wk_2", "wk_3"))
_EMPTY = CloseReply(stop=ConversationStop.QUEUE_EMPTY)


@pytest.fixture
def world(tmp_path: Path, spawn_executor: Executor) -> Iterator[DrivingWorld]:
    with closing(DrivingWorld(tmp_path, spawn_executor)) as made:
        made.plan_resumed()
        yield made


def _queued(world: DrivingWorld, *replies: CloseReply, rotate: RotateBounds | None = None) -> SentinelDriver:
    """A driver whose closes are answered with ``replies``."""
    world.hub.close_replies = list(replies)
    return world.driver(taken(session=SentinelSession(session_rotate=rotate)))


def _in_second_event(world: DrivingWorld) -> SentinelDriver:
    """A driver whose second event's turn replied and is held."""
    world.plan_resumed(held=True)
    driver = _queued(world, _SECOND)
    world.start(driver)
    world.start(driver)
    return driver


def _held(world: DrivingWorld) -> HeldConversation:
    (held,) = world.stores.conversations.open_conversations()
    return held


def _charged(world: DrivingWorld) -> tuple[int, float]:
    spent = world.stores.usage.usage_since(NOW - timedelta(hours=1))
    return spent.output_tokens, spent.spend_usd


def test_three_queued_events_run_in_one_session(world: DrivingWorld) -> None:
    world.finish(_queued(world, _SECOND, _THIRD, _EMPTY))
    first, *others = world.runs()
    session = first.argv[first.argv.index("--session-id") + 1]
    assert [run.argv[run.argv.index("--resume") + 1] for run in others] == [session, session]
    assert all(run.prompt.startswith("Wake: ") and "Watch the board." not in run.prompt for run in others)
    assert world.hub.answered == [
        ("started", "cv_1", "wk_1"),
        ("closed", "cv_1", "wk_1", "finished"),
        ("started", "cv_1", "wk_2"),
        ("closed", "cv_1", "wk_2", "finished"),
        ("started", "cv_1", "wk_3"),
        ("closed", "cv_1", "wk_3", "finished"),
        ("ended", "cv_1", "queue-empty", ""),
    ]
    assert _charged(world) == (60, 0.75), "each turn is charged once"
    assert not world.leftovers() and not any(world.alive(run.pid) for run in world.runs())


def test_each_events_turns_name_its_own_wake(world: DrivingWorld) -> None:
    world.finish(_queued(world, _SECOND, _EMPTY))
    wait_until(lambda: len(world.hub.said()) == 2)
    turns = [turn for _, turn in sorted(world.hub.turns["cv_1"].items())]
    assert [(turn["wake_id"], turn["text"]) for turn in turns] == [("wk_1", "On it."), ("wk_2", "Saved.")]


def test_a_brake_ends_it_after_the_event_in_hand(world: DrivingWorld) -> None:
    world.plan(held=True)
    driver = _queued(world, _SECOND)
    world.start(driver)
    world.held_back = True
    for _ in range(5):
        driver.step()
    assert world.calls("closed", "ended") == [], "never during the event"
    world.release()
    world.finish(driver)
    assert len(world.runs()) == 1
    assert world.calls("closed", "ended") == [
        ("closed", "cv_1", "wk_1", "finished"),
        ("ended", "cv_1", "held-back", ""),
    ]


def test_a_runner_that_is_stopping_takes_no_further_event(world: DrivingWorld) -> None:
    world.accepting = False
    world.finish(_queued(world, _SECOND))
    assert len(world.runs()) == 1 and world.calls("ended") == [("ended", "cv_1", "runner-stopped", "")]


def test_a_brake_changes_no_reason_the_hub_gave(world: DrivingWorld) -> None:
    world.held_back = True
    world.finish(_queued(world, _EMPTY))
    assert world.calls("ended") == [("ended", "cv_1", "queue-empty", "")]


@pytest.mark.parametrize(
    ("bounds", "events"),
    [
        pytest.param(RotateBounds(max_context_tokens=90), 1, id="context"),
        pytest.param(RotateBounds(max_transcript_bytes=10), 1, id="transcript"),
        pytest.param(RotateBounds(max_invocations=1), 2, id="invocations"),
        pytest.param(RotateBounds(max_context_tokens=10**6, max_invocations=9), 3, id="within"),
    ],
)
def test_a_session_past_its_bound_rotates_after_the_event(
    world: DrivingWorld, bounds: RotateBounds, events: int
) -> None:
    world.finish(_queued(world, _SECOND, _THIRD, _EMPTY, rotate=bounds))
    assert len(world.calls("closed")) == len(world.runs()) == events
    assert world.calls("ended") == [("ended", "cv_1", "queue-empty" if events == 3 else "rotated", "")]


def test_a_session_past_its_bound_finishes_the_event_it_is_in(world: DrivingWorld) -> None:
    world.plan(held=True)
    driver = _queued(world, _SECOND, rotate=RotateBounds(max_context_tokens=500))
    run = world.start(driver)
    world.writes(reply("Reading it.", message_id="msg_2", tokens=900))
    for _ in range(5):
        driver.step()
    assert world.alive(run.pid) and not world.calls("closed")
    world.release()
    world.finish(driver)
    assert world.calls("closed", "ended") == [
        ("closed", "cv_1", "wk_1", "finished"),
        ("ended", "cv_1", "rotated", ""),
    ]


def test_each_event_has_its_whole_limit(world: DrivingWorld) -> None:
    world.plan(held=True)
    world.hub.close_replies = [_SECOND]
    driver = world.driver(taken(limit=timedelta(seconds=15)))
    world.start(driver)
    world.stepped.advance(10)
    world.plan_resumed(held=True)
    world.release()
    world.step_until(driver, lambda: bool(world.calls("closed")))
    (world.stub / "release").unlink()
    run = world.start(driver)
    world.stepped.advance(10)
    driver.step()
    assert world.alive(run.pid)
    world.stepped.advance(5)
    world.finish(driver)
    assert world.calls("closed", "ended")[1:] == [
        ("closed", "cv_1", "wk_2", "time-limit"),
        ("ended", "cv_1", "time-limit", ""),
    ]


def test_a_further_event_that_never_starts_is_a_failed_start(world: DrivingWorld) -> None:
    world.plan_resumed(tools=["Bash"])
    world.finish(_queued(world, _SECOND))
    assert world.calls("started", "closed") == [("started", "cv_1", "wk_1"), ("closed", "cv_1", "wk_1", "finished")]
    (ended,) = world.calls("ended")
    assert ended[2] == "start-failed" and not world.leftovers()


def test_a_usage_limit_in_a_further_event_closes_that_event(world: DrivingWorld) -> None:
    limit = provider_error("rate_limit", "You've hit your session limit · resets 3pm (UTC)")
    world.plan_resumed(says=[reply(message_id="msg_2"), limit], transcript=[reply(message_id="msg_2"), limit], exit=1)
    world.finish(_queued(world, _SECOND))
    assert world.calls("closed")[-1] == ("closed", "cv_1", "wk_2", "usage-limit")
    assert world.calls("ended")[0][2] == "usage-limit"


def test_the_notes_merged_for_one_event_stand_for_the_next(world: DrivingWorld) -> None:
    def conflict(saved: str) -> CloseReply:
        return CloseReply(notes_conflict=NotesConflict("Ask Grace first.", 8, saved))

    world.hub.close_replies = [conflict("Ask Ada."), conflict("Ask both."), _SECOND, _EMPTY]
    world.finish(world.driver(taken(notes=SeatNotes("Ask Ada first.", 7))))
    assert world.hub.notes_revisions == [7, 7, 8, 8]
    assert [call[2] for call in world.calls("closed")] == ["wk_1", "wk_1", "wk_1", "wk_2"]
    assert len(world.runs()) == 3 and world.calls("ended") == [("ended", "cv_1", "queue-empty", "")]


def test_a_killed_runner_charges_only_the_event_it_was_in(world: DrivingWorld) -> None:
    driver = _in_second_event(world)
    assert (_held(world).wake_id, _charged(world)) == ("wk_2", (20, 0.25))
    world.step_until(driver, lambda: len(world.hub.said()) == 2)
    world.writes(reply("Unread.", message_id="msg_3", tokens=7))
    # The runner is gone here: nothing steps its driver again.
    assert world.recovery().run() == 1
    assert _charged(world)[0] == 20 + 100 + 7, "the second turn's own lines, added once"
    ConversationSender(world.stores.conversations, world.hub).send("cv_1")
    assert world.hub.turns["cv_1"][2]["wake_id"] == "wk_2"
    driver._tear_down()  # pyright: ignore[reportPrivateUsage]


def test_the_record_names_the_wake_in_hand(world: DrivingWorld) -> None:
    driver = _in_second_event(world)
    held = _held(world)
    assert (held.wake_id, held.wake_started_at) == ("wk_2", NOW)
    assert held.process is not None and held.process.pid == world.runs()[-1].pid
    world.release()
    world.finish(driver)


def test_one_wakes_refused_turns_cost_no_others(world: DrivingWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    store, ships = world.stores.conversations, world.hub.ship_turns
    open_conversation(store, "cv_1", at=NOW)
    store.keep_turns("cv_1", 0, [kept_turn("Taken back."), kept_turn("Mine.", wake_id="wk_2")], context_tokens=7)

    def refuses_the_first(conversation_id: str, version: int, from_seq: int, *args: Any, **kwargs: Any) -> None:
        if from_seq == 0:
            raise TurnsRefused("the wake is no longer this conversation's")
        ships(conversation_id, version, from_seq, *args, **kwargs)

    monkeypatch.setattr(world.hub, "ship_turns", refuses_the_first)
    ConversationSender(store, world.hub).send("cv_1")
    assert world.hub.said() == ["Mine."] and world.hub.context_tokens == {"cv_1": 7}
