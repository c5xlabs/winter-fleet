"""Ending a sentinel's conversation, the one way every cause takes."""

from __future__ import annotations

from datetime import datetime

from winter_fleet.foundation.crash import crashpoint
from winter_fleet.foundation.logging import get_logger
from winter_fleet.foundation.sentinels import ConversationEnd, WakeOutcome
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction
from winter_fleet.hub.domain.leases.model import INamedLeases
from winter_fleet.hub.domain.sentinels.conversations import (
    Conversation,
    IHandOverWakes,
    IWriteConversationRepository,
    StartFailure,
    seat_lease,
    start_wait,
)
from winter_fleet.hub.domain.sentinels.moving import WakeMoving

_log = get_logger("winter_fleet.hub.sentinels")

_CP_AFTER_WAKE_BEFORE_END = crashpoint(
    "sentinel.end.after-wake.before-release",
    "the wake in hand is settled, the conversation is not ended nor its seat released, and none of it is committed",
)

#: How a started wake closes when its conversation ends over it; any other cause leaves it as the runner's loss.
_CUT_SHORT = {
    ConversationEnd.TIME_LIMIT: WakeOutcome.TIME_LIMIT,
    ConversationEnd.USAGE_LIMIT: WakeOutcome.USAGE_LIMIT,
    ConversationEnd.REMOVED: WakeOutcome.REMOVED,
}


class ConversationEnding:
    """Ends a conversation in the caller's unit, which holds its seat's lease lock."""

    def __init__(
        self,
        conversations: IWriteConversationRepository,
        wakes: IHandOverWakes,
        leases: INamedLeases,
        moving: WakeMoving,
    ) -> None:
        self._conversations = conversations
        self._wakes = wakes
        self._leases = leases
        self._moving = moving

    def end(
        self,
        conversation: Conversation,
        cause: ConversationEnd,
        *,
        at: datetime,
        transaction: LockedTransaction,
        detail: str | None = None,
    ) -> None:
        """Settle the wake in hand, then end the conversation and free its seat. A started wake is closed and never
        offered again; one only offered goes back to its place, at a seat of the sentinel's present scope."""
        seat = conversation.seat
        held = self._wakes.in_hand(conversation.conversation_id, transaction=transaction)
        started = held is not None and held.started_at is not None
        if held is not None and started:
            outcome = _CUT_SHORT.get(cause, WakeOutcome.RUNNER_LOST)
            self._wakes.close(held.wake.wake_id, at=at, outcome=outcome, transaction=transaction)
        elif held is not None:
            self._wakes.requeue(held.wake.wake_id, transaction=transaction)
            self._moving.returned(seat, transaction=transaction)
        if cause is ConversationEnd.START_FAILED and not started:
            self._failed_start(conversation, detail, at, transaction)
        _CP_AFTER_WAKE_BEFORE_END.reached()
        self._conversations.end(
            conversation.conversation_id, cause=cause, detail=detail, at=at, transaction=transaction
        )
        self._leases.release(seat_lease(seat), conversation.lease_version, transaction=transaction)
        _log.info(
            "sentinel conversation ended",
            conversation_id=conversation.conversation_id,
            sentinel_id=seat.sentinel_id,
            runner_id=conversation.runner_id,
            cause=cause,
        )

    def _failed_start(
        self, conversation: Conversation, detail: str | None, at: datetime, unit: LockedTransaction
    ) -> None:
        earlier = self._conversations.failures(conversation.runner_id, transaction=unit).get(conversation.seat)
        failures = 1 if earlier is None else earlier.failures + 1
        failure = StartFailure(conversation.seat, failures, detail, at + start_wait(failures))
        self._conversations.record_failure(conversation.runner_id, failure, transaction=unit)
