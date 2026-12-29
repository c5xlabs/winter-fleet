"""The ``accountable_facts`` insert every write that gives a record a person calls on its own connection.

A write that inserts a chunk or a cadence calls :func:`insert_accountable` itself, in its own transaction, and
``tests/support/accountable_census.py`` fails one that does not."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import Connection

from winter_fleet.foundation.accountable_causes import AccountableCause
from winter_fleet.hub.domain.accountability.model import UNNAMED_PERSON, Accountable, Subject
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.scoped import ScopedConnections, statements_of


def insert_accountable(
    conn: Connection, accountable: Accountable, *, project_id: str | None, act_id: str | None
) -> None:
    """Append ``accountable``, in force from now on for its subject."""
    conn.execute(
        statements_of(conn)
        .insert(s.accountable_facts)
        .values(
            subject_kind=accountable.subject.kind,
            subject_id=accountable.subject.id,
            project_id=project_id,
            user_id=accountable.user_id,
            cause=str(accountable.cause),
            set_at=accountable.set_at,
            act_id=act_id,
        )
    )


def reassign_carried_over(
    store: ScopedConnections, user_id: str, *, at: datetime, record: Callable[[Subject, str | None], str] | None
) -> None:
    """Move only subjects whose latest fact still marks them as carried over."""
    with store.write("reassign_carried_over") as conn:
        _carry_over(
            conn, store, user_id, at, s.accountable_facts.c.cause == AccountableCause.CARRIED_OVER.value, record
        )


def adopt_operator_work(store: ScopedConnections, user_id: str, *, at: datetime) -> None:
    """Move every subject that still answers to the operator, whatever its newest cause."""
    with store.write("adopt_operator_work") as conn:
        _carry_over(conn, store, user_id, at, s.accountable_facts.c.user_id == UNNAMED_PERSON)


def _carry_over(
    conn: Connection,
    store: ScopedConnections,
    user_id: str,
    at: datetime,
    eligible: sa.ColumnElement[bool],
    record: Callable[[Subject, str | None], str] | None = None,
) -> None:
    facts = s.accountable_facts
    c = facts.c
    newest = store.select(facts, sa.func.max(c.id)).group_by(c.subject_kind, c.subject_id)
    rows = store.select(
        facts,
        c.subject_kind,
        c.subject_id,
        c.project_id,
        sa.literal(user_id),
        sa.literal(AccountableCause.CARRIED_OVER.value),
        sa.literal(at, type_=c.set_at.type),
    ).where(c.id.in_(newest), eligible, c.user_id != user_id)
    if record is not None:
        for row in conn.execute(rows).all():
            subject = Subject(row.subject_kind, row.subject_id, row.subject_id)
            insert_accountable(
                conn,
                Accountable(subject, user_id, AccountableCause.CARRIED_OVER, at),
                project_id=row.project_id,
                act_id=record(subject, row.project_id),
            )
        return
    conn.execute(
        store.insert_from_select(
            facts, ["subject_kind", "subject_id", "project_id", "user_id", "cause", "set_at"], rows
        )
    )
