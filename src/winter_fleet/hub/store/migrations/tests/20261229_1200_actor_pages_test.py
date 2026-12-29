"""Seek actor pages by channel or identity, with act id breaking ties at the same instant."""

import pytest
import sqlalchemy as sa

from tests.support.migrations.store_backends import MigratedHub
from tests.support.migrations.store_migrations import schema_snapshot

pytestmark = pytest.mark.component

_PARENT = "20261229_1100_deletion_actor"
_REVISION = "20261229_1200_actor_pages"
_REPLACED = "ix_acts_tenant_identity"
_ADDED = {
    "ix_acts_identity_page": ["tenant_id", "identity_id", "at", "act_id"],
    "ix_acts_via_page": ["tenant_id", "via", "at", "act_id"],
}


def _indexes(engine: sa.Engine) -> dict[str | None, list[str | None]]:
    return {index["name"]: list(index["column_names"]) for index in sa.inspect(engine).get_indexes("acts")}


def _assert_upgraded(engine: sa.Engine) -> None:
    indexes = _indexes(engine)
    assert _REPLACED not in indexes
    assert {name: indexes.get(name) for name in _ADDED} == _ADDED


def test_upgrade_rerun_and_downgrade(migrated_hub: MigratedHub) -> None:
    runner, engine = migrated_hub(_PARENT)
    before = schema_snapshot(engine, exemptions={}, name_exemptions={})
    assert _indexes(engine)[_REPLACED] == ["tenant_id", "identity_id", "at"]

    runner.upgrade(_REVISION)
    _assert_upgraded(engine)

    # A rerun over indexes already swapped, as after an interrupted upgrade left unstamped.
    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE alembic_version SET version_num=:revision"), {"revision": _PARENT})
    runner.upgrade(_REVISION)
    _assert_upgraded(engine)

    runner.downgrade(_PARENT)
    # The downgrade rerun over indexes already swapped back, likewise.
    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE alembic_version SET version_num=:revision"), {"revision": _REVISION})
    runner.downgrade(_PARENT)
    assert schema_snapshot(engine, exemptions={}, name_exemptions={}) == before

    runner.upgrade(_REVISION)
    _assert_upgraded(engine)
