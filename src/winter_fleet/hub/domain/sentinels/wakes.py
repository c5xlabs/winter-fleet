"""Wakes: what woke a sentinel, the seat it waits at, and the queue each event writes in its own transaction
(``engineering:wake-recorded``)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from winter_fleet.foundation.flags import Flags
from winter_fleet.foundation.roles import domain_model
from winter_fleet.foundation.trace_ids import StepKey
from winter_fleet.foundation.unrecognized import Unrecognized
from winter_fleet.hub.domain.accountability.model import Subject, chunk_subject
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction, ReadTransaction
from winter_fleet.hub.domain.projects.model import ProjectId

#: How many of a seat's queued wakes a read lists.
QUEUE_SHOWN = 20

#: ``Subject.kind`` of a garden proposal, of a question, and of a gate's decision.
PROPOSAL = "proposal"
QUESTION = "question"
DECISION = "decision"


class WakeKind(StrEnum):
    """What woke a sentinel: one of the fleet's events, an interval, or a person."""

    PROPOSAL_RAISED = "garden.proposal.raised"
    CHUNK_AWAITING_PROMOTION = "chunk.awaiting-promotion"
    CHUNK_ESCALATED = "chunk.escalated"
    QUESTION_ASKED = "question.asked"
    GATE_OPENED = "gate.opened"
    CHUNK_DELIVERED = "chunk.delivered"
    INTERVAL = "interval"
    BY_HAND = "by-hand"


@domain_model
@dataclass(frozen=True)
class Cause:
    """Why sentinels are woken. ``step`` is the step that caused it, when one did."""

    kind: WakeKind
    project_id: ProjectId | None
    subject: Subject | None
    step: StepKey | None


def proposal_raised(project_id: ProjectId, proposal_id: str, *, step: StepKey | None) -> Cause:
    """The proposal ``proposal_id`` was raised in ``project_id``, by ``step`` or by a person."""
    return Cause(WakeKind.PROPOSAL_RAISED, project_id, Subject(PROPOSAL, proposal_id, proposal_id), step)


def chunk_awaits_promotion(project_id: ProjectId | None, chunk_id: str, *, step: StepKey | None) -> Cause:
    """An act by ``step`` or by a person, or a cadence, left the chunk ``chunk_id`` resting unpromoted."""
    return Cause(WakeKind.CHUNK_AWAITING_PROMOTION, project_id, chunk_subject(chunk_id), step)


def chunk_escalated(project_id: ProjectId | None, chunk_id: str, *, epoch: int) -> Cause:
    """The chunk ``chunk_id`` was escalated by its step at ``epoch``."""
    step = StepKey.attempt(chunk_id, epoch)
    return Cause(WakeKind.CHUNK_ESCALATED, project_id, chunk_subject(chunk_id), step)


def question_asked(project_id: ProjectId | None, question_id: str, *, step: StepKey) -> Cause:
    """The worker of ``step`` asked the question ``question_id``."""
    return Cause(WakeKind.QUESTION_ASKED, project_id, Subject(QUESTION, question_id, question_id), step)


def gate_opened(project_id: ProjectId | None, decision_id: str, *, step: StepKey | None) -> Cause:
    """The gate holding the decision ``decision_id`` opened, by ``step`` or by a person's restart or requeue."""
    return Cause(WakeKind.GATE_OPENED, project_id, Subject(DECISION, decision_id, decision_id), step)


def chunk_delivered(project_id: ProjectId | None, chunk_id: str, *, step: StepKey | None) -> Cause:
    """The chunk ``chunk_id``, with something landed, became ``done``, by ``step`` or by a person."""
    return Cause(WakeKind.CHUNK_DELIVERED, project_id, chunk_subject(chunk_id), step)


@domain_model
@dataclass(frozen=True)
class Seat:
    """Where one conversation may run at a time: ``project_id`` is ``None`` for a tenant sentinel's only seat."""

    sentinel_id: str
    project_id: ProjectId | None


@domain_model
@dataclass(frozen=True)
class Wake:
    """One wake queued at ``seat``. ``project_id`` is where the event happened, whatever the seat."""

    wake_id: str
    seat: Seat
    kind: WakeKind | Unrecognized
    project_id: ProjectId | None
    subject: Subject | None
    step: StepKey | None
    queued_at: datetime


@domain_model
@dataclass(frozen=True)
class SeatQueue:
    """The wakes waiting at ``seat``, first in first: at most :data:`QUEUE_SHOWN` of the ``queued`` there are."""

    seat: Seat
    waiting: Sequence[Wake]
    queued: int


class IQueueWakes(Protocol):
    """Queues the wakes an event causes, in the transaction that records the event."""

    def queue(self, cause: Cause, *, at: datetime, transaction: LockedTransaction) -> int:
        """Queue one wake at ``at`` for each live sentinel, paused ones included, whose newest definition lists the
        kind and whose identity holds ``fleet:view`` in the cause's project; answers how many it wrote."""
        ...


class IReadWakeRepository(Protocol):
    """Read-only access to wakes. ``projects`` keeps to the wakes of events in them and to those by hand in no
    project; ``None`` is every wake."""

    def get(
        self, wake_id: str, *, projects: frozenset[ProjectId] | None, transaction: ReadTransaction | None = None
    ) -> Wake | None: ...

    def seats(
        self,
        sentinel_ids: Sequence[str],
        *,
        projects: frozenset[ProjectId] | None,
        transaction: ReadTransaction | None = None,
    ) -> dict[str, list[SeatQueue]]:
        """Every seat each of ``sentinel_ids`` has been woken at, with its queue; one never woken is absent."""
        ...


class IWriteWakeRepository(IReadWakeRepository, IQueueWakes, Protocol):
    """Adds the wake writes."""

    def add(self, wake: Wake, *, transaction: LockedTransaction) -> None:
        """Queue ``wake`` alone."""
        ...

    def last_queued(self, seat: Seat, *, transaction: LockedTransaction) -> datetime | None:
        """When the last wake waiting at ``seat`` was queued; ``None`` when none waits."""
        ...

    def drop_queued(self, sentinel_id: str, *, transaction: LockedTransaction) -> None:
        """Delete every wake of ``sentinel_id`` still waiting."""
        ...

    def interval_waits(self, seat: Seat, *, transaction: LockedTransaction) -> bool:
        """Whether an interval wake waits at ``seat``, one offered and not started included."""
        ...

    def move_to_projects(
        self, sentinel_id: str, projects: Sequence[ProjectId], *, transaction: LockedTransaction
    ) -> None:
        """Move the wakes waiting at the tenant seat, but one in a conversation's hand, to the seats of the projects
        their events happened in, each keeping its place. One about no project is queued at the seat of each of
        ``projects`` instead, and an interval wake is dropped."""
        ...

    def move_to_tenant(self, sentinel_id: str, *, transaction: LockedTransaction) -> None:
        """Move the wakes waiting at projects' seats, but those in a conversation's hand, to the tenant seat, each
        keeping its place. Of the interval wakes that would meet there the oldest stays, or else the one in hand."""
        ...


class FlaggedWakes:
    """The queue the fleet's events write through: it writes nothing while the ``sentinels`` flag is off."""

    def __init__(self, wakes: IWriteWakeRepository, flags: Flags) -> None:
        self._wakes = wakes
        self._flags = flags

    def queue(self, cause: Cause, *, at: datetime, transaction: LockedTransaction) -> int:
        return self._wakes.queue(cause, at=at, transaction=transaction) if self._flags.on("sentinels") else 0


_flagged_wakes_conform: type[IQueueWakes] = FlaggedWakes
