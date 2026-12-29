"""Existing visits gain no bearer when token storage lands."""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.support.migrations.store_backends import MigratedHub
from tests.support.migrations.store_migrations import schema_snapshot

pytestmark = pytest.mark.component

_PARENT = "20261228_1300_key_lifetime"
_REVISION = "20261229_1000_step_tokens"


def test_credentials_start_empty(migrated_hub: MigratedHub) -> None:
    runner, engine = migrated_hub(_PARENT)
    before = schema_snapshot(engine, exemptions={}, name_exemptions={})
    runner.upgrade(_REVISION)
    with engine.connect() as conn:
        assert conn.scalar(sa.text("SELECT count(*) FROM step_tokens")) == 0
        assert sa.inspect(conn).get_pk_constraint("step_tokens")["constrained_columns"] == ["token_hash"]
    runner.downgrade(_PARENT)
    assert schema_snapshot(engine, exemptions={}, name_exemptions={}) == before
