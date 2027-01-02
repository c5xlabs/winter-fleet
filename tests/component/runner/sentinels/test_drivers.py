"""A runner's driver threads, drained as the runner stops."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from concurrent.futures import Executor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from tests.support.conversations import kept_turn, open_conversation
from tests.support.sentinel_driving import NOW, DrivingWorld, wait_until
from tests.support.sentinel_hub import taken
from winter_fleet.foundation.clock import SystemMonotonicClock
from winter_fleet.runner.sentinels.driver import SentinelDriver
from winter_fleet.runner.sentinels.drivers import SentinelDrivers
from winter_fleet.runner.sentinels.turns import ConversationSender

_CLOCK = SystemMonotonicClock()


@pytest.fixture
def world(tmp_path: Path, spawn_executor: Executor) -> Iterator[DrivingWorld]:
    with closing(DrivingWorld(tmp_path, spawn_executor, monotonic=_CLOCK)) as made:
        yield made


def _drivers() -> SentinelDrivers:
    return SentinelDrivers(_CLOCK, step_seconds=0.02)


def test_a_turn_that_ends_during_the_drain_is_closed_as_finished(world: DrivingWorld) -> None:
    world.plan(held=True)
    drivers = _drivers()
    assert drivers.start(world.driver(taken()))
    wait_until(lambda: bool(world.calls("started")))
    threading.Timer(0.3, world.release).start()
    drivers.drain(drivers.stop_by(20))
    assert world.calls("closed", "ended") == [("closed", "cv_1", "wk_1", "finished"), ("ended", "cv_1", "rotated", "")]
    assert drivers.running() == ()


def test_a_turn_still_running_at_the_deadline_is_killed_and_nothing_more_starts(world: DrivingWorld) -> None:
    world.plan(held=True)
    drivers = _drivers()
    drivers.start(world.driver(taken()))
    wait_until(lambda: bool(world.calls("started")))
    deadline = drivers.stop_by(0.3)
    assert not drivers.start(world.driver(taken("cv_2")))
    began = time.monotonic()
    drivers.drain(deadline)
    assert time.monotonic() - began < 15
    (run,) = world.runs()
    assert not world.alive(run.pid) and not world.leftovers()
    assert world.calls("closed", "ended") == [("ended", "cv_1", "runner-stopped", "")]


def test_a_send_that_outlives_its_conversation_is_over_once_the_drain_is(
    world: DrivingWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    drivers, ships, asked = _drivers(), world.hub.ship_turns, threading.Event()

    def slowly(*args: Any, **kwargs: Any) -> None:
        asked.set()
        time.sleep(1)
        ships(*args, **kwargs)

    monkeypatch.setattr(world.hub, "ship_turns", slowly)
    driver = SentinelDriver(taken(), replace(world.ports, sends=drivers.sends), counts=False)
    world.finish(driver)
    assert asked.wait(5) and world.hub.said() == [], "the conversation ended with its turns on their way"
    drivers.drain(drivers.stop_by(0))
    assert world.hub.said() == ["On it."] and world.stores.conversations.ids_to_send(limit=1) == []
    assert not drivers.sends.start("cv_2", lambda: None)


def test_a_stop_ends_a_send_between_its_calls_and_keeps_the_rest(
    world: DrivingWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, sends, ships = world.stores.conversations, world.ports.sends, world.hub.ship_turns
    open_conversation(store, "cv_1", at=NOW)
    store.keep_turns("cv_1", 0, [kept_turn(str(n)) for n in range(70)], context_tokens=7)

    def stopped_meanwhile(*args: Any, **kwargs: Any) -> None:
        sends.stop(0)
        ships(*args, **kwargs)

    monkeypatch.setattr(world.hub, "ship_turns", stopped_meanwhile)
    ConversationSender(store, world.hub).send("cv_1", stopping=sends.stopping)
    left = store.turns_to_send("cv_1", max_turns=50, max_bytes=10**9)
    assert len(world.hub.said()) == 50 and left is not None and left.from_seq == 50


class _Faulty:
    """Fails at every step."""

    conversation_id = "cv_faulty"
    counts = False

    def __init__(self) -> None:
        self.steps = 0
        self.abandoned = False

    def step(self) -> bool:
        self.steps += 1
        raise RuntimeError("planted")

    def request_stop(self) -> None: ...

    def abandon(self) -> None:
        self.abandoned = True


def test_a_driver_that_keeps_failing_is_abandoned() -> None:
    drivers, faulty = _drivers(), _Faulty()
    drivers.start(faulty)
    wait_until(lambda: drivers.running() == ())
    assert faulty.abandoned and faulty.steps == 3


def test_an_abandoned_driver_leaves_no_session_and_an_end_for_the_next_tick(
    tmp_path: Path, spawn_executor: Executor, request: pytest.FixtureRequest
) -> None:
    world = DrivingWorld(tmp_path, spawn_executor)
    request.addfinalizer(world.close)
    world.plan(held=True)
    driver = world.driver(taken())
    run = world.start(driver)
    driver.abandon()
    assert not world.alive(run.pid) and not world.leftovers()
    (held,) = world.stores.conversations.open_conversations()
    assert held.end_cause == "runner-stopped"
    assert world.stores.usage.usage_since(world.clock.now()).input_tokens > 0
