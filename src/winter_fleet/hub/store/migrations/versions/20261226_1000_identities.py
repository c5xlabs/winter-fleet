"""Automation identities, starting empty. Each step inspects the store first, so a stopped run
reruns to the unbroken end.

Revision ID: 20261226_1000_identities
Revises: 20261226_0900_acts
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

import sqlalchemy as sa
from alembic import op
from alembic.operations import Operations

revision: str = "20261226_1000_identities"
down_revision: str | None = "20261226_0900_acts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "automation_identities"
_INDEX = "uq_automation_identities_tenant_name"


def _has_index(ops: Operations) -> bool:
    return any(i["name"] == _INDEX for i in sa.inspect(ops.get_bind()).get_indexes(_TABLE))


def _up(ops: Operations) -> Iterator[str]:
    if not sa.inspect(ops.get_bind()).has_table(_TABLE):
        ops.create_table(
            _TABLE,
            sa.Column("identity_id", sa.String(), nullable=False),
            sa.Column("tenant_id", sa.String(), nullable=False),
            sa.Column("name", sa.String(), nullable=False),
            sa.Column("project_id", sa.String(), nullable=True),
            sa.Column("created_by", sa.String(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("removed_at", sa.DateTime(), nullable=True),
            sa.PrimaryKeyConstraint("identity_id"),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.tenant_id"], name="fk_automation_identities_tenant_id"),
            sa.ForeignKeyConstraint(["project_id"], ["projects.project_id"], name="fk_automation_identities_projects"),
        )
        yield f"create {_TABLE}"
    if not _has_index(ops):
        live = sa.text("removed_at IS NULL")
        ops.create_index(_INDEX, _TABLE, ["tenant_id", "name"], unique=True, sqlite_where=live, postgresql_where=live)
        yield f"index {_INDEX}"


def _down(ops: Operations) -> Iterator[str]:
    if not sa.inspect(ops.get_bind()).has_table(_TABLE):
        return
    if _has_index(ops):
        ops.drop_index(_INDEX, table_name=_TABLE)
        yield f"drop {_INDEX}"
    ops.drop_table(_TABLE)
    yield f"drop {_TABLE}"


def upgrade() -> None:
    for _ in _up(op):  # pyright: ignore[reportArgumentType]  # alembic's ``op`` proxies an Operations instance.
        pass


def downgrade() -> None:
    for _ in _down(op):  # pyright: ignore[reportArgumentType]  # alembic's ``op`` proxies an Operations instance.
        pass
