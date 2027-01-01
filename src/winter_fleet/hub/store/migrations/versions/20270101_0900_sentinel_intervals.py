"""When each sentinel seat's interval last fell due, starting empty. Each step inspects the store first, so a stopped
run reruns to the unbroken end.

Revision ID: 20270101_0900_sentinel_intervals
Revises: 20261231_1000_sentinel_conversations
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

import sqlalchemy as sa
from alembic import op
from alembic.operations import Operations

revision: str = "20270101_0900_sentinel_intervals"
down_revision: str | None = "20261231_1000_sentinel_conversations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "sentinel_intervals"
#: Each index: its name, columns, and, for a unique one, the rows it covers.
_INDEXES: tuple[tuple[str, tuple[str, ...], str | None], ...] = (
    ("ix_sentinel_intervals_tenant_sentinel", ("tenant_id", "sentinel_id"), None),
    ("uq_sentinel_intervals_tenant_seat", ("tenant_id", "sentinel_id"), "project_id IS NULL"),
    ("uq_sentinel_intervals_project_seat", ("tenant_id", "sentinel_id", "project_id"), "project_id IS NOT NULL"),
)


def _has_table(ops: Operations) -> bool:
    return sa.inspect(ops.get_bind()).has_table(_TABLE)


def _has_index(ops: Operations, name: str) -> bool:
    return any(i["name"] == name for i in sa.inspect(ops.get_bind()).get_indexes(_TABLE))


def _up(ops: Operations) -> Iterator[str]:
    """Run the upgrade one change at a time, yielding after the table and each index."""
    if not _has_table(ops):
        ops.create_table(
            _TABLE,
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("tenant_id", sa.String(), nullable=False),
            sa.Column("sentinel_id", sa.String(), nullable=False),
            sa.Column("project_id", sa.String(), nullable=True),
            sa.Column("last_due", sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.tenant_id"], name="fk_sentinel_intervals_tenant_id"),
            sa.ForeignKeyConstraint(
                ["sentinel_id"], ["sentinels.sentinel_id"], name="fk_sentinel_intervals_sentinel_id"
            ),
            sa.ForeignKeyConstraint(["project_id"], ["projects.project_id"], name="fk_sentinel_intervals_projects"),
        )
        yield f"create {_TABLE}"
    for name, columns, rows in _INDEXES:
        if not _has_index(ops, name):
            where = None if rows is None else sa.text(rows)
            ops.create_index(
                name, _TABLE, list(columns), unique=rows is not None, sqlite_where=where, postgresql_where=where
            )
            yield f"index {name}"


def _down(ops: Operations) -> Iterator[str]:
    """Drop the indexes and the table, one at a time, each only while it is there."""
    if not _has_table(ops):
        return
    for name, *_ in reversed(_INDEXES):
        if _has_index(ops, name):
            ops.drop_index(name, table_name=_TABLE)
            yield f"drop {name}"
    ops.drop_table(_TABLE)
    yield f"drop {_TABLE}"


def upgrade() -> None:
    for _ in _up(op):  # pyright: ignore[reportArgumentType]  # alembic's ``op`` proxies an Operations instance.
        pass


def downgrade() -> None:
    for _ in _down(op):  # pyright: ignore[reportArgumentType]  # alembic's ``op`` proxies an Operations instance.
        pass
