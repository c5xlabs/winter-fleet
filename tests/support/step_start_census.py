"""The step-start census: every function under ``src/winter_fleet`` that writes a row ending a chunk's visit — a
route release, a movement off its node (a transition, a migration, a restart), a stop, a completion, a deletion, or a grouping away —
and whether it also ends the visit's ``step_starts`` row with ``end_visit``. :data:`ALLOWED` names the writes that owe
none. ``tests/guards/test_step_start_census.py`` is its only reader."""

from __future__ import annotations

import ast

from tests.support import table_write_census
from tests.support.table_write_census import TableWrite

#: The tables whose every new row ends the chunk's visit.
TABLES = frozenset(
    {
        "route_released",
        "transitions",
        "chunk_migrations",
        "chunk_restarts",
        "chunk_stopped",
        "chunk_completed",
        "chunk_deleted",
        "chunk_grouped",
    }
)

#: ``<module>:<qualified name>`` writers of :data:`TABLES` that owe no ``end_visit`` of their own, each with why.
ALLOWED: dict[str, str] = {
    "hub/store/internal/chunk_movement_store.py:ChunkMovementStore._repin_by_restart": (
        "the migration half of a restart, written inside record_restart, which ends the visit itself"
    ),
}

_OWES = "end_visit"


def writes_of(tree: ast.Module, module: str) -> list[TableWrite]:
    """Every function in ``tree`` (``module`` names it) writing a census table, with whether it ends the visit."""
    return table_write_census.writes_of(tree, module, tables=TABLES, owes=_OWES)


def census() -> list[TableWrite]:
    """Every visit-ending write in the package."""
    return table_write_census.census(tables=TABLES, owes=_OWES)


def unended(writes: list[TableWrite]) -> list[str]:
    """The writes that leave a live row behind: no ``end_visit`` of their own and not in :data:`ALLOWED`."""
    return [w.where for w in writes if not w.pays and w.where not in ALLOWED]
