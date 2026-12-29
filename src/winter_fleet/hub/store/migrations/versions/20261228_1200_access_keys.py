"""Tenant access keys, resolved by a hub-wide token hash."""

from __future__ import annotations

from collections.abc import Iterator, Sequence

import sqlalchemy as sa
from alembic import op
from alembic.operations import Operations

revision: str = "20261228_1200_access_keys"
down_revision: str | None = "20261229_0900_step_grants"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "access_keys"
_INDEXES = {f"ix_access_keys_tenant_{kind}": f"{kind}_id" for kind in ("user", "role", "identity")}


def _has_index(ops: Operations, name: str) -> bool:
    return any(i["name"] == name for i in sa.inspect(ops.get_bind()).get_indexes(_TABLE))


def _up(ops: Operations) -> Iterator[str]:
    if not sa.inspect(ops.get_bind()).has_table(_TABLE):
        ops.create_table(
            _TABLE,
            sa.Column("key_id", sa.String(), nullable=False),
            sa.Column("tenant_id", sa.String(), nullable=False),
            sa.Column("user_id", sa.String(), nullable=False),
            sa.Column("name", sa.String(), nullable=False),
            sa.Column("hint", sa.String(), nullable=False),
            sa.Column("token_hash", sa.String(), nullable=False),
            sa.Column("acts_as", sa.String(), nullable=False),
            sa.Column("role_id", sa.String(), nullable=True),
            sa.Column("project_id", sa.String(), nullable=True),
            sa.Column("identity_id", sa.String(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("expires_at", sa.DateTime(), nullable=False),
            sa.Column("last_used_at", sa.DateTime(), nullable=True),
            sa.Column("ended_at", sa.DateTime(), nullable=True),
            sa.Column("ended_cause", sa.String(), nullable=True),
            sa.Column("ended_by", sa.String(), nullable=True),
            sa.UniqueConstraint("token_hash", name="uq_access_keys_token_hash"),
            sa.CheckConstraint(
                "(acts_as = 'person' AND role_id IS NOT NULL AND identity_id IS NULL) OR "
                "(acts_as = 'identity' AND identity_id IS NOT NULL AND role_id IS NULL AND project_id IS NULL)",
                name="ck_access_keys_acts_as",
            ),
            sa.CheckConstraint(
                "(ended_at IS NULL AND ended_by IS NULL AND ended_cause IS NULL) OR "
                "(ended_at IS NOT NULL AND ended_by IS NOT NULL AND ended_cause IN ('revoked', 'member-removed') "
                "AND ended_cause IS NOT NULL)",
                name="ck_access_keys_ended",
            ),
            sa.PrimaryKeyConstraint("key_id"),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.tenant_id"], name="fk_access_keys_tenant_id"),
        )
        yield f"create {_TABLE}"
    for name, column in _INDEXES.items():
        if not _has_index(ops, name):
            ops.create_index(name, _TABLE, ["tenant_id", column])
            yield f"index {name}"


def _down(ops: Operations) -> Iterator[str]:
    if not sa.inspect(ops.get_bind()).has_table(_TABLE):
        return
    for name in _INDEXES:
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
