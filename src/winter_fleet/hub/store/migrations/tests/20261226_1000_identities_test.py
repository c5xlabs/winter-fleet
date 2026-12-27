"""The automation identities revision: the empty table and its indexes match the schema; a rerun changes nothing;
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
from sqlalchemy.exc import IntegrityError

from tests.support.migrations.store_backends import MigratedHub

pytestmark = pytest.mark.component

_PARENT = "20261226_0900_default_graph_setting"
_REVISION = "20261226_1000_identities"
_MODULE = importlib.import_module(f"winter_fleet.hub.store.migrations.versions.{_REVISION}")
_INDEXES = {
    "uq_automation_identities_tenant_name": ["tenant_id", "name"],
    "ix_automation_identities_tenant_project": ["tenant_id", "project_id"],
}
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


def test_the_upgrade_adds_an_empty_table_with_its_indexes(migrated_hub: MigratedHub) -> None:
    runner, engine = migrated_hub(_PARENT)

    runner.upgrade(_REVISION)

    assert _shape(engine)["automation_identities"][1] == _INDEXES
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT COUNT(*) FROM automation_identities")).scalar_one() == 0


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


def test_only_live_names_are_unique_within_a_tenant(migrated_hub: MigratedHub) -> None:
    _, engine = migrated_hub(_REVISION)
    insert = sa.text(
        "INSERT INTO automation_identities (identity_id, tenant_id, name, created_by, created_at) "
        "VALUES (:id, :tenant, 'builder', 'operator', CURRENT_TIMESTAMP)"
    )
    with engine.begin() as conn:
        for tenant in ("a", "b"):
            conn.execute(
                sa.text(
                    "INSERT INTO tenants (tenant_id, name, created_at, created_by) "
                    "VALUES (:tenant, :tenant, CURRENT_TIMESTAMP, 'operator')"
                ),
                {"tenant": tenant},
            )
            conn.execute(insert, {"id": tenant, "tenant": tenant})
        with pytest.raises(IntegrityError), conn.begin_nested():
            conn.execute(insert, {"id": "replacement", "tenant": "a"})
        conn.execute(sa.text("UPDATE automation_identities SET removed_at = CURRENT_TIMESTAMP WHERE tenant_id = 'a'"))
        conn.execute(insert, {"id": "replacement", "tenant": "a"})
