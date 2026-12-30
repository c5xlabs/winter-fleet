"""Remember a restart cutoff until the previous worker exits."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261229_1000_restart_reap"
down_revision: str | None = "20261226_1100_floor_clear_person"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "resume_intents"
_COLUMN = "reap_reason"


def _present() -> bool:
    return any(column["name"] == _COLUMN for column in sa.inspect(op.get_bind()).get_columns(_TABLE))


def upgrade() -> None:
    if not _present():
        op.add_column(_TABLE, sa.Column(_COLUMN, sa.String(), nullable=True))


def downgrade() -> None:
    if not _present():
        return
    copy = f"_alembic_tmp_{_TABLE}"[:50]
    if sa.inspect(op.get_bind()).has_table(copy):
        op.drop_table(copy)
    with op.batch_alter_table(_TABLE) as batch:
        batch.drop_column(_COLUMN)
