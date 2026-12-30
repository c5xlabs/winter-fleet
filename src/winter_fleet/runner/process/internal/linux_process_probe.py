"""The ``/proc``-backed process probe — the Linux driver behind ``IProcessProbe``."""

from __future__ import annotations

import contextlib
import os
import signal
from collections.abc import Iterator
from pathlib import Path

from winter_fleet.runner.process.groups import GROUP_GENERATION, GROUP_WITNESS, ProcStat, group_exists, signal_group
from winter_fleet.runner.process.probe import IProcessProbe


def _read_stat(pid: int) -> ProcStat:
    """Read ``pid``'s stat line — a vanished or unreadable pid yields empty fields."""
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
            return ProcStat.parse(fh.read())
    except (FileNotFoundError, ProcessLookupError, PermissionError):
        return ProcStat(())


def _is_witness(entry: Path) -> bool:
    # Worker overlays may contain the very same environment keys as the helper.
    # Its private interpreter invocation distinguishes it from a worker.
    try:
        argv = (entry / "cmdline").read_bytes().split(b"\0")
    except OSError:
        return False
    return len(argv) == 5 and argv[1:3] == [b"-IS", b"-c"] and argv[3].startswith(f"# {GROUP_WITNESS}\n".encode())


def _group_exists(pgid: int) -> bool:
    with contextlib.suppress(ChildProcessError):
        os.waitpid(pgid, os.WNOHANG)
    return group_exists(pgid)


def _live_members(pgid: int) -> Iterator[tuple[int, Path]]:
    for entry in Path("/proc").iterdir():
        if entry.name.isdecimal():
            pid = int(entry.name)
            with contextlib.suppress(ProcessLookupError):
                if os.getpgid(pid) == pgid and not _read_stat(pid).zombie:
                    yield pid, entry


class LinuxProcessProbe:
    """``/proc``-backed probe: field-22 ``starttime`` is the reuse-proof identity."""

    def start_time(self, pid: int) -> str | None:
        return _read_stat(pid).start_time

    def is_alive(self, pid: int, process_start_time: str) -> bool:
        # An unreaped child lingers in /proc with the same start time after it exits, so
        # a zombie must read as dead here.
        if _read_stat(pid).zombie:
            return False
        current = self.start_time(pid)
        return current is not None and current == process_start_time.partition(":")[0]

    def owned_group_alive(self, pgid: int, process_start_time: str) -> bool | None:
        # A numeric group can be recycled even when its replacement leader has
        # already exited. Require an inherited launch label on a current member.
        start, _, generation = process_start_time.partition(":")
        if self.start_time(pgid) not in (None, start) or not _group_exists(pgid):
            return False
        prefix = f"{GROUP_GENERATION}=".encode()
        marker = prefix + generation.encode()
        unverified = False
        replaced = False
        witnessed = False
        for pid, entry in _live_members(pgid):
            try:
                if os.getsid(pid) != pgid:
                    continue
                try:
                    environment = (entry / "environ").read_bytes().split(b"\0")
                except OSError:
                    unverified = True
                    continue
                if os.getpgid(pid) != pgid:
                    continue
                if _is_witness(entry):
                    if generation and marker in environment:
                        witnessed = True
                    elif generation:
                        replaced = True
                    continue
                if generation and marker in environment:
                    return True
                if generation and any(item.startswith(prefix) for item in environment):
                    replaced = True
                else:
                    # A descendant may filter its environment before exec.
                    unverified = True
            except ProcessLookupError:
                continue
            except PermissionError:
                unverified = True
        if not unverified or replaced or not _group_exists(pgid):
            return False
        return True if witnessed else None

    def group_alive(self, pgid: int) -> bool:
        if not _group_exists(pgid):
            return False
        # A leaderless group may contain only the helper or unreaped zombies.
        leader = _read_stat(pgid)
        if leader.start_time is not None and not leader.zombie:
            return True
        return any(not _is_witness(entry) for _, entry in _live_members(pgid))

    def kill(self, pid: int) -> None:
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            return

    def kill_group(self, pgid: int) -> None:
        with contextlib.suppress(PermissionError):
            signal_group(pgid, signal.SIGKILL)

    def interrupt_group(self, pgid: int) -> None:
        with contextlib.suppress(PermissionError):
            signal_group(pgid, signal.SIGINT)


_process_probe_conforms: type[IProcessProbe] = LinuxProcessProbe
