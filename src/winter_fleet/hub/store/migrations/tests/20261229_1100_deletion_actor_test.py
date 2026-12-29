"""An old deletion retains its person without inventing an agent."""

import pytest
import sqlalchemy as sa

from tests.support.migrations.store_backends import MigratedHub
from tests.support.migrations.store_migrations import schema_snapshot

pytestmark = pytest.mark.component


def test_prior_deletion_survives(migrated_hub: MigratedHub) -> None:
    parent = "20261229_1000_step_tokens"
    runner, engine = migrated_hub(parent)
    before = schema_snapshot(engine, exemptions={}, name_exemptions={})
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO tenant_deletions (tenant_id, name, closed_at, deleted_by) "
                "VALUES ('old', 'old', '2026-01-01 00:00:00', 'person')"
            )
        )
    runner.upgrade("20261229_1100_deletion_actor")
    with engine.connect() as conn:
        assert conn.execute(
            sa.text(
                "SELECT deleted_by, via_id, via_name, identity_id, identity_name FROM tenant_deletions WHERE tenant_id='old'"
            )
        ).one() == ("person", None, None, None, None)
    runner.downgrade(parent)
    assert schema_snapshot(engine, exemptions={}, name_exemptions={}) == before
