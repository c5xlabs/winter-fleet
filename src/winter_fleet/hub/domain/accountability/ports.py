"""The accountability seams — a tenant's acts and the people its records answer to, each appended by the change it
belongs to and never changed after, and the membership a start is judged by."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.auth.reach import Reach
from winter_fleet.hub.domain.accountability.model import Accountable, Act, Subject, ViaKind
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction, ReadTransaction
from winter_fleet.hub.domain.projects.model import ProjectId


@domain_model
@dataclass(frozen=True)
class ActPage:
    """One page of acts, newest first; ``next_cursor`` is ``None`` exactly when this page is the last one."""

    acts: Sequence[Act]
    next_cursor: str | None
    #: Visible navigation targets by act id, independent of the recorded subject.
    linked_chunks: Mapping[str, str]


@domain_model
@dataclass(frozen=True)
class ActFilter:
    """The acts selected for the events feed: those that came by any of ``via``, or any way when it names none."""

    via: tuple[ViaKind, ...] = ()
    via_id: str | None = None
    identity_id: str | None = None
    sentinel_id: str | None = None
    project: ProjectId | None = None
    chunk_id: str | None = None
    since: datetime | None = None
    until: datetime | None = None


@domain_model
@dataclass(frozen=True)
class AgentActors:
    """Every agent together."""


@domain_model
@dataclass(frozen=True)
class NamedActor:
    """One automation identity, access key or sentinel, by the name its latest visible act carries."""

    kind: Literal["identity", "key", "sentinel"]
    actor_id: str
    name: str | None


type KnownActor = AgentActors | NamedActor


class IReadActRepository(Protocol):
    """Read-only access to acts."""

    def matching_acts(self, selection: ActFilter, *, cursor: str | None, limit: int) -> ActPage:
        """With a cursor and limit zero, validate its scoped position without reading a page."""
        ...

    def actors(self, project: ProjectId | None) -> Sequence[KnownActor]:
        """Whoever has a visible act: agents and sentinels together, and each automation identity,
        access key and sentinel."""
        ...

    def chunk_acts(self, chunk_id: str, *, cursor: str | None, limit: int) -> ActPage:
        """The chunk's acts, newest first, after the act ``cursor`` names. A cursor naming no act of the chunk raises
        :class:`~winter_fleet.hub.domain.kernel.pagination.MalformedCursor`."""
        ...

    def acts_of_wakes(
        self, wake_ids: Sequence[str], *, transaction: ReadTransaction | None = None
    ) -> Mapping[str, Sequence[Act]]:
        """What a sentinel did in each of ``wake_ids``, oldest first; a wake it did nothing in is absent."""
        ...


class IWriteActRepository(IReadActRepository, Protocol):
    """Read-write access to acts."""

    def record(self, act: Act, *, transaction: LockedTransaction) -> None:
        """Append ``act`` in ``transaction``, the unit that writes the change it names."""
        ...


class IReadAccountableRepository(Protocol):
    """Read-only access to the person each record answers to, as stored."""

    def absent_since(
        self, user_ids: Sequence[str], *, transaction: ReadTransaction | None = None
    ) -> dict[str, datetime | None]:
        """Nonmembers only, mapped to their newest revocation or None if never a member."""
        ...

    def history_of(self, subject: Subject, *, transaction: ReadTransaction) -> Sequence[Accountable]:
        """Every fact for this subject, newest first in append order."""
        ...

    def in_force(
        self, kind: str, subject_ids: Sequence[str], *, transaction: ReadTransaction | None = None
    ) -> dict[str, Accountable]:
        """The newest fact of each of ``subject_ids`` of ``kind``, by id; one with no fact is absent. A read subject is
        named by its id."""
        ...


class IWriteAccountableRepository(IReadAccountableRepository, Protocol):
    """Read-write access to the person each record answers to."""

    def record(
        self,
        accountable: Accountable,
        *,
        project_id: ProjectId | None,
        act_id: str | None,
        transaction: LockedTransaction,
    ) -> None:
        """Append ``accountable`` in ``transaction``, the unit that writes the change behind it; ``act_id`` names the
        act that change records, if any."""
        ...


class IReadMembers(Protocol):
    """Who belongs to the tenant, and what each reaches there."""

    def reach_of(self, user_id: str, *, transaction: LockedTransaction) -> Reach | None:
        """What ``user_id``'s grants add up to as ``transaction`` reads them, or ``None`` with no membership."""
        ...

    def identity_reach(self, identity_id: str, *, transaction: LockedTransaction) -> Reach: ...

    def is_hub_admin(self, user_id: str, *, transaction: LockedTransaction) -> bool: ...

    def member_ids(self) -> frozenset[str]:
        """The user ids of the tenant's members."""
        ...
