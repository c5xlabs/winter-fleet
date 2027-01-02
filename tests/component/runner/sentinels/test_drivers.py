"""A runner's driver threads, drained as the runner stops."""

from __future__ import annotations

import threading
import time
from concurrent.futures import Executor
from pathlib import Path

from tests.support.sentinel_driving import DrivingWorld, wait_until
from tests.support.sentinel_hub import taken
from winter_fleet.foundation.clock import SystemMonotonicClock
from winter_fleet.runner.sentinels.drivers import SentinelDrivers

_CLOCK = SystemMonotonicClock()


def _drivers() -> SentinelDrivers:
    return SentinelDrivers(_CLOCK, step_seconds=0.02)


def test_a_turn_that_ends_during_the_drain_is_closed_as_finished(tmp_path: Path, spawn_executor: Executor) -> None:
    world = DrivingWorld(tmp_path, spawn_executor, monotonic=_CLOCK)
    world.plan(held=True)
    drivers = _drivers()
    assert drivers.start(world.driver(taken()))
    wait_until(lambda: bool(world.calls("started")))
    threading.Timer(0.3, world.release).start()
    drivers.drain(drivers.stop_by(20))
    assert world.calls("closed", "ended") == [("closed", "cv_1", "wk_1", "finished"), ("ended", "cv_1", "rotated", "")]
    assert drivers.running() == ()


def test_a_turn_still_running_at_the_deadline_is_killed_and_nothing_more_starts(
    tmp_path: Path, spawn_executor: Executor
) -> None:
    world = DrivingWorld(tmp_path, spawn_executor, monotonic=_CLOCK)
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
    tmp_path: Path, spawn_executor: Executor
) -> None:
    world = DrivingWorld(tmp_path, spawn_executor)
    world.plan(held=True)
    driver = world.driver(taken())
    run = world.start(driver)
    driver.abandon()
    assert not world.alive(run.pid) and not world.leftovers()
    (held,) = world.stores.conversations.open_conversations()
    assert held.end_cause == "runner-stopped"
    assert world.stores.usage.usage_since(world.clock.now()).input_tokens > 0
