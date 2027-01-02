"""A sentinel's conversations: who holds its seat, the wake in hand, and a runner's failed starts there."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Final, Protocol

from winter_fleet.foundation.roles import domain_model
from winter_fleet.foundation.sentinels import ConversationEnd, ConversationStop, WaitingReason, WakeOutcome
from winter_fleet.foundation.unrecognized import Unrecognized
from winter_fleet.hub.domain.accountability.start_check import StepGrant
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction, ReadTransaction
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.domain.sentinels.definition import SentinelDefinition
from winter_fleet.hub.domain.sentinels.wakes import Seat, Wake
from winter_fleet.hub.tenancy import TenantId

#: How long a seat stays held after its last renewal.
SEAT_TTL: Final = timedelta(seconds=120)

#: How long past a wake's limit the conversation's token still works, for the call already on its way.
TOKEN_GRACE: Final = timedelta(seconds=60)

#: How long a runner stays off a seat after its first failed start there; each one more doubles it.
FIRST_START_WAIT: Final = timedelta(minutes=1)
LONGEST_START_WAIT: Final = timedelta(minutes=30)


def seat_lease(seat: Seat) -> str:
    """The name of the lease that holds ``seat``."""
    return f"sentinel:{seat.sentinel_id}" + ("" if seat.project_id is None else f":{seat.project_id}")


def start_wait(failures: int) -> timedelta:
    """How long a runner stays off a seat after its ``failures``-th failed start in a row."""
    # The exponent is capped before it is raised, so a long run of failures cannot overflow.
    return min(FIRST_START_WAIT * 2 ** min(failures - 1, 10), LONGEST_START_WAIT)


@domain_model
@dataclass(frozen=True)
class Conversation:
    """One conversation at ``seat``, held by ``runner_id`` under ``lease_version``. It keeps ``definition_version``
    to its end. ``area_project_id`` is the widest area its identity had in it, or the notes it was given had, and so
    who may read it: ``None`` is the whole tenant. ``context_tokens`` is how full its context was last said to be."""

    conversation_id: str
    seat: Seat
    definition_version: int
    area_project_id: ProjectId | None
    runner_id: str
    lease_version: int
    opened_at: datetime
    ended_at: datetime | None = None
    end_cause: ConversationEnd | Unrecognized | None = None
    context_tokens: int | None = None


@domain_model
@dataclass(frozen=True)
class StartFailure:
    """A runner's ``failures`` failed starts at ``seat`` in a row; it stays off until ``retry_at``."""

    seat: Seat
    failures: int
    detail: str | None
    retry_at: datetime


@domain_model
@dataclass(frozen=True)
class SeatWaiting:
    """A seat with a wake not yet started, the first of them queued at ``oldest``. ``unoffered`` counts those in no
    conversation's hand."""

    seat: Seat
    oldest: datetime
    unoffered: int


@domain_model
@dataclass(frozen=True)
class Offer:
    """A wake handed to a conversation, with ``behind`` more waiting after it."""

    wake: Wake
    behind: int


@domain_model
@dataclass(frozen=True)
class CloseAnswer:
    """What closing a wake was answered: the ``next`` wake's id with those ``behind`` it, or why to ``stop``."""

    next: str | None = None
    behind: int = 0
    stop: ConversationStop | None = None


@domain_model
@dataclass(frozen=True)
class HandedWake:
    """A wake as its conversation has it. ``answer`` is what its close was answered, once closed by the runner."""

    wake: Wake
    conversation_id: str
    started_at: datetime | None
    limit_at: datetime | None
    closed_at: datetime | None
    answer: CloseAnswer | None


@domain_model
@dataclass(frozen=True)
class Taken:
    """A conversation just opened, with the definition it runs, its seat's notes with their revision, 0 for a seat that
    never had any, and the first wake it is offered. ``token`` is its credential, known only here: the store keeps its
    hash."""

    conversation: Conversation
    expires_at: datetime
    name: str
    definition: SentinelDefinition
    notes: tuple[str, int]
    offer: Offer
    token: str = field(repr=False)


@domain_model
@dataclass(frozen=True)
class PassedOver:
    """A seat a runner was not given. ``serves`` is whether the runner serves it."""

    seat: Seat
    name: str
    serves: bool
    reason: WaitingReason


@domain_model
@dataclass(frozen=True)
class TakeAnswer:
    """What asking for a sentinel gave, and every other seat with a wake queued."""

    taken: Taken | None
    waiting: Sequence[PassedOver]


class ConversationMissing(LookupError):
    """The runner never held a conversation of the id."""


class SeatLost(Exception):
    """The runner's lease version no longer holds the conversation's seat."""


class WakeNotInHand(Exception):
    """The conversation does not have the wake, or closes one that never started."""


class IReadConversationRepository(Protocol):
    """Read-only access to conversations and failed starts."""

    def get(self, conversation_id: str, *, transaction: ReadTransaction | None = None) -> Conversation | None: ...

    def list_open(
        self, sentinel_id: str | None = None, *, transaction: ReadTransaction | None = None
    ) -> list[Conversation]:
        """Every conversation not ended, or those of ``sentinel_id``, oldest first."""
        ...

    def open_at(self, seat: Seat, *, transaction: ReadTransaction) -> Conversation | None: ...

    def failures(self, runner_id: str, *, transaction: ReadTransaction | None = None) -> Mapping[Seat, StartFailure]:
        """Each seat ``runner_id`` last failed to start at."""
        ...


class IWriteConversationRepository(IReadConversationRepository, Protocol):
    """Adds the writes, each in the caller's unit."""

    def open(self, conversation: Conversation, *, token_hash: str, transaction: LockedTransaction) -> None: ...

    def widen(self, conversation_id: str, *, transaction: LockedTransaction) -> None:
        """Make the conversation's area the whole tenant."""
        ...

    def end(
        self,
        conversation_id: str,
        *,
        cause: ConversationEnd,
        detail: str | None,
        at: datetime,
        transaction: LockedTransaction,
    ) -> None: ...

    def record_failure(self, runner_id: str, failure: StartFailure, *, transaction: LockedTransaction) -> None:
        """Put ``failure`` in place of what the runner had at that seat."""
        ...

    def clear_failure(self, runner_id: str, seat: Seat, *, transaction: LockedTransaction) -> None: ...

    def forget_failures(self, sentinel_id: str, *, transaction: LockedTransaction) -> None:
        """Delete every runner's failed starts of ``sentinel_id``."""
        ...


class IHandOverWakes(Protocol):
    """Moves a wake from its seat's queue through one conversation."""

    def waiting_seats(self) -> list[SeatWaiting]:
        """Every seat with a wake not started, the one that has waited longest first."""
        ...

    def offer_first(
        self, seat: Seat, conversation_id: str, *, grant: StepGrant, at: datetime, transaction: LockedTransaction
    ) -> Offer | None:
        """Hand the first wake waiting at ``seat`` to the conversation, which reaches ``grant`` in it; ``None`` when
        none waits."""
        ...

    def offered(self, answer: CloseAnswer, *, transaction: LockedTransaction) -> Offer | None:
        """The offer ``answer`` made; ``None`` when it was to stop."""
        ...

    def handed(self, wake_id: str, *, transaction: LockedTransaction) -> HandedWake | None:
        """The wake as the conversation it was last offered to has it; ``None`` when none has it."""
        ...

    def in_hand(self, conversation_id: str, *, transaction: LockedTransaction) -> HandedWake | None:
        """The wake the conversation has not closed."""
        ...

    def start(self, wake_id: str, *, at: datetime, limit_at: datetime, transaction: LockedTransaction) -> None: ...

    def close(self, wake_id: str, *, at: datetime, outcome: WakeOutcome, transaction: LockedTransaction) -> None:
        """Close the wake, dropping any notes still saved in it."""
        ...

    def record_answer(self, wake_id: str, answer: CloseAnswer, *, transaction: LockedTransaction) -> None: ...

    def requeue(self, wake_id: str, *, transaction: LockedTransaction) -> None:
        """Take an offered wake back to its place in the queue, its grant gone."""
        ...


class IReadSentinelCorpus(Protocol):
    """Which tenants hold conversations or intervals, read across every open tenant."""

    def tenants_with_work(self) -> list[TenantId]:
        """Every open tenant holding a conversation not ended or a sentinel with an interval, in tenant id order."""
        ...
