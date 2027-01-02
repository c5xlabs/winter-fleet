"""Giving a runner a sentinel's seat, one conversation at a time per seat."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.crash import crashpoint
from winter_fleet.foundation.ids import Id, IdPrefix
from winter_fleet.foundation.logging import get_logger
from winter_fleet.foundation.roles import domain_model
from winter_fleet.foundation.sentinels import ConversationEnd, WaitingReason
from winter_fleet.foundation.tokens import TokenHash, mint_agent_token
from winter_fleet.hub.domain.accountability.start_check import PersonLeft, StartCheck
from winter_fleet.hub.domain.kernel.transactions import IHubTransactions, LockedTransaction
from winter_fleet.hub.domain.leases.model import INamedLeases, lease_lock
from winter_fleet.hub.domain.runners.registration import IReadRunnerRegistry, RunnerCapability, RunnerRegistration
from winter_fleet.hub.domain.runners.session_match import session_runs_on
from winter_fleet.hub.domain.sentinels.conversations import (
    SEAT_TTL,
    Conversation,
    IHandOverWakes,
    IWriteConversationRepository,
    PassedOver,
    SeatWaiting,
    StartFailure,
    TakeAnswer,
    Taken,
    seat_lease,
)
from winter_fleet.hub.domain.sentinels.ending import ConversationEnding
from winter_fleet.hub.domain.sentinels.model import SENTINEL, Paused, Sentinel
from winter_fleet.hub.domain.sentinels.notes import IReadNotesRepository, widest
from winter_fleet.hub.domain.sentinels.ports import IReadSentinelRepository

_log = get_logger("winter_fleet.hub.sentinels")

_CP_AFTER_OFFER_BEFORE_OPEN = crashpoint(
    "sentinel.take.after-offer.before-open",
    "a seat's lease is taken and a wake offered, their conversation is not written, and none of it is committed",
)


@domain_model
@dataclass(frozen=True)
class SentinelAsk:
    """A runner asking for a sentinel. ``harnesses`` are those it can hold to a sentinel's tools, and ``counted_free``
    whether it has an agent free for an entry that counts."""

    runner_id: str
    harnesses: Sequence[RunnerCapability]
    counted_free: bool


class SentinelTaking:
    """Finds the seat whose first wake has waited longest among those the runner may take, and gives it the seat."""

    def __init__(
        self,
        *,
        sentinels: IReadSentinelRepository,
        wakes: IHandOverWakes,
        conversations: IWriteConversationRepository,
        notes: IReadNotesRepository,
        registry: IReadRunnerRegistry,
        starts: StartCheck,
        leases: INamedLeases,
        ending: ConversationEnding,
        transactions: IHubTransactions,
        clock: IClock,
    ) -> None:
        self._sentinels = sentinels
        self._wakes = wakes
        self._conversations = conversations
        self._notes = notes
        self._registry = registry
        self._starts = starts
        self._leases = leases
        self._ending = ending
        self._transactions = transactions
        self._clock = clock

    def take(self, ask: SentinelAsk) -> TakeAnswer:
        """Open at most one conversation, and say why every other seat with a wake queued is waiting. The seats are
        judged on a read, and the one taken is judged again under its lock."""
        seats = self._wakes.waiting_seats()
        registration = self._registry.get_runner(ask.runner_id) if seats else None
        if registration is None:
            return TakeAnswer(None, ())
        ids = list(dict.fromkeys(each.seat.sentinel_id for each in seats))
        sentinels = self._sentinels.get_many(ids)
        left = self._starts.departed(ids, kind=SENTINEL)
        held = self._leases.held([seat_lease(each.seat) for each in seats])
        failures = self._conversations.failures(ask.runner_id)
        still_open = self._conversations.list_open()
        now = self._clock.now()
        taken: Taken | None = None
        waiting: list[PassedOver] = []
        for each in seats:
            sentinel = sentinels.get(each.seat.sentinel_id)
            holds = seat_lease(each.seat) in held
            if sentinel is None or sentinel.removed_at is not None or (holds and not each.unoffered):
                continue
            reason = _refusal(
                each,
                sentinel,
                registration,
                ask,
                person_left=each.seat.sentinel_id in left,
                held=holds or _finishing(sentinel, still_open),
                failure=failures.get(each.seat),
                now=now,
            )
            if reason is None and taken is None:
                outcome = self._take(each, ask)
                if isinstance(outcome, Taken):
                    taken = outcome
                    continue
                reason = outcome
                if reason is None:
                    continue
            serves = registration.sentinel_entry(each.seat.project_id) is not None
            waiting.append(PassedOver(each.seat, sentinel.definition.name, serves, reason or WaitingReason.NEXT))
        return TakeAnswer(taken, waiting)

    def _take(self, waiting: SeatWaiting, ask: SentinelAsk) -> Taken | WaitingReason | None:
        """The seat taken, or why not as judged under its lock; ``None`` when nothing waits there any more."""
        seat = waiting.seat
        lease = seat_lease(seat)
        with self._transactions.begin() as transaction:
            unit = transaction.lock_set(keys=[lease_lock(lease)])
            sentinel = self._sentinels.get(seat.sentinel_id, transaction=unit)
            registration = self._registry.get_runner(ask.runner_id, transaction=unit)
            if sentinel is None or sentinel.removed_at is not None or registration is None:
                return None
            now = self._clock.now()
            verdict = self._starts.judge(sentinel.subject(), transaction=unit)
            reason = _refusal(
                waiting,
                sentinel,
                registration,
                ask,
                person_left=isinstance(verdict, PersonLeft),
                held=_finishing(sentinel, self._conversations.list_open(seat.sentinel_id, transaction=unit)),
                failure=self._conversations.failures(ask.runner_id, transaction=unit).get(seat),
                now=now,
            )
            if reason is not None:
                return reason
            held = self._leases.take(lease, ask.runner_id, SEAT_TTL, transaction=unit)
            if held is None:
                return WaitingReason.HELD
            self._close_lost(waiting, now, unit)
            notes = self._notes.standing(seat, transaction=unit)
            area = sentinel.acts_as.project_id
            conversation = Conversation(
                conversation_id=Id.mint_at(IdPrefix.CONVERSATION, now).value,
                seat=seat,
                definition_version=sentinel.version,
                area_project_id=area if notes is None else widest(area, notes.area_project_id),
                runner_id=ask.runner_id,
                lease_version=held.version,
                opened_at=now,
            )
            grant = self._starts.grant(verdict, sentinel.acts_as.identity_id, transaction=unit)
            assert grant is not None  # a person who left was refused above
            offer = self._wakes.offer_first(seat, conversation.conversation_id, grant=grant, at=now, transaction=unit)
            if offer is None:
                self._leases.release(lease, held.version, transaction=unit)
                return None
            _CP_AFTER_OFFER_BEFORE_OPEN.reached()
            token = mint_agent_token()
            self._conversations.open(conversation, token_hash=TokenHash(token).hex, transaction=unit)
        _log.info(
            "sentinel conversation opened",
            conversation_id=conversation.conversation_id,
            sentinel_id=seat.sentinel_id,
            runner_id=ask.runner_id,
            wake_id=offer.wake.wake_id,
        )
        return Taken(
            conversation,
            held.expires_at,
            sentinel.definition.name,
            sentinel.definition,
            ("", 0) if notes is None else (notes.text, notes.revision),
            offer,
            token,
        )

    def _close_lost(self, waiting: SeatWaiting, at: datetime, unit: LockedTransaction) -> None:
        """End the conversation an expired holder left open at the seat."""
        stale = self._conversations.open_at(waiting.seat, transaction=unit)
        if stale is not None:
            self._ending.end(stale, ConversationEnd.RUNNER_LOST, at=at, transaction=unit)


def _finishing(sentinel: Sentinel, still_open: Sequence[Conversation]) -> bool:
    """Whether one of ``still_open`` is ``sentinel``'s at a seat of a lifetime scope it no longer has."""
    return any(each.seat.sentinel_id == sentinel.sentinel_id and not sentinel.sits_at(each.seat) for each in still_open)


def _refusal(
    waiting: SeatWaiting,
    sentinel: Sentinel,
    registration: RunnerRegistration,
    ask: SentinelAsk,
    *,
    person_left: bool,
    held: bool,
    failure: StartFailure | None,
    now: datetime,
) -> WaitingReason | None:
    """The first reason the runner may not take the seat; ``None`` when it may. ``held`` is whether a conversation
    holds the seat, or one of a former lifetime scope has yet to end."""
    if isinstance(sentinel.standing, Paused):
        return WaitingReason.PAUSED
    if person_left:
        return WaitingReason.PERSON_LEFT
    if held:
        return WaitingReason.HELD
    entry = registration.sentinel_entry(waiting.seat.project_id)
    if entry is None:
        return WaitingReason.NOT_SERVED
    session = sentinel.definition.effective_session()
    if not session_runs_on(ask.harnesses, session.harnesses, session.model):
        return WaitingReason.CANNOT_RUN
    if failure is not None and now < failure.retry_at:
        return WaitingReason.START_FAILED
    if entry.counts and not ask.counted_free:
        return WaitingReason.AGENTS_BUSY
    return None if registration.claim_bar() is None else WaitingReason.RUNNER_BARRED
