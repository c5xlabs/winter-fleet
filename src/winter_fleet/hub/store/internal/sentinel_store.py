"""SQLAlchemy adapter for the sentinel seam (package-private).

A definition change appends a version, and the newest is in force; standing is the newest ``sentinel_standing_facts``
row. ``sentinel_wake_kinds`` repeats what the newest version wakes on, so an event finds its sentinels in SQL. Instants
arrive already stamped (``bzh:injected-clock``)."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, Row, Select

from winter_fleet.foundation.store.batching import id_batches
from winter_fleet.foundation.unrecognized import open_member
from winter_fleet.hub.auth.automation import IdentityUse, IReadIdentityUses
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction, ReadTransaction
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.domain.sentinels.definition import SentinelDefinition, document, parse
from winter_fleet.hub.domain.sentinels.model import (
    SENTINEL,
    Active,
    ActsAs,
    PauseCause,
    Paused,
    Sentinel,
    Standing,
)
from winter_fleet.hub.domain.sentinels.ports import IWriteSentinelRepository
from winter_fleet.hub.domain.sentinels.wakes import WakeKind
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.errors import HubStoreConnections
from winter_fleet.hub.store.internal.newest_fact import newest_fact_select
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.store.transactions import connection_for, connection_in
from winter_fleet.hub.tenancy import StoreScope, TenantId

_sentinels = s.sentinels
_definitions = s.sentinel_definitions
_kinds = s.sentinel_wake_kinds
_standing = s.sentinel_standing_facts
_identities = s.automation_identities

#: Who set a standing that no person did.
_HUB = "hub"


class SentinelStore:
    """Read-write adapter over ``sentinels`` and what hangs from it, but its wakes."""

    def __init__(self, store: ScopedConnections) -> None:
        self._store = store

    # --- reads ----------------------------------------------------------

    def list_live(self, *, transaction: ReadTransaction | None = None) -> list[Sentinel]:
        with connection_in(self._store, transaction, "list_live_sentinels") as conn:
            return self._read(conn, self._newest().where(_sentinels.c.removed_at.is_(None)))

    def get(self, sentinel_id: str, *, transaction: ReadTransaction | None = None) -> Sentinel | None:
        with connection_in(self._store, transaction, "get_sentinel") as conn:
            return next(iter(self._read(conn, self._newest().where(_sentinels.c.sentinel_id == sentinel_id))), None)

    def get_many(self, sentinel_ids: Sequence[str]) -> Mapping[str, Sentinel]:
        found: dict[str, Sentinel] = {}
        with self._store.read("get_sentinels") as conn:
            for batch in id_batches(sentinel_ids):
                read = self._read(conn, self._newest().where(_sentinels.c.sentinel_id.in_(batch)))
                found.update({each.sentinel_id: each for each in read})
        return found

    def definition_at(self, sentinel_id: str, version: int, *, transaction: ReadTransaction) -> SentinelDefinition:
        with connection_in(self._store, transaction, "get_sentinel_definition") as conn:
            stored = conn.execute(
                self._store.select(_definitions, _definitions.c.document).where(
                    _definitions.c.sentinel_id == sentinel_id, _definitions.c.version == version
                )
            ).scalar_one()
        return _definition(sentinel_id, stored)

    def get_live_by_name(self, name: str, *, transaction: ReadTransaction | None = None) -> Sentinel | None:
        with connection_in(self._store, transaction, "get_live_sentinel_by_name") as conn:
            named = self._newest().where(_sentinels.c.name == name, _sentinels.c.removed_at.is_(None))
            return next(iter(self._read(conn, named)), None)

    def _newest(self) -> Select[Any]:
        """Each sentinel with its newest definition and the identity that one acts as, by name."""
        d = _definitions.c
        rival = _definitions.alias("later")
        joined = self._store.scope_join(
            self._store.scope_join(_sentinels, _definitions, d.sentinel_id == _sentinels.c.sentinel_id),
            _identities,
            _identities.c.identity_id == d.identity_id,
        )
        later = self._store.exists(rival, rival.c.sentinel_id == d.sentinel_id, rival.c.version > d.version)
        return (
            self._store.select(
                joined,
                _sentinels.c.sentinel_id,
                _sentinels.c.removed_at,
                d.version,
                d.document,
                d.identity_id,
                _identities.c.name.label("identity_name"),
                _identities.c.project_id,
            )
            .where(~later)
            .order_by(_sentinels.c.name, _sentinels.c.sentinel_id)
        )

    def _read(self, conn: Connection, query: Select[Any]) -> list[Sentinel]:
        rows = conn.execute(query).all()
        standing: dict[str, Standing] = {}
        for batch in id_batches([row.sentinel_id for row in rows]):
            facts = newest_fact_select(self._store, _standing, _standing.c.sentinel_id, batch, *_standing.c)
            standing.update({fact.sentinel_id: _standing_of(fact) for fact in conn.execute(facts)})
        return [_sentinel(row, standing.get(row.sentinel_id, Active())) for row in rows]

    # --- writes -----------------------------------------------------------

    def create(self, sentinel: Sentinel, *, at: datetime, by: str, transaction: LockedTransaction) -> None:
        conn = connection_for(self._store, transaction)
        conn.execute(
            self._store.insert(_sentinels).values(
                sentinel_id=sentinel.sentinel_id, name=sentinel.definition.name, created_at=at
            )
        )
        self._write_definition(conn, sentinel, at=at, by=by)

    def redefine(self, sentinel: Sentinel, *, at: datetime, by: str, transaction: LockedTransaction) -> None:
        conn = connection_for(self._store, transaction)
        conn.execute(
            self._store.update(_sentinels)
            .where(_sentinels.c.sentinel_id == sentinel.sentinel_id)
            .values(name=sentinel.definition.name)
        )
        self._write_definition(conn, sentinel, at=at, by=by)

    def _write_definition(self, conn: Connection, sentinel: Sentinel, *, at: datetime, by: str) -> None:
        definition = sentinel.definition
        conn.execute(
            self._store.insert(_definitions).values(
                sentinel_id=sentinel.sentinel_id,
                version=sentinel.version,
                document=json.dumps(document(definition)),
                lifetime_scope=definition.lifetime_scope,
                identity_id=sentinel.acts_as.identity_id,
                set_at=at,
                set_by=by,
            )
        )
        wanted = _wake_kinds(definition)
        of_sentinel = _kinds.c.sentinel_id == sentinel.sentinel_id
        held = {
            row.kind: row.every_minutes
            for row in conn.execute(
                self._store.select(_kinds, _kinds.c.kind, _kinds.c.every_minutes).where(of_sentinel)
            )
        }
        moved = sorted(kind for kind, every in held.items() if (kind, every) not in wanted.items())
        if moved:
            conn.execute(self._store.delete(_kinds).where(of_sentinel, _kinds.c.kind.in_(moved)))
        added = [(kind, every) for kind, every in wanted.items() if (kind, every) not in held.items()]
        if added:
            conn.execute(
                self._store.insert(_kinds),
                [
                    {"sentinel_id": sentinel.sentinel_id, "kind": kind, "every_minutes": every, "defined_at": at}
                    for kind, every in added
                ],
            )

    def record_standing(
        self, sentinel_id: str, standing: Standing, *, at: datetime, by: str | None, transaction: LockedTransaction
    ) -> None:
        paused = isinstance(standing, Paused)
        spent = standing.spent_usd if isinstance(standing, Paused) else None
        connection_for(self._store, transaction).execute(
            self._store.insert(_standing).values(
                sentinel_id=sentinel_id,
                paused=paused,
                cause=str(standing.cause if isinstance(standing, Paused) else PauseCause.OPERATOR),
                detail=None if spent is None else json.dumps({"spent_usd": spent}),
                set_at=at,
                set_by=_HUB if by is None else by,
            )
        )

    def remove(self, sentinel_id: str, *, at: datetime, transaction: LockedTransaction) -> None:
        conn = connection_for(self._store, transaction)
        conn.execute(
            self._store.update(_sentinels).where(_sentinels.c.sentinel_id == sentinel_id).values(removed_at=at)
        )
        for table in (_kinds, s.sentinel_intervals):
            conn.execute(self._store.delete(table).where(table.c.sentinel_id == sentinel_id))


class SentinelUses:
    """Which live sentinels act as an identity, for any tenant, read on a connection of its own."""

    def __init__(self, hub: HubStoreConnections) -> None:
        self._hub = hub

    def uses(self, tenant: TenantId, identity_ids: Sequence[str]) -> Mapping[str, Sequence[IdentityUse]]:
        store = self._hub.scoped(StoreScope(tenant))
        found: dict[str, list[IdentityUse]] = {}
        d = _definitions.c
        rival = _definitions.alias("later")
        joined = store.scope_join(_definitions, _sentinels, _sentinels.c.sentinel_id == d.sentinel_id)
        later = store.exists(rival, rival.c.sentinel_id == d.sentinel_id, rival.c.version > d.version)
        with store.read("sentinels_acting_as") as conn:
            for batch in id_batches(identity_ids):
                for row in conn.execute(
                    store.select(joined, d.identity_id, _sentinels.c.sentinel_id, _sentinels.c.name)
                    .where(d.identity_id.in_(batch), _sentinels.c.removed_at.is_(None), ~later)
                    .order_by(_sentinels.c.name)
                ):
                    found.setdefault(row.identity_id, []).append(IdentityUse(SENTINEL, row.sentinel_id, row.name))
        return found


def _wake_kinds(definition: SentinelDefinition) -> dict[str, int | None]:
    """What ``definition`` wakes on, each event with ``None`` and the interval with its minutes."""
    return dict(
        (item, None) if isinstance(item, str) else (WakeKind.INTERVAL.value, item.minutes) for item in definition.wake
    )


def _definition(sentinel_id: str, stored: str) -> SentinelDefinition:
    definition = parse(json.loads(stored))
    if isinstance(definition, list):
        raise ValueError(f"the stored definition of {sentinel_id} no longer parses: {definition}")
    return definition


def _sentinel(row: Row[Any], standing: Standing) -> Sentinel:
    definition = _definition(row.sentinel_id, row.document)
    project = None if row.project_id is None else ProjectId(row.project_id)
    return Sentinel(
        sentinel_id=row.sentinel_id,
        definition=replace(definition, acts_as=row.identity_name),
        version=row.version,
        standing=standing,
        acts_as=ActsAs(row.identity_id, row.identity_name, project),
        removed_at=row.removed_at,
    )


def _standing_of(row: Row[Any]) -> Standing:
    if not row.paused:
        return Active()
    spent = None if row.detail is None else json.loads(row.detail)["spent_usd"]
    by = None if row.set_by == _HUB else row.set_by
    return Paused(open_member(PauseCause, row.cause), by, row.set_at, spent_usd=spent)


_sentinels_conform: type[IWriteSentinelRepository] = SentinelStore
_sentinel_uses_conform: type[IReadIdentityUses] = SentinelUses
