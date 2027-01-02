"""A conversation from before the revision owes its hub every run, and keeps its row through the downgrade."""

import pytest
import sqlalchemy as sa

from tests.support.migrations.store_backends import RunnerHost
from winter_fleet.foundation.store.engine import create_engine_from_url
from winter_fleet.runner import runtime

pytestmark = pytest.mark.component
_PARENT = "20270101_1000_sentinel_conversations"
_REVISION = "20270102_0900_sentinel_invocations"


def test_a_conversation_from_before_has_no_run_taken_and_survives_the_downgrade(runner_host: RunnerHost) -> None:
    config = runner_host(_PARENT)
    migration = runtime.migration_runner(config)
    engine = create_engine_from_url(config.db_url)
    columns = (
        "conversation_id, runner_id, sentinel_name, lease_version, counts, harness_id, secret_hash, turns, opened_at"
    )
    values = "'cv_1', 'r1', 'watcher', 1, false, 'claude_code', 'h', 0, '2027-01-01 00:00:00'"
    try:
        with engine.begin() as conn:
            conn.execute(sa.text(f"INSERT INTO sentinel_conversations ({columns}) VALUES ({values})"))
        for _ in range(2):
            migration.upgrade(_REVISION)
        with engine.connect() as conn:
            assert conn.execute(sa.text("SELECT invocations_taken FROM sentinel_conversations")).scalar_one() == 0
        migration.downgrade(_PARENT)
        names = {column["name"] for column in sa.inspect(engine).get_columns("sentinel_conversations")}
        assert "invocations_taken" not in names
        with engine.connect() as conn:
            assert conn.execute(sa.text("SELECT conversation_id FROM sentinel_conversations")).scalar_one() == "cv_1"
    finally:
        engine.dispose()
