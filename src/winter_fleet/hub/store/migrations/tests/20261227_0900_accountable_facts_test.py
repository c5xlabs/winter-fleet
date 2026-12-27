"""The accountable-facts revision: every chunk and cadence, finished ones included, answers to its tenant's person —
the highest role, then the longest unbroken membership, then the lowest id, or ``operator`` with no members; a run
stopped after any step reruns to the unbroken end; and a downgrade then upgrade leaves nothing without a person."""

from __future__ import annotations

import importlib
from collections.abc import Generator
from datetime import datetime, timedelta
from itertools import islice
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext

from tests.support.migrations.store_backends import MigratedHub

pytestmark = pytest.mark.component

_PARENT = "20261226_1000_identities"
_REVISION = "20261227_0900_accountable_facts"
_MODULE = importlib.import_module(f"winter_fleet.hub.store.migrations.versions.{_REVISION}")
_INDEXES = {
    "ix_accountable_facts_tenant_subject": ["tenant_id", "subject_kind", "subject_id", "id"],
    "ix_accountable_facts_tenant_user": ["tenant_id", "user_id", "id"],
}
_T0 = datetime(2026, 7, 1)
_CHUNKS = 3

#: Each seeded tenant's membership facts, oldest first — who, role (``None`` leaves), minute — and its person.
_TENANTS: dict[str, tuple[list[tuple[str, str | None, int]], str]] = {
    "role": ([("usr_a", "guest", 1), ("usr_b", "contributor", 2), ("usr_c", "admin", 3)], "usr_c"),
    "contributor": ([("usr_a", "guest", 1), ("usr_b", "contributor", 2)], "usr_b"),
    "longest": ([("usr_a", "admin", 2), ("usr_b", "admin", 1)], "usr_b"),
    "broken": ([("usr_a", "admin", 1), ("usr_a", None, 2), ("usr_b", "admin", 3), ("usr_a", "admin", 4)], "usr_b"),
    "changed": ([("usr_b", "guest", 1), ("usr_a", "admin", 2), ("usr_b", "admin", 3)], "usr_b"),
    "tied": ([("usr_b", "admin", 1), ("usr_a", "admin", 1)], "usr_a"),
    "left": ([("usr_a", "admin", 1), ("usr_a", None, 2), ("usr_b", "guest", 3)], "usr_b"),
    "nobody": ([], "operator"),
    "everyone-left": ([("usr_a", "admin", 1), ("usr_a", None, 2)], "operator"),
}


def _at(minute: int) -> datetime:
    return _T0 + timedelta(minutes=minute)


def _seed(engine: sa.Engine) -> None:
    """Every tenant of :data:`_TENANTS` with its members, a project, chunks — the first finished — and a cadence."""
    meta = sa.MetaData()
    names = ("tenants", "users", "membership_facts", "projects", "graphs", "chunks", "chunk_completed", "cadences")
    with engine.begin() as conn:
        meta.reflect(conn, only=names)

        def add(table: str, **values: object) -> None:
            known = meta.tables[table].c
            conn.execute(meta.tables[table].insert().values({k: v for k, v in values.items() if k in known}))

        for user in ("usr_a", "usr_b", "usr_c"):
            add("users", id=user, username=user, display_name=user, created_at=_T0)
        for name, (facts, _) in _TENANTS.items():
            own: dict[str, Any] = {"tenant_id": f"ten_{name}", "project_id": f"proj_{name}", "created_at": _T0}
            add("tenants", **own, name=name, created_by="hub")
            for user, role, minute in facts:
                add("membership_facts", **own, user_id=user, role=role, set_at=_at(minute), set_by="hub")
            add("projects", **own, slug=name, name=name, description="", revision=1, color="blue")
            graph = f"gr_{name}"
            add("graphs", **own, graph_id=graph, name="g", entry_node_id="nd_1", definition_yaml="")
            for n in range(_CHUNKS):
                add("chunks", **own, chunk_id=f"ch_{name}_{n}", graph_id=graph, minted_at=_at(n))
            add("chunk_completed", **own, chunk_id=f"ch_{name}_0", completed_at=_at(9), completed_by="hub")
            add("cadences", **own, cadence_id=f"cad_{name}", slug="c", name="c", revision=1)


def _facts(engine: sa.Engine) -> list[tuple[Any, ...]]:
    """Every accountable fact but its row id, in subject order."""
    with engine.connect() as conn:
        rows = conn.execute(
            sa.text(
                "SELECT tenant_id, subject_kind, subject_id, project_id, user_id, cause, act_id"
                " FROM accountable_facts ORDER BY tenant_id, subject_kind, subject_id"
            )
        )
        return [tuple(row) for row in rows]


def _carried_over() -> list[tuple[Any, ...]]:
    return sorted(
        (f"ten_{name}", kind, subject, f"proj_{name}", person, "carried-over", None)
        for name, (_, person) in _TENANTS.items()
        for kind, subject in [("cadence", f"cad_{name}"), *(("chunk", f"ch_{name}_{n}") for n in range(_CHUNKS))]
    )


def _shape(engine: sa.Engine) -> dict[str, Any]:
    inspector = sa.inspect(engine)
    return {
        table: (
            sorted((str(c["name"]), bool(c["nullable"])) for c in inspector.get_columns(table)),
            {str(i["name"]): i["column_names"] for i in inspector.get_indexes(table)},
        )
        for table in sorted(inspector.get_table_names())
    }


def _stop_after(engine: sa.Engine, steps: int, *, up: bool) -> int:
    """Run ``steps`` steps of the revision in one direction, committing each, then stop; returns how many ran."""
    with engine.connect() as conn:
        ops = Operations(MigrationContext.configure(conn))
        run: Generator[str] = _MODULE._up(ops) if up else _MODULE._down(ops)
        ran = 0
        for _ in islice(run, steps):
            conn.commit()
            ran += 1
        conn.commit()
        run.close()
    return ran


def test_every_chunk_and_cadence_answers_to_its_tenants_person(migrated_hub: MigratedHub) -> None:
    runner, engine = migrated_hub(_PARENT)
    _seed(engine)

    runner.upgrade(_REVISION)

    assert _shape(engine)["accountable_facts"][1] == _INDEXES
    assert sorted(_facts(engine)) == _carried_over()
    with engine.connect() as conn:
        off = conn.execute(
            sa.text(
                "SELECT COUNT(*) FROM accountable_facts a JOIN chunks c ON c.chunk_id = a.subject_id"
                " WHERE a.set_at <> c.minted_at"
            )
        )
        assert off.scalar_one() == 0


def test_a_store_with_nothing_to_carry_over_gets_an_empty_table(migrated_hub: MigratedHub) -> None:
    runner, engine = migrated_hub(_PARENT)

    runner.upgrade(_REVISION)

    assert _facts(engine) == []


def test_an_upgrade_stopped_after_any_step_reruns_to_the_unbroken_end(
    migrated_hub: MigratedHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Batches smaller than one kind's rows, so a stop falls inside each backfill too.
    monkeypatch.setattr(_MODULE, "_BATCH", 10)
    runner, engine = migrated_hub(_PARENT)
    before = _shape(engine)
    _seed(engine)
    runner.upgrade(_REVISION)
    upgraded = _shape(engine)
    runner.downgrade(_PARENT)
    assert _shape(engine) == before
    steps = _stop_after(engine, 100, up=True)
    assert steps == 1 + len(_INDEXES) + 3 + 1  # the table, its indexes, 27 chunks in tens, 9 cadences
    runner.upgrade(_REVISION)
    runner.downgrade(_PARENT)

    for stopped_after in range(steps + 1):
        assert _stop_after(engine, stopped_after, up=True) == stopped_after
        runner.upgrade(_REVISION)
        assert _shape(engine) == upgraded, stopped_after
        assert sorted(_facts(engine)) == _carried_over(), stopped_after
        runner.downgrade(_PARENT)
        assert _shape(engine) == before, stopped_after


def test_a_downgrade_stopped_after_any_step_then_an_upgrade_leaves_nothing_without_a_person(
    migrated_hub: MigratedHub,
) -> None:
    runner, engine = migrated_hub(_PARENT)
    _seed(engine)
    runner.upgrade(_REVISION)

    for stopped_after in range(len(_INDEXES) + 2):
        assert _stop_after(engine, stopped_after, up=False) == stopped_after
        runner.downgrade(_PARENT)
        runner.upgrade(_REVISION)
        assert sorted(_facts(engine)) == _carried_over(), stopped_after
