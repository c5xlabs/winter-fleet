"""The sentinel conversations revision: two empty tables with their indexes, and two nullable columns; a rerun changes
nothing; the downgrade drops only what the upgrade added; and a run in either direction stopped after any step reruns
to the unbroken end."""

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

_PARENT = "20261231_0900_sentinels"
_REVISION = "20261231_1000_sentinel_conversations"
_MODULE = importlib.import_module(f"winter_fleet.hub.store.migrations.versions.{_REVISION}")
_INDEXES = {
    "sentinel_conversations": {
        "uq_sentinel_conversations_token_hash": ["token_hash"],
        "ix_sentinel_conversations_tenant_seat": ["tenant_id", "sentinel_id", "project_id", "opened_at"],
        "ix_sentinel_conversations_tenant_open": ["tenant_id", "opened_at", "conversation_id"],
        "uq_sentinel_conversations_open_tenant_seat": ["tenant_id", "sentinel_id"],
        "uq_sentinel_conversations_open_project_seat": ["tenant_id", "sentinel_id", "project_id"],
    },
    "sentinel_start_failures": {
        "ix_sentinel_start_failures_tenant_runner": ["tenant_id", "runner_id"],
        "uq_sentinel_start_failures_tenant_seat": ["tenant_id", "runner_id", "sentinel_id"],
        "uq_sentinel_start_failures_project_seat": ["tenant_id", "runner_id", "sentinel_id", "project_id"],
    },
}
#: The two columns, the wakes' index, and each table with its own.
_STEPS = 3 + len(_INDEXES) + sum(len(indexes) for indexes in _INDEXES.values())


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


def test_the_upgrade_adds_empty_tables_and_nullable_columns(migrated_hub: MigratedHub) -> None:
    runner, engine = migrated_hub(_PARENT)

    runner.upgrade(_REVISION)

    shape = _shape(engine)
    assert {table: shape[table][1] for table in _INDEXES} == _INDEXES
    assert ("sentinels", True) in shape["runner_registrations"][0]
    assert ("close_answer", True) in shape["sentinel_wakes"][0]
    assert "ix_sentinel_wakes_tenant_conversation" in shape["sentinel_wakes"][1]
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


def test_a_seat_holds_one_open_conversation(migrated_hub: MigratedHub) -> None:
    _, engine = migrated_hub(_REVISION)
    at = "2026-12-27 10:00:00"
    with engine.begin() as conn:
        _insert(conn, "tenants", tenant_id="a", name="a", created_at=at, created_by="operator")
        _insert(conn, "sentinels", sentinel_id="s1", tenant_id="a", name="gardener", created_at=at)
        held = {
            "tenant_id": "a",
            "sentinel_id": "s1",
            "definition_version": 1,
            "runner_id": "rn_1",
            "lease_version": 1,
            "opened_at": at,
        }
        _insert(conn, "sentinel_conversations", conversation_id="c1", **held)
        with pytest.raises(IntegrityError), conn.begin_nested():
            _insert(conn, "sentinel_conversations", conversation_id="c2", **held)

        conn.execute(sa.text("UPDATE sentinel_conversations SET ended_at = CURRENT_TIMESTAMP"))
        _insert(conn, "sentinel_conversations", conversation_id="c2", **held)
