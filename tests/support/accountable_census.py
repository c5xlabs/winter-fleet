"""The accountable census: every function under ``src/winter_fleet`` that inserts a ``chunks`` or ``cadences`` row — a
cadence a config file creates included — and whether it also writes the person the row answers to with
``insert_accountable``. ``tests/guards/test_accountable_census.py`` is its only reader."""

from __future__ import annotations

import ast

from tests.support import table_write_census
from tests.support.table_write_census import TableWrite

#: The tables whose every new row answers to a person from its first commit.
TABLES = frozenset({"chunks", "cadences"})

_OWES = "insert_accountable"


def writes_of(tree: ast.Module, module: str) -> list[TableWrite]:
    """Every function in ``tree`` (``module`` names it) inserting a chunk or a cadence, with whether it writes the
    person."""
    return table_write_census.writes_of(tree, module, tables=TABLES, owes=_OWES)


def census() -> list[TableWrite]:
    """Every insert of a chunk or a cadence in the package."""
    return table_write_census.census(tables=TABLES, owes=_OWES)


def unattributed(writes: list[TableWrite]) -> list[str]:
    """The inserts that leave a row answering to nobody."""
    return [w.where for w in writes if not w.pays]
