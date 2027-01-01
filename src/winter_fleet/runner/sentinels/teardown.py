"""Stopping a sentinel's session: its whole recorded process group, and the wait for it to be gone."""

from __future__ import annotations

from winter_fleet.foundation.clock import IMonotonicClock
from winter_fleet.foundation.logging import get_logger
from winter_fleet.runner.process.owned_process import IOwnedProcessControl, kill_owned_process, owned_process_alive
from winter_fleet.runner.sentinels.conversations import SessionProcess

_log = get_logger("winter_fleet.runner.sentinels")

_GONE_SECONDS = 5.0
_POLL_SECONDS = 0.05


def stop_session(process: IOwnedProcessControl, session: SessionProcess, clock: IMonotonicClock) -> bool:
    """Kill what is left of ``session`` and wait, bounded, until it is gone; whether any of it was alive. A process or
    group that took over a recorded id is never signalled."""
    pid, pgid, start = session.pid, session.pgid, session.start_time
    if not owned_process_alive(process, pid=pid, process_start_time=start, pgid=pgid):
        return False
    kill_owned_process(process, pid=pid, process_start_time=start, pgid=pgid)
    deadline = clock.monotonic() + _GONE_SECONDS
    while owned_process_alive(process, pid=pid, process_start_time=start, pgid=pgid):
        if clock.monotonic() >= deadline:
            _log.error("killed sentinel session is still there", pid=pid, pgid=pgid)
            break
        clock.sleep(_POLL_SECONDS)
    return True
