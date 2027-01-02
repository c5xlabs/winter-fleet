"""Keeping the turns a runner ships of a conversation: each once, in its place, under the caps transcripts have."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Final, Protocol

from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.logging import get_logger
from winter_fleet.foundation.roles import domain_model
from winter_fleet.foundation.token_redaction import redact_tokens
from winter_fleet.hub.domain.kernel.transactions import IHubTransactions, LockedTransaction
from winter_fleet.hub.domain.sentinels.conversations import (
    ConversationMissing,
    IReadConversationRepository,
    WakeNotInHand,
)

_log = get_logger("winter_fleet.hub.sentinels")

#: How long after a conversation ends its runner may still ship turns of it.
LATE_TURNS: Final = timedelta(days=1)

#: The span a runner's rate is counted over.
RATE_WINDOW: Final = timedelta(hours=24)


@domain_model
@dataclass(frozen=True)
class TurnCaps:
    """The most bytes one turn may have, and a runner may ship in a day."""

    turn_max_bytes: int
    runner_daily_max_bytes: int


@domain_model
@dataclass(frozen=True)
class Turn:
    """One turn shipped. ``content`` is it as JSON, ``text`` the words in it, and ``call_ids`` the calls it made through
    the hub's tool. ``compaction`` marks the one holding a compaction's summary, and ``at`` is when it was said."""

    wake_id: str
    content: str
    text: str
    call_ids: Sequence[str]
    compaction: bool = False
    at: datetime | None = None


@domain_model
@dataclass(frozen=True)
class TurnRow:
    """A turn at its place. One a cap refused keeps its ``byte_count`` and ``compacted_at`` alone: no content, no words,
    no calls."""

    seq: int
    wake_id: str
    content: str | None
    search_text: str | None
    call_ids: Sequence[str]
    byte_count: int
    compacted_at: datetime | None = None


class TurnsTooLate(Exception):
    """The conversation ended too long ago to take turns."""


class IKeepTurns(Protocol):
    """The turns of conversations, each written once in the caller's unit."""

    def wakes_of(self, conversation_id: str, *, transaction: LockedTransaction) -> frozenset[str]:
        """The ids of the wakes the conversation has, closed ones too."""
        ...

    def held_from(self, conversation_id: str, seq: int, *, transaction: LockedTransaction) -> frozenset[int]:
        """The places from ``seq`` on that are taken."""
        ...

    def next_seq(self, conversation_id: str, *, transaction: LockedTransaction) -> int:
        """The first place with no turn, counted from 0."""
        ...

    def shipped_bytes(self, runner_id: str, *, since: datetime, transaction: LockedTransaction) -> int:
        """What ``runner_id`` shipped since then, the turns a cap refused included."""
        ...

    def append(
        self,
        conversation_id: str,
        rows: Sequence[TurnRow],
        *,
        runner_id: str,
        at: datetime,
        transaction: LockedTransaction,
    ) -> None: ...

    def set_context_tokens(self, conversation_id: str, tokens: int, *, transaction: LockedTransaction) -> None: ...


def folded(text: str) -> str:
    """``text`` as it is searched: case folded, and without the NUL no store takes."""
    return text.replace("\x00", "").casefold()


class SentinelTurns:
    """Takes turns from the runner that held the conversation, whether or not it still does."""

    def __init__(
        self,
        *,
        turns: IKeepTurns,
        conversations: IReadConversationRepository,
        transactions: IHubTransactions,
        clock: IClock,
    ) -> None:
        self._turns = turns
        self._conversations = conversations
        self._transactions = transactions
        self._clock = clock

    def ship(
        self,
        conversation_id: str,
        from_seq: int,
        shipped: Sequence[Turn],
        *,
        context_tokens: int | None,
        runner_id: str,
        caps: TurnCaps,
    ) -> int:
        """Keep ``shipped``, the first at place ``from_seq``; answers the first place still without a turn. A place
        already taken keeps what it has. A turn for another place of a wake the conversation does not have refuses them
        all."""
        turns = [_cleaned(each) for each in shipped]
        refused: list[int] = []
        with self._transactions.begin() as transaction:
            # The unit holds the tenant's lock, so no other ship moves the places or the sums read here.
            unit = transaction.lock_set()
            found = self._conversations.get(conversation_id, transaction=unit)
            if found is None or found.runner_id != runner_id:
                raise ConversationMissing(conversation_id)
            now = self._clock.now()
            if found.ended_at is not None and now >= found.ended_at + LATE_TURNS:
                raise TurnsTooLate(conversation_id)
            held = self._turns.held_from(conversation_id, from_seq, transaction=unit)
            wakes = self._turns.wakes_of(conversation_id, transaction=unit)
            for seq, turn in enumerate(turns, start=from_seq):
                if seq not in held and turn.wake_id not in wakes:
                    raise WakeNotInHand(turn.wake_id)
            used = self._turns.shipped_bytes(runner_id, since=now - RATE_WINDOW, transaction=unit)
            rows: list[TurnRow] = []
            for seq, turn in enumerate(turns, start=from_seq):
                if seq in held:
                    continue
                size = len(turn.content.encode()) + sum(len(each.encode()) for each in turn.call_ids)
                used += size
                kept = size <= caps.turn_max_bytes and used <= caps.runner_daily_max_bytes
                if not kept:
                    refused.append(seq)
                rows.append(
                    TurnRow(
                        seq=seq,
                        wake_id=turn.wake_id,
                        content=turn.content if kept else None,
                        search_text=folded(turn.text) if kept else None,
                        call_ids=turn.call_ids if kept else (),
                        byte_count=size,
                        compacted_at=(turn.at or now) if turn.compaction else None,
                    )
                )
            if rows:
                self._turns.append(conversation_id, rows, runner_id=runner_id, at=now, transaction=unit)
            newest = not held or max(held) < from_seq + len(turns)
            if context_tokens is not None and newest:
                self._turns.set_context_tokens(conversation_id, context_tokens, transaction=unit)
            next_seq = self._turns.next_seq(conversation_id, transaction=unit)
        if refused:
            _log.warning(
                "sentinel turns refused by a cap",
                conversation_id=conversation_id,
                runner_id=runner_id,
                turns=len(refused),
                first_seq=refused[0],
            )
        return next_seq


def _cleaned(turn: Turn) -> Turn:
    return replace(
        turn,
        content=redact_tokens(turn.content),
        text=redact_tokens(turn.text),
        call_ids=tuple(redact_tokens(each) for each in turn.call_ids),
    )
