"""The sentinel spending revision: one empty table with its index, and one nullable column; a rerun changes nothing; the
downgrade drops only what the upgrade added; and a run in either direction stopped after any step reruns to the
unbroken end."""

from __future__ import annotations

import importlib
from collections.abc import Generator
from itertools import islice
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext

from tests.support.migrations.store_backends import MigratedHub

pytestmark = pytest.mark.component

_PARENT = "20270101_1000_sentinel_notes"
_REVISION = "20270102_0900_sentinel_spending"
_MODULE = importlib.import_module(f"winter_fleet.hub.store.migrations.versions.{_REVISION}")
#: The column, the table, and its index.
_STEPS = 3


def _shape(engine: sa.Engine) -> dict[str, Any]:
    inspector = sa.inspect(engine)
    return {
        table: (
            sorted((str(c["name"]), bool(c["nullable"])) for c in inspector.get_columns(table)),
            {str(i["name"]): i["column_names"] for i in inspector.get_indexes(table)},
        )
        for table in sorted(inspector.get_table_names())
    }


def _restamp(engine: sa.Engine, revision: str) -> None:
    with engine.begin() as conn:
        conn.execute(sa.text(f"UPDATE alembic_version SET version_num = '{revision}'"))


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


def test_the_upgrade_adds_an_empty_table_and_a_nullable_column(migrated_hub: MigratedHub) -> None:
    runner, engine = migrated_hub(_PARENT)

    runner.upgrade(_REVISION)

    shape = _shape(engine)
    assert shape["sentinel_invocations"][1] == {"ix_sentinel_invocations_tenant_ended_at": ["tenant_id", "ended_at"]}
    assert {("cost_usd", True), ("estimated_cost_usd", True)} <= set(shape["sentinel_invocations"][0])
    assert ("compacted_at", True) in shape["sentinel_turns"][0]
    with engine.connect() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(sa.table("sentinel_invocations"))).scalar_one() == 0


def test_a_rerun_over_an_upgraded_store_changes_nothing(migrated_hub: MigratedHub) -> None:
    runner, engine = migrated_hub(_PARENT)
    runner.upgrade(_REVISION)
    upgraded = _shape(engine)
    _restamp(engine, _PARENT)

    runner.upgrade(_REVISION)

    assert _shape(engine) == upgraded


def test_a_run_either_way_stopped_after_any_step_reruns_to_the_unbroken_end(migrated_hub: MigratedHub) -> None:
    runner, engine = migrated_hub(_PARENT)
    before = _shape(engine)
    runner.upgrade(_REVISION)
    upgraded = _shape(engine)
    runner.downgrade(_PARENT)
    assert _shape(engine) == before

    for stopped_after in range(_STEPS + 1):
        assert _stop_after(engine, stopped_after, up=True) == stopped_after
        runner.upgrade(_REVISION)
        assert _shape(engine) == upgraded, stopped_after
        assert _stop_after(engine, stopped_after, up=False) == stopped_after
        runner.downgrade(_PARENT)
        assert _shape(engine) == before, stopped_after
