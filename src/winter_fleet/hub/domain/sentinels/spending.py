"""What a sentinel's conversations spend: each run of the model kept once, and a sentinel over its daily limit paused at
its next close."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Protocol

from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.logging import get_logger
from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.domain.kernel.transactions import IHubTransactions, LockedTransaction, ReadTransaction
from winter_fleet.hub.domain.sentinels.conversations import ConversationMissing, IReadConversationRepository
from winter_fleet.hub.domain.sentinels.model import PauseCause, Paused, Sentinel
from winter_fleet.hub.domain.sentinels.ports import IWriteSentinelRepository

_log = get_logger("winter_fleet.hub.sentinels")

#: How long after a conversation ends its runner may still send what it spent.
LATE_INVOCATIONS: Final = timedelta(days=1)

#: The span a limit is set over.
SPEND_WINDOW: Final = timedelta(hours=24)


@domain_model
@dataclass(frozen=True)
class Invocation:
    """One run of the model. ``cost_usd`` is what its harness billed and ``estimated_cost_usd`` what it put on the rest,
    each ``None`` when it said nothing."""

    invocation_id: str
    wake_id: str
    model: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_create_tokens: int
    cost_usd: float | None
    estimated_cost_usd: float | None


class InvocationTooLate(Exception):
    """The conversation ended too long ago to take what it spent."""


class IReadSpendingRepository(Protocol):
    """Read-only access to what sentinels spent."""

    def spent(
        self, sentinel_ids: Sequence[str], *, since: datetime, transaction: ReadTransaction
    ) -> Mapping[str, float]:
        """What the conversations of each of ``sentinel_ids`` spent after ``since``, billed and estimated together. One
        that spent nothing is absent."""
        ...

    def limit_lifted_at(self, sentinel_id: str, *, transaction: ReadTransaction) -> datetime | None:
        """When the newest pause by its limit was resumed."""
        ...


class IWriteSpendingRepository(IReadSpendingRepository, Protocol):
    """Adds the one write, in the caller's unit."""

    def append(
        self,
        conversation_id: str,
        invocation: Invocation,
        *,
        runner_id: str,
        at: datetime,
        transaction: LockedTransaction,
    ) -> bool:
        """Keep the run as ended ``at``; ``False``, changing nothing, when the conversation has one of its id."""
        ...


class SpendLimit:
    """Judges a sentinel's own daily limit, every seat of it together."""

    def __init__(self, spending: IReadSpendingRepository, sentinels: IWriteSentinelRepository) -> None:
        self._spending = spending
        self._sentinels = sentinels

    def pause_over(self, sentinel: Sentinel, *, at: datetime, transaction: LockedTransaction) -> bool:
        """Pause ``sentinel`` with what it spent when that has reached its limit; whether it had. What it spent before
        it was last resumed from such a pause no longer counts."""
        limit = sentinel.definition.spend_limit_usd_per_day
        if limit is None:
            return False
        since = at - SPEND_WINDOW
        lifted = self._spending.limit_lifted_at(sentinel.sentinel_id, transaction=transaction)
        if lifted is not None:
            since = max(since, lifted)
        spent = self._spending.spent([sentinel.sentinel_id], since=since, transaction=transaction)
        amount = spent.get(sentinel.sentinel_id, 0.0)
        if amount < limit:
            return False
        paused = Paused(PauseCause.SPEND_LIMIT, None, at, spent_usd=amount)
        self._sentinels.record_standing(sentinel.sentinel_id, paused, at=at, by=None, transaction=transaction)
        _log.info("sentinel paused by its spend limit", sentinel_id=sentinel.sentinel_id, spent=amount, limit=limit)
        return True


class SentinelSpending:
    """Takes what a conversation spent from the runner that held it, whether or not it still does."""

    def __init__(
        self,
        *,
        spending: IWriteSpendingRepository,
        conversations: IReadConversationRepository,
        transactions: IHubTransactions,
        clock: IClock,
    ) -> None:
        self._spending = spending
        self._conversations = conversations
        self._transactions = transactions
        self._clock = clock

    def record(self, conversation_id: str, invocation: Invocation, *, runner_id: str) -> None:
        """Keep ``invocation``. One sent again keeps what it first was."""
        with self._transactions.begin() as transaction:
            # The unit holds the tenant's lock, so no close judges a limit while this is counted.
            unit = transaction.lock_set()
            found = self._conversations.get(conversation_id, transaction=unit)
            if found is None or found.runner_id != runner_id:
                raise ConversationMissing(conversation_id)
            now = self._clock.now()
            if found.ended_at is not None and now >= found.ended_at + LATE_INVOCATIONS:
                raise InvocationTooLate(conversation_id)
            at = now if found.ended_at is None else min(now, found.ended_at)
            self._spending.append(conversation_id, invocation, runner_id=runner_id, at=at, transaction=unit)
