"""Waking sentinels on an interval: each seat's falls due by the clock alone, and however many it owes, one waits."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.crash import crashpoint
from winter_fleet.foundation.ids import Id, IdPrefix
from winter_fleet.foundation.roles import domain_model
from winter_fleet.foundation.sentinels import SentinelLifetime
from winter_fleet.hub.auth.reach import AutomationIdentity
from winter_fleet.hub.domain.kernel.transactions import IHubTransactions, LockedTransaction, ReadTransaction
from winter_fleet.hub.domain.projects.model import IReadProjectRepository, ProjectId
from winter_fleet.hub.domain.sentinels.model import Sentinel, views
from winter_fleet.hub.domain.sentinels.ports import IReadSentinelIdentities, IReadSentinelRepository
from winter_fleet.hub.domain.sentinels.wakes import IWriteWakeRepository, Seat, Wake, WakeKind

_CP_AFTER_DUE_BEFORE_WAKE = crashpoint(
    "sentinel.interval.after-due.before-wake",
    "a seat's interval is recorded as fallen due, its wake is not queued, and neither is committed",
)

_MINUTE = timedelta(minutes=1)


@domain_model
@dataclass(frozen=True)
class Interval:
    """A live sentinel's interval of ``minutes``, as its definition has had it since ``defined_at``."""

    sentinel_id: str
    minutes: int
    defined_at: datetime

    def latest_due(self, last_due: datetime | None, now: datetime) -> datetime | None:
        """The latest moment it has fallen due since ``last_due``; ``None`` when it has not. Counted from when it was
        defined, if that is later."""
        since = self.defined_at if last_due is None else max(last_due, self.defined_at)
        # Counted in whole minutes, since a long interval added to an instant could pass the last one there is.
        times = (now - since) // _MINUTE // self.minutes
        return since + times * self.minutes * _MINUTE if times > 0 else None


class IReadIntervalRepository(Protocol):
    """Read-only access to intervals, and when each seat's last fell due."""

    def list_live(self) -> list[Interval]:
        """Every live sentinel's interval, paused ones included, by sentinel id."""
        ...

    def get(self, sentinel_id: str, *, transaction: ReadTransaction | None = None) -> Interval | None:
        """The interval of ``sentinel_id``; ``None`` when it has none or is removed."""
        ...

    def last_due(
        self, sentinel_ids: Sequence[str], *, transaction: ReadTransaction | None = None
    ) -> Mapping[Seat, datetime]:
        """When each seat of ``sentinel_ids`` last fell due; one that never has is absent."""
        ...


class IWriteIntervalRepository(IReadIntervalRepository, Protocol):
    """Adds the write."""

    def record_due(self, seat: Seat, due: datetime, *, transaction: LockedTransaction) -> None:
        """Put ``due`` in place of when ``seat`` last fell due."""
        ...


class IntervalWakes:
    """Queues the interval wakes that are due in one tenant."""

    def __init__(
        self,
        *,
        intervals: IWriteIntervalRepository,
        sentinels: IReadSentinelRepository,
        wakes: IWriteWakeRepository,
        identities: IReadSentinelIdentities,
        projects: IReadProjectRepository,
        transactions: IHubTransactions,
        clock: IClock,
    ) -> None:
        self._intervals = intervals
        self._sentinels = sentinels
        self._wakes = wakes
        self._identities = identities
        self._projects = projects
        self._transactions = transactions
        self._clock = clock

    def queue_due(self) -> int:
        """Queue a wake at each seat whose interval is due, unless one already waits there; answers how many. Each
        sentinel's are one unit, judged again inside it. With none due it only reads."""
        intervals = self._intervals.list_live()
        if not intervals:
            return 0
        ids = [each.sentinel_id for each in intervals]
        sentinels = self._sentinels.get_many(ids)
        identities = self._identities.live()
        projects = [each.project_id for each in self._projects.list_all()]
        last_due = self._intervals.last_due(ids)
        now = self._clock.now()
        return sum(
            self._queue(each.sentinel_id)
            for each in intervals
            if (sentinel := sentinels.get(each.sentinel_id)) is not None
            and _due(each, _seats(sentinel, identities, projects), last_due, now)
        )

    def _queue(self, sentinel_id: str) -> int:
        queued = 0
        with self._transactions.begin() as transaction:
            unit = transaction.lock_set()
            interval = self._intervals.get(sentinel_id, transaction=unit)
            sentinel = self._sentinels.get(sentinel_id, transaction=unit)
            if interval is None or sentinel is None:
                return 0
            projects = [each.project_id for each in self._projects.list_all(transaction=unit)]
            seats = _seats(sentinel, self._identities.live(transaction=unit), projects)
            now = self._clock.now()
            for seat, due in _due(interval, seats, self._intervals.last_due([sentinel_id], transaction=unit), now):
                self._intervals.record_due(seat, due, transaction=unit)
                if self._wakes.interval_waits(seat, transaction=unit):
                    continue
                _CP_AFTER_DUE_BEFORE_WAKE.reached()
                wake = Wake(
                    wake_id=Id.mint_at(IdPrefix.WAKE, now).value,
                    seat=seat,
                    kind=WakeKind.INTERVAL,
                    project_id=seat.project_id,
                    subject=None,
                    step=None,
                    queued_at=now,
                )
                self._wakes.add(wake, transaction=unit)
                queued += 1
        return queued


def _seats(
    sentinel: Sentinel, identities: Mapping[str, AutomationIdentity], projects: Sequence[ProjectId]
) -> list[Seat]:
    """The seats ``sentinel`` could be woken at: a project sentinel's in each of ``projects`` its identity sees, or a
    tenant sentinel's one if it sees any."""
    identity = identities.get(sentinel.acts_as.identity_id)
    seen = [] if identity is None else [each for each in projects if views(identity, each)]
    if sentinel.definition.lifetime_scope == SentinelLifetime.PROJECT:
        return [sentinel.seat(each) for each in seen]
    return [sentinel.seat(None)] if seen else []


def _due(
    interval: Interval, seats: Sequence[Seat], last_due: Mapping[Seat, datetime], now: datetime
) -> list[tuple[Seat, datetime]]:
    """Each of ``seats`` whose interval is due at ``now``, with the latest moment it fell due."""
    moments = ((seat, interval.latest_due(last_due.get(seat), now)) for seat in seats)
    return [(seat, due) for seat, due in moments if due is not None]
