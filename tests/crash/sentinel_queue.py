"""Kill the hub inside a change to a sentinel's queue that no runner asks for, then make it again against its store."""

from __future__ import annotations

import multiprocessing
import signal
from datetime import timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.support.event_wake_world import EventWorld
from tests.support.scaffolding import hub_scoped
from tests.support.sentinel_world import WAKES_ON_PROPOSAL, definition
from winter_fleet.foundation.crash import ENV_CRASH_FENCE, ENV_CRASH_POINT
from winter_fleet.hub.domain.sentinels.sweep import SentinelSweep
from winter_fleet.hub.store import schema as s
from winter_fleet.tools.invariants import hub_invariants

RESCOPE = "sentinel.rescope.after-definition.before-move"
INTERVAL = "sentinel.interval.after-due.before-wake"

_WAKE = [WAKES_ON_PROPOSAL, {"every": "1h"}]


def _change(world: EventWorld, point: str) -> None:
    if point == RESCOPE:
        world.ok("PUT", "/api/sentinels", definition("listener", lifetime_scope="project", wake=_WAKE))
    else:
        world.hub.clock.advance(timedelta(hours=1))
        world.hub.process.resolver.get(SentinelSweep).sweep()


def _die(root: Path, point: str) -> None:
    _change(EventWorld(root), point)


def _stored(world: EventWorld) -> list[list[str]]:
    """The definitions, when each interval fell due, and the wakes, as committed."""
    with world.hub.engine.connect() as conn:
        return [
            sorted(map(repr, conn.execute(hub_scoped(sa.select(table))).all()))
            for table in (s.sentinel_definitions, s.sentinel_intervals, s.sentinel_wakes)
        ]


def interrupt_queue(tmp_path: Path, point: str) -> None:
    world = EventWorld(tmp_path)
    world.listen(WAKES_ON_PROPOSAL)
    world.ok("PUT", "/api/sentinels", definition("listener", wake=_WAKE))
    if point == RESCOPE:
        world.ok("POST", "/api/sentinels/listener/wakes", {"project": world.project})
    before = _stored(world)
    world.hub.engine.dispose()

    child = multiprocessing.get_context("spawn").Process(target=_die, args=(tmp_path, point))
    with pytest.MonkeyPatch.context() as env:
        env.setenv(ENV_CRASH_POINT, point)
        env.setenv(ENV_CRASH_FENCE, "1")
        child.start()
    child.join(60)
    if child.is_alive():
        child.kill()
        child.join()
        pytest.fail(f"the change never reached {point}")
    assert child.exitcode == -signal.SIGKILL, f"{point} was never reached"

    restarted = EventWorld(tmp_path)
    assert _stored(restarted) == before, f"half a change survives the kill at {point}"
    assert hub_invariants(restarted.hub.engine).run() == []
    _change(restarted, point)
    [seat] = [each for each in restarted.ok("GET", "/api/sentinels/listener")["seats"] if each["queued"]]
    at = None if seat["project"] is None else seat["project"]["project_id"]
    expected = (restarted.project, "by-hand") if point == RESCOPE else (None, "interval")
    assert (at, [wake["kind"] for wake in seat["queue"]]) == (expected[0], [expected[1]])
    assert hub_invariants(restarted.hub.engine).run() == []
