"""One lease per tenant and name, accessed with the name locked, but for the advisory bulk read."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import and_

from winter_fleet.foundation.store.batching import id_batches
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction
from winter_fleet.hub.domain.leases.model import INamedLeaseRepository, NamedLease, lease_lock
from winter_fleet.hub.store.schema import named_leases
from winter_fleet.hub.store.scoped import ScopedConnections, statements_of
from winter_fleet.hub.store.transactions import connection_for


class NamedLeaseStore(INamedLeaseRepository):
    def __init__(self, store: ScopedConnections) -> None:
        self._store = store

    def get(self, name: str, *, transaction: LockedTransaction) -> NamedLease | None:
        conn = connection_for(self._store, transaction, key=lease_lock(name))
        row = conn.execute(statements_of(conn).select(named_leases).where(named_leases.c.name == name)).one_or_none()
        return None if row is None else NamedLease(name, row.holder, row.version, row.expires_at)

    def list_held(self, names: Sequence[str], now: datetime) -> frozenset[str]:
        found: set[str] = set()
        held = and_(named_leases.c.holder.is_not(None), named_leases.c.expires_at > now)
        with self._store.read("list_held_leases") as conn:
            for batch in id_batches(names):
                query = self._store.select(named_leases, named_leases.c.name).where(
                    named_leases.c.name.in_(batch), held
                )
                found.update(conn.scalars(query))
        return frozenset(found)

    def save(self, lease: NamedLease, *, transaction: LockedTransaction) -> None:
        conn = connection_for(self._store, transaction, key=lease_lock(lease.name))
        statements = statements_of(conn)
        values = {"holder": lease.holder, "version": lease.version, "expires_at": lease.expires_at}
        updated = conn.execute(statements.update(named_leases).where(named_leases.c.name == lease.name).values(values))
        if not updated.rowcount:
            conn.execute(statements.insert(named_leases).values(name=lease.name, **values))
