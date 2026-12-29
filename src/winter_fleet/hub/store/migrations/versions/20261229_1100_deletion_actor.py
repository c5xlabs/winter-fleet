"""Keep visit attribution after a tenant's acts have been drained."""

import sqlalchemy as sa
from alembic import op

revision = "20261229_1100_deletion_actor"
down_revision = "20261229_1000_step_tokens"
branch_labels = None
depends_on = None

_FIELDS = ("via_id", "via_name", "identity_id", "identity_name")


def _columns() -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns("tenant_deletions")}


def upgrade() -> None:
    for name in sorted(set(_FIELDS) - _columns()):
        op.add_column("tenant_deletions", sa.Column(name, sa.String(), nullable=True))


def downgrade() -> None:
    for name in sorted(set(_FIELDS) & _columns()):
        op.drop_column("tenant_deletions", name)
