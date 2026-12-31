"""The sentinels revision: five empty tables with their indexes; a rerun changes nothing;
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

_PARENT = "20261229_1300_device_requests"
_REVISION = "20261231_0900_sentinels"
_MODULE = importlib.import_module(f"winter_fleet.hub.store.migrations.versions.{_REVISION}")
_INDEXES = {
    "sentinels": {"uq_sentinels_tenant_name": ["tenant_id", "name"]},
    "sentinel_definitions": {
        "ix_sentinel_definitions_tenant_sentinel": ["tenant_id", "sentinel_id", "version"],
        "ix_sentinel_definitions_tenant_identity": ["tenant_id", "identity_id"],
    },
    "sentinel_wake_kinds": {"ix_sentinel_wake_kinds_tenant_kind": ["tenant_id", "kind"]},
    "sentinel_standing_facts": {"ix_sentinel_standing_facts_tenant_sentinel": ["tenant_id", "sentinel_id", "id"]},
    "sentinel_wakes": {
        "ix_sentinel_wakes_tenant_queue": ["tenant_id", "sentinel_id", "project_id", "queued_at", "wake_id"],
        "ix_sentinel_wakes_tenant_seat": ["tenant_id", "sentinel_id", "project_id"],
        "uq_sentinel_wakes_interval_tenant_seat": ["tenant_id", "sentinel_id"],
        "uq_sentinel_wakes_interval_project_seat": ["tenant_id", "sentinel_id", "project_id"],
        "ix_sentinel_wakes_closed": ["closed_at", "wake_id"],
    },
}
_STEPS = len(_INDEXES) + sum(len(indexes) for indexes in _INDEXES.values())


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


def test_the_upgrade_adds_empty_tables_with_their_indexes(migrated_hub: MigratedHub) -> None:
    runner, engine = migrated_hub(_PARENT)

    runner.upgrade(_REVISION)

    shape = _shape(engine)
    assert {table: shape[table][1] for table in _INDEXES} == _INDEXES
    with engine.connect() as conn:
        for table in _INDEXES:
            assert conn.execute(sa.select(sa.func.count()).select_from(sa.table(table))).scalar_one() == 0, table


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


def test_a_live_name_and_a_waiting_interval_are_each_held_once(migrated_hub: MigratedHub) -> None:
    _, engine = migrated_hub(_REVISION)
    at = "2026-12-27 10:00:00"
    with engine.begin() as conn:
        _insert(conn, "tenants", tenant_id="a", name="a", created_at=at, created_by="operator")
        _insert(conn, "sentinels", sentinel_id="s1", tenant_id="a", name="gardener", created_at=at)
        with pytest.raises(IntegrityError), conn.begin_nested():
            _insert(conn, "sentinels", sentinel_id="s2", tenant_id="a", name="gardener", created_at=at)
        wake = {"tenant_id": "a", "sentinel_id": "s1", "queued_at": at}
        _insert(conn, "sentinel_wakes", wake_id="w1", kind="interval", **wake)
        _insert(conn, "sentinel_wakes", wake_id="w2", kind="by-hand", **wake)
        _insert(conn, "sentinel_wakes", wake_id="w3", kind="by-hand", **wake)
        with pytest.raises(IntegrityError), conn.begin_nested():
            _insert(conn, "sentinel_wakes", wake_id="w4", kind="interval", **wake)

        conn.execute(sa.text("UPDATE sentinels SET removed_at = CURRENT_TIMESTAMP"))
        conn.execute(sa.text("UPDATE sentinel_wakes SET started_at = CURRENT_TIMESTAMP"))
        _insert(conn, "sentinels", sentinel_id="s2", tenant_id="a", name="gardener", created_at=at)
        _insert(conn, "sentinel_wakes", wake_id="w4", kind="interval", **wake)
