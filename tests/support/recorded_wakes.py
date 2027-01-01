"""The wake queue a test hands a service it builds by hand."""

from __future__ import annotations

from datetime import datetime

from winter_fleet.hub.domain.kernel.transactions import LockedTransaction
from winter_fleet.hub.domain.sentinels.wakes import Cause


class RecordedWakes:
    """A queue that wakes nothing, recording each cause with the unit it was queued in."""

    def __init__(self) -> None:
        self.queued: list[tuple[Cause, datetime, LockedTransaction]] = []

    def queue(self, cause: Cause, *, at: datetime, transaction: LockedTransaction) -> int:
        self.queued.append((cause, at, transaction))
        return 0
