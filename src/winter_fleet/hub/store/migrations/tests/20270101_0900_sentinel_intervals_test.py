"""The sentinel intervals revision: one empty table that keeps one row per seat; a rerun changes nothing; the downgrade
drops only what the upgrade added; and a run in either direction stopped after any step reruns to the unbroken end."""

from __future__ import annotations

import importlib
from collections.abc import Generator
from itertools import islice
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy.exc import IntegrityError

from tests.support.migrations.store_backends import MigratedHub

pytestmark = pytest.mark.component

_PARENT = "20261231_1000_sentinel_conversations"
_REVISION = "20270101_0900_sentinel_intervals"
_MODULE = importlib.import_module(f"winter_fleet.hub.store.migrations.versions.{_REVISION}")
_TABLE = "sentinel_intervals"
_INDEXES = {
    "ix_sentinel_intervals_tenant_sentinel": ["tenant_id", "sentinel_id"],
    "uq_sentinel_intervals_tenant_seat": ["tenant_id", "sentinel_id"],
    "uq_sentinel_intervals_project_seat": ["tenant_id", "sentinel_id", "project_id"],
}
#: The table and its indexes.
_STEPS = 1 + len(_INDEXES)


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


def test_the_upgrade_adds_an_empty_table(migrated_hub: MigratedHub) -> None:
    runner, engine = migrated_hub(_PARENT)

    runner.upgrade(_REVISION)

    assert _shape(engine)[_TABLE][1] == _INDEXES
    with engine.connect() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(sa.table(_TABLE))).scalar_one() == 0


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


def _insert(conn: sa.Connection, table: str, **values: object) -> None:
    columns = ", ".join(values)
    params = ", ".join(f":{name}" for name in values)
    conn.execute(sa.text(f"INSERT INTO {table} ({columns}) VALUES ({params})"), values)


def test_a_seat_keeps_one_row(migrated_hub: MigratedHub) -> None:
    _, engine = migrated_hub(_REVISION)
    at = "2027-01-01 10:00:00"
    with engine.begin() as conn:
        _insert(conn, "tenants", tenant_id="a", name="a", created_at=at, created_by="operator")
        _insert(conn, "sentinels", sentinel_id="s1", tenant_id="a", name="gardener", created_at=at)
        seat = {"tenant_id": "a", "sentinel_id": "s1", "last_due": at}
        _insert(conn, _TABLE, **seat)
        with pytest.raises(IntegrityError), conn.begin_nested():
            _insert(conn, _TABLE, **seat)
