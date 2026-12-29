"""Hash-only credentials bound to one visit grant and route."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261229_1000_step_tokens"
down_revision: str | None = "20261228_1300_key_lifetime"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("step_tokens"):
        op.create_table(
            "step_tokens",
            sa.Column("token_hash", sa.String(), primary_key=True),
            sa.Column(
                "tenant_id",
                sa.String(),
                sa.ForeignKey("tenants.tenant_id", name="fk_step_tokens_tenant_id"),
                nullable=False,
            ),
            sa.Column(
                "start_id",
                sa.String(),
                sa.ForeignKey("step_grants.start_id", name="fk_step_tokens_start_id"),
                nullable=False,
            ),
            sa.Column(
                "route_id",
                sa.String(),
                sa.ForeignKey("route_created.route_id", name="fk_step_tokens_route_id"),
                nullable=False,
            ),
            sa.Column("runner_id", sa.String(), nullable=False),
            sa.Column("issued_at", sa.DateTime(), nullable=False),
            sa.Column("expires_at", sa.DateTime(), nullable=False),
            sa.Column("ended_at", sa.DateTime(), nullable=True),
        )
    name = "uq_step_tokens_tenant_start_live"
    if not any(i["name"] == name for i in sa.inspect(op.get_bind()).get_indexes("step_tokens")):
        live = sa.text("ended_at IS NULL")
        op.create_index(
            name, "step_tokens", ["tenant_id", "start_id"], unique=True, sqlite_where=live, postgresql_where=live
        )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("step_tokens"):
        op.drop_table("step_tokens")
