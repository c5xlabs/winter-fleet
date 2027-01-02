"""Record sentinel conversations and the turns waiting for the hub, and let a usage row belong to a conversation in
place of a lease. Every existing usage row keeps its lease. The downgrade drops the conversations' usage rows alone."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20270101_1000_sentinel_conversations"
down_revision: str | None = "20261229_1000_restart_reap"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_USAGE = "usage_facts"
_OWNER = "conversation_id"
_CHECK = "ck_usage_facts_one_owner"
_LEASE_COLUMNS = (("lease_id", sa.String()), ("chunk_id", sa.String()), ("node_id", sa.String()), ("epoch", sa.Integer()))


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _owned_by_conversations() -> bool:
    return any(column["name"] == _OWNER for column in sa.inspect(op.get_bind()).get_columns(_USAGE))


def _drop_stale_copy() -> None:
    copy = f"_alembic_tmp_{_USAGE}"[:50]
    if _has_table(copy):
        op.drop_table(copy)


def upgrade() -> None:
    if not _has_table("sentinel_conversations"):
        op.create_table(
            "sentinel_conversations",
            sa.Column("conversation_id", sa.String(), nullable=False),
            sa.Column("runner_id", sa.String(), nullable=False),
            sa.Column("sentinel_name", sa.String(), nullable=False),
            sa.Column("project_slug", sa.String(), nullable=True),
            sa.Column("lease_version", sa.Integer(), nullable=False),
            sa.Column("counts", sa.Boolean(), nullable=False),
            sa.Column("harness_id", sa.String(), nullable=False),
            sa.Column("session_id", sa.String(), nullable=True),
            sa.Column("secret_hash", sa.String(), nullable=False),
            sa.Column("pid", sa.Integer(), nullable=True),
            sa.Column("pgid", sa.Integer(), nullable=True),
            sa.Column("process_start_time", sa.String(), nullable=True),
            sa.Column("wake_id", sa.String(), nullable=True),
            sa.Column("wake_summary", sa.Text(), nullable=True),
            sa.Column("wake_started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("queued_behind", sa.Integer(), nullable=True),
            sa.Column("context_tokens", sa.Integer(), nullable=True),
            sa.Column("turns", sa.Integer(), nullable=False),
            sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("end_cause", sa.String(), nullable=True),
            sa.PrimaryKeyConstraint("conversation_id"),
        )
        op.create_index(
            "ix_sentinel_conversations_runner_id_ended_at", "sentinel_conversations", ["runner_id", "ended_at"]
        )
    if not _has_table("sentinel_turn_buffer"):
        op.create_table(
            "sentinel_turn_buffer",
            sa.Column("conversation_id", sa.String(), nullable=False),
            sa.Column("seq", sa.Integer(), nullable=False),
            sa.Column("turn", sa.Text(), nullable=False),
            sa.Column("runner_id", sa.String(), nullable=False),
            sa.PrimaryKeyConstraint("conversation_id", "seq", name="pk_sentinel_turn_buffer"),
        )
    if not _owned_by_conversations():
        _drop_stale_copy()
        with op.batch_alter_table(_USAGE) as batch:
            for name, kind in _LEASE_COLUMNS:
                batch.alter_column(name, existing_type=kind, nullable=True)
            batch.add_column(sa.Column(_OWNER, sa.String(), nullable=True))
            batch.create_check_constraint(_CHECK, "(lease_id IS NULL) <> (conversation_id IS NULL)")


def downgrade() -> None:
    if _owned_by_conversations():
        _drop_stale_copy()
        op.execute(sa.text("DELETE FROM usage_facts WHERE lease_id IS NULL"))
        with op.batch_alter_table(_USAGE) as batch:
            batch.drop_constraint(_CHECK, type_="check")
            batch.drop_column(_OWNER)
            for name, kind in _LEASE_COLUMNS:
                batch.alter_column(name, existing_type=kind, nullable=False)
    for table in ("sentinel_turn_buffer", "sentinel_conversations"):
        if _has_table(table):
            op.drop_table(table)
