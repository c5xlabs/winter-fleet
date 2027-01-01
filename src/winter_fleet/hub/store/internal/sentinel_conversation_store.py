"""SQLAlchemy adapter for sentinels' conversations and runners' failed starts (package-private).

Instants arrive already stamped (``bzh:injected-clock``)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, Row, and_

from winter_fleet.foundation.sentinels import ConversationEnd
from winter_fleet.foundation.unrecognized import open_member
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction, ReadTransaction
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.domain.sentinels.conversations import Conversation, IWriteConversationRepository, StartFailure
from winter_fleet.hub.domain.sentinels.wakes import Seat
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.store.transactions import connection_for, connection_in

_conversations = s.sentinel_conversations
_failures = s.sentinel_start_failures


class SentinelConversationStore:
    """Read-write adapter over ``sentinel_conversations`` and ``sentinel_start_failures``."""

    def __init__(self, store: ScopedConnections) -> None:
        self._store = store

    # --- reads ----------------------------------------------------------

    def get(self, conversation_id: str, *, transaction: ReadTransaction | None = None) -> Conversation | None:
        with connection_in(self._store, transaction, "get_conversation") as conn:
            row = conn.execute(
                self._store.select(_conversations).where(_conversations.c.conversation_id == conversation_id)
            ).one_or_none()
        return None if row is None else conversation_of(row)

    def list_open(
        self, sentinel_id: str | None = None, *, transaction: ReadTransaction | None = None
    ) -> list[Conversation]:
        query = self._store.select(_conversations).where(_conversations.c.ended_at.is_(None))
        if sentinel_id is not None:
            query = query.where(_conversations.c.sentinel_id == sentinel_id)
        ordered = query.order_by(_conversations.c.opened_at, _conversations.c.conversation_id)
        with connection_in(self._store, transaction, "list_open_conversations") as conn:
            return [conversation_of(row) for row in conn.execute(ordered)]

    def open_at(self, seat: Seat, *, transaction: ReadTransaction) -> Conversation | None:
        with connection_in(self._store, transaction, "open_conversation_at") as conn:
            row = conn.execute(
                self._store.select(_conversations).where(
                    _conversations.c.sentinel_id == seat.sentinel_id,
                    _conversations.c.project_id.is_not_distinct_from(seat.project_id),
                    _conversations.c.ended_at.is_(None),
                )
            ).one_or_none()
        return None if row is None else conversation_of(row)

    def failures(self, runner_id: str, *, transaction: ReadTransaction | None = None) -> Mapping[Seat, StartFailure]:
        with connection_in(self._store, transaction, "sentinel_start_failures") as conn:
            rows = conn.execute(self._store.select(_failures).where(_failures.c.runner_id == runner_id)).all()
        return {_seat(row): StartFailure(_seat(row), row.failures, row.detail, row.retry_at) for row in rows}

    # --- writes -----------------------------------------------------------

    def open(self, conversation: Conversation, *, token_hash: str, transaction: LockedTransaction) -> None:
        connection_for(self._store, transaction).execute(
            self._store.insert(_conversations).values(
                conversation_id=conversation.conversation_id,
                sentinel_id=conversation.seat.sentinel_id,
                project_id=conversation.seat.project_id,
                definition_version=conversation.definition_version,
                area_project_id=conversation.area_project_id,
                runner_id=conversation.runner_id,
                lease_version=conversation.lease_version,
                token_hash=token_hash,
                opened_at=conversation.opened_at,
            )
        )

    def widen(self, conversation_id: str, *, transaction: LockedTransaction) -> None:
        connection_for(self._store, transaction).execute(
            self._store.update(_conversations)
            .where(_conversations.c.conversation_id == conversation_id)
            .values(area_project_id=None)
        )

    def end(
        self,
        conversation_id: str,
        *,
        cause: ConversationEnd,
        detail: str | None,
        at: datetime,
        transaction: LockedTransaction,
    ) -> None:
        connection_for(self._store, transaction).execute(
            self._store.update(_conversations)
            .where(_conversations.c.conversation_id == conversation_id)
            .values(ended_at=at, end_cause=cause.value, detail=detail)
        )

    def record_failure(self, runner_id: str, failure: StartFailure, *, transaction: LockedTransaction) -> None:
        self.clear_failure(runner_id, failure.seat, transaction=transaction)
        connection_for(self._store, transaction).execute(
            self._store.insert(_failures).values(
                runner_id=runner_id,
                sentinel_id=failure.seat.sentinel_id,
                project_id=failure.seat.project_id,
                failures=failure.failures,
                detail=failure.detail,
                retry_at=failure.retry_at,
            )
        )

    def clear_failure(self, runner_id: str, seat: Seat, *, transaction: LockedTransaction) -> None:
        connection_for(self._store, transaction).execute(
            self._store.delete(_failures).where(_failures.c.runner_id == runner_id, _at(seat))
        )

    def forget_failures(self, sentinel_id: str, *, transaction: LockedTransaction) -> None:
        connection_for(self._store, transaction).execute(
            self._store.delete(_failures).where(_failures.c.sentinel_id == sentinel_id)
        )


def _at(seat: Seat) -> ColumnElement[bool]:
    return and_(
        _failures.c.sentinel_id == seat.sentinel_id, _failures.c.project_id.is_not_distinct_from(seat.project_id)
    )


def _seat(row: Row[Any]) -> Seat:
    return Seat(row.sentinel_id, None if row.project_id is None else ProjectId(row.project_id))


def conversation_of(row: Row[Any]) -> Conversation:
    return Conversation(
        conversation_id=row.conversation_id,
        seat=_seat(row),
        definition_version=row.definition_version,
        area_project_id=None if row.area_project_id is None else ProjectId(row.area_project_id),
        runner_id=row.runner_id,
        lease_version=row.lease_version,
        opened_at=row.opened_at,
        ended_at=row.ended_at,
        end_cause=None if row.end_cause is None else open_member(ConversationEnd, row.end_cause),
        context_tokens=row.context_tokens,
    )


_conversations_conform: type[IWriteConversationRepository] = SentinelConversationStore
