"""Existing work remains builder work, with no implied grant or runner support."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from tests.support.migrations.store_backends import MigratedHub
from tests.support.migrations.store_migrations import schema_snapshot

pytestmark = pytest.mark.component

_PARENT = "20261228_1100_candidacy"
_REVISION = "20261229_0900_step_grants"


def test_existing_work_and_runner(migrated_hub: MigratedHub) -> None:
    runner, engine = migrated_hub(_PARENT)
    before = schema_snapshot(engine, exemptions={}, name_exemptions={})
    with engine.begin() as conn:
        tenant, project = conn.execute(sa.text("SELECT tenant_id, project_id FROM projects LIMIT 1")).one()
        values = {"tenant": tenant, "project": project, "at": datetime(2026, 12, 29, tzinfo=UTC)}
        for statement in (
            "INSERT INTO graphs (graph_id, name, entry_node_id, definition_yaml, created_at, tenant_id)"
            " VALUES ('gr_old', 'old', 'nd_old', 'yaml', :at, :tenant)",
            "INSERT INTO chunks (chunk_id, graph_id, minted_at, tenant_id, project_id)"
            " VALUES ('ch_old', 'gr_old', :at, :tenant, :project)",
            "INSERT INTO cadences (cadence_id, slug, name, created_at, tenant_id, project_id)"
            " VALUES ('cad_old', 'old', 'Old', :at, :tenant, :project)",
            "INSERT INTO runner_registrations (runner_id, name, added_at, tenant_id)"
            " VALUES ('rn_old', 'old', :at, :tenant)",
        ):
            conn.execute(sa.text(statement), values)

    runner.upgrade(_REVISION)
    with engine.begin() as conn:
        assert conn.scalar(sa.text("SELECT features FROM runner_registrations WHERE runner_id = 'rn_old'")) == "[]"
        assert conn.scalar(sa.text("SELECT count(*) FROM step_grants")) == 0
        for table in ("chunks", "cadences"):
            work = sa.Table(table, sa.MetaData(), autoload_with=conn)
            assert conn.execute(sa.select(work.c.run_as, work.c.run_as_identity_id)).one() == ("builder", None)
            for kind, identity in (("builder", "id"), ("identity", None), ("other", None)):
                with pytest.raises(IntegrityError), conn.begin_nested():
                    conn.execute(work.update().values(run_as=kind, run_as_identity_id=identity))

    runner.downgrade(_PARENT)
    assert schema_snapshot(engine, exemptions={}, name_exemptions={}) == before
