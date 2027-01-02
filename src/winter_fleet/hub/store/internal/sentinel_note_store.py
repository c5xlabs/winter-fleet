"""SQLAlchemy adapter for the notes of sentinels' seats (package-private). Instants arrive already stamped
(``bzh:injected-clock``)."""

from __future__ import annotations

from sqlalchemy import ColumnElement, and_

from winter_fleet.hub.domain.kernel.transactions import LockedTransaction, ReadTransaction
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.domain.sentinels.notes import IWriteNotesRepository, Notes
from winter_fleet.hub.domain.sentinels.wakes import Seat
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.internal.sentinel_rows import seat_of
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.store.transactions import connection_for, connection_in

_notes = s.sentinel_notes
_wakes = s.sentinel_wakes


class SentinelNoteStore:
    """Read-write adapter over ``sentinel_notes``, never changing a row, and over what a wake holds until it closes."""

    def __init__(self, store: ScopedConnections) -> None:
        self._store = store

    def standing(self, seat: Seat, *, transaction: ReadTransaction | None = None) -> Notes | None:
        newest = self._store.select(_notes).where(_at(seat)).order_by(_notes.c.revision.desc()).limit(1)
        with connection_in(self._store, transaction, "standing_notes") as conn:
            row = conn.execute(newest).one_or_none()
        if row is None:
            return None
        return Notes(
            seat=seat_of(row),
            text=row.text,
            revision=row.revision,
            area_project_id=None if row.area_project_id is None else ProjectId(row.area_project_id),
            set_at=row.set_at,
            set_by=row.set_by,
            wake_id=row.wake_id,
        )

    def corrected_since(self, seat: Seat, revision: int, *, transaction: ReadTransaction) -> bool:
        later = (
            self._store.select(_notes, _notes.c.revision)
            .where(_at(seat), _notes.c.revision > revision, _notes.c.set_by.is_not(None))
            .limit(1)
        )
        with connection_in(self._store, transaction, "notes_corrected_since") as conn:
            return conn.scalar(later) is not None

    def saved_in(self, wake_id: str, *, transaction: ReadTransaction) -> str | None:
        with connection_in(self._store, transaction, "notes_saved_in_wake") as conn:
            return conn.scalar(self._store.select(_wakes, _wakes.c.pending_notes).where(_wakes.c.wake_id == wake_id))

    def append(self, notes: Notes, *, transaction: LockedTransaction) -> None:
        connection_for(self._store, transaction).execute(
            self._store.insert(_notes).values(
                sentinel_id=notes.seat.sentinel_id,
                project_id=notes.seat.project_id,
                text=notes.text,
                revision=notes.revision,
                area_project_id=notes.area_project_id,
                set_at=notes.set_at,
                set_by=notes.set_by,
                wake_id=notes.wake_id,
            )
        )

    def save_in(self, wake_id: str, text: str, *, transaction: LockedTransaction) -> None:
        connection_for(self._store, transaction).execute(
            self._store.update(_wakes).where(_wakes.c.wake_id == wake_id).values(pending_notes=text)
        )


def _at(seat: Seat) -> ColumnElement[bool]:
    """The rows of ``seat``, its null project spelled as the index of the tenant's seats is."""
    c = _notes.c
    project = c.project_id.is_(None) if seat.project_id is None else c.project_id == seat.project_id
    return and_(c.sentinel_id == seat.sentinel_id, project)


_notes_conform: type[IWriteNotesRepository] = SentinelNoteStore
