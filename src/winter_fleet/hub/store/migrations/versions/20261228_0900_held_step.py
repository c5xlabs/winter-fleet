"""Remember a withheld completion reply even after the visit starts or the route goes away."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261228_0900_held_step"
down_revision: str | None = "20261227_0900_accountable_facts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _present() -> bool:
    return any(c["name"] == "held_step" for c in sa.inspect(op.get_bind()).get_columns("transitions"))


def upgrade() -> None:
    if not _present():
        op.add_column("transitions", sa.Column("held_step", sa.Boolean(), nullable=True))


def downgrade() -> None:
    if _present():
        op.drop_column("transitions", "held_step")
