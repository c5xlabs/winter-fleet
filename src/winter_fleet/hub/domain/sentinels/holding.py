"""What the runner holding a sentinel's seat may do with it. Every call is judged against the lease version it carries,
under the seat's lock, and one sent again gets the answer it got first."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime, timedelta

from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.crash import crashpoint
from winter_fleet.foundation.sentinels import ConversationEnd, ConversationStop, WakeOutcome
from winter_fleet.hub.domain.accountability.start_check import StartCheck
from winter_fleet.hub.domain.kernel.transactions import IHubTransactions, LockedTransaction
from winter_fleet.hub.domain.leases.model import INamedLeases, Lost, lease_lock
from winter_fleet.hub.domain.sentinels.conversations import (
    SEAT_TTL,
    CloseAnswer,
    Conversation,
    ConversationMissing,
    HandedWake,
    IHandOverWakes,
    IWriteConversationRepository,
    Offer,
    SeatLost,
    WakeNotInHand,
    seat_lease,
)
from winter_fleet.hub.domain.sentinels.ending import ConversationEnding
from winter_fleet.hub.domain.sentinels.model import Paused
from winter_fleet.hub.domain.sentinels.notes import IWriteNotesRepository, NotesConflict, settle
from winter_fleet.hub.domain.sentinels.ports import IReadSentinelRepository
from winter_fleet.hub.domain.sentinels.spending import SpendLimit

_CP_AFTER_CLOSE_BEFORE_NEXT = crashpoint(
    "sentinel.close.after-close.before-next",
    "a wake is closed, the next is not offered nor the answer recorded, and none of it is committed",
)


class SentinelHolding:
    """The calls of the runner that took a seat."""

    def __init__(
        self,
        *,
        sentinels: IReadSentinelRepository,
        wakes: IHandOverWakes,
        conversations: IWriteConversationRepository,
        notes: IWriteNotesRepository,
        limit: SpendLimit,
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
        self._limit = limit
        self._starts = starts
        self._leases = leases
        self._ending = ending
        self._transactions = transactions
        self._clock = clock

    def renew(self, conversation_id: str, version: int, *, runner_id: str) -> datetime:
        """Keep the seat; answers when the lease now ends."""
        conversation = self._own(conversation_id, runner_id)
        if conversation.ended_at is not None or conversation.lease_version != version:
            raise SeatLost(conversation_id)
        expires_at = self._leases.renew(seat_lease(conversation.seat), version, SEAT_TTL)
        if isinstance(expires_at, Lost):
            raise SeatLost(conversation_id)
        return expires_at

    def started(self, conversation_id: str, wake_id: str, version: int, *, runner_id: str) -> datetime:
        """Take the wake out of its queue for good; answers the instant by which it must close."""
        with self._held(conversation_id, version, runner_id) as (conversation, unit):
            handed = self._in_conversation(conversation, wake_id, unit)
            if handed.limit_at is not None:
                return handed.limit_at
            seat = conversation.seat
            definition = self._sentinels.definition_at(
                seat.sentinel_id, conversation.definition_version, transaction=unit
            )
            now = self._clock.now()
            limit_at = now + timedelta(minutes=definition.effective_event_time_limit().minutes)
            self._wakes.start(wake_id, at=now, limit_at=limit_at, transaction=unit)
            self._conversations.clear_failure(runner_id, seat, transaction=unit)
            return limit_at

    def closed(
        self,
        conversation_id: str,
        wake_id: str,
        version: int,
        outcome: WakeOutcome,
        *,
        notes_revision: int | None,
        runner_id: str,
    ) -> Offer | ConversationStop | NotesConflict:
        """Close a started wake; answers the next one of the same conversation, or why it stops. One that finished makes
        the notes saved in it the seat's, by ``notes_revision``, the last revision the sentinel was given; a conflict
        leaves the wake open and nothing recorded, so the next close is judged afresh."""
        with self._held(conversation_id, version, runner_id) as (conversation, unit):
            handed = self._in_conversation(conversation, wake_id, unit)
            if handed.answer is not None:
                return self._answered(handed.answer, unit)
            if handed.started_at is None or handed.closed_at is not None:
                raise WakeNotInHand(wake_id)
            now = self._clock.now()
            if outcome is WakeOutcome.FINISHED:
                conflict = settle(
                    self._notes,
                    conversation.seat,
                    wake_id,
                    revision=notes_revision,
                    area_project_id=conversation.area_project_id,
                    at=now,
                    transaction=unit,
                )
                if conflict is not None:
                    return conflict
            self._wakes.close(wake_id, at=now, outcome=outcome, transaction=unit)
            _CP_AFTER_CLOSE_BEFORE_NEXT.reached()
            after = self._next(conversation, now, unit)
            answer = (
                CloseAnswer(next=after.wake.wake_id, behind=after.behind)
                if isinstance(after, Offer)
                else CloseAnswer(stop=after)
            )
            self._wakes.record_answer(wake_id, answer, transaction=unit)
            return after

    def end(
        self, conversation_id: str, version: int, cause: ConversationEnd, detail: str | None, *, runner_id: str
    ) -> None:
        """Give the seat up. Ending again for the same cause changes nothing."""
        conversation = self._own(conversation_id, runner_id)
        with self._transactions.begin() as transaction:
            unit = transaction.lock_set(keys=[lease_lock(seat_lease(conversation.seat))])
            conversation = self._own(conversation_id, runner_id, unit)
            if conversation.ended_at is not None:
                if conversation.lease_version == version and conversation.end_cause == cause:
                    return
                raise SeatLost(conversation_id)
            self._require_held(conversation, version, unit)
            self._ending.end(conversation, cause, detail=detail, at=self._clock.now(), transaction=unit)

    def _next(self, conversation: Conversation, at: datetime, unit: LockedTransaction) -> Offer | ConversationStop:
        """The next wake at the seat, offered, or why the conversation takes no more. Here alone a sentinel that reached
        its limit is paused, so each of its seats stops after the event it has."""
        sentinel = self._sentinels.get(conversation.seat.sentinel_id, transaction=unit)
        if sentinel is None or sentinel.removed_at is not None:
            return ConversationStop.REMOVED
        if isinstance(sentinel.standing, Paused):
            return ConversationStop.PAUSED
        if self._limit.pause_over(sentinel, at=at, transaction=unit):
            return ConversationStop.PAUSED
        verdict = self._starts.judge(sentinel.subject(), transaction=unit)
        grant = self._starts.grant(verdict, sentinel.acts_as.identity_id, transaction=unit)
        if grant is None:
            return ConversationStop.PERSON_LEFT
        if not sentinel.sits_at(conversation.seat):
            return ConversationStop.SCOPE_CHANGED
        offer = self._wakes.offer_first(
            conversation.seat, conversation.conversation_id, grant=grant, at=at, transaction=unit
        )
        if offer is None:
            return ConversationStop.QUEUE_EMPTY
        if conversation.area_project_id not in (None, sentinel.acts_as.project_id):
            # What it does next may come from outside the area it opened with, so that area no longer covers it.
            self._conversations.widen(conversation.conversation_id, transaction=unit)
        return offer

    def _answered(self, answer: CloseAnswer, unit: LockedTransaction) -> Offer | ConversationStop:
        offer = self._wakes.offered(answer, transaction=unit)
        if offer is not None:
            return offer
        assert answer.stop is not None  # an answer is an offer or a stop
        return answer.stop

    @contextmanager
    def _held(
        self, conversation_id: str, version: int, runner_id: str
    ) -> Generator[tuple[Conversation, LockedTransaction]]:
        """One unit under the seat's lock, entered only while ``version`` holds the seat."""
        conversation = self._own(conversation_id, runner_id)
        with self._transactions.begin() as transaction:
            unit = transaction.lock_set(keys=[lease_lock(seat_lease(conversation.seat))])
            conversation = self._own(conversation_id, runner_id, unit)
            self._require_held(conversation, version, unit)
            yield conversation, unit

    def _own(self, conversation_id: str, runner_id: str, unit: LockedTransaction | None = None) -> Conversation:
        found = self._conversations.get(conversation_id, transaction=unit)
        if found is None or found.runner_id != runner_id:
            raise ConversationMissing(conversation_id)
        return found

    def _require_held(self, conversation: Conversation, version: int, unit: LockedTransaction) -> None:
        lease = seat_lease(conversation.seat)
        if (
            conversation.ended_at is not None
            or conversation.lease_version != version
            or not self._leases.holds(lease, version, transaction=unit)
        ):
            raise SeatLost(conversation.conversation_id)

    def _in_conversation(self, conversation: Conversation, wake_id: str, unit: LockedTransaction) -> HandedWake:
        handed = self._wakes.handed(wake_id, transaction=unit)
        if handed is None or handed.conversation_id != conversation.conversation_id:
            raise WakeNotInHand(wake_id)
        return handed
