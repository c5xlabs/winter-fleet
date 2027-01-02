"""One incarnation of a runner driving one sentinel conversation. Only the hub and the ``claude`` binary are stand-ins;
the hub's answers and what it was told outlive the runner in a file."""

from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from tests.support.runner_fakes import fleet_flags
from tests.support.sentinel_driving import DrivingWorld
from tests.support.sentinel_hub import FakeSentinelHub, offered, taken
from winter_fleet.foundation.clock import IClock, SystemMonotonicClock
from winter_fleet.runner.hub.flags import FlagsHolder
from winter_fleet.runner.hub.sentinel_lease import CloseReply
from winter_fleet.runner.sentinels.recovery import SentinelSettlement
from winter_fleet.runner.sentinels.turns import LeftoverCursor
from winter_fleet.runner.stores import RunnerStores


class JournalledHub(FakeSentinelHub):
    """Writes each answered call to ``calls.jsonl`` before its answer returns."""

    def __init__(self, journal: Path) -> None:
        super().__init__()
        self._journal = journal

    def _answer(self, call: str, *details: str) -> None:
        super()._answer(call, *details)
        with self._journal.open("a") as journal:
            print(json.dumps([call, *details]), file=journal, flush=True)


@dataclass(frozen=True)
class _Tick:
    stores: RunnerStores
    sentinel_hub: FakeSentinelHub
    clock: IClock
    flags: FlagsHolder
    leftover_cursor: LeftoverCursor = field(default_factory=LeftoverCursor)

    def running_sentinels(self) -> tuple[str, ...]:
        return ()


def run(root: Path, conversation_id: str, point: str) -> None:
    """Recover what an earlier incarnation left, then, as the first one, drive the conversation towards ``point``."""
    first = not (root / "stub").exists()
    hub = JournalledHub(root / "calls.jsonl")
    with ThreadPoolExecutor(max_workers=1) as executor:
        world = DrivingWorld(root, executor, monotonic=SystemMonotonicClock(), hub=hub)
        world.recovery().run()
        if first:
            # A turn that ends by itself reaches the later points; the earlier ones need it still running.
            ended = ("sentineldrive.end.", "sentineldrive.next.", "sentineldrive.invocation.")
            world.plan(held=not point.startswith(ended), descendant=True)
            if point.startswith("sentineldrive.next."):
                hub.close_replies = [CloseReply(next=offered("wk_2"))]
            driver = world.driver(taken(conversation_id))
            if point.startswith("sentineldrive.settle."):
                world.start(driver)
                hub.silent = True
                driver.request_stop()
            deadline = time.monotonic() + 25
            while driver.step():
                assert time.monotonic() < deadline, "the conversation reached neither its point nor its end"
                time.sleep(0.01)
            hub.silent = False
        SentinelSettlement(_Tick(world.stores, hub, world.clock, fleet_flags(sentinels=True))).run()
        assert world.stores.conversations.ids_to_send(limit=1) == []
        assert world.stores.conversations.open_conversations() == []


if __name__ == "__main__":
    run(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
