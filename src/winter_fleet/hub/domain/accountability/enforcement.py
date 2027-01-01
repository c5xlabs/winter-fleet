"""What the hub does with a start the check refuses, as the ``[access] start_check`` setting names it."""

from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum


class StartEnforcement(StrEnum):
    """What a start the check refuses does: goes ahead with a warning, or does not start."""

    LOG = "log"
    ENFORCE = "enforce"


class LiveStartEnforcement:
    """The setting, read live: a change reaches the next pass or request without a restart."""

    def __init__(self, read: Callable[[], StartEnforcement]) -> None:
        self._read = read

    def enforces(self) -> bool:
        return self._read() is StartEnforcement.ENFORCE
