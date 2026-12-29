"""The lifetime revision preserves existing settings and reverses cleanly."""

from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.support.migrations.project_columns_migration import insert
from tests.support.migrations.store_backends import Backend, MigratedHub, Selection, hub_stores
from tests.support.migrations.store_migrations import schema_snapshot
from winter_fleet.hub.store import schema as s

pytestmark = [pytest.mark.component]

_PARENT = "20261228_1200_access_keys"
_REVISION = "20261228_1300_key_lifetime"


def _snapshot(engine: sa.Engine) -> dict[str, object]:
    return schema_snapshot(engine, exemptions={}, name_exemptions={})


def test_the_upgrade_adds_the_column_as_the_schema_declares(
    migrated_hub: MigratedHub, store_backend: Backend, store_selection: Selection, tmp_path: Path
) -> None:
    runner, engine = migrated_hub(_PARENT)
    runner.upgrade(_REVISION)
    with hub_stores(store_backend, tmp_path / "declared", store_selection.postgres_url) as peer:
        _, declared = peer("head")
        s.metadata.drop_all(declared)
        s.metadata.create_all(declared)
        assert _snapshot(engine)["tenant_settings"] == _snapshot(declared)["tenant_settings"]


def test_existing_tenants_start_without_a_limit_and_survive_a_round_trip(migrated_hub: MigratedHub) -> None:
    runner, engine = migrated_hub(_PARENT)
    before = _snapshot(engine)
    insert(engine, "tenants", [{"tenant_id": "t", "name": "tenant"}])
    insert(engine, "urgencies", [{"urgency_id": "u", "tenant_id": "t", "slug": "standard"}])
    insert(engine, "tenant_settings", [{"tenant_id": "t", "default_urgency_id": "u", "revision": 3}])
    runner.upgrade(_REVISION)
    with engine.connect() as conn:
        assert (
            conn.execute(sa.text("SELECT max_key_lifetime_days FROM tenant_settings WHERE tenant_id='t'")).scalar_one()
            is None
        )
    runner.downgrade(_PARENT)
    assert _snapshot(engine) == before
    runner.upgrade(_REVISION)
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT revision FROM tenant_settings WHERE tenant_id='t'")).scalar_one() == 3
