"""SQLAlchemy adapter for the sentinel-conversation repository seam (package-private)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Row

from winter_fleet.foundation.instants import as_utc
from winter_fleet.foundation.sentinels import ConversationEnd
from winter_fleet.runner.sentinels.conversations import (
    HeldConversation,
    IWriteConversationRepository,
    OpenedConversation,
    SessionProcess,
)
from winter_fleet.runner.store.schema import sentinel_conversations, sentinel_turn_buffer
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
                    opened_at=opened_at,
                )
            )

    def record_process(self, conversation_id: str, process: SessionProcess) -> None:
        self._set(conversation_id, pid=process.pid, pgid=process.pgid, process_start_time=process.start_time)

    def record_wake_started(self, conversation_id: str, *, started_at: datetime) -> None:
        self._set(conversation_id, wake_started_at=started_at)

    def record_stopped(self, conversation_id: str, cause: ConversationEnd) -> None:
        self._set(conversation_id, end_cause=cause.value)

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
    )


_conversation_store_conforms: type[IWriteConversationRepository] = ConversationStore
