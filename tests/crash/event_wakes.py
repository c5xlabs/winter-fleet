"""Kill the hub between a chunk's event and the wakes it causes, then make the event again against its store."""

from __future__ import annotations

import multiprocessing
import signal
from datetime import timedelta
from pathlib import Path

import pytest

from tests.support.event_wake_world import EVENT_ACTS, EventWorld
from winter_fleet.foundation.crash import ENV_CRASH_FENCE, ENV_CRASH_POINT
from winter_fleet.hub.store import schema as s
from winter_fleet.tools.invariants import hub_invariants


def _act(root: Path, name: str, subject: tuple[str, ...]) -> None:
    EVENT_ACTS[name].act(EventWorld(root), *subject)


def interrupt_event(tmp_path: Path, point: str, name: str) -> None:
    each = EVENT_ACTS[name]
    world = EventWorld(tmp_path)
    subject = each.arrange(world)
    world.listen(each.kind)
    before = world.count(each.table)
    # A chunk seeded as landed has no closure queued until it is done; the kill must add nothing to that.
    standing = hub_invariants(world.hub.engine).run()
    world.hub.engine.dispose()

    child = multiprocessing.get_context("spawn").Process(target=_act, args=(tmp_path, name, subject))
    with pytest.MonkeyPatch.context() as env:
        env.setenv(ENV_CRASH_POINT, point)
        env.setenv(ENV_CRASH_FENCE, "1")
        child.start()
    child.join(60)
    if child.is_alive():
        child.kill()
        child.join()
        pytest.fail(f"the event never reached {point}")
    assert child.exitcode == -signal.SIGKILL, f"{point} was never reached"

    restarted = EventWorld(tmp_path)
    assert (restarted.count(each.table), restarted.count(s.sentinel_wakes)) == (before, 0)
    assert hub_invariants(restarted.hub.engine).run() == standing
    restarted.hub.clock.advance(timedelta(hours=1))
    each.act(restarted, *subject)
    assert (restarted.count(each.table), restarted.count(s.sentinel_wakes)) == (before + 1, 1)
    assert hub_invariants(restarted.hub.engine).run() == []
