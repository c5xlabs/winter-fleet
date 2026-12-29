"""Track reported leases and reversible withdrawals per visit."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261228_1000_step_lease"
down_revision: str | None = "20261228_0900_held_step"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _present() -> bool:
    return any(c["name"] == "lease_state" for c in sa.inspect(op.get_bind()).get_columns("step_starts"))


def upgrade() -> None:
    if not _present():
        op.add_column("step_starts", sa.Column("lease_state", sa.String(), nullable=True))

    op.execute("""UPDATE step_starts SET lease_state = 'reported'
            WHERE ended_at IS NULL AND lease_state IS NULL AND EXISTS (
                SELECT 1 FROM lease_facts l WHERE l.tenant_id = step_starts.tenant_id
                AND l.chunk_id = step_starts.chunk_id AND l.minted_at >= step_starts.started_at)""")


def downgrade() -> None:
    if _present():
        op.drop_column("step_starts", "lease_state")
