"""Global device requests, with user codes reserved only while pending."""

from __future__ import annotations

from collections.abc import Iterator, Sequence

import sqlalchemy as sa
from alembic import op
from alembic.operations import Operations

revision: str = "20261229_1300_device_requests"
down_revision: str | None = "20261229_1200_actor_pages"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "device_requests"
_PENDING = "uq_device_requests_pending_user"
_EXPIRY = "ix_device_requests_expiry"


def _up(ops: Operations) -> Iterator[str]:
    if not sa.inspect(ops.get_bind()).has_table(_TABLE):
        ops.create_table(
            _TABLE,
            sa.Column("request_id", sa.String(), primary_key=True),
            sa.Column("device_code_hash", sa.String(), nullable=False),
            sa.Column("user_code_hash", sa.String(), nullable=False),
            sa.Column("machine_name", sa.String(), nullable=False),
            sa.Column("address", sa.String(), nullable=False),
            sa.Column("asked_at", sa.DateTime(), nullable=False),
            sa.Column("expires_at", sa.DateTime(), nullable=False),
            sa.Column("polled_at", sa.DateTime(), nullable=True),
            sa.Column("interval_seconds", sa.Integer(), nullable=False),
            sa.Column("state", sa.String(), nullable=False),
            sa.Column("user_id", sa.String(), nullable=True),
            sa.Column("grant", sa.JSON(none_as_null=True), nullable=True),
            sa.UniqueConstraint("device_code_hash", name="uq_device_requests_device"),
            sa.CheckConstraint("state IN ('pending', 'approved', 'denied', 'used')", name="ck_device_requests_state"),
        )
        yield f"create {_TABLE}"
    indexes = {i["name"] for i in sa.inspect(ops.get_bind()).get_indexes(_TABLE)}
    if _PENDING not in indexes:
        pending = sa.text("state = 'pending'")
        ops.create_index(
            _PENDING, _TABLE, ["user_code_hash"], unique=True, sqlite_where=pending, postgresql_where=pending
        )
        yield f"index {_PENDING}"
    if _EXPIRY not in indexes:
        ops.create_index(_EXPIRY, _TABLE, ["expires_at"])
        yield f"index {_EXPIRY}"


def _down(ops: Operations) -> Iterator[str]:
    if sa.inspect(ops.get_bind()).has_table(_TABLE):
        ops.drop_table(_TABLE)
        yield f"drop {_TABLE}"


def upgrade() -> None:
    for _ in _up(op):  # pyright: ignore[reportArgumentType]  # alembic's op proxies Operations.
        pass


def downgrade() -> None:
    for _ in _down(op):  # pyright: ignore[reportArgumentType]  # alembic's op proxies Operations.
        pass
