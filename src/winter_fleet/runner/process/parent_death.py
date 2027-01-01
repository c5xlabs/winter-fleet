"""The child-side half of the parent-death signal: run between ``fork()`` and ``exec()``."""

from __future__ import annotations

import ctypes
import signal

# ``man 2 prctl`` — arms the child's own death signal.
_PR_SET_PDEATHSIG = 1

# Handle and symbol both resolved at import, never post-fork: the dynamic linker deadlocks forked children.
_LIBC = ctypes.CDLL(None, use_errno=True)
_PRCTL = _LIBC.prctl


def die_with_parent() -> None:
    """``child_setup``: arms ``PR_SET_PDEATHSIG``, so the child is killed when its launcher dies, however it dies. The
    "parent" ``prctl`` tracks is the OS *thread* that forked the child, unaffected by the child's later ``setsid()``."""
    _PRCTL(_PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0)
