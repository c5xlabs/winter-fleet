"""Reading sentinels' conversations back: who may read which, their wakes, and their turns."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Protocol

from winter_fleet.foundation.roles import domain_model
from winter_fleet.foundation.sentinels import WakeOutcome
from winter_fleet.foundation.unrecognized import Unrecognized
from winter_fleet.hub.domain.accountability.model import Act
from winter_fleet.hub.domain.kernel.transactions import IHubReadUnits, ReadTransaction
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.domain.sentinels.conversations import Conversation
from winter_fleet.hub.domain.sentinels.turns import folded
from winter_fleet.hub.domain.sentinels.wakes import Seat, Wake

#: How many conversations a page of the list has.
CONVERSATIONS_SHOWN: Final = 50

#: How many turns one read answers, and about how many bytes of them.
TURNS_SHOWN: Final = 500
TURN_BYTES_SHOWN: Final = 8 * 1024 * 1024


@domain_model
@dataclass(frozen=True)
class OwnConversations:
    """A sentinel's own: those of its ``seat`` whose area lies in ``project_id``, its identity's present area, or any
    of them when that is ``None``, the whole tenant."""

    seat: Seat
    project_id: ProjectId | None


@domain_model
@dataclass(frozen=True)
class ConversationSight:
    """The conversations a caller reads: those whose whole area is one of ``projects`` (``None``: every one), and, for
    a sentinel itself, its ``own``."""

    projects: frozenset[ProjectId] | None
    own: OwnConversations | None = None


@domain_model
@dataclass(frozen=True)
class ConversationWake:
    """A wake the conversation was handed, and how it went."""

    wake: Wake
    started_at: datetime | None
    closed_at: datetime | None
    outcome: WakeOutcome | Unrecognized | None


@domain_model
@dataclass(frozen=True)
class ConversationRecord:
    """A conversation with its wakes, first handed first, how many turns are kept of it, and when its context was
    compacted, in their order."""

    conversation: Conversation
    wakes: Sequence[ConversationWake]
    turns: int
    compacted_at: Sequence[datetime] = ()


@domain_model
@dataclass(frozen=True)
class KeptTurn:
    """One turn as it was shipped; ``content`` is its JSON, ``None`` when a cap refused it. ``compaction`` marks the one
    holding a compaction's summary."""

    seq: int
    wake_id: str
    call_ids: Sequence[str]
    content: str | None
    compaction: bool = False


@domain_model
@dataclass(frozen=True)
class ConversationRead:
    """A conversation with its turns from a place on. ``next_seq`` is where the next read goes on from, or ``None``
    when these are the last kept."""

    record: ConversationRecord
    turns: Sequence[KeptTurn]
    next_seq: int | None


type CallPlace = tuple[str, str]
"""A conversation's id, and the id of a call made in it."""


class IReadConversationRecords(Protocol):
    """Conversations as they are read back, confined to what ``sight`` lets the caller read."""

    def newest(
        self,
        sentinel_id: str,
        sight: ConversationSight,
        *,
        project_id: ProjectId | None,
        words: str | None,
        cursor: str | None,
        limit: int,
        transaction: ReadTransaction,
    ) -> list[Conversation]:
        """Those of ``sentinel_id``, newest first, after the one ``cursor`` names: at ``project_id``'s seat or woken
        from it when given, and with ``words``, already folded, in some turn. A cursor naming none of them raises
        :class:`~winter_fleet.hub.domain.kernel.pagination.MalformedCursor`."""
        ...

    def find(
        self, conversation_id: str, sight: ConversationSight, *, transaction: ReadTransaction
    ) -> Conversation | None: ...

    def wakes_of(
        self, conversation_ids: Sequence[str], *, transaction: ReadTransaction
    ) -> dict[str, list[ConversationWake]]: ...

    def turn_counts(self, conversation_ids: Sequence[str], *, transaction: ReadTransaction) -> dict[str, int]: ...

    def compactions(
        self, conversation_ids: Sequence[str], *, transaction: ReadTransaction
    ) -> dict[str, list[datetime]]:
        """When each was compacted, in the order of its turns. One never compacted is absent."""
        ...

    def turns_from(
        self, conversation_id: str, seq: int, *, limit: int, max_bytes: int, transaction: ReadTransaction
    ) -> list[KeptTurn]:
        """At most ``limit`` turns from place ``seq`` on, in order: at least one when there is one, and no more once
        they pass ``max_bytes``."""
        ...

    def turns_calling(self, conversation_ids: Collection[str]) -> Mapping[CallPlace, int]:
        """The place of the turn that made each call in those conversations, as far as the turns have arrived."""
        ...


class ConversationReader:
    """Reads conversations, each answer of one moment."""

    def __init__(self, records: IReadConversationRecords, units: IHubReadUnits) -> None:
        self._records = records
        self._units = units

    def listing(
        self,
        sentinel_id: str,
        sight: ConversationSight,
        *,
        project_id: ProjectId | None = None,
        search: str | None = None,
        cursor: str | None = None,
    ) -> list[ConversationRecord]:
        words = folded(search).strip() if search is not None else ""
        with self._units.read() as unit:
            found = self._records.newest(
                sentinel_id,
                sight,
                project_id=project_id,
                words=words or None,
                cursor=cursor,
                limit=CONVERSATIONS_SHOWN,
                transaction=unit,
            )
            return self._recorded(found, unit)

    def read(self, conversation_id: str, sight: ConversationSight, *, from_seq: int = 0) -> ConversationRead | None:
        with self._units.read() as unit:
            found = self._records.find(conversation_id, sight, transaction=unit)
            if found is None:
                return None
            turns = self._records.turns_from(
                conversation_id, from_seq, limit=TURNS_SHOWN, max_bytes=TURN_BYTES_SHOWN, transaction=unit
            )
            after = turns[-1].seq + 1 if turns else from_seq
            more = self._records.turns_from(conversation_id, after, limit=1, max_bytes=1, transaction=unit)
            return ConversationRead(self._recorded([found], unit)[0], turns, after if more else None)

    def turns_of(self, acts: Sequence[Act]) -> Mapping[str, int]:
        """The place in its conversation of the turn that did each of ``acts``, by act id. An act done in no call, or
        whose turn has not arrived, is absent."""
        called = {
            act.act_id: (act.sentinel.conversation_id, act.sentinel.call_id)
            for act in acts
            if act.sentinel is not None and act.sentinel.call_id is not None
        }
        if not called:
            return {}
        places = self._records.turns_calling({conversation_id for conversation_id, _ in called.values()})
        return {act_id: places[call] for act_id, call in called.items() if call in places}

    def reads_any(self, sentinel_id: str, sight: ConversationSight) -> bool:
        """Whether ``sight`` covers some conversation of ``sentinel_id``."""
        with self._units.read() as unit:
            return bool(
                self._records.newest(
                    sentinel_id, sight, project_id=None, words=None, cursor=None, limit=1, transaction=unit
                )
            )

    def _recorded(self, found: Sequence[Conversation], unit: ReadTransaction) -> list[ConversationRecord]:
        ids = [each.conversation_id for each in found]
        if not ids:
            return []
        wakes = self._records.wakes_of(ids, transaction=unit)
        counts = self._records.turn_counts(ids, transaction=unit)
        compacted = self._records.compactions(ids, transaction=unit)
        return [
            ConversationRecord(
                each,
                wakes.get(each.conversation_id, []),
                counts.get(each.conversation_id, 0),
                compacted.get(each.conversation_id, []),
            )
            for each in found
        ]
