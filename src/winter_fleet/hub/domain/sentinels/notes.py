"""What a sentinel carries from one event to the next: one text for each seat.

The sentinel's own are held on the wake they were saved in and become the seat's when it closes as finished, so an event
cut short leaves those of the event before. A person's correction is the seat's at once."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Final, Protocol

from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.auth.reach import Principal
from winter_fleet.hub.auth.reach import Sentinel as SentinelCaller
from winter_fleet.hub.domain.accountability.model import Subject, act_by
from winter_fleet.hub.domain.accountability.ports import IWriteActRepository
from winter_fleet.hub.domain.kernel.transactions import (
    IHubReadUnits,
    IHubTransactions,
    LockedTransaction,
    ReadTransaction,
)
from winter_fleet.hub.domain.leases.model import lease_lock
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.domain.sentinels.conversations import (
    IHandOverWakes,
    IReadConversationRepository,
    seat_lease,
)
from winter_fleet.hub.domain.sentinels.model import SENTINEL, Sentinel
from winter_fleet.hub.domain.sentinels.wakes import Seat

#: The most bytes notes have, in UTF-8.
NOTES_MAX_BYTES: Final = 16 * 1024


@domain_model
@dataclass(frozen=True)
class Notes:
    """A seat's notes at ``revision``, which counts from 1. ``area_project_id`` is the widest area what they say may
    come from, and so who may read them: ``None`` is the whole tenant. ``set_by`` is the person who corrected them, and
    ``wake_id`` the wake the sentinel saved them in; one of the two is set."""

    seat: Seat
    text: str
    revision: int
    area_project_id: ProjectId | None
    set_at: datetime
    set_by: str | None = None
    wake_id: str | None = None


@domain_model
@dataclass(frozen=True)
class NotesConflict:
    """A close refused: ``standing`` is notes the sentinel was not given, and ``saved`` what it would have put in
    their place."""

    standing: Notes
    saved: str


class TextTooLong(Exception):
    """A text of ``size`` bytes, more than the ``limit`` its kind has."""

    def __init__(self, what: str, size: int, limit: int) -> None:
        super().__init__(f"{what} are at most {limit} bytes; these are {size}")
        self.size = size
        self.limit = limit


class NotesMoved(Exception):
    """The seat's notes are not at the revision a correction names; ``standing`` is as they are, if any."""

    def __init__(self, standing: Notes | None) -> None:
        super().__init__(f"the notes are at revision {0 if standing is None else standing.revision}")
        self.standing = standing


class SeatRefused(Exception):
    """The sentinel has no such seat to keep notes at."""


class NoWakeInHand(Exception):
    """The sentinel's wake closed while it was saving."""


def fitting(text: str, *, what: str, limit: int) -> str:
    """``text``, or :class:`TextTooLong`."""
    size = len(text.encode())
    if size > limit:
        raise TextTooLong(what, size, limit)
    return text


def seated(sentinel: Sentinel, seat: Seat) -> None:
    """:class:`SeatRefused` unless ``seat`` is one of the sentinel's present lifetime scope."""
    if not sentinel.sits_at(seat):
        raise SeatRefused(
            "a tenant sentinel keeps one set of notes: name no project"
            if seat.project_id is not None
            else "a project sentinel keeps notes for each project: name one"
        )


def widest(one: ProjectId | None, other: ProjectId | None) -> ProjectId | None:
    """The smallest area covering both; two projects are covered by the tenant alone."""
    return one if one == other else None


class IReadNotesRepository(Protocol):
    """Read-only access to seats' notes, and to what a sentinel saved in a wake not closed yet."""

    def standing(self, seat: Seat, *, transaction: ReadTransaction | None = None) -> Notes | None:
        """The notes in force at ``seat``; ``None`` when it never had any."""
        ...

    def corrected_since(self, seat: Seat, revision: int, *, transaction: ReadTransaction) -> bool:
        """Whether a person set the seat's notes after ``revision``."""
        ...

    def saved_in(self, wake_id: str, *, transaction: ReadTransaction) -> str | None: ...


class IWriteNotesRepository(IReadNotesRepository, Protocol):
    """Adds the writes, each in the caller's unit."""

    def append(self, notes: Notes, *, transaction: LockedTransaction) -> None: ...

    def save_in(self, wake_id: str, text: str, *, transaction: LockedTransaction) -> None:
        """Put ``text`` in place of what was saved in the wake."""
        ...


def settle(
    notes: IWriteNotesRepository,
    seat: Seat,
    wake_id: str,
    *,
    revision: int | None,
    area_project_id: ProjectId | None,
    at: datetime,
    transaction: LockedTransaction,
) -> NotesConflict | None:
    """Make what the sentinel saved in a wake closing as finished the seat's notes. ``revision`` is the last the
    sentinel was given, and a person's correction since then is a conflict, with nothing written. So is a revision the
    seat has not reached, which no sentinel was given. ``None`` keeps the seat's as they are."""
    saved = notes.saved_in(wake_id, transaction=transaction)
    if saved is None or revision is None:
        return None
    standing = notes.standing(seat, transaction=transaction)
    if standing is not None and (
        revision > standing.revision or notes.corrected_since(seat, revision, transaction=transaction)
    ):
        return NotesConflict(standing, saved)
    after = 1 if standing is None else standing.revision + 1
    notes.append(Notes(seat, saved, after, area_project_id, at, wake_id=wake_id), transaction=transaction)
    return None


class SentinelNotes:
    """Seats' notes, and a sentinel's own from inside the wake it has in hand."""

    def __init__(
        self,
        *,
        notes: IWriteNotesRepository,
        wakes: IHandOverWakes,
        conversations: IReadConversationRepository,
        acts: IWriteActRepository,
        units: IHubReadUnits,
        transactions: IHubTransactions,
        clock: IClock,
    ) -> None:
        self._notes = notes
        self._wakes = wakes
        self._conversations = conversations
        self._acts = acts
        self._units = units
        self._transactions = transactions
        self._clock = clock

    def standing(self, seat: Seat) -> Notes | None:
        """The notes in force at ``seat``."""
        return self._notes.standing(seat)

    def own(self, sentinel: SentinelCaller) -> tuple[str, int]:
        """What ``sentinel`` saved in the wake it has in hand, else its seat's, with the seat's revision."""
        with self._units.read() as unit:
            saved = self._notes.saved_in(sentinel.wake_id, transaction=unit)
            standing = self._notes.standing(Seat(sentinel.sentinel_id, sentinel.project_id), transaction=unit)
        text = "" if standing is None else standing.text
        return text if saved is None else saved, 0 if standing is None else standing.revision

    def save(self, sentinel: SentinelCaller, text: str, *, by: Principal) -> None:
        """Hold ``text`` on the wake ``sentinel`` has in hand, in place of any it saved there before."""
        fitting(text, what="notes", limit=NOTES_MAX_BYTES)
        seat = Seat(sentinel.sentinel_id, sentinel.project_id)
        with self._transactions.begin() as transaction:
            unit = transaction.lock_set(keys=[lease_lock(seat_lease(seat))])
            held = self._wakes.in_hand(sentinel.conversation_id, transaction=unit)
            conversation = self._conversations.get(sentinel.conversation_id, transaction=unit)
            if (
                held is None
                or held.started_at is None
                or held.wake.wake_id != sentinel.wake_id
                or conversation is None
                or conversation.ended_at is not None
            ):
                raise NoWakeInHand(sentinel.wake_id)
            if self._notes.saved_in(sentinel.wake_id, transaction=unit) == text:
                return
            self._notes.save_in(sentinel.wake_id, text, transaction=unit)
            act = act_by(
                by,
                "sentinel.notes",
                None,
                Subject(SENTINEL, sentinel.sentinel_id, sentinel.name),
                project_id=conversation.area_project_id,
                chunk_id=None,
                at=self._clock.now(),
            )
            self._acts.record(act, transaction=unit)
