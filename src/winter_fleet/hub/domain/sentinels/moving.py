"""Moving a sentinel's waiting wakes to the seats of its present lifetime scope.

A change of scope moves the queue at once. A wake then in a conversation's hand stays with it, and moves when that
conversation ends without having started it."""

from __future__ import annotations

from winter_fleet.foundation.sentinels import SentinelLifetime
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction
from winter_fleet.hub.domain.projects.model import IReadProjectRepository
from winter_fleet.hub.domain.sentinels.model import Sentinel, views
from winter_fleet.hub.domain.sentinels.ports import IReadSentinelIdentities, IReadSentinelRepository
from winter_fleet.hub.domain.sentinels.wakes import IWriteWakeRepository, Seat


class WakeMoving:
    """Moves wakes in the caller's unit."""

    def __init__(
        self,
        *,
        sentinels: IReadSentinelRepository,
        wakes: IWriteWakeRepository,
        identities: IReadSentinelIdentities,
        projects: IReadProjectRepository,
    ) -> None:
        self._sentinels = sentinels
        self._wakes = wakes
        self._identities = identities
        self._projects = projects

    def move(self, sentinel: Sentinel, *, transaction: LockedTransaction) -> None:
        """Move each wake waiting at a seat of ``sentinel``'s former scope to those of its present one."""
        if sentinel.definition.lifetime_scope != SentinelLifetime.PROJECT:
            self._wakes.move_to_tenant(sentinel.sentinel_id, transaction=transaction)
            return
        identity = self._identities.live(transaction=transaction)[sentinel.acts_as.identity_id]
        projects = [each.project_id for each in self._projects.list_all(transaction=transaction)]
        seen = [each for each in projects if views(identity, each)]
        self._wakes.move_to_projects(sentinel.sentinel_id, seen, transaction=transaction)

    def returned(self, seat: Seat, *, transaction: LockedTransaction) -> None:
        """Move the wake a conversation gave back to ``seat``, if the sentinel's scope has changed since it opened."""
        sentinel = self._sentinels.get(seat.sentinel_id, transaction=transaction)
        if sentinel is not None and sentinel.removed_at is None and not sentinel.sits_at(seat):
            self.move(sentinel, transaction=transaction)
