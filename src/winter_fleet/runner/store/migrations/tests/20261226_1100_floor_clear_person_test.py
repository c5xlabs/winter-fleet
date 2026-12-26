"""A floor clear already recorded names no signed-in person, and only that column comes and goes."""

import pytest
import sqlalchemy as sa

from tests.support.migrations.store_backends import RunnerHost
from winter_fleet.foundation.store.engine import create_engine_from_url
from winter_fleet.runner import runtime

pytestmark = pytest.mark.component
_PARENT = "20261226_1000_lease_acts_on_hub"
_REVISION = "20261226_1100_floor_clear_person"
_OWNER = {"subscription_floor_clears": "slug", "runner_floor_clears": "runner_id"}
_TABLES = tuple(_OWNER)


def _columns(engine: sa.Engine, table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(engine).get_columns(table)}


def _record(conn: sa.Connection, table: str) -> None:
    conn.execute(
        sa.text(
            f"INSERT INTO {table} ({_OWNER[table]}, cleared_at, \"by\") VALUES ('own', '2026-12-26 00:00:00', 'bob')"
        )
    )


def _kept(conn: sa.Connection, table: str) -> list[tuple[object, ...]]:
    return [tuple(row) for row in conn.execute(sa.text(f'SELECT {_OWNER[table]}, "by" FROM {table}'))]


def test_a_recorded_clear_names_nobody_and_only_the_column_comes_and_goes(runner_host: RunnerHost) -> None:
    config = runner_host(_PARENT)
    migration = runtime.migration_runner(config)
    engine = create_engine_from_url(config.db_url)
    try:
        parent = {table: _columns(engine, table) for table in _TABLES}
        with engine.begin() as conn:
            for table in _TABLES:
                _record(conn, table)
        migration.upgrade(_REVISION)
        with engine.begin() as conn:
            for table in _TABLES:
                assert _columns(engine, table) == parent[table] | {"by_user_id"}
                assert conn.execute(sa.text(f"SELECT by_user_id FROM {table}")).scalar_one() is None
                conn.execute(sa.text(f"UPDATE {table} SET by_user_id = 'usr_1'"))
        migration.downgrade(_PARENT)
        with engine.connect() as conn:
            for table in _TABLES:
                assert _columns(engine, table) == parent[table]
                assert _kept(conn, table) == [("own", "bob")]
    finally:
        engine.dispose()


@pytest.mark.migration_backend_only(
    "sqlite", reason="PostgreSQL DDL is transactional, so only SQLite keeps a partial migration"
)
def test_each_direction_completes_over_a_partial_run(runner_host: RunnerHost) -> None:
    config = runner_host(_REVISION)
    migration = runtime.migration_runner(config)
    engine = create_engine_from_url(config.db_url)
    try:
        with engine.begin() as conn:
            for table in _TABLES:
                _record(conn, table)
            conn.execute(sa.text("ALTER TABLE runner_floor_clears DROP COLUMN by_user_id"))
            conn.execute(sa.text("CREATE TABLE _alembic_tmp_subscription_floor_clears (id INTEGER)"))
        migration.downgrade(_PARENT)
        assert all("by_user_id" not in _columns(engine, table) for table in _TABLES)
        assert "_alembic_tmp_subscription_floor_clears" not in sa.inspect(engine).get_table_names()
        with engine.begin() as conn:
            conn.execute(sa.text("ALTER TABLE subscription_floor_clears ADD COLUMN by_user_id VARCHAR"))
        migration.upgrade(_REVISION)
        assert migration.current_revision() == _REVISION
        with engine.connect() as conn:
            for table in _TABLES:
                assert "by_user_id" in _columns(engine, table)
                assert _kept(conn, table) == [("own", "bob")]
    finally:
        engine.dispose()
