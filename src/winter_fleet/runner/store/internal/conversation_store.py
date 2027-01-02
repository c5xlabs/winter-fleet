"""SQLAlchemy adapter for the sentinel-conversation repository seam (package-private)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Join, Row, func

from winter_fleet.foundation.instants import as_utc
from winter_fleet.foundation.sentinels import ConversationEnd
from winter_fleet.runner.hub.sentinel_lease import Invocation
from winter_fleet.runner.sentinels.conversations import (
    BufferedInvocation,
    BufferedTurns,
    HeldConversation,
    IWriteConversationRepository,
    OpenedConversation,
    SessionProcess,
)
from winter_fleet.runner.store.schema import sentinel_conversations, sentinel_turn_buffer, usage_facts
from winter_fleet.runner.store.scoped import RunnerStoreConnections

#: The area whose tables this module writes, matched against each table's ``info["owner"]``.
AREA = "sentinels"

#: How long an ended conversation is kept.
CONVERSATION_RETENTION = timedelta(days=30)
#: How long after a conversation ends its hub still takes a turn of it.
TURN_RETENTION = timedelta(days=1)


class ConversationStore:
    """Read-write sentinel-conversation adapter over the runner store engine."""

    def __init__(self, store: RunnerStoreConnections) -> None:
        self._store = store

    def open_conversations(self) -> list[HeldConversation]:
        table = sentinel_conversations
        stmt = (
            self._store.select(table)
            .where(table.c.ended_at.is_(None))
            .order_by(table.c.opened_at, table.c.conversation_id)
        )
        return [_held(row) for row in self._store.all(stmt)]

    def recorded_ids(self) -> list[str]:
        table = sentinel_conversations
        return [row.conversation_id for row in self._store.all(self._store.select(table, table.c.conversation_id))]

    def counted_ids(self) -> list[str]:
        table = sentinel_conversations
        stmt = self._store.select(table, table.c.conversation_id).where(
            table.c.ended_at.is_(None), table.c.end_cause.is_(None), table.c.counts.is_(True)
        )
        return [row.conversation_id for row in self._store.all(stmt)]

    def ids_to_send(self, *, after: str = "", limit: int) -> list[str]:
        of, held = sentinel_turn_buffer.c.conversation_id, sentinel_conversations.c.conversation_id
        turns = self._store.select(sentinel_turn_buffer, of).group_by(of).order_by(of <= after, of)
        runs = self._store.select(self._untaken(), held).group_by(held).order_by(held <= after, held)
        found = {row.conversation_id for query in (turns, runs) for row in self._store.all(query.limit(limit))}
        return sorted(found, key=lambda each: (each <= after, each))[:limit]

    def invocations_to_send(self, conversation_id: str) -> list[BufferedInvocation]:
        held, used = sentinel_conversations.c, usage_facts.c
        query = (
            self._store.select(self._untaken(), held.lease_version, held.wake_id, *used)
            .where(held.conversation_id == conversation_id, held.wake_id.isnot(None))
            .order_by(used.generation)
        )
        return [
            BufferedInvocation(
                lease_version=row.lease_version,
                generation=row.generation,
                invocation=Invocation(
                    # The same each time, so that one sent again counts once.
                    invocation_id=f"{conversation_id}.{row.generation}",
                    wake_id=row.wake_id,
                    model=row.model,
                    input_tokens=row.input_tokens,
                    output_tokens=row.output_tokens,
                    cache_read_tokens=row.cache_read_tokens,
                    cache_create_tokens=row.cache_create_tokens,
                    cost_usd=row.cost_usd,
                    estimated_cost_usd=row.estimated_cost_usd,
                ),
            )
            for row in self._store.all(query)
        ]

    @staticmethod
    def _untaken() -> Join:
        """Each conversation with the usage rows of its runs the hub has not taken."""
        held, used = sentinel_conversations.c, usage_facts.c
        return sa.join(
            sentinel_conversations,
            usage_facts,
            sa.and_(
                used.conversation_id == held.conversation_id,
                used.runner_id == held.runner_id,
                used.generation > held.invocations_taken,
            ),
        )

    def turns_to_send(self, conversation_id: str, *, max_turns: int, max_bytes: int) -> BufferedTurns | None:
        held, buffer = sentinel_conversations, sentinel_turn_buffer
        # The sizes are read first, so turns past the bound are never read into memory.
        sizes = self._store.all(
            self._store.select(buffer, buffer.c.seq, func.length(buffer.c.turn).label("size"))
            .where(buffer.c.conversation_id == conversation_id)
            .order_by(buffer.c.seq)
            .limit(max_turns + 1)
        )
        if not sizes:
            return None
        first, last, total = sizes[0].seq, sizes[0].seq, sizes[0].size
        for row in sizes[1:max_turns]:
            total += row.size
            if row.seq != last + 1 or total > max_bytes:
                break
            last = row.seq
        rows = self._store.all(
            self._store.select(buffer, buffer.c.seq, buffer.c.turn)
            .where(buffer.c.conversation_id == conversation_id, buffer.c.seq.between(first, last))
            .order_by(buffer.c.seq)
        )
        owners = self._store.all(
            self._store.select(held, held.c.lease_version, held.c.context_tokens).where(
                held.c.conversation_id == conversation_id
            )
        )
        if not owners or not rows:
            return None
        (of,) = owners
        return BufferedTurns(
            lease_version=of.lease_version,
            # Another sender may have dropped the first ones since the sizes were read.
            from_seq=rows[0].seq,
            turns=tuple(row.turn for row in rows),
            context_tokens=of.context_tokens if last == sizes[-1].seq else None,
        )

    def open_conversation(self, conversation: OpenedConversation, *, opened_at: datetime) -> None:
        with self._store.begin() as conn:
            conn.execute(
                self._store.insert(sentinel_conversations).values(
                    conversation_id=conversation.conversation_id,
                    sentinel_name=conversation.sentinel_name,
                    project_slug=conversation.project_slug,
                    lease_version=conversation.lease_version,
                    counts=conversation.counts,
                    harness_id=conversation.harness_id,
                    session_id=conversation.session_id,
                    secret_hash=conversation.secret_hash,
                    wake_id=conversation.wake_id,
                    wake_summary=conversation.wake_summary,
                    queued_behind=conversation.queued_behind,
                    turns=0,
                    invocations_taken=0,
                    opened_at=opened_at,
                )
            )

    def record_process(self, conversation_id: str, process: SessionProcess) -> None:
        self._set(conversation_id, pid=process.pid, pgid=process.pgid, process_start_time=process.start_time)

    def record_wake_started(self, conversation_id: str, *, started_at: datetime) -> None:
        self._set(conversation_id, wake_started_at=started_at)

    def record_next_wake(self, conversation_id: str, wake_id: str, *, summary: str, queued_behind: int) -> None:
        self._set(
            conversation_id, wake_id=wake_id, wake_summary=summary, queued_behind=queued_behind, wake_started_at=None
        )

    def record_stopped(self, conversation_id: str, cause: ConversationEnd) -> None:
        self._set(conversation_id, end_cause=cause.value)

    def keep_turns(
        self, conversation_id: str, from_seq: int, turns: Sequence[str], *, context_tokens: int | None
    ) -> None:
        row = sentinel_conversations.c
        kept = {"turns": from_seq + len(turns)} | ({} if context_tokens is None else {"context_tokens": context_tokens})
        with self._store.begin() as conn:
            for seq, turn in enumerate(turns, start=from_seq):
                conn.execute(
                    self._store.insert(sentinel_turn_buffer).values(conversation_id=conversation_id, seq=seq, turn=turn)
                )
            conn.execute(
                self._store.update(sentinel_conversations).where(row.conversation_id == conversation_id).values(**kept)
            )

    def drop_turns(self, conversation_id: str, *, through: int | None = None) -> None:
        buffer = sentinel_turn_buffer
        stmt = self._store.delete(buffer).where(buffer.c.conversation_id == conversation_id)
        with self._store.begin() as conn:
            conn.execute(stmt if through is None else stmt.where(buffer.c.seq <= through))

    def record_invocations_taken(self, conversation_id: str, *, through: int) -> None:
        row = sentinel_conversations.c
        with self._store.begin() as conn:
            conn.execute(
                self._store.update(sentinel_conversations)
                .where(row.conversation_id == conversation_id, row.invocations_taken < through)
                .values(invocations_taken=through)
            )

    def end_conversation(self, conversation_id: str, cause: ConversationEnd, *, ended_at: datetime) -> None:
        self._set(conversation_id, end_cause=cause.value, ended_at=ended_at)

    def prune_conversations(self, *, now: datetime) -> int:
        ended_at, turn_of = sentinel_conversations.c.ended_at, sentinel_turn_buffer.c.conversation_id
        stale = self._store.select(sentinel_conversations, sentinel_conversations.c.conversation_id).where(
            ended_at < now - TURN_RETENTION
        )
        with self._store.begin() as conn:
            dropped = conn.execute(self._store.delete(sentinel_turn_buffer).where(turn_of.in_(stale)))
            ended = conn.execute(
                self._store.delete(sentinel_conversations).where(ended_at < now - CONVERSATION_RETENTION)
            )
        return dropped.rowcount + ended.rowcount

    def _set(self, conversation_id: str, **values: object) -> None:
        """Write one open conversation's ``values``; an ended one is never rewritten."""
        row = sentinel_conversations.c
        with self._store.begin() as conn:
            conn.execute(
                self._store.update(sentinel_conversations)
                .where(row.conversation_id == conversation_id, row.ended_at.is_(None))
                .values(**values)
            )


def _held(row: Row[Any]) -> HeldConversation:
    process = (
        SessionProcess(pid=int(row.pid), pgid=int(row.pgid), start_time=str(row.process_start_time))
        if row.pid is not None
        else None
    )
    return HeldConversation(
        conversation_id=row.conversation_id,
        lease_version=row.lease_version,
        harness_id=row.harness_id,
        session_id=row.session_id,
        process=process,
        wake_id=row.wake_id,
        wake_started_at=as_utc(row.wake_started_at) if row.wake_started_at is not None else None,
        opened_at=as_utc(row.opened_at),
        end_cause=ConversationEnd(row.end_cause) if row.end_cause is not None else None,
        turns=row.turns,
    )


_conversation_store_conforms: type[IWriteConversationRepository] = ConversationStore
