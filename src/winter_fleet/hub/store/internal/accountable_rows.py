"""The ``accountable_facts`` insert every write that gives a record a person calls on its own connection.

A write that inserts a chunk or a cadence calls :func:`insert_accountable` itself, in its own transaction, and
``tests/support/accountable_census.py`` fails one that does not."""

from __future__ import annotations

from sqlalchemy import Connection

from winter_fleet.hub.domain.accountability.model import Accountable
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.scoped import statements_of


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
