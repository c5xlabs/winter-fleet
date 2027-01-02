"""What sentinels tell their operators: each report once, never changed, read by whoever views all its conversation may
have drawn on."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final, Protocol

from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.ids import Id, IdPrefix
from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.auth.reach import Principal
from winter_fleet.hub.auth.reach import Sentinel as SentinelCaller
from winter_fleet.hub.domain.accountability.model import Subject, act_by
from winter_fleet.hub.domain.accountability.ports import IWriteActRepository
from winter_fleet.hub.domain.kernel.transactions import IHubTransactions, LockedTransaction
from winter_fleet.hub.domain.leases.model import lease_lock
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.domain.sentinels.conversations import (
    IHandOverWakes,
    IReadConversationRepository,
    seat_lease,
)
from winter_fleet.hub.domain.sentinels.model import SENTINEL
from winter_fleet.hub.domain.sentinels.notes import NoWakeInHand, fitting
from winter_fleet.hub.domain.sentinels.wakes import Seat

#: The most bytes a report has, in UTF-8.
REPORT_MAX_BYTES: Final = 8 * 1024

#: How many reports a page of the feed has.
REPORTS_SHOWN: Final = 50


class AboutKind(StrEnum):
    """What a report may be about."""

    CHUNK = "chunk"
    PROPOSAL = "proposal"


@domain_model
@dataclass(frozen=True)
class About:
    """The record a report is about, and the project it is in."""

    kind: AboutKind
    id: str
    project_id: ProjectId


@domain_model
@dataclass(frozen=True)
class SentinelReport:
    """One report, sent from ``conversation_id`` in ``wake_id``. ``project_id`` is that of the record it is about, else
    of the event it was sent in; ``about`` is that record's kind, as stored, and id."""

    report_id: str
    sentinel_id: str
    conversation_id: str
    wake_id: str
    project_id: ProjectId | None
    about: tuple[str, str] | None
    text: str
    at: datetime


@domain_model
@dataclass(frozen=True)
class NamedReport:
    """A report and the name its sentinel has now, or had when it was removed."""

    report: SentinelReport
    sentinel: str


@domain_model
@dataclass(frozen=True)
class ReportFilter:
    """Which reports to read; each field left ``None`` narrows nothing."""

    sentinel_id: str | None = None
    project_id: ProjectId | None = None
    about: tuple[str, str] | None = None


class IReadReportRepository(Protocol):
    """Read-only access to reports, confined to those whose conversation's area lies in ``projects`` (``None``: every
    one)."""

    def newest(
        self, selection: ReportFilter, *, projects: frozenset[ProjectId] | None, cursor: str | None, limit: int
    ) -> Sequence[NamedReport]:
        """The matching reports, newest first, after the one ``cursor`` names. A cursor naming none of them raises
        :class:`~winter_fleet.hub.domain.kernel.pagination.MalformedCursor`."""
        ...


class IWriteReportRepository(IReadReportRepository, Protocol):
    """Adds the one write, in the caller's unit."""

    def append(self, report: SentinelReport, *, transaction: LockedTransaction) -> None: ...


class ReportReader:
    """Reports as someone who views ``projects`` (``None``: the whole tenant) sees them."""

    def __init__(self, reports: IReadReportRepository) -> None:
        self._reports = reports

    def newest(
        self, selection: ReportFilter, *, projects: frozenset[ProjectId] | None, cursor: str | None = None
    ) -> Sequence[NamedReport]:
        return self._reports.newest(selection, projects=projects, cursor=cursor, limit=REPORTS_SHOWN)


class SentinelReports:
    """Sends a sentinel's reports."""

    def __init__(
        self,
        *,
        reports: IWriteReportRepository,
        wakes: IHandOverWakes,
        conversations: IReadConversationRepository,
        acts: IWriteActRepository,
        transactions: IHubTransactions,
        clock: IClock,
    ) -> None:
        self._reports = reports
        self._wakes = wakes
        self._conversations = conversations
        self._acts = acts
        self._transactions = transactions
        self._clock = clock

    def send(self, sentinel: SentinelCaller, text: str, about: About | None, *, by: Principal) -> NamedReport:
        """Keep what ``sentinel`` says from the wake it has in hand."""
        fitting(text, what="reports", limit=REPORT_MAX_BYTES)
        seat = Seat(sentinel.sentinel_id, sentinel.project_id)
        with self._transactions.begin() as transaction:
            unit = transaction.lock_set(keys=[lease_lock(seat_lease(seat))])
            held = self._wakes.in_hand(sentinel.conversation_id, transaction=unit)
            conversation = self._conversations.get(sentinel.conversation_id, transaction=unit)
            if held is None or held.wake.wake_id != sentinel.wake_id or conversation is None:
                raise NoWakeInHand(sentinel.wake_id)
            at = self._clock.now()
            report = SentinelReport(
                report_id=Id.mint_at(IdPrefix.REPORT, at).value,
                sentinel_id=sentinel.sentinel_id,
                conversation_id=sentinel.conversation_id,
                wake_id=sentinel.wake_id,
                project_id=about.project_id if about is not None else held.wake.project_id or seat.project_id,
                about=None if about is None else (about.kind.value, about.id),
                text=text,
                at=at,
            )
            self._reports.append(report, transaction=unit)
            act = act_by(
                by,
                "sentinel.report",
                None,
                Subject(SENTINEL, sentinel.sentinel_id, sentinel.name),
                project_id=conversation.area_project_id,
                chunk_id=None,
                at=at,
            )
            self._acts.record(act, transaction=unit)
        return NamedReport(report, sentinel.name)
