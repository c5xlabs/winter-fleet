"""The threads one runner's sentinel drivers run on, and their drain as the runner stops."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Protocol

from winter_fleet.foundation.clock import IMonotonicClock
from winter_fleet.foundation.logging import get_logger
from winter_fleet.runner.sentinels.turns import TurnSends

_log = get_logger("winter_fleet.runner.sentinels")

#: How long a driver waits between passes.
STEP_SECONDS = 1.0
#: How long a driver told to stop has to kill its session and end its conversation.
_STOP_SECONDS = 30.0
#: How long the sends of turns have to finish the calls they are in.
_SENDS_STOP_SECONDS = 20.0
_MAX_FAULTS = 3


class SteppedDriver(Protocol):
    """What a thread repeats: :class:`~winter_fleet.runner.sentinels.driver.SentinelDriver`."""

    @property
    def conversation_id(self) -> str: ...
    @property
    def counts(self) -> bool: ...
    def step(self) -> bool: ...
    def request_stop(self) -> None: ...
    def abandon(self) -> None: ...


class SentinelDrivers:
    """One runner's running drivers, one thread each. Once it is draining it starts no more."""

    def __init__(self, clock: IMonotonicClock, *, step_seconds: float = STEP_SECONDS) -> None:
        self._clock = clock
        self._step_seconds = step_seconds
        self._lock = threading.Lock()
        self._running: dict[str, tuple[SteppedDriver, threading.Thread]] = {}
        self._refusing = False
        self._hurry = threading.Event()
        self.sends = TurnSends(clock)

    def start(self, driver: SteppedDriver) -> bool:
        """Run ``driver`` on a thread of its own; ``False``, starting nothing, once the runner is stopping."""
        with self._lock:
            if self._refusing:
                return False
            thread = threading.Thread(
                target=self._run, args=(driver,), name=f"sentinel-{driver.conversation_id}", daemon=True
            )
            self._running[driver.conversation_id] = (driver, thread)
            thread.start()
            return True

    def running(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._running)

    def counted(self) -> tuple[str, ...]:
        """The running conversations whose session takes one of the runner's agents, recorded yet or not."""
        with self._lock:
            return tuple(key for key, (driver, _) in self._running.items() if driver.counts)

    def accepting(self) -> bool:
        with self._lock:
            return not self._refusing

    def refuse_more(self) -> None:
        with self._lock:
            self._refusing = True

    def stop_by(self, seconds: float) -> float:
        """Start no more from now on; the monotonic deadline ``seconds`` away, which :meth:`drain` is handed."""
        self.refuse_more()
        return self._clock.monotonic() + seconds

    def drain(self, deadline: float) -> None:
        """Let each turn end and its conversation close until the monotonic ``deadline``, then stop what still runs,
        the sends of turns last: nothing uses the runner's store after this."""
        self.refuse_more()
        with self._lock:
            running = list(self._running.values())
        for _, thread in running:
            thread.join(max(0.0, deadline - self._clock.monotonic()))
        late = [(driver, thread) for driver, thread in running if thread.is_alive()]
        for driver, _ in late:
            driver.request_stop()
        self._hurry.set()
        for driver, thread in late:
            thread.join(_STOP_SECONDS)
            if thread.is_alive():
                _log.error("sentinel driver did not stop", conversation_id=driver.conversation_id)
        self.sends.stop(_SENDS_STOP_SECONDS)

    def _run(self, driver: SteppedDriver) -> None:
        try:
            self._repeat(driver.step, driver)
        finally:
            with self._lock:
                self._running.pop(driver.conversation_id, None)

    def _repeat(self, step: Callable[[], bool], driver: SteppedDriver) -> None:
        faults = 0
        while True:
            try:
                if not step():
                    return
                faults = 0
            except Exception:
                faults += 1
                _log.exception("sentinel driver step failed", conversation_id=driver.conversation_id, faults=faults)
                if faults >= _MAX_FAULTS:
                    self._abandon(driver)
                    return
            self._hurry.wait(self._step_seconds)

    def _abandon(self, driver: SteppedDriver) -> None:
        try:
            driver.abandon()
        except Exception:
            _log.exception("abandoning a sentinel driver failed", conversation_id=driver.conversation_id)


def sentinel_drivers(monotonic_clock: IMonotonicClock) -> SentinelDrivers:
    """A runner's sentinel driver threads, for its whole life."""
    return SentinelDrivers(monotonic_clock)
