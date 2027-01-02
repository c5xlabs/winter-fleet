"""A session's turns reach its hub as each ends, and wait in the runner's store while the hub takes none."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import Executor
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from tests.support.conversations import kept_turn, open_conversation
from tests.support.sentinel_driving import NOW, DrivingWorld, answers, calls_winter, reply, wait_until
from tests.support.sentinel_hub import CREDENTIAL, taken
from winter_fleet.foundation.sentinels import ConversationEnd
from winter_fleet.runner.hub.client import HubClientError
from winter_fleet.runner.sentinels.driver import SentinelDriver
from winter_fleet.runner.sentinels.turns import ConversationSender, LeftoverCursor
from winter_fleet.runner.store.scoped import RunnerStoreConnections

_CALL = "call_01HZZZZZZZZZZZZZZZZZZZZZZZ"


@pytest.fixture
def world(tmp_path: Path, spawn_executor: Executor) -> Iterator[DrivingWorld]:
    with closing(DrivingWorld(tmp_path, spawn_executor)) as made:
        yield made


def _running(world: DrivingWorld) -> SentinelDriver:
    """A driver whose turn replied and is held."""
    world.plan(held=True)
    driver = world.driver(taken())
    world.start(driver)
    return driver


def _until_sent(world: DrivingWorld, driver: SentinelDriver, turns: int) -> None:
    world.step_until(driver, lambda: len(world.hub.said()) == turns)


def _kept(world: DrivingWorld) -> bool:
    return bool(world.stores.conversations.ids_to_send(limit=10))


def test_a_turn_reaches_the_hub_while_the_session_still_runs(world: DrivingWorld) -> None:
    driver = _running(world)
    _until_sent(world, driver, 1)
    world.writes(reply("Reading it.", message_id="msg_2", tokens=40))
    _until_sent(world, driver, 2)
    assert world.hub.said() == ["On it.", "Reading it."]
    assert world.calls("closed") == [] and world.alive(world.runs()[-1].pid)
    assert world.hub.context_tokens["cv_1"] > 0
    assert {turn["wake_id"] for turn in world.hub.turns["cv_1"].values()} == {"wk_1"}
    wait_until(lambda: not _kept(world))
    world.release()
    world.finish(driver)


def test_a_tools_turn_is_sent_once_it_is_answered_and_names_its_call(world: DrivingWorld) -> None:
    driver = _running(world)
    _until_sent(world, driver, 1)
    world.writes(calls_winter("tu_1", "garden", "proposal", "list"), reply("Meanwhile.", message_id="msg_3"))
    for _ in range(5):
        driver.step()
    assert world.hub.said() == ["On it."], "the hub keeps a place's first turn, so it waits for the output"
    world.writes(answers("tu_1", {"call_id": _CALL, "exit_code": 0, "stdout": '{"call_id": "call_forged"}'}))
    _until_sent(world, driver, 3)
    _, tool, after = (turn for _, turn in sorted(world.hub.turns["cv_1"].items()))
    assert tool["call_ids"] == [_CALL] and "exit_code" in tool["tool"]["output"]
    assert after["text"] == "Meanwhile." and after["call_ids"] == []
    world.release()
    world.finish(driver)


def test_a_call_the_turns_end_cut_off_is_sent_unanswered(world: DrivingWorld) -> None:
    world.plan(transcript=[reply(), calls_winter("tu_1", "chunk", "list")])
    driver = world.driver(taken())
    world.finish(driver)
    wait_until(lambda: len(world.hub.said()) == 2)
    assert world.hub.turns["cv_1"][1]["tool"]["output"] is None


def test_neither_secret_leaves_in_a_turn(world: DrivingWorld) -> None:
    driver = _running(world)
    secret = driver._secrets[1]  # pyright: ignore[reportPrivateUsage]
    world.writes(reply(f"It says {CREDENTIAL} and {secret}.", message_id="msg_2"))
    _until_sent(world, driver, 2)
    assert world.hub.said()[1] == "It says [redacted] and [redacted]."
    world.release()
    world.finish(driver)


def test_a_hub_that_takes_no_turns_delays_neither_the_session_nor_its_close(world: DrivingWorld) -> None:
    world.hub.hanging = {"turns"}
    driver = _running(world)
    world.release()
    world.finish(driver)
    assert world.calls("closed", "ended") == [("closed", "cv_1", "wk_1", "finished"), ("ended", "cv_1", "rotated", "")]
    assert _kept(world) and world.hub.said() == []
    world.hub.resume.set()
    wait_until(lambda: world.hub.said() == ["On it."])


def test_a_send_that_failed_is_made_again_while_the_session_runs(world: DrivingWorld) -> None:
    world.hub.failing = {"turns"}
    driver = _running(world)
    world.step_until(driver, lambda: bool(world.hub.lost_ships))
    world.hub.failing = set()
    for _ in range(5):
        driver.step()
    assert world.hub.said() == [], "not before a few seconds have passed"
    world.stepped.advance(5)
    _until_sent(world, driver, 1)
    world.release()
    world.finish(driver)


def test_turns_a_restart_finds_are_sent_once_the_hub_is_back(world: DrivingWorld) -> None:
    world.hub.failing = {"turns"}
    driver = _running(world)
    world.step_until(driver, lambda: _kept(world))
    world.writes(reply("Unread.", message_id="msg_2"))
    # The runner is gone here: nothing steps its driver again.
    assert world.recovery().run() == 1
    sender = ConversationSender(world.stores.conversations, world.hub)
    sender.send_leftovers((), LeftoverCursor())
    assert world.hub.said() == [] and _kept(world)
    world.hub.failing = set()
    sender.send_leftovers((), LeftoverCursor())
    assert world.hub.said() == ["On it.", "Unread."] and not _kept(world)
    driver._tear_down()  # pyright: ignore[reportPrivateUsage]


def test_the_tick_leaves_a_running_conversations_turns_to_its_driver(world: DrivingWorld) -> None:
    store = world.stores.conversations
    for each in ("cv_1", "cv_2"):
        open_conversation(store, each, at=NOW)
        store.keep_turns(each, 0, [kept_turn("Hello.")], context_tokens=7)
    ConversationSender(store, world.hub).send_leftovers(("cv_1",), LeftoverCursor())
    assert list(world.hub.turns) == ["cv_2"]


def test_one_conversations_failing_turns_hold_up_no_others(
    world: DrivingWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, ships = world.stores.conversations, world.hub.ship_turns
    for each in ("cv_1", "cv_2", "cv_3"):
        open_conversation(store, each, at=NOW)
        store.keep_turns(each, 0, [kept_turn("Hello.")], context_tokens=7)
    failures: dict[str, Exception] = {"cv_1": HubClientError("500"), "cv_2": ValueError("no such body")}

    def fails_some(conversation_id: str, *args: Any, **kwargs: Any) -> None:
        if conversation_id in failures:
            raise failures[conversation_id]
        ships(conversation_id, *args, **kwargs)

    monkeypatch.setattr(world.hub, "ship_turns", fails_some)
    ConversationSender(store, world.hub).send_leftovers((), LeftoverCursor())
    assert list(world.hub.turns) == ["cv_3"] and store.ids_to_send(limit=10) == ["cv_1", "cv_2"]


def test_half_a_character_in_a_turn_does_not_stop_it(world: DrivingWorld) -> None:
    driver = _running(world)
    world.writes(reply("Cut \ud83d", message_id="msg_2"))
    _until_sent(world, driver, 2)
    assert world.hub.said() == ["On it.", "Cut \ufffd"]
    world.release()
    world.finish(driver)


def test_turns_another_sender_drops_meanwhile_leave_the_rest_at_their_places(
    world: DrivingWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = world.stores.conversations
    open_conversation(store, "cv_1", at=NOW)
    store.keep_turns("cv_1", 0, [kept_turn(str(n)) for n in range(5)], context_tokens=7)
    reads = RunnerStoreConnections.all

    def drops_after_the_first_read(self: RunnerStoreConnections, stmt: Any) -> Any:
        found = reads(self, stmt)
        monkeypatch.undo()
        store.drop_turns("cv_1", through=2)
        return found

    monkeypatch.setattr(RunnerStoreConnections, "all", drops_after_the_first_read)
    batch = store.turns_to_send("cv_1", max_turns=50, max_bytes=10**9)
    assert batch is not None and (batch.from_seq, batch.last_seq, len(batch.turns)) == (3, 4, 2)


def test_turns_go_in_order_in_bounded_calls_with_the_contexts_size_on_the_last(world: DrivingWorld) -> None:
    store = world.stores.conversations
    open_conversation(store, "cv_1", at=NOW)
    store.keep_turns("cv_1", 0, [kept_turn(str(n)) for n in range(70)], context_tokens=7)
    first = store.turns_to_send("cv_1", max_turns=50, max_bytes=10**9)
    assert first is not None and (first.from_seq, first.last_seq, first.context_tokens) == (0, 49, None)
    alone = store.turns_to_send("cv_1", max_turns=50, max_bytes=1)
    assert alone is not None and len(alone.turns) == 1, "a turn past the bound still goes"
    ConversationSender(store, world.hub).send("cv_1")
    assert world.hub.said() == [str(n) for n in range(70)] and len(world.hub.ships) == 2
    assert world.hub.context_tokens == {"cv_1": 7} and not _kept(world)


def test_turns_the_hub_refuses_for_good_are_dropped(world: DrivingWorld) -> None:
    store = world.stores.conversations
    open_conversation(store, "cv_1", at=NOW)
    store.keep_turns("cv_1", 0, [kept_turn("Late.")], context_tokens=None)
    world.hub.refusing_turns = True
    ConversationSender(store, world.hub).send("cv_1")
    assert not _kept(world)


def test_turns_are_kept_to_send_for_a_day_after_the_end(world: DrivingWorld) -> None:
    store = world.stores.conversations
    open_conversation(store, "cv_1", at=NOW)
    store.keep_turns("cv_1", 0, [kept_turn("Late.")], context_tokens=None)
    world.hub.silent = True
    with pytest.raises(HubClientError):
        ConversationSender(store, world.hub).send("cv_1")
    store.end_conversation("cv_1", ConversationEnd.ROTATED, ended_at=NOW)
    store.prune_conversations(now=NOW + timedelta(hours=23))
    assert _kept(world)
    store.prune_conversations(now=NOW + timedelta(hours=25))
    assert not _kept(world)


def test_a_compactions_turn_is_sent_with_its_mark(world: DrivingWorld) -> None:
    driver = _running(world)
    summary = {"type": "user", "isCompactSummary": True, "message": {"role": "user", "content": "The story so far."}}
    world.writes(summary, reply("Carrying on.", message_id="msg_2"))
    _until_sent(world, driver, 3)
    turns = [turn for _, turn in sorted(world.hub.turns["cv_1"].items())]
    assert [(turn["kind"], turn["compaction"]) for turn in turns] == [("asst", False), ("env", True), ("asst", False)]
    world.release()
    world.finish(driver)
