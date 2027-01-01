"""SQLAlchemy adapter for the interval seam (package-private).

An interval is its sentinel's row in ``sentinel_wake_kinds``; ``sentinel_intervals`` keeps when each seat's last fell
due. Instants arrive already stamped (``bzh:injected-clock``)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Row

from winter_fleet.foundation.store.batching import id_batches
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction, ReadTransaction
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.domain.sentinels.intervals import Interval, IWriteIntervalRepository
from winter_fleet.hub.domain.sentinels.wakes import Seat, WakeKind
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.store.transactions import connection_for, connection_in

_kinds = s.sentinel_wake_kinds
_intervals = s.sentinel_intervals


class SentinelIntervalStore:
    """Read-write adapter over ``sentinel_intervals``, and the intervals definitions list."""

    def __init__(self, store: ScopedConnections) -> None:
        self._store = store

    def list_live(self) -> list[Interval]:
        with self._store.read("list_sentinel_intervals") as conn:
            rows = conn.execute(
                self._store.select(_kinds)
                .where(_kinds.c.kind == WakeKind.INTERVAL.value)
                .order_by(_kinds.c.sentinel_id)
            ).all()
        return [_interval(row) for row in rows]

    def get(self, sentinel_id: str, *, transaction: ReadTransaction | None = None) -> Interval | None:
        with connection_in(self._store, transaction, "get_sentinel_interval") as conn:
            row = conn.execute(
                self._store.select(_kinds).where(
                    _kinds.c.sentinel_id == sentinel_id, _kinds.c.kind == WakeKind.INTERVAL.value
                )
            ).one_or_none()
        return None if row is None else _interval(row)

    def last_due(
        self, sentinel_ids: Sequence[str], *, transaction: ReadTransaction | None = None
    ) -> Mapping[Seat, datetime]:
        found: dict[Seat, datetime] = {}
        with connection_in(self._store, transaction, "sentinel_intervals_last_due") as conn:
            for batch in id_batches(sentinel_ids):
                for row in conn.execute(self._store.select(_intervals).where(_intervals.c.sentinel_id.in_(batch))):
                    project_id = None if row.project_id is None else ProjectId(row.project_id)
                    found[Seat(row.sentinel_id, project_id)] = row.last_due
        return found

    def record_due(self, seat: Seat, due: datetime, *, transaction: LockedTransaction) -> None:
        conn = connection_for(self._store, transaction)
        moved = conn.execute(
            self._store.update(_intervals)
            .where(
                _intervals.c.sentinel_id == seat.sentinel_id,
                _intervals.c.project_id.is_not_distinct_from(seat.project_id),
            )
            .values(last_due=due)
        )
        if moved.rowcount == 0:
            conn.execute(
                self._store.insert(_intervals).values(
                    sentinel_id=seat.sentinel_id, project_id=seat.project_id, last_due=due
                )
            )


def _interval(row: Row[Any]) -> Interval:
    return Interval(row.sentinel_id, row.every_minutes, row.defined_at)


_intervals_conform: type[IWriteIntervalRepository] = SentinelIntervalStore
