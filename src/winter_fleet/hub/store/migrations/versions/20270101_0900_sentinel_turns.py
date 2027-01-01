"""The turns of sentinels' conversations, what each wake was granted, and how full a conversation's context is. Each step
inspects the store first, so a stopped run reruns to the unbroken end.

Revision ID: 20270101_0900_sentinel_turns
Revises: 20261231_1000_sentinel_conversations
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from alembic.operations import Operations

revision: str = "20270101_0900_sentinel_turns"
down_revision: str | None = "20261231_1000_sentinel_conversations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TURNS = "sentinel_turns"

#: Each nullable column added to a table already there.
_COLUMNS: tuple[tuple[str, str, type[sa.types.TypeEngine[Any]]], ...] = (
    ("sentinel_wakes", "grant_user_id", sa.String),
    ("sentinel_wakes", "grant_identity_id", sa.String),
    ("sentinel_conversations", "context_tokens", sa.Integer),
)

#: Each index of the new table, with its columns.
_INDEXES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("ix_sentinel_turns_tenant_conversation", ("tenant_id", "conversation_id", "seq")),
    ("ix_sentinel_turns_tenant_runner_received_at", ("tenant_id", "runner_id", "received_at")),
)


def _has_table(ops: Operations, table: str) -> bool:
    return sa.inspect(ops.get_bind()).has_table(table)


def _has_column(ops: Operations, table: str, name: str) -> bool:
    return any(c["name"] == name for c in sa.inspect(ops.get_bind()).get_columns(table))


def _has_index(ops: Operations, table: str, name: str) -> bool:
    return any(i["name"] == name for i in sa.inspect(ops.get_bind()).get_indexes(table))


def _up(ops: Operations) -> Iterator[str]:
    """Run the upgrade one change at a time, yielding after each column, the table and each index."""
    for table, name, kind in _COLUMNS:
        if not _has_column(ops, table, name):
            ops.add_column(table, sa.Column(name, kind(), nullable=True))
            yield f"add {table}.{name}"
    if not _has_table(ops, _TURNS):
        ops.create_table(
            _TURNS,
            sa.Column("conversation_id", sa.String(), nullable=False),
            sa.Column("seq", sa.Integer(), nullable=False),
            sa.Column("tenant_id", sa.String(), nullable=False),
            sa.Column("wake_id", sa.String(), nullable=False),
            sa.Column("runner_id", sa.String(), nullable=False),
            sa.Column("turn", sa.Text(), nullable=True),
            sa.Column("search_text", sa.Text(), nullable=True),
            sa.Column("call_ids", sa.Text(), nullable=False),
            sa.Column("byte_count", sa.Integer(), nullable=False),
            sa.Column("received_at", sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint("conversation_id", "seq", name="pk_sentinel_turns"),
            sa.ForeignKeyConstraint(
                ["conversation_id"],
                ["sentinel_conversations.conversation_id"],
                name="fk_sentinel_turns_conversation_id",
            ),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.tenant_id"], name="fk_sentinel_turns_tenant_id"),
        )
        yield f"create {_TURNS}"
    for name, columns in _INDEXES:
        if not _has_index(ops, _TURNS, name):
            ops.create_index(name, _TURNS, list(columns))
            yield f"index {name}"


def _down(ops: Operations) -> Iterator[str]:
    """Drop what the upgrade added, one piece at a time, each only while it is there."""
    if _has_table(ops, _TURNS):
        for name, _ in reversed(_INDEXES):
            if _has_index(ops, _TURNS, name):
                ops.drop_index(name, table_name=_TURNS)
                yield f"drop {name}"
        ops.drop_table(_TURNS)
        yield f"drop {_TURNS}"
    for table, name, _ in reversed(_COLUMNS):
        if _has_column(ops, table, name):
            ops.drop_column(table, name)
            yield f"drop {table}.{name}"


def upgrade() -> None:
    for _ in _up(op):  # pyright: ignore[reportArgumentType]  # alembic's ``op`` proxies an Operations instance.
        pass


def downgrade() -> None:
    for _ in _down(op):  # pyright: ignore[reportArgumentType]  # alembic's ``op`` proxies an Operations instance.
        pass
