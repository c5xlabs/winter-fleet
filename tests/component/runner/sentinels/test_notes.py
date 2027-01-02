"""A conversation's notes on its runner: given to the model as it starts, and merged once by the same session when a
person corrected them meanwhile."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from concurrent.futures import Executor
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from tests.support.sentinel_driving import NOW, DrivingWorld, provider_error, reply, wait_until
from tests.support.sentinel_hub import taken
from winter_fleet.runner.harness.json_value import JsonValue
from winter_fleet.runner.hub.sentinel_lease import CloseReply, NotesConflict, SeatNotes
from winter_fleet.runner.sentinels.driver import SentinelDriver
from winter_fleet.runner.sentinels.turns import ConversationSender, LeftoverCursor

_NOTES = SeatNotes("Ask Ada first.", 7)
_THEIRS = NotesConflict("Ask Grace first.", 8, "Ask Ada, then wait.")


@pytest.fixture
def world(tmp_path: Path, spawn_executor: Executor) -> Iterator[DrivingWorld]:
    with closing(DrivingWorld(tmp_path, spawn_executor)) as made:
        made.plan_resumed()
        yield made


def _conflict(revision: int = 8, saved: str = _THEIRS.saved_text) -> CloseReply:
    return CloseReply(notes_conflict=NotesConflict("Ask Grace first.", revision, saved))


def _merging(world: DrivingWorld, *replies: CloseReply, **conversation: Any) -> SentinelDriver:
    """A driver whose first close is answered with the correction, and each later one with ``replies``."""
    world.hub.close_replies = [_conflict(), *replies]
    return world.driver(taken(notes=_NOTES, **conversation))


def _closed_as_finished(world: DrivingWorld) -> bool:
    return {call[3] for call in world.calls("closed")} == {"finished"} and world.calls("ended") == [
        ("ended", "cv_1", "rotated", "")
    ]


def _charged(world: DrivingWorld) -> tuple[int, float]:
    spent = world.stores.usage.usage_since(NOW - timedelta(hours=1))
    return spent.output_tokens, spent.spend_usd


def test_the_notes_stand_between_the_instructions_and_the_wake(world: DrivingWorld) -> None:
    world.finish(world.driver(taken(notes=_NOTES)))
    (run,) = world.runs()
    instructions, notes, wake = run.prompt.split("\n\n")
    assert instructions == "Watch the board."
    assert notes == "Your notes from earlier events:\nAsk Ada first."
    assert wake.startswith("Wake: ")
    assert world.hub.notes_revisions == [7]


def test_a_correction_is_merged_by_the_same_conversation(world: DrivingWorld) -> None:
    world.finish(_merging(world, _conflict(saved="Ask Grace, then wait.")))
    first, second = world.runs()
    session = first.argv[first.argv.index("--session-id") + 1]
    assert second.argv[second.argv.index("--resume") + 1] == session
    assert _THEIRS.text in second.prompt and _THEIRS.saved_text in second.prompt
    assert world.hub.notes_revisions == [7, 7, 8]
    assert _closed_as_finished(world)
    assert _charged(world) == (40, 0.5), "both turns are charged, each once"
    assert not world.leftovers() and not world.alive(second.pid)


@pytest.mark.parametrize(
    "after",
    [
        pytest.param([_conflict()], id="it-saved-nothing-new"),
        pytest.param([_conflict(9, "Ask Grace, then wait.")], id="corrected-again-before-the-close"),
        pytest.param(
            [_conflict(saved="Ask Grace, then wait."), _conflict(9, "Ask Grace, then wait.")],
            id="corrected-again-at-the-close",
        ),
    ],
)
def test_after_one_turn_the_persons_text_is_kept(world: DrivingWorld, after: list[CloseReply]) -> None:
    world.finish(_merging(world, *after))
    assert len(world.runs()) == 2, "the model is given the texts once"
    assert world.hub.notes_revisions[-1] is None
    assert _closed_as_finished(world)


def test_merging_has_only_what_is_left_of_the_events_own_limit(world: DrivingWorld) -> None:
    world.plan_resumed(held=True)
    driver = _merging(world, limit=timedelta(minutes=1))
    world.start(driver)
    for _ in range(30):
        world.stepped.advance(1)
        driver.step()
    world.step_until(driver, lambda: len(world.runs()) == 2)
    world.stepped.advance(30)
    world.finish(driver)
    assert not world.alive(world.runs()[1].pid) and not world.leftovers()
    assert world.hub.notes_revisions == [7, None]
    assert _closed_as_finished(world), "the event itself finished"
    assert _charged(world)[0] == 120, "the killed turn is charged for its own lines alone"


@pytest.mark.parametrize(
    "resumed",
    [
        pytest.param({"tools": ["Bash"]}, id="other-tools"),
        pytest.param({"says": [provider_error("overloaded", "Try later")], "transcript": [], "exit": 1}, id="no-reply"),
    ],
)
def test_a_turn_that_cannot_merge_keeps_the_persons_text(world: DrivingWorld, resumed: dict[str, Any]) -> None:
    world.plan_resumed(**resumed)
    world.finish(_merging(world))
    assert world.hub.notes_revisions == [7, None]
    assert _closed_as_finished(world)


def test_a_runner_told_to_stop_merges_nothing(world: DrivingWorld) -> None:
    driver = _merging(world)
    world.hub.failing = {"closed"}
    world.step_until(driver, lambda: "closed" in world.hub.unanswered)
    world.hub.failing = set()
    world.stepped.advance(5)
    driver.request_stop()
    world.finish(driver)
    assert len(world.runs()) == 1 and world.hub.notes_revisions[-1] is None
    assert _closed_as_finished(world)


def test_a_seat_lost_while_merging_ends_the_second_session_too(world: DrivingWorld) -> None:
    world.plan_resumed(held=True)
    driver = _merging(world)
    world.step_until(driver, lambda: len(world.runs()) == 2)
    world.hub.lost = True
    world.stepped.advance(20)
    assert not driver.step()
    assert not world.alive(world.runs()[1].pid) and not world.leftovers()


def test_a_restart_charges_a_merging_turn_for_its_own_lines_alone(world: DrivingWorld) -> None:
    world.plan_resumed(held=True, transcript=[reply("Saving.", message_id="msg_again")])
    driver = _merging(world)
    world.step_until(driver, lambda: len(world.runs()) == 2)
    world.step_until(driver, lambda: _saving(world))
    assert _charged(world)[0] == 20

    assert world.recovery().run() == 1

    assert not world.alive(world.runs()[1].pid) and not world.leftovers()
    assert _charged(world)[0] == 120
    driver.abandon()
    assert _charged(world)[0] == 120


@pytest.fixture
def places(world: DrivingWorld, monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Each place the hub was sent, in order, one sent again counted again."""
    sent, ships = list[int](), world.hub.ship_turns

    def recorded(conversation_id: str, version: int, from_seq: int, turns: Sequence[JsonValue], **rest: Any) -> None:
        ships(conversation_id, version, from_seq, turns, **rest)
        sent.extend(range(from_seq, from_seq + len(turns)))

    monkeypatch.setattr(world.hub, "ship_turns", recorded)
    return sent


def test_the_merging_turns_places_follow_the_first_ones(world: DrivingWorld, places: list[int]) -> None:
    world.plan(transcript=[reply("One."), reply("Two.", message_id="msg_2")])
    world.plan_resumed(held=True)
    driver = _merging(world, _conflict(saved="Ask Grace, then wait."))
    world.step_until(driver, lambda: world.hub.said() == ["One.", "Two.", "Saved."])
    assert world.alive(world.runs()[1].pid), "sent while the second turn runs"
    world.writes(reply("Done.", message_id="msg_4"))
    world.release()
    world.finish(driver)
    wait_until(lambda: world.stores.conversations.ids_to_send(limit=1) == [])
    assert places == [0, 1, 2, 3], "each place is sent once"
    assert world.hub.said() == ["One.", "Two.", "Saved.", "Done."]
    assert {turn["wake_id"] for turn in world.hub.turns["cv_1"].values()} == {"wk_1"}


@pytest.mark.parametrize("sent", [True, False], ids=["sent-before", "still-kept"])
def test_a_restart_goes_on_from_the_merging_turns_last_place(
    world: DrivingWorld, places: list[int], sent: bool
) -> None:
    store = world.stores.conversations
    world.hub.failing = set() if sent else {"turns"}
    world.plan(transcript=[reply("One."), reply("Two.", message_id="msg_2")])
    world.plan_resumed(held=True, transcript=[reply("Saving.", message_id="msg_3")])
    driver = _merging(world)
    world.step_until(driver, lambda: [held.turns for held in store.open_conversations()] == [3])
    if sent:
        world.step_until(driver, lambda: store.ids_to_send(limit=1) == [])
    world.writes(reply("Unread.", message_id="msg_4"))
    # The runner is gone here: nothing steps its driver again.

    assert world.recovery().run() == 1

    world.hub.failing = set()
    ConversationSender(store, world.hub).send_leftovers((), LeftoverCursor())
    assert places == [0, 1, 2, 3], "each place is sent once"
    assert world.hub.said() == ["One.", "Two.", "Saving.", "Unread."]
    assert store.ids_to_send(limit=1) == []
    driver.abandon()


def _saving(world: DrivingWorld) -> bool:
    """Whether the second turn has written to the transcript."""
    return any("Saving." in path.read_text() for path in (world.stub / "projects").rglob("*.jsonl"))
