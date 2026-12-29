"""SQLAlchemy adapter for the accountable seam (package-private).

Append-only (``bzh:facts-not-status``): the newest ``accountable_facts`` row per subject is in force. Instants arrive
already stamped (``bzh:injected-clock``)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa

from winter_fleet.foundation.accountable_causes import AccountableCause
from winter_fleet.foundation.store.batching import id_batches
from winter_fleet.foundation.unrecognized import Unrecognized
from winter_fleet.hub.domain.accountability.model import Accountable, Subject
from winter_fleet.hub.domain.accountability.ports import IWriteAccountableRepository
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction, ReadTransaction
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.internal.accountable_rows import insert_accountable
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.store.transactions import connection_for, connection_in

_t = s.accountable_facts


class AccountableStore:
    """Read-write adapter over ``accountable_facts``."""

    def __init__(self, store: ScopedConnections) -> None:
        self._store = store

    def absent_since(
        self, user_ids: Sequence[str], *, transaction: ReadTransaction | None = None
    ) -> dict[str, datetime | None]:
        absent: dict[str, datetime | None] = dict.fromkeys(user_ids)
        m = s.membership_facts.c
        with connection_in(self._store, transaction, "absent_since") as conn:
            for batch in id_batches(sorted(absent)):
                latest = (
                    sa.select(sa.func.max(m.id))
                    .where(m.tenant_id == self._store.scope.tenant, m.user_id.in_(batch))
                    .group_by(m.user_id)
                )
                for row in conn.execute(sa.select(m.user_id, m.role, m.set_at).where(m.id.in_(latest))):
                    if row.role is None:
                        absent[row.user_id] = row.set_at
                    else:
                        del absent[row.user_id]
        return absent

    def history_of(self, subject: Subject, *, transaction: ReadTransaction) -> list[Accountable]:
        statement = (
            self._store.select(_t)
            .where(_t.c.subject_kind == subject.kind, _t.c.subject_id == subject.id)
            .order_by(_t.c.id.desc())
        )
        with connection_in(self._store, transaction, "accountable_history") as conn:
            return [Accountable(subject, row.user_id, _cause(row.cause), row.set_at) for row in conn.execute(statement)]

    def in_force(
        self, kind: str, subject_ids: Sequence[str], *, transaction: ReadTransaction | None = None
    ) -> dict[str, Accountable]:
        found: dict[str, Accountable] = {}
        with connection_in(self._store, transaction, "accountable_in_force") as conn:
            for batch in id_batches(sorted(set(subject_ids))):
                newest = (
                    self._store.select(_t, sa.func.max(_t.c.id).label("id"))
                    .where(_t.c.subject_kind == kind, _t.c.subject_id.in_(batch))
                    .group_by(_t.c.subject_id)
                    .subquery()
                )
                for row in conn.execute(self._store.select(_t).join(newest, _t.c.id == newest.c.id)).all():
                    found[row.subject_id] = Accountable(
                        subject=Subject(row.subject_kind, row.subject_id, row.subject_id),
                        user_id=row.user_id,
                        cause=_cause(row.cause),
                        set_at=row.set_at,
                    )
        return found

    def record(
        self,
        accountable: Accountable,
        *,
        project_id: ProjectId | None,
        act_id: str | None,
        transaction: LockedTransaction,
    ) -> None:
        insert_accountable(connection_for(self._store, transaction), accountable, project_id=project_id, act_id=act_id)


def _cause(name: str) -> AccountableCause | Unrecognized:
    try:
        return AccountableCause(name)
    except ValueError:
        return Unrecognized(name)


_accountables_conform: type[IWriteAccountableRepository] = AccountableStore
