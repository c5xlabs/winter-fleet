"""Record how many runs of a conversation's model the hub has taken. Those of a conversation from before count as not
sent, and the hub takes them for a day after it ended."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20270102_0900_sentinel_invocations"
down_revision: str | None = "20270101_1000_sentinel_conversations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "sentinel_conversations"
_COLUMN = "invocations_taken"


def _has_column() -> bool:
    return any(column["name"] == _COLUMN for column in sa.inspect(op.get_bind()).get_columns(_TABLE))


def upgrade() -> None:
    if not _has_column():
        op.add_column(_TABLE, sa.Column(_COLUMN, sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    if _has_column():
        op.drop_column(_TABLE, _COLUMN)
