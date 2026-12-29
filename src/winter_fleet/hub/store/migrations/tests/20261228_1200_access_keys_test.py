"""The access-key revision starts empty and restores the prior schema on downgrade."""

import pytest
import sqlalchemy as sa

from tests.support.migrations.store_backends import MigratedHub
from tests.support.migrations.store_migrations import schema_snapshot

pytestmark = pytest.mark.component

_PARENT = "20261229_0900_step_grants"
_REVISION = "20261228_1200_access_keys"


def test_access_keys_round_trip(migrated_hub: MigratedHub) -> None:
    runner, engine = migrated_hub(_PARENT)
    before = schema_snapshot(engine, exemptions={}, name_exemptions={})
    runner.upgrade(_REVISION)
    inspector = sa.inspect(engine)
    assert inspector.get_pk_constraint("access_keys")["constrained_columns"] == ["key_id"]
    assert [u["column_names"] for u in inspector.get_unique_constraints("access_keys")] == [["token_hash"]]
    assert {tuple(i["column_names"]) for i in inspector.get_indexes("access_keys") if not i["unique"]} == {
        ("tenant_id", "user_id"),
        ("tenant_id", "role_id"),
        ("tenant_id", "identity_id"),
    }
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT COUNT(*) FROM access_keys")).scalar_one() == 0
    runner.downgrade(_PARENT)
    assert schema_snapshot(engine, exemptions={}, name_exemptions={}) == before
