"""The sentinel repository seams, and the identities a sentinel may act as."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Protocol

from winter_fleet.hub.auth.keys import AccessKey
from winter_fleet.hub.auth.reach import AutomationIdentity, Reach
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction, ReadTransaction
from winter_fleet.hub.domain.sentinels.definition import SentinelDefinition
from winter_fleet.hub.domain.sentinels.model import Sentinel, Standing


class IReadSentinelIdentities(Protocol):
    """The tenant's live automation identities."""

    def live(self, *, transaction: ReadTransaction | None = None) -> Mapping[str, AutomationIdentity]:
        """Every live identity with its grant, by id."""
        ...

    def key_reach(self, key: AccessKey, person: Reach, *, transaction: LockedTransaction) -> Reach:
        """What ``key`` reaches as ``transaction`` reads its role or identity, within its owner's ``person``."""
        ...


class IReadSentinelRepository(Protocol):
    """Read-only access to sentinels, each with its newest definition and standing."""

    def list_live(self, *, transaction: ReadTransaction | None = None) -> list[Sentinel]:
        """Every sentinel not removed, by name."""
        ...

    def get(self, sentinel_id: str, *, transaction: ReadTransaction | None = None) -> Sentinel | None:
        """The sentinel of that id, removed or not."""
        ...

    def get_many(self, sentinel_ids: Sequence[str]) -> Mapping[str, Sentinel]:
        """Those of ``sentinel_ids`` there are, removed ones included, by id."""
        ...

    def definition_at(self, sentinel_id: str, version: int, *, transaction: ReadTransaction) -> SentinelDefinition:
        """The definition as version ``version`` set it."""
        ...

    def get_live_by_name(self, name: str, *, transaction: ReadTransaction | None = None) -> Sentinel | None: ...


class IWriteSentinelRepository(IReadSentinelRepository, Protocol):
    """Adds the sentinel writes, each in the caller's unit. ``by`` is a user id."""

    def create(self, sentinel: Sentinel, *, at: datetime, by: str, transaction: LockedTransaction) -> None:
        """Insert ``sentinel`` with its first definition version and what it wakes on."""
        ...

    def redefine(self, sentinel: Sentinel, *, at: datetime, by: str, transaction: LockedTransaction) -> None:
        """Append ``sentinel``'s definition as its ``version``, taking its name and what it wakes on from it. A wake
        the version before listed too keeps the moment it was defined."""
        ...

    def record_standing(
        self, sentinel_id: str, standing: Standing, *, at: datetime, by: str | None, transaction: LockedTransaction
    ) -> None:
        """Append ``standing``; ``by`` is ``None`` when the hub itself set it."""
        ...

    def remove(self, sentinel_id: str, *, at: datetime, transaction: LockedTransaction) -> None:
        """Remove it: its name is free again and no event wakes it. It stays readable by id."""
        ...
