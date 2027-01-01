"""The sentinel turns revision: one empty table with its indexes, and three nullable columns; a rerun changes nothing;
the downgrade drops only what the upgrade added; and a run in either direction stopped after any step reruns to the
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

_PARENT = "20261231_1000_sentinel_conversations"
_REVISION = "20270101_0900_sentinel_turns"
_MODULE = importlib.import_module(f"winter_fleet.hub.store.migrations.versions.{_REVISION}")
_INDEXES = {
    "ix_sentinel_turns_tenant_conversation": ["tenant_id", "conversation_id", "seq"],
    "ix_sentinel_turns_tenant_runner_received_at": ["tenant_id", "runner_id", "received_at"],
}
#: The three columns, the table, and its indexes.
_STEPS = 4 + len(_INDEXES)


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


def test_the_upgrade_adds_an_empty_table_and_nullable_columns(migrated_hub: MigratedHub) -> None:
    runner, engine = migrated_hub(_PARENT)

    runner.upgrade(_REVISION)

    shape = _shape(engine)
    assert shape["sentinel_turns"][1] == _INDEXES
    assert {("grant_user_id", True), ("grant_identity_id", True)} <= set(shape["sentinel_wakes"][0])
    assert ("context_tokens", True) in shape["sentinel_conversations"][0]
    with engine.connect() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(sa.table("sentinel_turns"))).scalar_one() == 0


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
