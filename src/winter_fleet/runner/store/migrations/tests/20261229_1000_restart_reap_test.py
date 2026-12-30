"""Existing restart intents remain resumable across the cutoff migration."""

import pytest
import sqlalchemy as sa

from tests.support.migrations.store_backends import RunnerHost
from winter_fleet.foundation.store.engine import create_engine_from_url
from winter_fleet.runner import runtime

pytestmark = pytest.mark.component
_PARENT = "20261226_1100_floor_clear_person"
_REVISION = "20261229_1000_restart_reap"


def test_existing_intent_has_no_cutoff_and_survives_downgrade(runner_host: RunnerHost) -> None:
    config = runner_host(_PARENT)
    migration = runtime.migration_runner(config)
    engine = create_engine_from_url(config.db_url)
    try:
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO resume_intents (runner_id, lease_id, marked_at) VALUES ('r1', 'l1', '2026-12-29 00:00:00')"
                )
            )
        migration.upgrade(_REVISION)
        with engine.begin() as conn:
            assert conn.execute(sa.text("SELECT reap_reason FROM resume_intents")).scalar_one() is None
            conn.execute(sa.text("UPDATE resume_intents SET reap_reason = 'reap-stalled'"))
        migration.downgrade(_PARENT)
        assert "reap_reason" not in {column["name"] for column in sa.inspect(engine).get_columns("resume_intents")}
        with engine.connect() as conn:
            assert conn.execute(sa.text("SELECT lease_id FROM resume_intents")).scalar_one() == "l1"
    finally:
        engine.dispose()
