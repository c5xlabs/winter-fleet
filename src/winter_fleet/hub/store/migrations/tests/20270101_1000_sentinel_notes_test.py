"""The sentinel notes revision: two empty tables with their indexes, and three nullable columns on ``acts``, filled for a
sentinel's own acts from their wakes; a rerun changes nothing; the downgrade drops only what the upgrade added; and a
run in either direction stopped after any step reruns to the unbroken end."""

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

_PARENT = "20270101_0900_sentinel_turns"
_REVISION = "20270101_1000_sentinel_notes"
_MODULE = importlib.import_module(f"winter_fleet.hub.store.migrations.versions.{_REVISION}")
_NOTES_INDEXES = {
    "uq_sentinel_notes_tenant_seat": ["tenant_id", "sentinel_id", "revision"],
    "uq_sentinel_notes_project_seat": ["tenant_id", "sentinel_id", "project_id", "revision"],
}
_REPORTS_INDEXES = {
    "ix_sentinel_reports_tenant_at": ["tenant_id", "at", "report_id"],
    "ix_sentinel_reports_tenant_about": ["tenant_id", "about_kind", "about_id"],
}
_ACTS_INDEXES = {
    "ix_acts_sentinel_page": ["tenant_id", "sentinel_id", "at", "act_id"],
    "ix_acts_tenant_call": ["tenant_id", "call_id"],
}
_ADDED = {"sentinel_id", "conversation_id", "call_id"}
#: The three columns, the two tables, and their indexes.
_STEPS = 5 + len(_NOTES_INDEXES) + len(_REPORTS_INDEXES) + len(_ACTS_INDEXES)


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


def test_the_upgrade_adds_two_empty_tables_and_nullable_columns(migrated_hub: MigratedHub) -> None:
    runner, engine = migrated_hub(_PARENT)

    runner.upgrade(_REVISION)

    shape = _shape(engine)
    assert shape["sentinel_notes"][1] == _NOTES_INDEXES
    assert shape["sentinel_reports"][1] == _REPORTS_INDEXES
    assert {(name, True) for name in _ADDED} <= set(shape["acts"][0])
    assert _ACTS_INDEXES.items() <= shape["acts"][1].items()
    with engine.connect() as conn:
        for table in ("sentinel_notes", "sentinel_reports"):
            assert conn.execute(sa.select(sa.func.count()).select_from(sa.table(table))).scalar_one() == 0


def test_an_act_already_stored_is_given_its_wakes_sentinel_and_conversation(migrated_hub: MigratedHub) -> None:
    runner, engine = migrated_hub(_PARENT)
    at = "2027-01-01 09:00:00"
    with engine.begin() as conn:
        tenant = conn.execute(sa.text("SELECT tenant_id FROM tenants")).scalars().first()
        assert tenant is not None
        conn.execute(
            sa.text("INSERT INTO sentinels (sentinel_id, tenant_id, name, created_at) VALUES ('sen_1', :t, 'g', :at)"),
            {"t": tenant, "at": at},
        )
        conn.execute(
            sa.text(
                "INSERT INTO sentinel_wakes (wake_id, tenant_id, sentinel_id, kind, queued_at, conversation_id)"
                " VALUES ('wk_1', :t, 'sen_1', 'by-hand', :at, 'snc_1')"
            ),
            {"t": tenant, "at": at},
        )
        for act_id, via, via_id in (("act_1", "sentinel", "wk_1"), ("act_2", "session", None)):
            conn.execute(
                sa.text(
                    "INSERT INTO acts (act_id, tenant_id, at, kind, subject_kind, subject_id, subject_name, via, via_id)"
                    " VALUES (:act, :t, :at, 'chunk.promote', 'chunk', 'ch_1', 'ch_1', :via, :via_id)"
                ),
                {"act": act_id, "t": tenant, "at": at, "via": via, "via_id": via_id},
            )

    runner.upgrade(_REVISION)

    with engine.connect() as conn:
        named = conn.execute(
            sa.text("SELECT act_id, sentinel_id, conversation_id, call_id FROM acts ORDER BY act_id")
        ).all()
    assert [tuple(row) for row in named] == [("act_1", "sen_1", "snc_1", None), ("act_2", None, None, None)]
    runner.downgrade(_PARENT)
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM acts")).scalar_one() == 2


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
