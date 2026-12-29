"""Process-liveness by (pid, start time) — the reap signal.

A bare pid check is unsafe: the OS reuses pids, so this probe keys on **pid AND the
recorded process start time together**. It is a seam (``bzh:pluggable-seams``).
"""

from __future__ import annotations

from typing import Protocol

from winter_fleet.runner.process.owned_process import IOwnedProcessControl


class IProcessProbe(IOwnedProcessControl, Protocol):
    """Process identity, liveness, and guarded teardown for runner workers."""

    def start_time(self, pid: int) -> str | None:
        """Read the current kernel start time, including an unreaped leader's."""
        ...
