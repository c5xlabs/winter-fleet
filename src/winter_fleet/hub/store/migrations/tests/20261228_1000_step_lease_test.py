"""A downgrade restores the schema before visit lease tracking."""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.support.migrations.store_backends import MigratedHub
from tests.support.migrations.store_migrations import schema_snapshot

pytestmark = [pytest.mark.component]

_PARENT = "20261228_0900_held_step"
_REVISION = "20261228_1000_step_lease"


def test_lease_state_round_trip(migrated_hub: MigratedHub) -> None:
    runner, engine = migrated_hub(_PARENT)
    before = schema_snapshot(engine, exemptions={}, name_exemptions={})
    runner.upgrade(_REVISION)
    assert "lease_state" in {column["name"] for column in sa.inspect(engine).get_columns("step_starts")}
    runner.downgrade(_PARENT)
    assert schema_snapshot(engine, exemptions={}, name_exemptions={}) == before
