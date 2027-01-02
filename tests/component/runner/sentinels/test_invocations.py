"""What each run of a session's model cost reaches its hub once, before the close that judges the sentinel's limit, and
whatever ends the run."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import Executor
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from tests.support.sentinel_driving import NOW, DrivingWorld, reply, result, wait_until
from tests.support.sentinel_hub import offered, taken
from winter_fleet.foundation.sentinels import ConversationStop
from winter_fleet.runner.hub.sentinel_lease import CloseReply, Invocation
from winter_fleet.runner.sentinels.driver import SentinelDriver
from winter_fleet.runner.sentinels.turns import ConversationSender, LeftoverCursor

_EMPTY = CloseReply(stop=ConversationStop.QUEUE_EMPTY)


@pytest.fixture
def world(tmp_path: Path, spawn_executor: Executor) -> Iterator[DrivingWorld]:
    with closing(DrivingWorld(tmp_path, spawn_executor)) as made:
        made.plan_resumed()
        yield made


def _running(world: DrivingWorld) -> SentinelDriver:
    """A driver whose turn replied and is held."""
    world.plan(held=True)
    driver = world.driver(taken())
    world.start(driver)
    return driver


def _left(world: DrivingWorld) -> list[str]:
    return world.stores.conversations.ids_to_send(limit=10)


def _sent(world: DrivingWorld) -> dict[str, tuple[str, int, float | None]]:
    return {key: (run.wake_id, run.output_tokens, run.cost_usd) for key, run in world.hub.invocations.items()}


def test_each_run_is_sent_before_its_wake_is_closed(world: DrivingWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    world.hub.close_replies = [CloseReply(next=offered("wk_2")), _EMPTY]
    at_close: list[list[str]] = []
    closes = world.hub.close_wake

    def noting(*args: Any, **kwargs: Any) -> CloseReply:
        at_close.append(sorted(world.hub.invocations))
        return closes(*args, **kwargs)

    monkeypatch.setattr(world.hub, "close_wake", noting)
    world.finish(world.driver(taken()))
    assert at_close == [["cv_1.1"], ["cv_1.1", "cv_1.2"]]
    assert _sent(world) == {"cv_1.1": ("wk_1", 20, 0.25), "cv_1.2": ("wk_2", 20, 0.25)}
    wait_until(lambda: _left(world) == [])


def test_a_figure_for_the_whole_session_counts_only_the_runs_own_share(world: DrivingWorld) -> None:
    def whole(cost: float, tokens: int) -> dict[str, Any]:
        usage = {"inputTokens": tokens, "outputTokens": 0, "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0}
        return result(cost) | {"modelUsage": {"claude-opus-4-8": usage | {"costUSD": cost}}}

    world.plan(result=whole(0.25, 30))
    world.plan_resumed(result=whole(0.75, 60))
    world.hub.close_replies = [CloseReply(next=offered("wk_2")), _EMPTY]
    world.finish(world.driver(taken()))
    assert [run.cost_usd for run in world.hub.invocations.values()] == [0.25, 0.5]


def test_a_run_over_its_time_limit_is_sent_as_its_transcript_sums(world: DrivingWorld) -> None:
    world.plan(held=True)
    driver = world.driver(taken(limit=timedelta(seconds=5)))
    world.start(driver)
    world.writes(reply("Reading it.", message_id="msg_2", tokens=7))
    world.stepped.advance(5)
    world.finish(driver)
    assert _sent(world) == {"cv_1.1": ("wk_1", 107, None)}
    assert world.calls("closed") == [("closed", "cv_1", "wk_1", "time-limit")]


@pytest.mark.parametrize("ended_by", ["stop", "lost"])
def test_a_killed_run_is_sent_though_its_wake_is_never_closed(world: DrivingWorld, ended_by: str) -> None:
    driver = _running(world)
    if ended_by == "stop":
        driver.request_stop()
    else:
        world.hub.lost = True
        world.stepped.advance(20)
    world.finish(driver)
    wait_until(lambda: _sent(world) == {"cv_1.1": ("wk_1", 100, None)})
    assert world.calls("closed") == []


def test_a_run_a_killed_runner_left_is_sent_by_the_next_one(world: DrivingWorld) -> None:
    driver = _running(world)
    # The runner is gone here: nothing steps its driver again.
    assert world.recovery().run() == 1
    sender = ConversationSender(world.stores.conversations, world.hub)
    world.hub.failing = {"invocation"}
    sender.send_leftovers((), LeftoverCursor())
    assert _left(world) == ["cv_1"] and len(world.hub.said()) == 1, "the turns do not wait for it"
    world.hub.failing = set()
    sender.send_leftovers((), LeftoverCursor())
    assert _sent(world) == {"cv_1.1": ("wk_1", 100, None)} and _left(world) == []
    driver._tear_down()  # pyright: ignore[reportPrivateUsage]


def test_the_close_waits_for_a_hub_that_does_not_take_the_run(world: DrivingWorld) -> None:
    driver = _running(world)
    world.hub.failing = {"invocation"}
    world.release()
    world.step_until(driver, lambda: "invocation" in world.hub.lost_ships)
    for _ in range(5):
        driver.step()
    assert world.calls("closed") == []
    world.hub.failing = set()
    world.stepped.advance(5)
    world.finish(driver)
    assert world.calls("closed", "ended") == [
        ("closed", "cv_1", "wk_1", "finished"),
        ("ended", "cv_1", "rotated", ""),
    ]
    assert list(world.hub.invocations) == ["cv_1.1"]


def test_a_run_the_hub_refuses_for_good_holds_up_nothing(world: DrivingWorld) -> None:
    world.hub.refusing_invocations = True
    world.finish(world.driver(taken()))
    assert world.calls("closed") == [("closed", "cv_1", "wk_1", "finished")]
    wait_until(lambda: _left(world) == [])


def test_an_answer_that_was_lost_sends_the_same_run_again(world: DrivingWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    store, sent = world.stores.conversations, list[Invocation]()

    def takes(conversation_id: str, version: int, run: Invocation, *, timeout: float) -> None:
        sent.append(run)

    def forgets(self: object, conversation_id: str, *, through: int) -> None:
        """The answer never came."""

    monkeypatch.setattr(world.hub, "record_invocation", takes)
    recorded = store.record_invocations_taken
    monkeypatch.setattr(type(store), "record_invocations_taken", forgets)
    world.finish(world.driver(taken()))
    sender = ConversationSender(store, world.hub)
    sender.send_invocations("cv_1")
    assert len(sent) >= 2 and len(set(sent)) == 1
    monkeypatch.undo()
    recorded("cv_1", through=1)
    assert store.invocations_to_send("cv_1") == [], "an ended conversation's is recorded too"
    assert world.stores.usage.usage_since(NOW - timedelta(hours=1)).spend_usd == 0.25
