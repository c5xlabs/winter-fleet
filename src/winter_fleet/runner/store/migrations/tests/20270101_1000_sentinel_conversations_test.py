"""A usage row keeps its lease across the revision, and the way back drops the conversations' rows alone."""

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from tests.support.migrations.store_backends import RunnerHost
from winter_fleet.foundation.store.engine import create_engine_from_url
from winter_fleet.runner import runtime

pytestmark = pytest.mark.component
_PARENT = "20261229_1000_restart_reap"
_REVISION = "20270101_1000_sentinel_conversations"
_TABLES = {"sentinel_conversations", "sentinel_turn_buffer"}


def _insert(conn: sa.Connection, **owner: object) -> None:
    usage = sa.Table("usage_facts", sa.MetaData(), autoload_with=conn)
    figures = dict.fromkeys(("input_tokens", "output_tokens", "cache_read_tokens", "cache_create_tokens"), 1)
    row = {"generation": 1, "kind": "spawn", "model": "m", "cost_usd": 1.0, "cost_is_share": False, **figures}
    at = datetime(2026, 12, 31, tzinfo=UTC)
    conn.execute(sa.insert(usage).values(runner_id="r1", recorded_at=at, **row, **owner))


def test_usage_rows_survive_both_ways_and_each_has_one_owner(runner_host: RunnerHost) -> None:
    config = runner_host(_PARENT)
    migration = runtime.migration_runner(config)
    engine = create_engine_from_url(config.db_url)
    lease = {"lease_id": "l1", "chunk_id": "c1", "node_id": "n1", "epoch": 1}
    rows = sa.text("SELECT lease_id, chunk_id, node_id, epoch, cost_usd FROM usage_facts ORDER BY id")
    try:
        with engine.begin() as conn:
            _insert(conn, **lease)
            before = conn.execute(rows).all()
        migration.upgrade(_REVISION)
        assert set(sa.inspect(engine).get_table_names()) >= _TABLES
        with engine.begin() as conn:
            assert conn.execute(rows).all() == before
            _insert(conn, conversation_id="cv_1")
        for owners in ({}, {**lease, "conversation_id": "cv_1"}):
            with pytest.raises(IntegrityError), engine.begin() as conn:
                _insert(conn, **owners)
        migration.downgrade(_PARENT)
        inspector = sa.inspect(engine)
        assert _TABLES.isdisjoint(inspector.get_table_names())
        columns = {column["name"]: column["nullable"] for column in inspector.get_columns("usage_facts")}
        assert "conversation_id" not in columns
        assert not any(columns[name] for name in lease)
        with engine.connect() as conn:
            assert conn.execute(rows).all() == before
    finally:
        engine.dispose()
