"""What each run of a sentinel's model cost, and when a turn compacted its conversation. Each step inspects the store
first, so a stopped run can rerun.

Revision ID: 20270102_0900_sentinel_spending
Revises: 20270101_1000_sentinel_notes
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

import sqlalchemy as sa
from alembic import op
from alembic.operations import Operations

revision: str = "20270102_0900_sentinel_spending"
down_revision: str | None = "20270101_1000_sentinel_notes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "sentinel_invocations"
_INDEX = "ix_sentinel_invocations_tenant_ended_at"
_TURNS = "sentinel_turns"
_COMPACTED_AT = "compacted_at"


def _has_table(ops: Operations) -> bool:
    return sa.inspect(ops.get_bind()).has_table(_TABLE)


def _has_column(ops: Operations) -> bool:
    return any(c["name"] == _COMPACTED_AT for c in sa.inspect(ops.get_bind()).get_columns(_TURNS))


def _has_index(ops: Operations) -> bool:
    return any(i["name"] == _INDEX for i in sa.inspect(ops.get_bind()).get_indexes(_TABLE))


def _up(ops: Operations) -> Iterator[str]:
    """Run the upgrade one change at a time, yielding after each."""
    if not _has_column(ops):
        ops.add_column(_TURNS, sa.Column(_COMPACTED_AT, sa.DateTime(), nullable=True))
        yield f"add {_TURNS}.{_COMPACTED_AT}"
    if not _has_table(ops):
        ops.create_table(
            _TABLE,
            sa.Column("conversation_id", sa.String(), nullable=False),
            sa.Column("invocation_id", sa.String(), nullable=False),
            sa.Column("tenant_id", sa.String(), nullable=False),
            sa.Column("wake_id", sa.String(), nullable=False),
            sa.Column("runner_id", sa.String(), nullable=False),
            sa.Column("model", sa.String(), nullable=False),
            sa.Column("input_tokens", sa.Integer(), nullable=False),
            sa.Column("output_tokens", sa.Integer(), nullable=False),
            sa.Column("cache_read_tokens", sa.Integer(), nullable=False),
            sa.Column("cache_create_tokens", sa.Integer(), nullable=False),
            sa.Column("cost_usd", sa.Float(), nullable=True),
            sa.Column("estimated_cost_usd", sa.Float(), nullable=True),
            sa.Column("ended_at", sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint("conversation_id", "invocation_id", name="pk_sentinel_invocations"),
            sa.ForeignKeyConstraint(
                ["conversation_id"],
                ["sentinel_conversations.conversation_id"],
                name="fk_sentinel_invocations_conversation_id",
            ),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.tenant_id"], name="fk_sentinel_invocations_tenant_id"),
        )
        yield f"create {_TABLE}"
    if not _has_index(ops):
        ops.create_index(_INDEX, _TABLE, ["tenant_id", "ended_at"])
        yield f"index {_INDEX}"


def _down(ops: Operations) -> Iterator[str]:
    """Drop what the upgrade added, one piece at a time, each only while it is there."""
    if _has_table(ops):
        if _has_index(ops):
            ops.drop_index(_INDEX, table_name=_TABLE)
            yield f"drop {_INDEX}"
        ops.drop_table(_TABLE)
        yield f"drop {_TABLE}"
    if _has_column(ops):
        ops.drop_column(_TURNS, _COMPACTED_AT)
        yield f"drop {_TURNS}.{_COMPACTED_AT}"


def upgrade() -> None:
    for _ in _up(op):  # pyright: ignore[reportArgumentType]  # alembic's ``op`` proxies an Operations instance.
        pass


def downgrade() -> None:
    for _ in _down(op):  # pyright: ignore[reportArgumentType]  # alembic's ``op`` proxies an Operations instance.
        pass
