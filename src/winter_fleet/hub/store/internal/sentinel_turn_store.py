"""SQLAlchemy adapters for the turns of sentinels' conversations and for reading those conversations back
(package-private). Instants arrive already stamped (``bzh:injected-clock``)."""

from __future__ import annotations

import json
from collections.abc import Collection, Sequence
from datetime import datetime

from sqlalchemy import ColumnElement, and_, func, or_, true

from winter_fleet.foundation.sentinels import WakeOutcome
from winter_fleet.foundation.store.batching import id_batches
from winter_fleet.foundation.unrecognized import open_member
from winter_fleet.hub.domain.kernel.pagination import MalformedCursor
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction, ReadTransaction
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.domain.sentinels.conversations import Conversation
from winter_fleet.hub.domain.sentinels.record import (
    CallPlace,
    ConversationSight,
    ConversationWake,
    IReadConversationRecords,
    KeptTurn,
)
from winter_fleet.hub.domain.sentinels.turns import IKeepTurns, TurnRow
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.internal.sentinel_rows import conversation_of, wake_of
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.store.transactions import connection_for, connection_in

_conversations = s.sentinel_conversations
_turns = s.sentinel_turns
_wakes = s.sentinel_wakes


class SentinelTurnStore:
    """Writes ``sentinel_turns``, never changing a row, and reads which wakes they may be of."""

    def __init__(self, store: ScopedConnections) -> None:
        self._store = store

    def wakes_of(self, conversation_id: str, *, transaction: LockedTransaction) -> frozenset[str]:
        query = self._store.select(_wakes, _wakes.c.wake_id).where(_wakes.c.conversation_id == conversation_id)
        return frozenset(connection_for(self._store, transaction).scalars(query))

    def held_from(self, conversation_id: str, seq: int, *, transaction: LockedTransaction) -> frozenset[int]:
        query = self._store.select(_turns, _turns.c.seq).where(
            _turns.c.conversation_id == conversation_id, _turns.c.seq >= seq
        )
        return frozenset(connection_for(self._store, transaction).scalars(query))

    def next_seq(self, conversation_id: str, *, transaction: LockedTransaction) -> int:
        after = _turns.alias("after")
        mine = _turns.c.conversation_id == conversation_id
        conn = connection_for(self._store, transaction)
        if conn.scalar(self._store.select(_turns, _turns.c.seq).where(mine, _turns.c.seq == 0)) is None:
            return 0
        last = self._store.select(_turns, func.min(_turns.c.seq)).where(
            mine,
            ~self._store.exists(
                after, after.c.conversation_id == _turns.c.conversation_id, after.c.seq == _turns.c.seq + 1
            ),
        )
        return conn.execute(last).scalar_one() + 1

    def shipped_bytes(self, runner_id: str, *, since: datetime, transaction: LockedTransaction) -> int:
        total = func.coalesce(func.sum(_turns.c.byte_count), 0)
        query = self._store.select(_turns, total).where(_turns.c.runner_id == runner_id, _turns.c.received_at >= since)
        return int(connection_for(self._store, transaction).execute(query).scalar_one())

    def append(
        self,
        conversation_id: str,
        rows: Sequence[TurnRow],
        *,
        runner_id: str,
        at: datetime,
        transaction: LockedTransaction,
    ) -> None:
        conn = connection_for(self._store, transaction)
        for batch in id_batches(rows):
            values = [
                {
                    "conversation_id": conversation_id,
                    "seq": row.seq,
                    "wake_id": row.wake_id,
                    "runner_id": runner_id,
                    "turn": row.content,
                    "search_text": row.search_text,
                    "call_ids": json.dumps(list(row.call_ids)),
                    "byte_count": row.byte_count,
                    "received_at": at,
                    "compacted_at": row.compacted_at,
                }
                for row in batch
            ]
            conn.execute(self._store.insert_rows(_turns, values))

    def set_context_tokens(self, conversation_id: str, tokens: int, *, transaction: LockedTransaction) -> None:
        connection_for(self._store, transaction).execute(
            self._store.update(_conversations)
            .where(_conversations.c.conversation_id == conversation_id)
            .values(context_tokens=tokens)
        )


class ConversationRecordStore:
    """Reads conversations back with their wakes and turns."""

    def __init__(self, store: ScopedConnections) -> None:
        self._store = store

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
        c = _conversations.c
        query = self._store.select(_conversations).where(c.sentinel_id == sentinel_id, _in_sight(sight))
        if project_id is not None:
            woken_there = self._store.exists(
                _wakes, _wakes.c.conversation_id == c.conversation_id, _wakes.c.event_project_id == project_id
            )
            query = query.where(or_(c.project_id == project_id, woken_there))
        if words is not None:
            said = _turns.c.search_text.contains(words, autoescape=True)
            query = query.where(self._store.exists(_turns, _turns.c.conversation_id == c.conversation_id, said))
        with connection_in(self._store, transaction, "list_conversations") as conn:
            if cursor is not None:
                opened = conn.execute(
                    query.with_only_columns(c.opened_at).where(c.conversation_id == cursor)
                ).scalar_one_or_none()
                if opened is None:
                    raise MalformedCursor(cursor)
                query = query.where(or_(c.opened_at < opened, and_(c.opened_at == opened, c.conversation_id < cursor)))
            ordered = query.order_by(c.opened_at.desc(), c.conversation_id.desc()).limit(limit)
            return [conversation_of(row) for row in conn.execute(ordered)]

    def find(
        self, conversation_id: str, sight: ConversationSight, *, transaction: ReadTransaction
    ) -> Conversation | None:
        with connection_in(self._store, transaction, "find_conversation") as conn:
            row = conn.execute(
                self._store.select(_conversations).where(
                    _conversations.c.conversation_id == conversation_id, _in_sight(sight)
                )
            ).one_or_none()
        return None if row is None else conversation_of(row)

    def wakes_of(
        self, conversation_ids: Sequence[str], *, transaction: ReadTransaction
    ) -> dict[str, list[ConversationWake]]:
        found: dict[str, list[ConversationWake]] = {}
        with connection_in(self._store, transaction, "conversation_wakes") as conn:
            for batch in id_batches(conversation_ids):
                query = (
                    self._store.select(_wakes)
                    .where(_wakes.c.conversation_id.in_(batch))
                    .order_by(_wakes.c.offered_at, _wakes.c.wake_id)
                )
                for row in conn.execute(query):
                    outcome = None if row.outcome is None else open_member(WakeOutcome, row.outcome)
                    found.setdefault(row.conversation_id, []).append(
                        ConversationWake(wake_of(row), row.started_at, row.closed_at, outcome)
                    )
        return found

    def turn_counts(self, conversation_ids: Sequence[str], *, transaction: ReadTransaction) -> dict[str, int]:
        found: dict[str, int] = {}
        conversation = _turns.c.conversation_id
        with connection_in(self._store, transaction, "conversation_turn_counts") as conn:
            for batch in id_batches(conversation_ids):
                query = (
                    self._store.select(_turns, conversation, func.count().label("turns"))
                    .where(conversation.in_(batch))
                    .group_by(conversation)
                )
                found.update({row.conversation_id: row.turns for row in conn.execute(query)})
        return found

    def compactions(
        self, conversation_ids: Sequence[str], *, transaction: ReadTransaction
    ) -> dict[str, list[datetime]]:
        t = _turns.c
        found: dict[str, list[datetime]] = {}
        with connection_in(self._store, transaction, "conversation_compactions") as conn:
            for batch in id_batches(conversation_ids):
                query = (
                    self._store.select(_turns, t.conversation_id, t.compacted_at)
                    .where(t.conversation_id.in_(batch), t.compacted_at.isnot(None))
                    .order_by(t.conversation_id, t.seq)
                )
                for row in conn.execute(query):
                    found.setdefault(row.conversation_id, []).append(row.compacted_at)
        return found

    def turns_from(
        self, conversation_id: str, seq: int, *, limit: int, max_bytes: int, transaction: ReadTransaction
    ) -> list[KeptTurn]:
        t = _turns.c
        with connection_in(self._store, transaction, "conversation_turns") as conn:
            sizes = conn.execute(
                self._store.select(_turns, t.seq, func.coalesce(func.length(t.turn), 0).label("size"))
                .where(t.conversation_id == conversation_id, t.seq >= seq)
                .order_by(t.seq)
                .limit(limit)
            ).all()
            last, total = seq - 1, 0
            for row in sizes:
                if total and total + row.size > max_bytes:
                    break
                last, total = row.seq, total + row.size
            rows = conn.execute(
                self._store.select(_turns, t.seq, t.wake_id, t.call_ids, t.turn, t.compacted_at)
                .where(t.conversation_id == conversation_id, t.seq >= seq, t.seq <= last)
                .order_by(t.seq)
            ).all()
        return [
            KeptTurn(row.seq, row.wake_id, json.loads(row.call_ids), row.turn, row.compacted_at is not None)
            for row in rows
        ]

    def turns_calling(self, conversation_ids: Collection[str]) -> dict[CallPlace, int]:
        t = _turns.c
        found: dict[CallPlace, int] = {}
        with self._store.read("turns_calling") as conn:
            for batch in id_batches(sorted(conversation_ids)):
                calling = self._store.select(_turns, t.conversation_id, t.seq, t.call_ids).where(
                    t.conversation_id.in_(batch), t.call_ids != "[]"
                )
                for row in conn.execute(calling):
                    found.update({(row.conversation_id, call_id): row.seq for call_id in json.loads(row.call_ids)})
        return found


def _in_sight(sight: ConversationSight) -> ColumnElement[bool]:
    c = _conversations.c
    if sight.projects is None:
        return true()
    readable = c.area_project_id.in_(sorted(sight.projects))
    own = sight.own
    if own is None:
        return readable
    mine = [c.sentinel_id == own.seat.sentinel_id, c.project_id.is_not_distinct_from(own.seat.project_id)]
    if own.project_id is not None:
        mine.append(c.area_project_id == own.project_id)
    return or_(readable, and_(*mine))


_turns_conform: type[IKeepTurns] = SentinelTurnStore
_records_conform: type[IReadConversationRecords] = ConversationRecordStore
