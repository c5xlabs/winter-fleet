"""Record work's run-as choice, visit grants and runner features."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261229_0900_step_grants"
down_revision: str | None = "20261228_1100_candidacy"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_WORK = ("chunks", "cadences")


def _columns(table: str) -> set[str]:
    return {col["name"] for col in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    for table in _WORK:
        columns = _columns(table)
        if "run_as_identity_id" not in columns:
            op.add_column(table, sa.Column("run_as_identity_id", sa.String(), nullable=True))
        if "run_as" not in columns:
            # Adding the check with its column avoids copying either populated table on SQLite.
            check = sa.CheckConstraint(
                "(run_as IN ('builder', 'person') AND run_as_identity_id IS NULL)"
                " OR (run_as = 'identity' AND run_as_identity_id IS NOT NULL)",
                name=f"ck_{table}_run_as",
            )
            op.add_column(table, sa.Column("run_as", sa.String(), check, nullable=False, server_default="builder"))
    if not sa.inspect(op.get_bind()).has_table("step_grants"):
        op.create_table(
            "step_grants",
            sa.Column("start_id", sa.String(), primary_key=True),
            sa.Column("tenant_id", sa.String(), nullable=False),
            sa.Column("run_as", sa.String(), nullable=False),
            sa.Column("run_as_identity_id", sa.String(), nullable=True),
            sa.Column("user_id", sa.String(), nullable=False),
            sa.Column("reach", sa.Text(), nullable=False),
            sa.Column("hub_permissions", sa.Text(), nullable=False),
            sa.ForeignKeyConstraint(["start_id"], ["step_starts.start_id"], name="fk_step_grants_start_id"),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.tenant_id"], name="fk_step_grants_tenant_id"),
        )
    indexes = sa.inspect(op.get_bind()).get_indexes("step_grants")
    if not any(index["name"] == "ix_step_grants_tenant_start" for index in indexes):
        op.create_index("ix_step_grants_tenant_start", "step_grants", ["tenant_id", "start_id"])
    if "features" not in _columns("runner_registrations"):
        op.add_column("runner_registrations", sa.Column("features", sa.Text(), nullable=False, server_default="[]"))


def downgrade() -> None:
    if "features" in _columns("runner_registrations"):
        op.drop_column("runner_registrations", "features")
    if sa.inspect(op.get_bind()).has_table("step_grants"):
        op.drop_table("step_grants")
    for table in _WORK:
        columns = _columns(table)
        for column in ("run_as", "run_as_identity_id"):
            if column in columns:
                op.drop_column(table, column)
