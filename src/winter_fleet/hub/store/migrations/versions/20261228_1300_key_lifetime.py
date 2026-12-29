"""Add the optional tenant limit on access key lifetime, in days."""

from __future__ import annotations

from collections.abc import Iterator, Sequence

import sqlalchemy as sa
from alembic import op
from alembic.operations import Operations

revision: str = "20261228_1300_key_lifetime"
down_revision: str | None = "20261228_1200_access_keys"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "tenant_settings"
_COLUMN = "max_key_lifetime_days"
_BATCH_COPY = f"_alembic_tmp_{_TABLE}"


def _columns(ops: Operations) -> set[str]:
    return {str(c["name"]) for c in sa.inspect(ops.get_bind()).get_columns(_TABLE)}


def _up(ops: Operations) -> Iterator[str]:
    if _COLUMN not in _columns(ops):
        ops.add_column(_TABLE, sa.Column(_COLUMN, sa.Integer(), nullable=True))
        yield f"add {_TABLE}.{_COLUMN}"


def _down(ops: Operations) -> Iterator[str]:
    """Drop the column while it is there, removing a stale SQLite batch copy first."""
    if sa.inspect(ops.get_bind()).has_table(_BATCH_COPY):
        ops.drop_table(_BATCH_COPY)
        yield f"drop {_BATCH_COPY}"
    if _COLUMN in _columns(ops):
        with ops.batch_alter_table(_TABLE) as batch:
            batch.drop_column(_COLUMN)
        yield f"drop {_TABLE}.{_COLUMN}"


def upgrade() -> None:
    for _ in _up(op):  # pyright: ignore[reportArgumentType]  # alembic's ``op`` proxies an Operations instance.
        pass


def downgrade() -> None:
    for _ in _down(op):  # pyright: ignore[reportArgumentType]  # alembic's ``op`` proxies an Operations instance.
        pass
