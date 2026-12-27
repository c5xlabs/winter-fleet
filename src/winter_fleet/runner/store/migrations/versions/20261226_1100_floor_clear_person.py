"""Keep the hub user id of a signed-in person who opens a floor by hand; every clear already recorded names none."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261226_1100_floor_clear_person"
down_revision: str | None = "20261226_1000_lease_acts_on_hub"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("subscription_floor_clears", "runner_floor_clears")
_COLUMN = "by_user_id"


def _present(table: str) -> bool:
    return any(column["name"] == _COLUMN for column in sa.inspect(op.get_bind()).get_columns(table))


def upgrade() -> None:
    for table in _TABLES:
        if not _present(table):
            op.add_column(table, sa.Column(_COLUMN, sa.String(), nullable=True))


def downgrade() -> None:
    for table in reversed(_TABLES):
        if not _present(table):
            continue
        copy = f"_alembic_tmp_{table}"[:50]
        if sa.inspect(op.get_bind()).has_table(copy):
            op.drop_table(copy)
        with op.batch_alter_table(table) as batch:
            batch.drop_column(_COLUMN)
