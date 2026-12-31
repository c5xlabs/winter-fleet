"""Which sentinels a runner serves, the conversations sentinels hold, a runner's failed starts, and what a wake's close
was answered. Each step inspects the store first, so a stopped run reruns to the unbroken end.

Revision ID: 20261231_1000_sentinel_conversations
Revises: 20261231_0900_sentinels
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from alembic.operations import Operations

revision: str = "20261231_1000_sentinel_conversations"
down_revision: str | None = "20261231_0900_sentinels"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Each column added to a table already there: nullable text.
_COLUMNS = (("runner_registrations", "sentinels"), ("sentinel_wakes", "close_answer"))


def _key(table: str, column: str, target: str, name: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], [target], name=f"fk_{table}_{name}")


def _tenant(table: str) -> sa.ForeignKeyConstraint:
    return _key(table, "tenant_id", "tenants.tenant_id", "tenant_id")


def _sentinel(table: str) -> sa.ForeignKeyConstraint:
    return _key(table, "sentinel_id", "sentinels.sentinel_id", "sentinel_id")


def _text(name: str, *, nullable: bool = False) -> sa.Column[Any]:
    return sa.Column(name, sa.String(), nullable=nullable)


def _instant(name: str, *, nullable: bool = False) -> sa.Column[Any]:
    return sa.Column(name, sa.DateTime(), nullable=nullable)


def _integer(name: str) -> sa.Column[Any]:
    return sa.Column(name, sa.Integer(), nullable=False)


def _tables() -> dict[str, tuple[sa.Column[Any] | sa.Constraint, ...]]:
    """Each table's columns and constraints, built anew each time, since a column belongs to one table."""
    return {
        "sentinel_conversations": (
            _text("conversation_id"),
            _text("tenant_id"),
            _text("sentinel_id"),
            _text("project_id", nullable=True),
            _integer("definition_version"),
            _text("area_project_id", nullable=True),
            _text("runner_id"),
            _integer("lease_version"),
            _text("token_hash", nullable=True),
            _instant("opened_at"),
            _instant("ended_at", nullable=True),
            _text("end_cause", nullable=True),
            sa.Column("detail", sa.Text(), nullable=True),
            sa.PrimaryKeyConstraint("conversation_id"),
            _tenant("sentinel_conversations"),
            _sentinel("sentinel_conversations"),
            _key("sentinel_conversations", "project_id", "projects.project_id", "projects"),
            _key("sentinel_conversations", "area_project_id", "projects.project_id", "area_projects"),
        ),
        "sentinel_start_failures": (
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            _text("tenant_id"),
            _text("runner_id"),
            _text("sentinel_id"),
            _text("project_id", nullable=True),
            _integer("failures"),
            sa.Column("detail", sa.Text(), nullable=True),
            _instant("retry_at"),
            sa.PrimaryKeyConstraint("id"),
            _tenant("sentinel_start_failures"),
            _sentinel("sentinel_start_failures"),
            _key("sentinel_start_failures", "project_id", "projects.project_id", "projects"),
        ),
    }


_OPEN = "ended_at IS NULL"
_FAILED_SEAT = ("tenant_id", "runner_id", "sentinel_id")
#: Each index: its table, name, columns, whether it is unique, and the rows it covers when not all.
_INDEXES: tuple[tuple[str, str, tuple[str, ...], bool, str | None], ...] = (
    ("sentinel_wakes", "ix_sentinel_wakes_tenant_conversation", ("tenant_id", "conversation_id"), False, None),
    ("sentinel_conversations", "uq_sentinel_conversations_token_hash", ("token_hash",), True, None),
    (
        "sentinel_conversations",
        "ix_sentinel_conversations_tenant_seat",
        ("tenant_id", "sentinel_id", "project_id", "opened_at"),
        False,
        None,
    ),
    (
        "sentinel_conversations",
        "ix_sentinel_conversations_tenant_open",
        ("tenant_id", "opened_at", "conversation_id"),
        False,
        _OPEN,
    ),
    (
        "sentinel_conversations",
        "uq_sentinel_conversations_open_tenant_seat",
        ("tenant_id", "sentinel_id"),
        True,
        f"{_OPEN} AND project_id IS NULL",
    ),
    (
        "sentinel_conversations",
        "uq_sentinel_conversations_open_project_seat",
        ("tenant_id", "sentinel_id", "project_id"),
        True,
        f"{_OPEN} AND project_id IS NOT NULL",
    ),
    (
        "sentinel_start_failures",
        "ix_sentinel_start_failures_tenant_runner",
        ("tenant_id", "runner_id"),
        False,
        None,
    ),
    (
        "sentinel_start_failures",
        "uq_sentinel_start_failures_tenant_seat",
        _FAILED_SEAT,
        True,
        "project_id IS NULL",
    ),
    (
        "sentinel_start_failures",
        "uq_sentinel_start_failures_project_seat",
        (*_FAILED_SEAT, "project_id"),
        True,
        "project_id IS NOT NULL",
    ),
)


def _has_table(ops: Operations, table: str) -> bool:
    return sa.inspect(ops.get_bind()).has_table(table)


def _has_column(ops: Operations, table: str, name: str) -> bool:
    return any(c["name"] == name for c in sa.inspect(ops.get_bind()).get_columns(table))


def _has_index(ops: Operations, table: str, name: str) -> bool:
    return any(i["name"] == name for i in sa.inspect(ops.get_bind()).get_indexes(table))


def _up(ops: Operations) -> Iterator[str]:
    """Run the upgrade one change at a time, yielding after each column, table and index."""
    for table, name in _COLUMNS:
        if not _has_column(ops, table, name):
            ops.add_column(table, sa.Column(name, sa.Text(), nullable=True))
            yield f"add {table}.{name}"
    for table, parts in _tables().items():
        if not _has_table(ops, table):
            ops.create_table(table, *parts)
            yield f"create {table}"
    for table, name, columns, unique, rows in _INDEXES:
        if not _has_index(ops, table, name):
            where = None if rows is None else sa.text(rows)
            ops.create_index(name, table, list(columns), unique=unique, sqlite_where=where, postgresql_where=where)
            yield f"index {name}"


def _down(ops: Operations) -> Iterator[str]:
    """Drop what the upgrade added, one piece at a time, each only while it is there."""
    for table, name, *_ in reversed(_INDEXES):
        if _has_table(ops, table) and _has_index(ops, table, name):
            ops.drop_index(name, table_name=table)
            yield f"drop {name}"
    for table in reversed(_tables()):
        if _has_table(ops, table):
            ops.drop_table(table)
            yield f"drop {table}"
    for table, name in reversed(_COLUMNS):
        if _has_column(ops, table, name):
            ops.drop_column(table, name)
            yield f"drop {table}.{name}"


def upgrade() -> None:
    for _ in _up(op):  # pyright: ignore[reportArgumentType]  # alembic's ``op`` proxies an Operations instance.
        pass


def downgrade() -> None:
    for _ in _down(op):  # pyright: ignore[reportArgumentType]  # alembic's ``op`` proxies an Operations instance.
        pass
