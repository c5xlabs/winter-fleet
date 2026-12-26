"""Every store write that inserts a chunk or a cadence gives it a person itself: the census
(``tests/support/accountable_census.py``) finds each one under ``src/winter_fleet`` and fails one that leaves a row
answering to nobody."""

from __future__ import annotations

import ast
from textwrap import dedent

import pytest

from tests.support.accountable_census import census, unattributed, writes_of

#: Every write that inserts a chunk or a cadence today; a config file's cadence goes through ``insert_cadence``.
_WRITES = {
    "hub/store/internal/cadence_store.py:insert_cadence",
    "hub/store/internal/chunk_rows.py:insert_chunk_rows",
}


def test_every_write_that_inserts_a_chunk_or_a_cadence_writes_its_person() -> None:
    writes = census()

    assert {w.where for w in writes} == _WRITES
    assert unattributed(writes) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            """
            class Store:
                def mint(self, conn, chunk_id):
                    conn.execute(self._store.insert(s.chunks).values(chunk_id=chunk_id))
            """,
            id="chunk",
        ),
        pytest.param(
            """
            def apply_file(conn, rows):
                conn.execute(statements_of(conn).insert_rows(cadences, rows))
            """,
            id="cadence-from-a-file",
        ),
        pytest.param(
            """
            def copy(conn):
                conn.execute(text("INSERT INTO chunks (chunk_id) VALUES (:c)"))
            """,
            id="sql-text",
        ),
        pytest.param(
            """
            def mint(conn, chunk_id):
                conn.execute(statements_of(conn).insert(s.chunks).values(chunk_id=chunk_id))
                def later():
                    insert_accountable(conn, chunk_id)
            """,
            id="person-in-a-nested-function",
        ),
    ],
)
def test_an_insert_that_writes_no_person_fails(source: str) -> None:
    writes = writes_of(ast.parse(dedent(source)), "hub/store/internal/example.py")

    assert len(writes) == 1
    assert unattributed(writes) == [writes[0].where]


def test_an_insert_that_writes_its_person_passes() -> None:
    source = """
        def mint(conn, chunk_id, person):
            conn.execute(statements_of(conn).insert(s.chunks).values(chunk_id=chunk_id))
            insert_accountable(conn, person)
        """

    assert unattributed(writes_of(ast.parse(dedent(source)), "hub/store/internal/example.py")) == []


def test_an_insert_into_another_table_is_no_mint() -> None:
    source = """
        def note(conn):
            conn.execute(statements_of(conn).insert(s.chunk_stopped).values(chunk_id="ch_1"))
        """

    assert writes_of(ast.parse(dedent(source)), "hub/store/internal/example.py") == []
