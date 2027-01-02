"""What a start does with the conversations its store holds open, and how the tick settles them with the hub."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from concurrent.futures import Executor
from contextlib import closing
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest

from tests.support.conversations import kept_turn, open_conversation
from tests.support.runner_fakes import (
    FIXTURE_RUNNER_ID,
    FakeHarness,
    FakeHub,
    FakeProbe,
    FakeProvider,
    fleet_flags,
    make_context,
    serving,
)
from tests.support.sentinel_driving import NOW, DrivingWorld, reply
from tests.support.sentinel_hub import FakeSentinelHub
from winter_fleet.foundation.clock import FixedClock
from winter_fleet.foundation.sentinels import ConversationEnd
from winter_fleet.runner.harness.adapter import WorkerHandle
from winter_fleet.runner.hub.client import HubClientError
from winter_fleet.runner.hub.flags import FlagsHolder
from winter_fleet.runner.loop.context import LoopConfig, LoopContext
from winter_fleet.runner.loop.steps import SentinelSettle
from winter_fleet.runner.sentinels.conversations import SessionProcess
from winter_fleet.runner.sentinels.recovery import SentinelSettlement
from winter_fleet.runner.sentinels.turns import LeftoverCursor
from winter_fleet.runner.stores import RunnerStores


@pytest.fixture
def world(tmp_path: Path, spawn_executor: Executor) -> Iterator[DrivingWorld]:
    with closing(DrivingWorld(tmp_path, spawn_executor)) as made:
        yield made


@pytest.fixture
def survivor() -> Iterator[subprocess.Popen[bytes]]:
    """A session still running in a process group of its own, as a killed runner leaves one."""
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    try:
        yield child
    finally:
        child.kill()
        child.wait()


@dataclass(frozen=True)
class _Tick:
    stores: RunnerStores
    sentinel_hub: FakeSentinelHub
    clock: FixedClock
    flags: FlagsHolder
    leftover_cursor: LeftoverCursor = field(default_factory=LeftoverCursor)

    def running_sentinels(self) -> tuple[str, ...]:
        return ()


def _settle(world: DrivingWorld) -> None:
    SentinelSettlement(_Tick(world.stores, world.hub, world.clock, fleet_flags(sentinels=True))).run()


def _context(world: DrivingWorld, *, on: bool) -> LoopContext:
    ctx = make_context(
        world.store,
        hub=FakeHub(),
        provider=FakeProvider({}),
        harness=FakeHarness(handle=WorkerHandle("s", 100, "start-100", 100), verdict=None),
        probe=FakeProbe(),
        clock=world.clock,
        config=LoopConfig(runner_name="r1", runner_id=FIXTURE_RUNNER_ID, bindings=serving(), agents=1),
    )
    return replace(ctx, sentinel_hub=world.hub, flags=fleet_flags(sentinels=on))


def _recorded(world: DrivingWorld, pid: int, start_time: str | None = None) -> None:
    start = start_time or world.process.start_time(pid)
    assert start is not None
    open_conversation(
        world.stores.conversations,
        "cv_1",
        at=NOW,
        harness_id="claude_code",
        session_id="sess-1",
        process=SessionProcess(pid, pid, start),
    )


def test_a_start_kills_the_survivor_charges_it_and_clears_its_files(
    world: DrivingWorld, survivor: subprocess.Popen[bytes]
) -> None:
    _recorded(world, survivor.pid)
    cwd = world.data / "sentinels" / "cv_1"
    cwd.mkdir(parents=True)
    (cwd.parent / "cv_1.config.json").write_text("{}")
    another = cwd.parent / "cv_10"
    another.mkdir()
    transcript = world.stub / "projects" / str(cwd).replace("/", "-") / "sess-1.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text(json.dumps(reply(tokens=70)) + "\n")
    assert world.recovery().run() == 1
    assert not world.alive(survivor.pid)
    assert world.leftovers() == [another], "another runner of the host may be running it"
    assert world.stores.usage.usage_since(NOW).output_tokens == 70
    (held,) = world.stores.conversations.open_conversations()
    assert held.end_cause is ConversationEnd.RUNNER_STOPPED
    assert world.hub.answered == [], "the token is not verified as a runner starts, so no call is made"
    _settle(world)
    assert world.hub.answered == [("ended", "cv_1", "runner-stopped", "")]
    assert world.stores.conversations.open_conversations() == []
    _settle(world)
    assert len(world.hub.answered) == 1


def test_a_process_that_took_over_the_pid_is_left_alone(world: DrivingWorld, survivor: subprocess.Popen[bytes]) -> None:
    _recorded(world, survivor.pid, "another-start")
    assert world.recovery().run() == 1
    assert survivor.poll() is None and os.getpgid(survivor.pid) == survivor.pid


def test_a_second_start_charges_nothing_twice(world: DrivingWorld, survivor: subprocess.Popen[bytes]) -> None:
    _recorded(world, survivor.pid)
    world.recovery().run()
    assert world.recovery().run() == 0
    (held,) = world.stores.conversations.open_conversations()
    assert held.end_cause is ConversationEnd.RUNNER_STOPPED


def test_an_unreachable_hub_is_told_at_a_later_tick(world: DrivingWorld) -> None:
    open_conversation(world.stores.conversations, "cv_1", at=NOW)
    world.recovery().run()
    world.hub.silent = True
    _settle(world)
    assert len(world.stores.conversations.open_conversations()) == 1
    world.hub.silent = False
    _settle(world)
    assert world.stores.conversations.open_conversations() == []


def test_a_seat_the_hub_already_took_back_settles(world: DrivingWorld) -> None:
    open_conversation(world.stores.conversations, "cv_1", at=NOW)
    world.recovery().run()
    world.hub.lost = True
    _settle(world)
    assert world.stores.conversations.open_conversations() == []


def test_a_running_conversation_is_not_settled(world: DrivingWorld) -> None:
    open_conversation(world.stores.conversations, "cv_1", at=NOW)
    _settle(world)
    assert world.hub.answered == [] and len(world.stores.conversations.open_conversations()) == 1


def test_the_ticks_step_tells_the_hub_of_a_stopped_conversation(world: DrivingWorld) -> None:
    open_conversation(world.stores.conversations, "cv_1", at=NOW)
    world.recovery().run()
    SentinelSettle(_context(world, on=False)).run()
    assert world.hub.answered == [("ended", "cv_1", "runner-stopped", "")]
    assert world.stores.conversations.open_conversations() == []


def _leaves_turns(world: DrivingWorld, *conversation_ids: str) -> None:
    for each in conversation_ids:
        open_conversation(world.stores.conversations, each, at=NOW)
        world.stores.conversations.keep_turns(each, 0, [kept_turn("Hello.")], context_tokens=7)


@pytest.mark.parametrize("on", [True, False])
def test_the_ticks_step_sends_the_turns_left_only_while_the_flag_is_on(world: DrivingWorld, on: bool) -> None:
    _leaves_turns(world, "cv_1")
    SentinelSettle(_context(world, on=on)).run()
    assert list(world.hub.turns) == (["cv_1"] if on else [])
    assert world.stores.conversations.ids_with_turns(limit=10) == ([] if on else ["cv_1"])


def test_conversations_whose_turns_keep_failing_starve_no_later_one(
    world: DrivingWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    failing = ["cv_1", "cv_2", "cv_3", "cv_4"]
    _leaves_turns(world, *failing, "cv_5")
    ships, tried = world.hub.ship_turns, list[str]()

    def fails_most(conversation_id: str, *args: Any, **kwargs: Any) -> None:
        tried.append(conversation_id)
        if conversation_id in failing:
            raise HubClientError("500")
        ships(conversation_id, *args, **kwargs)

    monkeypatch.setattr(world.hub, "ship_turns", fails_most)
    ctx = _context(world, on=True)
    SentinelSettle(ctx).run()
    assert tried == ["cv_1", "cv_2", "cv_3"], "a hub that is down costs a tick three calls"
    SentinelSettle(ctx).run()
    assert tried[3:] == ["cv_4", "cv_5", "cv_1", "cv_2"] and list(world.hub.turns) == ["cv_5"]
    SentinelSettle(ctx).run()
    assert tried[7:] == ["cv_3", "cv_4", "cv_1"], "each failing one is still tried again"


def test_one_end_that_keeps_failing_holds_back_no_other(world: DrivingWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    for conversation_id in ("cv_1", "cv_2"):
        open_conversation(world.stores.conversations, conversation_id, at=NOW)
    world.recovery().run()
    end = world.hub.end_conversation

    def refuse_the_first(conversation_id: str, *rest: Any, **timeout: Any) -> None:
        if conversation_id == "cv_1":
            raise HubClientError("500")
        end(conversation_id, *rest, **timeout)

    monkeypatch.setattr(world.hub, "end_conversation", refuse_the_first)
    _settle(world)
    assert [held.conversation_id for held in world.stores.conversations.open_conversations()] == ["cv_1"]


def test_a_start_clears_what_an_ended_conversation_could_not_remove(world: DrivingWorld) -> None:
    open_conversation(world.stores.conversations, "cv_1", at=NOW)
    world.stores.conversations.end_conversation("cv_1", ConversationEnd.ROTATED, ended_at=NOW)
    (world.data / "sentinels" / "cv_1").mkdir(parents=True)
    assert world.recovery().run() == 0
    assert not world.leftovers()
